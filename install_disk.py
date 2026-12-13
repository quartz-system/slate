"""Apply a reviewed whole-disk plan for the x86-64 QEMU development profile."""

from contextlib import contextmanager
import fcntl
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

from coordinator import (KERNEL_LOCK, RELEASE_FILES, SystemDeclaration, parse_release_manifest,
                         release_fingerprint, revalidate_plan)
from boot_menu import publish_menu
from storage import device_id, read


TOOLS = ("sfdisk", "mkfs.fat", "mkfs.btrfs", "btrfs", "blkid", "mount",
         "umount", "tar", "cpio", "grub-mkstandalone", "grub-editenv",
         "mmd", "mcopy", "mren", "sync", "file", "cp")
REQUIRED_ROOT = {"usr/sbin/garnet", "usr/libexec/quartz-core", "etc/quartz/services.tsv"}


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


@contextmanager
def mounted(device, destination, *options):
    run("mount", *options, device, destination)
    try:
        yield destination
    finally:
        run("umount", destination)


def snapshot_release(source, destination):
    destination.mkdir()
    lock = source / KERNEL_LOCK
    files = (*RELEASE_FILES, "SHA256SUMS")
    if lock.exists() or lock.is_symlink():
        files += (KERNEL_LOCK,)
    for name in files:
        path = source / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Missing regular release file: {name}")
        shutil.copyfile(path, destination / name)


def kernel_lock(directory, kernel_digest):
    path = directory / KERNEL_LOCK
    if not path.exists():
        return None
    with path.open("rb") as source:
        contents = source.read(513)
    match = re.fullmatch(
        rb"kernel-lock-1\tx86-64-qemu\t([a-zA-Z0-9][a-zA-Z0-9_.+-]*)"
        rb"\t([a-zA-Z0-9][a-zA-Z0-9_.+-]*)\t([0-9a-f]{64})\t[0-9a-f]{64}\n",
        contents,
    )
    if len(contents) > 512 or match is None:
        raise ValueError("Invalid x86-64 QEMU kernel.lock.")
    if match[3].decode("ascii") != kernel_digest:
        raise ValueError("The release kernel differs from the selected kernel.lock.")
    return tuple(field.decode("ascii") for field in match.groups())


def boot_identity(artifact, release, root_id):
    manifest = (artifact / "SHA256SUMS").read_bytes()
    lock = kernel_lock(artifact, parse_release_manifest(manifest)["kernel"])
    if lock is None:
        return None
    build, version, kernel_digest = lock
    return (f"{release} {root_id} {build} {version} {kernel_digest} "
            f"{hashlib.sha256(manifest).hexdigest()}\n")


def verify_release(directory, expected, bash=""):
    digest = release_fingerprint(directory, expected)
    manifest = parse_release_manifest((directory / "SHA256SUMS").read_bytes())
    for name, checksum in manifest.items():
        path = directory / name
        if path.is_symlink() or not path.is_file():
            raise ValueError(f"Missing regular release file: {name}")
        with path.open("rb") as artifact:
            if hashlib.file_digest(artifact, "sha256").hexdigest() != checksum:
                raise ValueError(f"Release checksum failed: {name}")
    if release_fingerprint(directory, expected) != digest:
        raise ValueError("Release manifest changed during verification.")
    kernel_lock(directory, manifest["kernel"])
    with subprocess.Popen(("tar", "-tf", directory / "rootfs.tar"),
                          text=True, stdout=subprocess.PIPE) as listing:
        files = {line.strip().removeprefix("./") for line in listing.stdout}
        if "usr/sbin" in files and "usr/bin/garnet" in files:
            files.add("usr/sbin/garnet")
        if listing.wait() or not REQUIRED_ROOT.issubset(files):
            raise ValueError("The release must contain garnet, quartz-core, and a service manifest.")
        if bash and f"usr/lib/quartz/subsystems/bash/{bash}/bin/bash" not in files:
            raise ValueError(f"The release does not contain Bash build {bash}.")
    return digest


def wait_for_partitions(device):
    root = Path("/sys/class/block") / device.name
    for _ in range(50):
        partitions = {}
        for child in root.iterdir():
            number = read(child / "partition")
            identity = read(child / "dev")
            node = Path("/dev") / child.name
            if number and identity and device_id(node) == identity:
                partitions[number] = node
        if set(partitions) == {"1", "2"}:
            return partitions["1"], partitions["2"]
        time.sleep(0.1)
    raise ValueError("The expected EFI and Btrfs partition devices did not appear.")


def filesystem_id(partition):
    return run("blkid", "-s", "UUID", "-o", "value", partition,
               text=True, stdout=subprocess.PIPE).stdout.strip()


