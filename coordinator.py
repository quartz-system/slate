"""Read the initial system.scm schema and produce a read-only install plan."""

from dataclasses import asdict, dataclass
import hashlib
import json
from pathlib import Path
import re

from storage import DiskPlan, list_disks


# The initial schema uses flat fields with numbers or quoted strings.
# Scan the complete input in order so Scheme expressions cannot enter a plan.
FIELD = re.compile(r'\s*\(([a-z][a-z-]*)\s+("(?:[^"\\\x00-\x1f]|\\["\\])*"|[0-9]+)\s*\)', re.ASCII)
HEADER = re.compile(r'\s*\(quartz-system(?=\s|\))', re.ASCII)
FIELDS = ("schema", "profile", "release", "hostname", "device", "operation", "filesystem")
OPTIONAL_FIELDS = ("bash",)
RELEASE_FILES = ("kernel", "rootfs.tar", "release")
KERNEL_LOCK = "kernel.lock"


@dataclass(frozen=True)
class SystemDeclaration:
    schema: int
    profile: str
    release: str
    hostname: str
    device: str
    operation: str
    filesystem: str
    bash: str = ""

    def __post_init__(self):
        if type(self.schema) is not int or self.schema != 1:
            raise ValueError("system.scm: unsupported schema version")
        rules = {
            "profile": r"x86-64-qemu-gnome",
            "release": r"[A-Za-z0-9_-]*",
            "hostname": r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",
            "device": r"/dev/[A-Za-z0-9_.-]+",
            "operation": r"entire-disk|format-disk",
            "filesystem": r"btrfs|ext4|exfat",
            "bash": r"(?:[0-9][A-Za-z0-9._-]*)?",
        }
        for field, rule in rules.items():
            value = getattr(self, field)
            if not isinstance(value, str) or not re.fullmatch(rule, value, re.ASCII):
                raise ValueError(f"system.scm: invalid {field}")
        if self.operation == "entire-disk" and (not self.release or self.filesystem != "btrfs"):
            raise ValueError("system.scm: an entire-disk install requires a release and Btrfs")

    @classmethod
    def parse(cls, source):
        if len(source) > 8192:
            raise ValueError("system.scm: declaration exceeds 8 KiB")
        opening = HEADER.match(source)
        if not opening:
            raise ValueError("system.scm: expected one quartz-system declaration")
        offset = opening.end()
        values = {}
        while field := FIELD.match(source, offset):
            name, value = field.groups()
            if name not in (*FIELDS, *OPTIONAL_FIELDS) or name in values:
                raise ValueError(f"system.scm: unexpected or duplicate field {name}")
            values[name] = json.loads(value)
            offset = field.end()
        if source[offset:].strip() != ")":
            line = source.count("\n", 0, offset) + 1
            raise ValueError(f"system.scm: invalid field or trailing input near line {line}")
        for name in FIELDS:
            if name not in values:
                raise ValueError(f"system.scm: missing field {name}")
        return cls(**values)

    def to_scheme(self):
        fields = "\n".join(f"  ({name} {json.dumps(value)})" for name, value in asdict(self).items()
                           if name not in OPTIONAL_FIELDS or value)
        return f"(quartz-system\n{fields})\n"


def release_fingerprint(directory, expected):
    """Bind the review to a release manifest before the later payload check."""
    directory = Path(directory)
    if (directory / "release").read_text(encoding="ascii").strip() != expected:
        raise ValueError("The installation release differs from the declaration.")
    with (directory / "SHA256SUMS").open("rb") as source:
        contents = source.read(1025)
    manifest = parse_release_manifest(contents)
    if (directory / KERNEL_LOCK).exists() != (KERNEL_LOCK in manifest):
        raise ValueError("kernel.lock must be present exactly when listed in SHA256SUMS.")
    return hashlib.sha256(contents).hexdigest()


def parse_release_manifest(contents):
    """Accept the legacy payload and an optional, manifest-bound Scheme lock."""
    matches = [re.fullmatch(rb"([0-9a-f]{64})  (kernel|rootfs\.tar|release|kernel\.lock)", line)
               for line in contents.splitlines()]
    if len(contents) > 1024 or not all(matches):
        raise ValueError("Invalid release SHA256SUMS.")
    manifest = {match[2].decode("ascii"): match[1].decode("ascii") for match in matches}
    if len(manifest) != len(matches) or not set(RELEASE_FILES).issubset(manifest):
        raise ValueError("The release manifest must list the kernel, rootfs.tar, and release hashes once.")
    return manifest


def canonical_json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def plan_system(declaration, *, selected=None, inventory=list_disks, artifact_digest=None):
    """Resolve the declaration against one fresh inventory without writing to it."""
    disks = inventory()
    if selected is None:
        selected = next((disk for disk in disks if disk.path == declaration.device), None)
    if selected is None or selected.path != declaration.device:
        raise ValueError("Disk is unavailable. Run slate disks to list targets.")
    storage = DiskPlan.create(selected, declaration.operation, declaration.filesystem,
                              inventory=lambda: disks)
    steps = ["create-gpt"]
    if storage.operation == "entire-disk":
        steps += ["create-efi-partition", "create-btrfs-partition", "stage-base", "register-boot-entry"]
    else:
        steps += [f"create-{storage.filesystem}-partition"]
    review = storage.review()
    if storage.operation == "entire-disk":
        review = f"Install quartz {declaration.release} on {declaration.hostname}\n\n{review}"
        if declaration.bash:
            steps.insert(-1, "select-bash-release")
            review += f"\n\nDefault Bash release: {declaration.bash}"
    plan = {
        "plan_version": 1,
        "declaration": asdict(declaration),
        "target": asdict(storage.disk),
        "artifact_digest": artifact_digest,
        "destructive": True,
        "steps": steps,
        "review": review,
    }
    plan["plan_id"] = hashlib.sha256(canonical_json(plan).encode("utf-8")).hexdigest()
    return plan


def revalidate_plan(reviewed, *, inventory=list_disks, artifact_digest=None):
    """Rebuild a reviewed plan from current inputs. This grants no authority."""
    if not isinstance(reviewed, dict) or not isinstance(reviewed.get("declaration"), dict):
        raise ValueError("The reviewed plan has no declaration.")
    declaration = SystemDeclaration(**reviewed["declaration"])
    current = plan_system(declaration, inventory=inventory, artifact_digest=artifact_digest)
    if canonical_json(current) != canonical_json(reviewed):
        raise ValueError("The target or release changed. Review a fresh install plan.")
    return current
