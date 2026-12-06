#!/usr/bin/env python3
"""Prepare or apply a slate installation plan."""

import argparse
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys

from storage import DiskPlan, list_disks
from coordinator import SystemDeclaration, plan_system, release_fingerprint, revalidate_plan
from install_disk import apply_disk
from update_system import deployment_action, installed_disk, stage_retained


@dataclass(frozen=True)
class InstallPlan:
    artifact: str
    destination: str
    size_gib: int = 8

    @classmethod
    def create(cls, artifact, destination, size_gib=8):
        if not artifact or not destination:
            raise ValueError("Choose a release and a new destination.")
        source = Path(artifact).expanduser().resolve(strict=True)
        target = Path(destination).expanduser().absolute()
        release_name(source)
        if type(size_gib) is not int or not 8 <= size_gib <= 128:
            raise ValueError("Choose an image size between 8 and 128 GiB.")
        if target.exists() or target.is_symlink():
            raise ValueError("Choose a new destination directory.")
        if not target.parent.is_dir():
            raise ValueError("The destination’s parent directory must exist.")
        return cls(str(source), str(target.resolve()), size_gib)

    def review(self):
        release = release_name(Path(self.artifact))
        return (f"Install quartz {release}\n\n"
                f"Destination: {self.destination}\n"
                f"Storage: new {self.size_gib} GiB Btrfs VM image\n"
                "Desktop: GNOME preview\n\n"
                "This plan creates a new VM image. It leaves existing disks and files intact.")


def release_name(source):
    if not all((source / name).is_file() for name in ("kernel", "rootfs.tar", "release", "SHA256SUMS")):
        raise ValueError("Choose the folder containing the quartz release.")
    name = (source / "release").read_text().strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ValueError("The release name is invalid.")
    return name