def prepare_boot(build, artifact, busybox, release, root_id, esp_id=None):
    initrd = build / "initramfs"
    for name in ("bin", "dev", "proc", "sys", "run", "newroot"):
        (initrd / name).mkdir(parents=True, exist_ok=True)
    shutil.copy2(busybox, initrd / "bin" / "busybox")
    boot_script = initrd / "init"
    shutil.copyfile(Path(__file__).with_name("installed-init"), boot_script)
    boot_script.chmod(0o755)
    (initrd / "deployment").write_text(f"{release} {root_id}\n", encoding="ascii")
    identity = boot_identity(artifact, release, root_id)
    if identity is not None:
        (initrd / "boot-identity").write_text(identity, encoding="ascii")
    entries = sorted(str(entry.relative_to(initrd)) for entry in initrd.rglob("*"))
    archive = run("cpio", "--null", "--quiet", "-o", "-H", "newc", cwd=initrd,
                  input=("\0".join(entries) + "\0").encode(), stdout=subprocess.PIPE).stdout
    (build / "initramfs.gz").write_bytes(gzip.compress(archive, mtime=0))
    shutil.copyfile(artifact / "kernel", build / "linux")
    if esp_id is None:
        return

    config = build / "grub.cfg"
    config.write_text(
        f"search --no-floppy --fs-uuid --set=root {esp_id.lower()}\n"
        "serial --speed=115200\nterminal_output serial console\n"
        "configfile /quartz/menu.cfg\n", encoding="ascii")
    run("grub-mkstandalone", "-O", "x86_64-efi",
        "--modules=part_gpt fat search search_fs_uuid linux serial configfile normal loadenv test",
        "-o", build / "BOOTX64.EFI",
        f"boot/grub/grub.cfg={config}")


def stage_base(filesystem, artifact, declaration, plan, root_id, previous=None):
    releases = filesystem / "@base"
    releases.mkdir(exist_ok=True)
    destination = releases / declaration.release
    if destination.exists():
        raise ValueError("That base release is already staged.")
    temporary = Path(tempfile.mkdtemp(prefix=".installing-", dir=releases))
    temporary.rmdir()
    home = filesystem / "@home"
    state = filesystem / "@state"
    for path in (home, state):
        if not path.exists():
            run("btrfs", "subvolume", "create", path)
    run("btrfs", "subvolume", "create", temporary)
    try:
        populate_base(temporary, artifact, declaration, plan, root_id,
                      releases, home, state, previous)
        run("btrfs", "property", "set", "-ts", temporary, "ro", "true")
        temporary.rename(destination)
        run("sync", "-f", filesystem)
    finally:
        if temporary.exists():
            run("btrfs", "subvolume", "delete", temporary)


def populate_base(temporary, artifact, declaration, plan, root_id,
                  releases, home, state, previous):
    run("tar", "--numeric-owner", "-xpf", artifact / "rootfs.tar", "-C", temporary)
    if not all((temporary / file).is_file() for file in REQUIRED_ROOT):
        raise ValueError("The release must contain garnet, quartz-core, and a service manifest.")
    if declaration.bash:
        store = temporary / "usr" / "lib" / "quartz" / "subsystems" / "bash"
        runtime = store / declaration.bash
        if runtime.is_symlink() or not os.access(runtime / "bin" / "bash", os.X_OK):
            raise ValueError(f"Bash build {declaration.bash} is unavailable.")
        (store / "current").unlink(missing_ok=True)
        (store / "current").symlink_to(declaration.bash)
    first_user = temporary / "usr" / "libexec" / "quartz-first-user"
    shutil.copyfile(Path(__file__).with_name("first_user.py"), first_user)
    first_user.chmod(0o755)
    if (temporary / "usr/share/quartz/first-run-required").is_file():
        console = first_user.with_name("quartz-first-user-console")
        shutil.copyfile(Path(__file__).with_name("first-user-console"), console)
        console.chmod(0o755)
        manifest = temporary / "etc/quartz/services.tsv"
        with manifest.open("a", encoding="ascii") as services:
            services.write("first-user\tsystem\t0\t0\tauto\texec\t5000\t3000\t0\t60000\t-\t"
                           "/usr/libexec/quartz-first-user-console\n")
    configuration = state / "etc" / declaration.release
    (temporary / "etc" / "quartz" / "install-volume").write_text(root_id + "\n", encoding="ascii")
    identity = boot_identity(artifact, declaration.release, root_id)
    if identity is not None:
        boot_record = temporary / "usr/lib/quartz/boot-identity"
        boot_record.parent.mkdir(parents=True, exist_ok=True)
        boot_record.write_text(identity, encoding="ascii")
    copies = [("etc", configuration)]
    if previous is None:
        copies += [("var", state / "var"), ("home", home)]
    for name, destination in copies:
        destination.mkdir(parents=True, exist_ok=True)
        source = temporary / name
        source.mkdir(exist_ok=True)
        run("cp", "-a", f"{source}/.", destination)
    for directory in ("home", "var"):
        (temporary / directory).mkdir(exist_ok=True)
    if previous is not None:
        preserve_accounts(releases / previous / "etc", temporary / "etc",
                          state / "etc" / previous, configuration)
    (configuration / "hostname").write_text(declaration.hostname + "\n", encoding="ascii")
    records = state / "deployments" / declaration.release
    records.mkdir(parents=True, exist_ok=True)
    (records / "deployment.json").write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8")
    (records / "system.scm").write_text(declaration.to_scheme(), encoding="utf-8")
    if previous is None:
        shutil.copyfile(records / "deployment.json", state / "deployment.json")
        shutil.copyfile(records / "system.scm", state / "system.scm")


