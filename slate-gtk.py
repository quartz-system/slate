#!/usr/bin/env python3
"""GTK 4 front end for slate."""

import argparse
import json
import os
from pathlib import Path
import sys

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk

from slate import declared_artifact, release_name
from coordinator import SystemDeclaration, plan_system
from storage import list_disks


class Installer(Gtk.ApplicationWindow):
    __gtype_name__ = "SlateInstallerWindow"

    def __init__(self, application, declaration=None):
        super().__init__(application=application, title="Install quartz")
        self.set_default_size(660, 480)
        self.selected = None
        self.operation = "entire-disk"
        self.overview_return = "disk"
        self.release = None
        self.release_directory = None
        self.declaration = declaration
        self.reviewed_plan = None
        locations = (os.environ.get("QUARTZ_INSTALL_RELEASE"), "/run/quartz/install/release",
                     "/usr/share/quartz/install/release")
        for location in filter(None, locations):
            try:
                self.release = release_name(Path(location))
                self.release_directory = Path(location)
                break
            except (OSError, ValueError):
                continue

        header = Gtk.HeaderBar()
        self.set_titlebar(header)
        self.back = Gtk.Button(label="Back")
        self.back.connect("clicked", self.previous)
        header.pack_start(self.back)
        self.next = Gtk.Button(label="Next")
        self.next.add_css_class("suggested-action")
        self.next.connect("clicked", self.advance)
        header.pack_end(self.next)
        self.options = Gtk.Button(label="All options")
        self.options.connect("clicked", self.overview)
        header.pack_end(self.options)

        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        frame.set_margin_top(24)
        frame.set_margin_bottom(20)
        frame.set_margin_start(32)
        frame.set_margin_end(32)
        self.set_child(frame)
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        scroll.set_child(self.stack)
        frame.append(scroll)
        self.notice = Gtk.Label(xalign=0, wrap=True)
        frame.append(self.notice)

        disk = self.page("Where should quartz go?",
                         f"Select a disk for quartz {self.release}." if self.release else
                         "Select a disk. This live image has no quartz installation payload.")
        destination = Gtk.Grid(column_spacing=18, column_homogeneous=True)
        disk_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.disks = Gtk.ListBox(selection_mode=Gtk.SelectionMode.SINGLE)
        self.disks.add_css_class("boxed-list")
        self.disks.connect("row-selected", self.select_disk)
        disk_list.append(self.disks)
        self.inventory_status = Gtk.Label(xalign=0, wrap=True)
        disk_list.append(self.inventory_status)
        disk_list.append(self.button("Refresh disks", self.refresh))
        destination.attach(disk_list, 0, 0, 1, 1)
        self.disk_setup = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.entire = Gtk.CheckButton(label="Use entire disk for quartz")
        self.entire.set_active(True)
        self.entire.connect("toggled", self.change_operation)
        self.disk_setup.append(self.entire)
        self.disk_setup.append(Gtk.Label(label="Create EFI and Btrfs partitions and install quartz.",
                                         xalign=0, wrap=True))
        self.format = Gtk.CheckButton(label="Format disk only")
        self.format.set_group(self.entire)
        self.format.connect("toggled", self.change_operation)
        self.disk_setup.append(self.format)
        formatting = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        formatting.append(Gtk.Label(label="Filesystem", xalign=0))
        self.filesystems = ("btrfs", "ext4", "exfat")
        self.filesystem = Gtk.DropDown.new_from_strings(["Btrfs", "ext4", "exFAT"])
        formatting.append(self.filesystem)
        formatting.append(Gtk.Label(
            label="Create one new partition and leave it empty.",
            xalign=0, wrap=True))
        self.format_options = Gtk.Revealer()
        self.format_options.set_child(formatting)
        self.disk_setup.append(self.format_options)
        self.disk_setup.set_sensitive(False)
        destination.attach(self.disk_setup, 1, 0, 1, 1)
        disk.append(destination)
        self.stack.add_named(disk, "disk")

        review = self.page("Review disk changes", "")
        self.summary = Gtk.Label(xalign=0, wrap=True, selectable=True)
        review.append(self.summary)
        self.plan_id = Gtk.Label(xalign=0, wrap=True, selectable=True)
        self.plan_id.add_css_class("dim-label")
        review.append(self.plan_id)
        review.append(self.button("Save reviewed plan", self.save_review))
        self.stack.add_named(review, "review")

        options = self.page("Installation options", "")
        grid = Gtk.Grid(column_spacing=24, row_spacing=18, column_homogeneous=True)
        storage = self.section("Storage")
        self.target_status = Gtk.Label(xalign=0, wrap=True)
        storage.append(self.menu_row("drive-harddisk-symbolic", "Installation destination",
                                     self.target_status, lambda *_: self.show("disk")))
        software = self.section("Software")
        software.append(self.menu_row("media-optical-symbolic", "Installation media",
                                      Gtk.Label(label=self.release or "Release unavailable",
                                                xalign=0, wrap=True)))
        setup = self.section("Setup")
        setup.append(self.menu_row("document-properties-symbolic", "Review disk changes",
                                   Gtk.Label(label="Confirm the target and erase scope",
                                             xalign=0, wrap=True), self.show_review))
        setup.append(self.menu_row("system-users-symbolic", "Account and preferences",
                                   Gtk.Label(label="After installation", xalign=0)))
        grid.attach(storage, 0, 0, 1, 1)
        grid.attach(software, 1, 0, 1, 1)
        grid.attach(setup, 0, 1, 2, 1)
        advanced = Gtk.ToggleButton(label="Advanced", halign=Gtk.Align.START)
        options.append(advanced)
        extra = Gtk.Revealer()
        details = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        details.append(self.button("Open formatting controls", self.open_format))
        details.append(Gtk.Label(label="Partition table: GPT", xalign=0))
        extra.set_child(details)
        advanced.connect("toggled", lambda button: extra.set_reveal_child(button.get_active()))
        grid.attach(extra, 0, 2, 2, 1)
        options.append(grid)
        self.stack.add_named(options, "options")

        self.refresh()
        self.show("disk")
        if declaration:
            self.load_target(declaration)

    def load_target(self, declaration):
        if declaration.operation == "entire-disk" and self.release != declaration.release:
            self.notice.set_text("This live image does not provide the declared installation release.")
            return
        row = self.disks.get_first_child()
        while row and row.disk.path != declaration.device:
            row = row.get_next_sibling()
        if not row or row.disk.blocked:
            self.notice.set_text("The declared disk is unavailable.")
            return
        self.disks.select_row(row)
        self.format.set_active(declaration.operation == "format-disk")
        self.filesystem.set_selected(self.filesystems.index(declaration.filesystem))
        self.show_review()

    @staticmethod
    def page(title, subtitle):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        heading = Gtk.Label(label=title, xalign=0, wrap=True)
        heading.add_css_class("title-1")
        box.append(heading)
        if subtitle:
            box.append(Gtk.Label(label=subtitle, xalign=0, wrap=True))
        return box

    @staticmethod
    def button(label, action):
        button = Gtk.Button(label=label, halign=Gtk.Align.START)
        button.connect("clicked", action)
        return button

    @staticmethod
    def section(title):
        section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        heading = Gtk.Label(label=title, xalign=0)
        heading.add_css_class("heading")
        section.append(heading)
        return section

    @staticmethod
    def menu_row(icon, title, status, action=None):
        row = Gtk.Box(spacing=10, hexpand=True)
        row.append(Gtk.Image.new_from_icon_name(icon))
        text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        heading = Gtk.Label(label=title, xalign=0, wrap=True)
        heading.add_css_class("heading")
        text.append(heading)
        status.add_css_class("dim-label")
        text.append(status)
        row.append(text)
        if action is None:
            row.set_margin_start(8)
            row.set_margin_top(5)
            row.set_margin_bottom(5)
            return row
        row.append(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        button = Gtk.Button(child=row)
        button.connect("clicked", action)
        return button

    def refresh(self, *_):
        selected = self.selected
        while row := self.disks.get_first_child():
            self.disks.remove(row)
        try:
            disks = list_disks()
        except OSError as error:
            disks = []
            self.inventory_status.set_text(f"Could not read disks: {error}")
        else:
            self.inventory_status.set_text("" if disks else "No disks found. Attach a target disk and refresh.")
        self.inventory_status.set_visible(bool(self.inventory_status.get_text()))
        for disk in disks:
            row = Gtk.ListBoxRow(selectable=not disk.blocked, activatable=not disk.blocked)
            row.disk = disk
            label = Gtk.Label(label=disk.label + (f"\n{disk.blocked}" if disk.blocked else ""),
                              xalign=0, wrap=True)
            label.set_margin_top(10)
            label.set_margin_bottom(10)
            label.set_margin_start(12)
            label.set_margin_end(12)
            row.set_child(label)
            self.disks.append(row)
            if selected == disk and not disk.blocked:
                self.disks.select_row(row)

    def select_disk(self, _list, row):
        self.selected = row.disk if row else None
        self.disk_setup.set_sensitive(self.selected is not None)
        if self.stack.get_visible_child_name() == "disk":
            self.next.set_sensitive(self.selected is not None)

    def change_operation(self, button):
        if button.get_active():
            self.operation = "format-disk" if button is self.format else "entire-disk"
            self.format_options.set_reveal_child(button is self.format)

    def show(self, page):
        self.stack.set_visible_child_name(page)
        self.notice.set_text("")
        self.options.set_visible(page != "options")
        self.back.set_sensitive(page != "disk")
        self.next.set_visible(True)
        self.next.set_label({"review": "Apply changes", "options": "Done"}.get(page, "Next"))
        self.next.set_sensitive(page not in ("review", "disk") or
                                (page == "disk" and self.selected is not None))
        if page == "review":
            self.notice.set_text("Save the reviewed plan to apply it from the installer CLI.")

    def require_disk(self):
        if self.selected:
            return True
        self.show("disk")
        self.notice.set_text("Choose an available disk first.")
        return False

    def open_format(self, *_):
        self.show("disk")
        self.format.set_active(True)

    def show_review(self, *_):
        if not self.require_disk():
            return
        if self.operation == "entire-disk" and not self.release:
            self.notice.set_text("The installation release is missing from the live image.")
            return
        filesystem = self.filesystems[self.filesystem.get_selected()] if self.operation == "format-disk" else "btrfs"
        try:
            hostname = self.declaration.hostname if self.declaration else "quartz"
            release = self.release or ""
            if self.declaration and self.operation == self.declaration.operation:
                release = self.declaration.release
            declaration = SystemDeclaration(1, "x86-64-qemu-gnome", release, hostname,
                                            self.selected.path, self.operation, filesystem,
                                            self.declaration.bash if self.declaration else "")
            if declaration.operation == "entire-disk" and declaration.release != self.release:
                raise ValueError("This live image does not provide the declared installation release.")
            digest = declared_artifact(declaration, self.release_directory)
            plan = plan_system(declaration, selected=self.selected, artifact_digest=digest)
        except (OSError, ValueError) as error:
            self.notice.set_text(str(error))
            return
        self.summary.set_text(plan["review"])
        self.plan_id.set_text("Plan ID: " + plan["plan_id"])
        self.reviewed_plan = plan
        self.show("review")

    def save_review(self, *_):
        if self.reviewed_plan is None:
            return
        chooser = Gtk.FileChooserNative.new("Save reviewed plan", self,
                                            Gtk.FileChooserAction.SAVE, "Save", "Cancel")
        chooser.set_current_name("quartz-install-plan.json")
        chooser.connect("response", self.write_review, self.reviewed_plan)
        chooser.show()

    def write_review(self, chooser, response, plan):
        try:
            if response != Gtk.ResponseType.ACCEPT:
                return
            destination = chooser.get_file().get_path()
            if destination is None:
                raise ValueError("Choose a local file for the reviewed plan.")
            with Path(destination).open("x", encoding="utf-8") as output:
                json.dump(plan, output, indent=2)
                output.write("\n")
            self.notice.set_text("Reviewed plan saved.")
        except (OSError, ValueError) as error:
            self.notice.set_text(str(error))
        finally:
            chooser.destroy()

    def overview(self, *_):
        self.overview_return = self.stack.get_visible_child_name()
        self.target_status.set_text(
            self.selected.path + (" · Format only" if self.operation == "format-disk"
                                  else " · Use entire disk")
            if self.selected else "Choose a disk")
        self.show("options")

    def previous(self, *_):
        page = self.stack.get_visible_child_name()
        if page == "options":
            self.show(self.overview_return)
        else:
            self.show("disk")

    def advance(self, *_):
        page = self.stack.get_visible_child_name()
        if page == "disk":
            self.show_review()
        elif page == "options":
            self.previous()


def activate(application, declaration):
    (application.get_active_window() or Installer(application, declaration)).present()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--system", type=Path, help="review a system.scm declaration")
    args, gtk_args = parser.parse_known_args()
    declaration = None
    if args.system:
        try:
            with args.system.open(encoding="utf-8") as source:
                declaration = SystemDeclaration.parse(source.read(8193))
        except (OSError, ValueError) as error:
            parser.exit(1, f"slate: {error}\n")
    app = Gtk.Application(application_id="org.quartz.Slate")
    app.connect("activate", activate, declaration)
    raise SystemExit(app.run([sys.argv[0], *gtk_args]))
