#!/bin/sh
set -eu
: "${DESTDIR:?run via gem build}"

install -Dm0644 slate.py "$DESTDIR/usr/share/slate/slate.py"
install -Dm0644 storage.py "$DESTDIR/usr/share/slate/storage.py"
install -Dm0644 slate-gtk.py "$DESTDIR/usr/share/slate/slate-gtk.py"
install -d "$DESTDIR/usr/bin"
cat > "$DESTDIR/usr/bin/slate" <<'EOF'
#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
exec /usr/bin/python3 "$root/share/slate/slate-gtk.py" "$@"
EOF
chmod 0755 "$DESTDIR/usr/bin/slate"