def preserve_accounts(previous_base, new_base, previous_settings, new_settings):
    for name in ("passwd", "group", "shadow", "gshadow"):
        old, new = previous_base / name, new_base / name
        if not old.exists() and not new.exists():
            continue
        # Require a migration before switching between different system account maps.
        if not old.is_file() or not new.is_file() or old.read_bytes() != new.read_bytes():
            raise ValueError(f"The new release needs an account migration for {name}.")
        run("cp", "-a", "--", previous_settings / name, new_settings / name)


def write_target(target, artifact, busybox, declaration, plan, work):
    """Write the approved target. The caller owns authorization and revalidation."""
    layout = "label: gpt\nsize=512MiB, type=U\ntype=L\n"
    run("sfdisk", "--wipe", "always", "--wipe-partitions", "always",
        target, input=layout, text=True)
    esp, data = wait_for_partitions(target)
    run("mkfs.fat", "-F", "32", "-n", "QUARTZEFI", esp)
    run("mkfs.btrfs", "--force", "--label", "quartz", data)
    root_id = filesystem_id(data)
    esp_id = filesystem_id(esp)
    root, efi = work / "root", work / "efi"
    root.mkdir()
    efi.mkdir()
    with mounted(data, root, "-t", "btrfs", "-o", "subvolid=5") as filesystem:
        stage_base(filesystem, artifact, declaration, plan, root_id)
        (filesystem / "@state" / "boot-volumes").write_text(f"{root_id} {esp_id}\n", encoding="ascii")
        run("sync", "-f", filesystem)
    prepare_boot(work, artifact, busybox, declaration.release,
                 root_id, esp_id)
    boot_release = efi / "quartz" / declaration.release
    boot_release.mkdir(parents=True)
    for name in ("linux", "initramfs.gz"):
        shutil.copyfile(work / name, boot_release / name)
    run("grub-editenv", efi / "quartz" / "grubenv", "create")
    publish_menu(efi, [declaration.release], declaration.release)
    # Publish through the EFI partition directly. The installer kernel
    # need not mount a FAT filesystem to write the firmware boot files.
    run("mmd", "-i", esp, "::/EFI", "::/EFI/BOOT")
    run("mcopy", "-s", "-i", esp, efi / "quartz", "::/")
    run("mcopy", "-i", esp, work / "BOOTX64.EFI", "::/EFI/BOOT/BOOTX64.NEW")
    run("sync", "-f", esp)
    run("mren", "-i", esp, "::/EFI/BOOT/BOOTX64.NEW", "::/EFI/BOOT/BOOTX64.EFI")
    run("sync", "-f", esp)


def apply_disk(reviewed, release_dir, busybox, confirmation):
    if os.geteuid() != 0:
        raise PermissionError("Applying a disk plan requires administrator access.")
    declaration = SystemDeclaration(**reviewed["declaration"])
    if declaration.operation != "entire-disk" or not re.fullmatch(r"/dev/vd[a-z]+", declaration.device):
        raise ValueError("This installer supports whole-disk installation on the QEMU virtio target.")
    if confirmation != reviewed.get("plan_id"):
        raise ValueError("Confirm the reviewed plan ID before erasing the target disk.")
    if not reviewed.get("target", {}).get("sequence"):
        raise ValueError("The reviewed disk has no kernel disk sequence. Refresh the plan.")
    missing = [tool for tool in TOOLS if not shutil.which(tool)]
    if missing:
        raise ValueError(f"Missing installation tools: {', '.join(missing)}")
    busybox = busybox.resolve(strict=True)
    if not busybox.is_file() or not os.access(busybox, os.X_OK):
        raise ValueError("Supply an executable static x86-64 BusyBox.")
    description = run("file", "-b", busybox, text=True, stdout=subprocess.PIPE).stdout
    if "x86-64" not in description or not any(kind in description for kind in ("statically linked", "static-pie linked")):
        raise ValueError("Supply an executable static x86-64 BusyBox.")
    if not Path("/usr/lib/grub/x86_64-efi/modinfo.sh").is_file():
        raise ValueError("Install the x86-64 EFI GRUB modules before applying a plan.")
    release_dir = release_dir.resolve(strict=True)
    target = Path(declaration.device)
    with open("/run/lock/quartz-disk-install.lock", "a", encoding="ascii") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        work = Path(tempfile.mkdtemp(prefix="quartz-install-"))
        try:
            artifact = work / "release"
            snapshot_release(release_dir, artifact)
            digest = verify_release(artifact, declaration.release, declaration.bash)
            # Hold the device lock through revalidation and publication.
            with target.open("rb") as disk:
                fcntl.flock(disk, fcntl.LOCK_EX | fcntl.LOCK_NB)
                plan = revalidate_plan(reviewed, artifact_digest=digest)
                write_target(target, artifact, busybox, declaration, plan, work)
        finally:
            if not any(os.path.ismount(work / name) for name in ("root", "efi")):
                shutil.rmtree(work)
