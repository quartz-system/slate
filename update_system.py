"""Stage and select retained releases on an installed quartz disk."""

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

from boot_menu import publish_menu, read_menu, select_retained, set_trial
from install_disk import filesystem_id, mounted, prepare_boot, run, stage_base, verify_release, wait_for_partitions


@contextmanager
def installed_disk(device):
    if os.geteuid() != 0:
        raise PermissionError("Managing installed releases requires administrator access.")
    if not re.fullmatch(r"/dev/vd[a-z]+", str(device)):
        raise ValueError("Choose the installed QEMU virtio disk.")
    with open("/run/lock/quartz-disk-install.lock", "a", encoding="ascii") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        esp, data = wait_for_partitions(device)
        identifiers = [filesystem_id(data), filesystem_id(esp)]
        scratch = Path(tempfile.mkdtemp(prefix="quartz-deploy-"))
        root, efi = scratch / "root", scratch / "efi"
        root.mkdir()
        efi.mkdir()
        try:
            with mounted(data, root, "-t", "btrfs", "-o", "subvolid=5") as filesystem:
                record = filesystem / "@state" / "boot-volumes"
                if record.read_text(encoding="ascii").split() != identifiers:
                    raise ValueError("The EFI and Btrfs volumes do not belong to the same quartz install.")
                with mounted(esp, efi, "-t", "vfat") as boot:
                    yield filesystem, boot, identifiers[0]
        finally:
            # If unmount fails, leave the mount point intact for recovery.
            if not any(os.path.ismount(path) for path in (root, efi)):
                shutil.rmtree(scratch)


def stage_retained(filesystem, boot, root_id, artifact, busybox, declaration, previous=None):
    releases, default = read_menu(boot)
    if previous is None:
        previous = default
    if previous not in releases:
        raise ValueError("The source deployment is not retained.")
    if declaration.release in releases:
        raise ValueError("The requested release is already in the boot menu.")

    with tempfile.TemporaryDirectory(prefix="quartz-stage-") as directory:
        work = Path(directory)
        snapshot = work / "artifact"
        snapshot.mkdir()
        for name in ("release", "kernel", "rootfs.tar", "SHA256SUMS"):
            source = artifact / name
            if source.is_symlink() or not source.is_file():
                raise ValueError(f"Missing regular release file: {name}")
            shutil.copyfile(source, snapshot / name)
        digest = verify_release(snapshot, declaration.release, declaration.bash)
        record = {"artifact_digest": digest, "parent": previous}
        base = filesystem / "@base" / declaration.release
        if base.exists():
            saved = filesystem / "@state" / "deployments" / declaration.release
            if (json.loads((saved / "deployment.json").read_text()) != record or
                    (saved / "system.scm").read_text() != declaration.to_scheme()):
                raise ValueError("A different release is already staged under this name.")
        else:
            stage_base(filesystem, snapshot, declaration, record, root_id, previous)
        prepare_boot(work, snapshot, busybox, declaration.release, root_id)
        boot_release = boot / "quartz" / declaration.release
        boot_release.mkdir(exist_ok=True)
        for filename in ("linux", "initramfs.gz"):
            temporary = boot_release / (filename + ".new")
            shutil.copyfile(work / filename, temporary)
            run("sync", "-f", temporary)
            temporary.replace(boot_release / filename)
        run("sync", "-f", boot)
        publish_menu(boot, [*releases, declaration.release], default)


def deployment_action(device, action, release=None):
    with installed_disk(device) as (_, boot, _):
        if action == "list":
            releases, default = read_menu(boot)
            return {"retained": releases, "default": default}
        if action == "trial":
            set_trial(boot, release)
        elif action == "select":
            select_retained(boot, release)
        elif action == "accept":
            running = Path("/run/quartz-active-release").read_text(encoding="ascii").strip()
            if running != release:
                raise ValueError("Only the currently running deployment can be accepted.")
            select_retained(boot, release)
