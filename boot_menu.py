"""Manage the installed EFI menu and its one-boot trial selection."""

import os
from pathlib import Path
import re
import subprocess
import tempfile


RELEASE = re.compile(r"[A-Za-z0-9_-]+")


def menu_text(releases, default, *, legacy=False):
    if not releases or default not in releases or len(set(releases)) != len(releases):
        raise ValueError("The boot menu requires unique releases and a retained default.")
    if not all(RELEASE.fullmatch(name) for name in releases):
        raise ValueError("Invalid release name in the boot menu.")
    rows = [f"# quartz-default {default}", *(f"# quartz-release {name}" for name in releases),
            f"set default={default}", "set timeout=5",
            "load_env --file /quartz/grubenv quartz_trial",
            'if [ -n "$quartz_trial" ]; then',
            '  set trial_entry="$quartz_trial"',
            "  set quartz_trial=",
            "  if save_env --file /quartz/grubenv quartz_trial; then",
            '    set default="$trial_entry"',
            "  fi",
            "fi"]
    for name in releases:
        selection = "" if legacy else f" quartz.release={name}"
        rows += [f"menuentry 'quartz {name}' --id {name} {{",
                 f"  linux /quartz/{name}/linux console=tty0 console=ttyS0{selection}",
                 f"  initrd /quartz/{name}/initramfs.gz", "}"]
    return "\n".join(rows) + "\n"


def publish_menu(boot, releases, default):
    directory = boot / "quartz"
    for name in releases:
        if not RELEASE.fullmatch(name):
            raise ValueError("Invalid release name in the boot menu.")
        if not all((directory / name / file).is_file() for file in ("linux", "initramfs.gz")):
            raise ValueError(f"Boot files are missing for {name}.")
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as output:
        staged = Path(output.name)
        try:
            output.write(menu_text(releases, default))
            output.flush()
            os.fsync(output.fileno())
            staged.replace(directory / "menu.cfg")
            descriptor = os.open(directory, os.O_DIRECTORY)
            try:
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        finally:
            staged.unlink(missing_ok=True)


def read_menu(boot):
    text = (boot / "quartz" / "menu.cfg").read_text(encoding="ascii")
    default = re.search(r"(?m)^# quartz-default ([A-Za-z0-9_-]+)$", text)
    releases = re.findall(r"(?m)^# quartz-release ([A-Za-z0-9_-]+)$", text)
    if not default or text not in (menu_text(releases, default[1]),
                                    menu_text(releases, default[1], legacy=True)):
        raise ValueError("The installed boot menu is not a quartz-generated menu.")
    return releases, default[1]


def set_trial(boot, release):
    releases, _ = read_menu(boot)
    if release not in releases:
        raise ValueError("The trial release is not retained.")
    subprocess.run(("grub-editenv", boot / "quartz" / "grubenv", "set",
                    f"quartz_trial={release}"), check=True)
    subprocess.run(("sync", "-f", boot), check=True)


def select_retained(boot, release):
    releases, _ = read_menu(boot)
    if release not in releases:
        raise ValueError("The requested release is not retained.")
    subprocess.run(("grub-editenv", boot / "quartz" / "grubenv", "unset", "quartz_trial"),
                   check=True)
    publish_menu(boot, releases, release)
