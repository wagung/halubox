#!/usr/bin/env bash
set -euo pipefail

# Build binary .deb langsung di Ubuntu / Debian
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$APP_DIR"

chmod +x debian/rules bin/halubox debian/postinst debian/prerm debian/postrm

if ! command -v dpkg-buildpackage >/dev/null 2>&1; then
  echo "[ERROR] dpkg-buildpackage belum terpasang. Jalankan:"
  echo "  sudo apt update && sudo apt install -y build-essential debhelper devscripts"
  exit 1
fi

dpkg-buildpackage -us -uc -b
echo ""
echo "Paket .deb berhasil dibuat di direktori induk ($(dirname "$APP_DIR")):"
ls -lh "$(dirname "$APP_DIR")"/halubox_*.deb
