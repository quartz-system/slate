# slate

slate is the GTK 4 installer for quartz. The GUI leads with release and
target selection, then shows a review before applying any changes.
Advanced options are collapsed until requested. The same plan can be
created and applied from the CLI.

## Pre-installation preview

The GTK wizard detects its release on the live image and starts at the
disk list. **Use entire disk** plans a GPT layout with EFI and Btrfs
partitions. **Format disk** opens a separate filesystem chooser for a
format-only operation. Both routes show the selected disk and the erase
warning before any disk write. **All options** opens a grid of the same
steps, and **Advanced** reveals extra storage controls in that grid.

`python3 slate.py disks` lists the same targets in the CLI.
`python3 slate.py disk-plan /dev/vdb --operation format-disk --filesystem ext4`
reviews a format plan. Format-only plans are read-only. The QEMU
whole-disk mode can apply a reviewed plan from the administrator CLI.

## Shared system declaration

Save a declaration as `system.scm`. Use a device from `slate.py disks`
and the name recorded in the chosen release directory.

```scheme
(quartz-system
  (schema 1)
  (profile "x86-64-qemu-gnome")
  (release "gnome-demo-live")
  (hostname "quartz")
  (device "/dev/vdb")
  (operation "entire-disk")
  (filesystem "btrfs"))
```

```sh
python3 slate.py system-plan system.scm --release-dir /path/to/release > reviewed.json
python3 slate.py verify-plan reviewed.json --release-dir /path/to/release
QUARTZ_INSTALL_RELEASE=/path/to/release python3 slate-gtk.py --system system.scm
```

The CLI prints the normalized plan as JSON. The GUI shows the same plan's
review text. Both refresh the disk inventory before planning and refuse a
blocked or missing disk. The plan ID binds the target fingerprint and
release checksum manifest. `verify-plan` reads both inputs again and fails
if they differ. It neither authorizes an install nor verifies the payload
bytes. These commands only plan changes. The separate Buildroot deployment
schema still belongs to quartz-system.

## Install on a disposable QEMU disk

Use a trusted local garnet release, a static x86-64 BusyBox, and the
installer tools listed in `install_disk.py`. Slate can save the reviewed
plan from the GTK window. Review the chosen disk and copy the plan ID
before running the writer as an administrator.

```sh
sudo python3 slate.py apply-system reviewed.json \
    --release-dir /path/to/release --busybox /path/to/busybox \
    --confirm REVIEWED_PLAN_ID
```

The writer erases the reviewed virtio disk. It verifies the release bytes
and rechecks the disk before partitioning. Boot the disk with x86-64
OVMF firmware after detaching the installer. The graphical Apply button
still needs the privileged platform integration.

## Boot with a Scheme kernel lock

Include the master manager's `kernel.lock` in the release directory and
list it in `SHA256SUMS` with `kernel`, `rootfs.tar`, and `release`.
The lock uses the `kernel-lock-1` row emitted by the
[quartz kernel fixture](https://github.com/quartz-system/quartz-system/tree/main/board/kernel-fixture).
Slate checks that the lock targets x86-64 QEMU and names the verified
kernel digest before writing or updating the disk.

Each locked EFI entry selects a generation and its kernel and initramfs.
Early boot compares that selection, the running kernel release, and the
identity in the initramfs with the identity in the read-only Btrfs root.
A mismatch stops boot before handing control to the installed init.
Look for `quartz installed boot: verified` on the serial console and
`/run/quartz-boot-identity` in the running guest. Legacy artifacts
without a lock remain bootable.

## Retained deployments

With the installed disk available, use `deployment list` to inspect the
current default and retained releases. `stage-system` adds a verified local
release and keeps the existing default. Use `deployment trial` for a
one-boot trial, `deployment accept` to accept the running trial, or
`deployment select` to pick a retained default offline. These administrator
commands require a kernel with FAT support. Earlier releases can also be
selected in the EFI boot menu.

```sh
sudo python3 slate.py deployment list /dev/vda
sudo python3 slate.py stage-system system.scm --release-dir /path/to/update \
    --busybox /path/to/busybox
sudo python3 slate.py deployment trial /dev/vda release-b
```

An optional `(bash "BUILD-ID")` selects a Bash build already included
in the release. The system package manager still needs to supply and
verify subsystem packages independently.

The development CLI can use quartz-deploy to create a new Btrfs QEMU
image and stage a checksum-verified release.

```sh
python3 slate-gtk.py
python3 slate.py plan /path/to/release /path/to/new-vm > install.json
sudo python3 slate.py apply install.json
python3 ../quartz-deploy/vm-deploy.py /path/to/new-vm boot --memory-mib 4096 --cpus 4
```

The GUI needs PyGObject and GTK 4. The production GUI needs an authenticated
deployment helper that verifies the disk again immediately before writing.

## First boot

Account creation, locale and time preferences, and default gem
provisioning belong to the installed system's first-run flow. The
pre-installation plan contains only release and disk information. The
earlier GNOME development artifact contains its existing preview
account. An account-free payload marked with `first-run-required`
starts a first-user prompt on the QEMU serial console. A graphical
first-run flow remains pending.

## Scheme GTK prototype

Build the review screen in `scheme-ui` after building the quartz CLI
and its patched TinyScheme reader. The screen accepts the review text
from `system-plan --review-text`. It is a prototype for evaluating
the GTK binding before migrating Slate.

The official installer ISO, manual partitioning, and the source-build
option remain pending.

## Live GNOME integration

Build the installer gem from this repository's parent directory:

```sh
mkdir -p slate/build
gem/build/gem build slate "$PWD/slate/build/slate.gem" -- sh stage-gem.sh
```

Set `QUARTZ_SLATE_GEM` to this bundle when assembling the live GNOME
profile with `QUARTZ_CLI_STAGE`. The image registers slate through the
normal gem preload service. GDM signs into the disposable GNOME session,
whose autostart entry launches slate with `gem launch-id`. The installed
target comes from a separate release artifact. Set
`QUARTZ_INSTALL_PAYLOAD` to that release directory to embed it in the live
image for automatic discovery. Alternatively, mount the release at
`/run/quartz/install/release`.

The preview gem uses the live image's Python and GTK bindings.
