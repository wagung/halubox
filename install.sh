#!/usr/bin/env bash
set -euo pipefail

# Installer HaluBox (Simple KVM Web-Based Manager) untuk Host Linux (Ubuntu / Debian)
if [ "$EUID" -ne 0 ]; then
  echo "Jalankan script ini dengan sudo: sudo bash install.sh"
  exit 1
fi

INSTALL_DIR="/opt/halubox"
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "[1/5] Menginstall dependensi sistem KVM/Libvirt & Python..."
apt-get update -y
apt-get install -y \
  qemu-kvm \
  libvirt-daemon-system \
  libvirt-clients \
  qemu-utils \
  python3 \
  python3-venv \
  python3-pip \
  python3-libvirt \
  curl \
  tar

systemctl enable --now libvirtd

echo "[2/5] Menyalin file aplikasi ke ${INSTALL_DIR}..."
mkdir -p "$INSTALL_DIR"
cp -r "${SRC_DIR}/backend" "${SRC_DIR}/static" "${SRC_DIR}/requirements.txt" "${SRC_DIR}/run.sh" "$INSTALL_DIR/"
chmod +x "${INSTALL_DIR}/run.sh"

echo "[3/5] Menyiapkan Python virtual environment (--system-site-packages untuk python3-libvirt)..."
python3 -m venv --system-site-packages "${INSTALL_DIR}/.venv"
"${INSTALL_DIR}/.venv/bin/pip" install --upgrade pip
"${INSTALL_DIR}/.venv/bin/pip" install -r "${INSTALL_DIR}/requirements.txt"

echo "[4/5] Mengunduh noVNC lokal agar Web Console berjalan tanpa internet..."
mkdir -p "${INSTALL_DIR}/static/vendor/novnc"
if curl -fsSL "https://github.com/novnc/noVNC/archive/refs/tags/v1.5.0.tar.gz" -o /tmp/novnc.tar.gz; then
  tar -xzf /tmp/novnc.tar.gz --strip-components=1 -C "${INSTALL_DIR}/static/vendor/novnc"
  rm -f /tmp/novnc.tar.gz
  echo "noVNC lokal berhasil dipasang."
else
  echo "Peringatan: gagal mengunduh noVNC lokal, frontend akan fallback ke CDN."
fi

echo "[5/5] Membuat systemd service halubox.service..."
cat >/etc/systemd/system/halubox.service <<EOF
[Unit]
Description=HaluBox - Simple KVM Web-Based Manager
After=network.target libvirtd.service
Requires=libvirtd.service

[Service]
Type=simple
WorkingDirectory=${INSTALL_DIR}
Environment=LIBVIRT_URI=qemu:///system
Environment=KVM_WEB_HOST=0.0.0.0
Environment=KVM_WEB_PORT=8000
ExecStart=${INSTALL_DIR}/.venv/bin/uvicorn backend.main:app --host 0.0.0.0 --port 8000
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now halubox.service

echo ""
echo "=========================================================="
echo " HaluBox (Simple KVM Web-Based Manager) berhasil terpasang!"
echo " Akses GUI Web di: http://$(hostname -I | awk '{print $1}'):8000"
echo " Cek status:       systemctl status halubox"
echo "=========================================================="
