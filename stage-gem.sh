#!/bin/sh
set -eu
: "${DESTDIR:?run via gem build}"

install -Dm0644 slate.py "$DESTDIR/usr/share/slate/slate.py"
install -Dm0644 storage.py "$DESTDIR/usr/share/slate/storage.py"
install -Dm0644 coordinator.py "$DESTDIR/usr/share/slate/coordinator.py"
install -Dm0644 install_disk.py "$DESTDIR/usr/share/slate/install_disk.py"
install -Dm0644 boot_menu.py "$DESTDIR/usr/share/slate/boot_menu.py"
install -Dm0644 update_system.py "$DESTDIR/usr/share/slate/update_system.py"
install -Dm0644 first_user.py "$DESTDIR/usr/share/slate/first_user.py"
install -Dm0644 first-user-console "$DESTDIR/usr/share/slate/first-user-console"
install -Dm0644 installed-init "$DESTDIR/usr/share/slate/installed-init"
install -Dm0644 slate-gtk.py "$DESTDIR/usr/share/slate/slate-gtk.py"
install -d "$DESTDIR/usr/bin"
cat > "$DESTDIR/usr/bin/slate" <<'EOF'
#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
case ${1:-} in
    system-plan|verify-plan|apply-system|stage-system|deployment)
        exec /usr/bin/python3 "$root/share/slate/slate.py" "$@" ;;
esac
exec /usr/bin/python3 "$root/share/slate/slate-gtk.py" "$@"
EOF
chmod 0755 "$DESTDIR/usr/bin/slate"