def apply(plan, deployer):
    plan = InstallPlan.create(**asdict(plan))
    if os.geteuid() != 0:
        raise PermissionError("Applying this plan requires the trusted deployment helper.")
    deployer = Path(deployer).resolve(strict=True)
    source = Path(plan.artifact)
    # Verify the release before creating the destination. The deployment
    # manager verifies it again while staging the base.
    runpy.run_path(str(deployer))["verify_artifact"](source)
    destination = Path(plan.destination)
    destination.mkdir(mode=0o750)
    # The destination must belong to the invoking account so it can boot QEMU.
    uid = os.environ.get("SUDO_UID")
    gid = os.environ.get("SUDO_GID")
    if uid is not None and gid is not None:
        os.chown(destination, int(uid), int(gid))
    executable = [sys.executable, str(deployer), str(destination)]
    subprocess.run([*executable, "init", "--size-gib", str(plan.size_gib)], check=True)
    subprocess.run([*executable, "stage", plan.artifact], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("disks", help="list visible block disks")
    disk_parser = commands.add_parser("disk-plan", help="review a physical disk operation")
    disk_parser.add_argument("device")
    disk_parser.add_argument("--operation", choices=("entire-disk", "format-disk"), default="entire-disk")
    disk_parser.add_argument("--filesystem", choices=("btrfs", "ext4", "exfat"), default="btrfs")
    system_parser = commands.add_parser("system-plan", help="read system.scm and print a read-only disk plan")
    system_parser.add_argument("configuration", type=Path)
    system_parser.add_argument("--release-dir", type=Path)
    system_parser.add_argument("--review-text", action="store_true",
                               help="print only the review for a graphical client")
    verify_parser = commands.add_parser("verify-plan", help="recheck a reviewed plan against current inputs")
    verify_parser.add_argument("plan", type=Path)
    verify_parser.add_argument("--release-dir", type=Path)
    disk_apply = commands.add_parser("apply-system", help="apply an approved whole-disk QEMU plan")
    disk_apply.add_argument("plan", type=Path)
    disk_apply.add_argument("--release-dir", type=Path, required=True)
    disk_apply.add_argument("--busybox", type=Path, required=True)
    disk_apply.add_argument("--confirm", required=True, help="the plan ID shown at review")
    update_parser = commands.add_parser("stage-system", help="stage a retained base release")
    update_parser.add_argument("configuration", type=Path)
    update_parser.add_argument("--release-dir", type=Path, required=True)
    update_parser.add_argument("--busybox", type=Path, required=True)
    deployment_parser = commands.add_parser("deployment", help="manage retained EFI boot entries")
    deployment_parser.add_argument("action", choices=("list", "trial", "select", "accept"))
    deployment_parser.add_argument("device", type=Path)
    deployment_parser.add_argument("release", nargs="?")
    plan_parser = commands.add_parser("plan")
    plan_parser.add_argument("artifact")
    plan_parser.add_argument("destination")
    plan_parser.add_argument("--size-gib", type=int, default=8)
    apply_parser = commands.add_parser("apply")
    apply_parser.add_argument("plan", type=Path)
    apply_parser.add_argument("--deployer", type=Path,
                              default=Path(__file__).resolve().parents[1] / "quartz-deploy/vm-deploy.py")
    args = parser.parse_args()
    try:
        if args.command == "disks":
            for disk in list_disks():
                print(f"{disk.label}" + (f" — {disk.blocked}" if disk.blocked else ""))
        elif args.command == "disk-plan":
            selected = next((disk for disk in list_disks() if disk.path == args.device), None)
            if selected is None:
                raise ValueError("Disk is unavailable. Run slate disks to list targets.")
            print(DiskPlan.create(selected, args.operation, args.filesystem).review())
        elif args.command == "system-plan":
            with args.configuration.open(encoding="utf-8") as source:
                declaration = SystemDeclaration.parse(source.read(8193))
            digest = declared_artifact(declaration, args.release_dir)
            plan = plan_system(declaration, artifact_digest=digest)
            print(plan["review"] if args.review_text else json.dumps(plan, indent=2))
        elif args.command == "verify-plan":
            reviewed = json.loads(args.plan.read_text(encoding="utf-8"))
            if not isinstance(reviewed, dict) or not isinstance(reviewed.get("declaration"), dict):
                raise ValueError("The reviewed plan has no declaration.")
            declaration = SystemDeclaration(**reviewed["declaration"])
            digest = declared_artifact(declaration, args.release_dir)
            print(revalidate_plan(reviewed, artifact_digest=digest)["plan_id"])
        elif args.command == "apply-system":
            reviewed = json.loads(args.plan.read_text(encoding="utf-8"))
            if not isinstance(reviewed, dict) or not isinstance(reviewed.get("declaration"), dict):
                raise ValueError("The reviewed plan has no declaration.")
            apply_disk(reviewed, args.release_dir, args.busybox, args.confirm)
        elif args.command == "stage-system":
            with args.configuration.open(encoding="utf-8") as source:
                declaration = SystemDeclaration.parse(source.read(8193))
            if declaration.operation != "entire-disk":
                raise ValueError("Staging requires an installed-system declaration.")
            with installed_disk(Path(declaration.device)) as (filesystem, boot, root_id):
                active_file = Path("/run/quartz-active-release")
                previous = active_file.read_text(encoding="ascii").strip() if active_file.is_file() else None
                stage_retained(filesystem, boot, root_id, args.release_dir,
                               args.busybox.resolve(strict=True), declaration, previous)
        elif args.command == "deployment":
            if (args.action == "list") != (args.release is None):
                raise ValueError("Specify a release for trial, select, or accept.")
            result = deployment_action(args.device, args.action, args.release)
            if result is not None:
                print(json.dumps(result, indent=2))
        elif args.command == "plan":
            plan = InstallPlan.create(args.artifact, args.destination, args.size_gib)
            print(json.dumps(asdict(plan), indent=2))
        else:
            plan = InstallPlan.create(**json.loads(args.plan.read_text()))
            apply(plan, args.deployer)
    except (OSError, ValueError, TypeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"slate: {error}\n")


def declared_artifact(declaration, directory):
    if declaration.operation == "format-disk":
        return None
    if directory is None or release_name(directory) != declaration.release:
        raise ValueError("Supply --release-dir with the declared installation release.")
    return release_fingerprint(directory, declaration.release)


if __name__ == "__main__":
    main()
