#!/usr/bin/env bash
set -euo pipefail

# Build paket RPM (.noarch.rpm & .src.rpm) untuk Rocky Linux / AlmaLinux / RHEL / Fedora
PKG_NAME="halubox"
VERSION="1.1.0"
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if ! command -v rpmbuild >/dev/null 2>&1; then
  echo "[ERROR] rpmbuild belum terpasang. Install terlebih dahulu:"
  echo "  sudo dnf install -y rpm-build rpmdevtools tar"
  exit 1
fi

RPMBUILD_TOP="${HOME}/rpmbuild"
mkdir -p "${RPMBUILD_TOP}/"{BUILD,RPMS,SOURCES,SPECS,SRPMS}

TARBALL="${RPMBUILD_TOP}/SOURCES/${PKG_NAME}-${VERSION}.tar.gz"
echo "[1/3] Membuat source tarball: ${TARBALL}"
tar --exclude='./.git' \
    --exclude='./.venv' \
    --exclude='./data' \
    --exclude='./__pycache__' \
    --exclude='./backend/__pycache__' \
    --exclude='./*.deb' \
    --exclude='./*.rpm' \
    --exclude='./*.sha256' \
    --transform "s,^\.,${PKG_NAME}-${VERSION}," \
    -C "$APP_DIR" -czf "$TARBALL" .

echo "[2/3] Menyalin spec file ke ${RPMBUILD_TOP}/SPECS/halubox.spec"
cp "${APP_DIR}/rpm/halubox.spec" "${RPMBUILD_TOP}/SPECS/halubox.spec"

echo "[3/3] Membangun paket RPM (rpmbuild -ba)..."
rpmbuild -ba "${RPMBUILD_TOP}/SPECS/halubox.spec"

echo ""
echo "=========================================================="
echo " Paket RPM berhasil dibangun!"
echo " Binary RPM:"
ls -lh "${RPMBUILD_TOP}/RPMS/noarch/${PKG_NAME}-${VERSION}"*.rpm
echo " Source RPM:"
ls -lh "${RPMBUILD_TOP}/SRPMS/${PKG_NAME}-${VERSION}"*.src.rpm
echo "=========================================================="
