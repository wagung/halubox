#!/usr/bin/env bash
set -euo pipefail

# Build & Sign Debian Source Package untuk Upload ke Launchpad PPA (HaluBox)
# Contoh penggunaan:
#   ./build-ppa.sh --name "Nama Anda" --email "email@anda.com" --series noble --ppa ppa:username/halubox

PKG_NAME="halubox"
UPSTREAM_VER="1.1.0"
PPA_REV="1~ppa1"
SERIES="noble"
MAINTAINER_NAME=""
MAINTAINER_EMAIL=""
GPG_KEY=""
PPA_TARGET=""
DO_UPLOAD=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --name) MAINTAINER_NAME="$2"; shift 2 ;;
    --email) MAINTAINER_EMAIL="$2"; shift 2 ;;
    --series) SERIES="$2"; shift 2 ;;
    --rev) PPA_REV="$2"; shift 2 ;;
    --key) GPG_KEY="$2"; shift 2 ;;
    --ppa) PPA_TARGET="$2"; shift 2 ;;
    --upload) DO_UPLOAD=1; shift ;;
    -h|--help)
      echo "Penggunaan: $0 --name \"Nama\" --email \"email@domain.com\" [--series noble] [--rev 1~ppa1] [--key KEYID] [--ppa ppa:user/nama-ppa] [--upload]"
      exit 0
      ;;
    *) echo "Opsi tidak dikenal: $1"; exit 1 ;;
  esac
done

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PARENT_DIR="$(dirname "$APP_DIR")"
ORIG_TAR="${PARENT_DIR}/${PKG_NAME}_${UPSTREAM_VER}.orig.tar.gz"
FULL_VER="${UPSTREAM_VER}-${PPA_REV}"

for cmd in debuild dpkg-source tar; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "[ERROR] Tool '$cmd' belum terpasang. Install dulu:"
    echo "  sudo apt update && sudo apt install -y devscripts debhelper dh-python dput-ng gnupg lintian"
    exit 1
  fi
done

cd "$APP_DIR"
chmod +x debian/rules bin/halubox debian/postinst debian/prerm debian/postrm

# Update Maintainer & Changelog jika --name dan --email diberikan
if [[ -n "$MAINTAINER_NAME" && -n "$MAINTAINER_EMAIL" ]]; then
  echo "[1/4] Memperbarui Maintainer & debian/changelog (${FULL_VER} -> ${SERIES})..."
  sed -i "s/^Maintainer: .*/Maintainer: ${MAINTAINER_NAME} <${MAINTAINER_EMAIL}>/" debian/control
  DATE_RFC="$(date -R)"
  cat > debian/changelog <<EOF
${PKG_NAME} (${FULL_VER}) ${SERIES}; urgency=medium

  * Launchpad PPA build for Ubuntu ${SERIES}.
  * Full KVM/QEMU management via libvirt (CPU, memory, storage, networking).
  * Embedded VNC (noVNC) and Serial TTY web console.
  * JWT authentication, user management, VM snapshots, and browser ISO upload.

 -- ${MAINTAINER_NAME} <${MAINTAINER_EMAIL}>  ${DATE_RFC}
EOF
else
  echo "[1/4] Menggunakan Maintainer & debian/changelog yang sudah ada."
  echo "      (Tips: gunakan --name dan --email sesuai kunci GPG Launchpad Anda)"
fi

echo "[2/4] Membuat orig tarball: ${ORIG_TAR}"
tar --exclude='./debian' \
    --exclude='./.git' \
    --exclude='./.venv' \
    --exclude='./data' \
    --exclude='./__pycache__' \
    --exclude='./backend/__pycache__' \
    --exclude='./*.deb' \
    --exclude='./*.sha256' \
    --exclude='./build-deb.ps1' \
    --transform "s,^\.,${PKG_NAME}-${UPSTREAM_VER}," \
    -czf "$ORIG_TAR" .

echo "[3/4] Membangun & menandatangani source package (debuild -S -sa)..."
DEBUILD_ARGS=(-S -sa)
if [[ -n "$GPG_KEY" ]]; then
  DEBUILD_ARGS+=(-k"$GPG_KEY")
fi
debuild "${DEBUILD_ARGS[@]}"

CHANGES_FILE="${PARENT_DIR}/${PKG_NAME}_${FULL_VER}_source.changes"
echo ""
echo "[4/4] Source package siap di: ${CHANGES_FILE}"

if command -v lintian >/dev/null 2>&1; then
  echo "Menjalankan pengecekan lintian..."
  lintian "${PARENT_DIR}/${PKG_NAME}_${FULL_VER}.dsc" || true
fi

if [[ "$DO_UPLOAD" -eq 1 ]]; then
  if [[ -z "$PPA_TARGET" ]]; then
    echo "[ERROR] Sertakan --ppa ppa:<username>/<nama-ppa> untuk upload otomatis."
    exit 1
  fi
  echo "Mengunggah ke Launchpad: dput ${PPA_TARGET} ${CHANGES_FILE}"
  dput "$PPA_TARGET" "$CHANGES_FILE"
else
  echo ""
  echo "Langkah upload ke Launchpad PPA:"
  echo "  dput ${PPA_TARGET:-ppa:<LAUNCHPAD-USER>/halubox} \"${CHANGES_FILE}\""
fi
