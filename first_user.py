#!/usr/bin/env python3
"""Create the first local administrator from an installed quartz system."""

import argparse
import fcntl
import getpass
import grp
import os
from pathlib import Path
import pwd
import re
import subprocess
import tempfile


def sync_directory(directory):
    descriptor = os.open(directory, os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def save_pending(directory, username):
    with tempfile.NamedTemporaryFile(mode="w", dir=directory, delete=False) as receipt:
        temporary = Path(receipt.name)
        try:
            receipt.write(username + "\n")
            receipt.flush()
            os.fsync(receipt.fileno())
            temporary.replace(directory / "pending")
            sync_directory(directory)
        finally:
            temporary.unlink(missing_ok=True)


def provision(username, password):
    if not re.fullmatch(r"[a-z_][a-z0-9_-]{0,31}", username):
        raise ValueError("Choose a local account name using lower-case letters, digits, underscores, or hyphens.")
    if not password or any(character in password for character in "\n\r\0"):
        raise ValueError("The password must be nonempty and fit on one line.")
    directory = Path("/var/lib/quartz/first-run")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (directory / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        pending = directory / "pending"
        complete = directory / "complete"
        if complete.exists():
            raise ValueError("First-user setup has already completed.")
        if pending.exists():
            if pending.read_text(encoding="ascii").strip() != username:
                raise ValueError("Resume first-user setup with the account already selected.")
        else:
            if any(1000 <= account.pw_uid < 60000 for account in pwd.getpwall()):
                raise ValueError("This installation already has a local user.")
            grp.getgrnam("wheel")
            save_pending(directory, username)

        try:
            account = pwd.getpwnam(username)
        except KeyError:
            subprocess.run(("/usr/sbin/useradd", "-m", "-G", "wheel", username), check=True)
            account = pwd.getpwnam(username)
        if not 1000 <= account.pw_uid < 60000:
            raise ValueError("The pending account does not have a regular user ID.")
        subprocess.run(("/usr/sbin/chpasswd",), input=f"{username}:{password}\n",
                       text=True, check=True)
        pending.replace(complete)
        sync_directory(directory)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("username", nargs="?")
    args = parser.parse_args()
    if os.geteuid() != 0 or not Path("/run/quartz-state/deployment.json").is_file():
        parser.exit(1, "quartz-first-user: use an administrator console on the installed system.\n")
    try:
        # Require a terminal so a password cannot silently fall back to echoed input.
        os.close(os.open("/dev/tty", os.O_RDWR | os.O_CLOEXEC))
        username = args.username or input("First administrator username: ").strip()
        password = getpass.getpass("Password: ")
        if password != getpass.getpass("Confirm password: "):
            raise ValueError("Passwords do not match.")
        provision(username, password)
        print(f"Created {username}. Sign in at the GNOME login screen.")
    except (OSError, EOFError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"quartz-first-user: {error}\n")


if __name__ == "__main__":
    main()
