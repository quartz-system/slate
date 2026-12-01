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
reviews a format plan. The physical disk writer is pending, so these
operations currently produce plans only.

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
current GNOME development artifact still contains its existing preview
account. First-run account provisioning on the installed system is
pending.

ISO boot, manual partitioning, and the source-build option remain pending.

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
