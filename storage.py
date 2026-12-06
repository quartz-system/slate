"""Read Linux disk inventory and validate slate storage plans."""

from dataclasses import dataclass
import os
from pathlib import Path
import re
import stat


def read(path, default=""):
    try:
        return path.read_text().strip()
    except OSError:
        return default


def device_id(path):
    try:
        info = path.stat()
        if stat.S_ISBLK(info.st_mode):
            return f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}"
    except OSError:
        pass
    return ""


def mounted_devices():
    devices = set()
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        mount, _, filesystem = line.partition(" - ")
        fields = mount.split()
        if len(fields) >= 3:
            devices.add(fields[2])
        fields = filesystem.split()
        if len(fields) >= 2 and fields[1].startswith("/dev/"):
            source = re.sub(r"\\([0-7]{3})", lambda match: chr(int(match[1], 8)), fields[1])
            devices.add(device_id(Path(source)))
    swaps = read(Path("/proc/swaps")).splitlines()[1:]
    for line in swaps:
        fields = line.split()
        if fields:
            devices.add(device_id(Path(fields[0])))
    return devices


@dataclass(frozen=True)
class Disk:
    name: str
    path: str
    identity: str
    size: int
    blocked: str = ""
    sequence: str = ""
    logical_sector: str = ""
    partitions: tuple = ()

    def fingerprint(self):
        return (self.path, self.identity, self.size, self.sequence,
                self.logical_sector, self.partitions)

    @property
    def label(self):
        return f"{self.name} · {self.size / (1024 ** 3):.1f} GiB · {self.path}"


def list_disks():
    mounted = mounted_devices()
    disks = []
    for entry in sorted(Path("/sys/block").iterdir()):
        if entry.name.startswith(("loop", "ram", "zram", "dm-", "sr", "fd")):
            continue
        node = Path("/dev") / entry.name
        identity = read(entry / "dev")
        size = read(entry / "size")
        if not identity or identity != device_id(node) or not size.isdigit() or size == "0":
            continue
        parts = sorted(child for child in entry.iterdir() if (child / "partition").exists())
        reason = ""
        if read(entry / "ro") != "0":
            reason = "Read-only disk"
        elif mounted.intersection(read(item / "dev") for item in [entry, *parts]):
            reason = "Disk or partition is mounted"
        elif any(list((item / "holders").glob("*")) for item in [entry, *parts]):
            reason = "Disk is in use by another storage device"
        model = read(entry / "device/model", entry.name)
        geometry = tuple((part.name, read(part / "start"), read(part / "size")) for part in parts)
        disks.append(Disk(model or entry.name, str(node), identity, int(size) * 512, reason,
                          read(entry / "diskseq"), read(entry / "queue/logical_block_size"), geometry))
    return disks


@dataclass(frozen=True)
class DiskPlan:
    disk: Disk
    operation: str
    filesystem: str = "btrfs"

    @classmethod
    def create(cls, selected, operation, filesystem="btrfs", inventory=None):
        if operation not in ("entire-disk", "format-disk"):
            raise ValueError("Choose a supported disk operation.")
        allowed = {"btrfs"} if operation == "entire-disk" else {"btrfs", "ext4", "exfat"}
        if filesystem not in allowed:
            raise ValueError("That filesystem is unavailable for this operation.")
        current = next((disk for disk in (inventory or list_disks)()
                        if disk.fingerprint() == selected.fingerprint()), None)
        if current is None:
            raise ValueError("The selected disk changed. Refresh the disk list.")
        if current.blocked:
            raise ValueError(current.blocked)
        if operation == "entire-disk" and current.size < 8 * 1024 ** 3:
            raise ValueError("Choose a disk with at least 8 GiB for quartz.")
        return cls(current, operation, filesystem)

    def review(self):
        layout = ("Create a GPT partition table, an EFI boot partition, and a Btrfs "
                  "partition for quartz." if self.operation == "entire-disk" else
                  f"Format only: create a GPT partition table with one {self.filesystem} partition.")
        return f"{self.disk.label}\n\n{layout}\n\nThis will erase all data on {self.disk.path}."
