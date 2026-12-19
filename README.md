<p align="center">
  <img src="static/img/halubox-logo.png" alt="HaluBox — Simple KVM Web-Based Manager" width="320" />
</p>

<h3 align="center">Simple KVM Web-Based Manager</h3>

<p align="center">
  <img src="https://img.shields.io/badge/License-MIT-blue.svg" alt="MIT License" />
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB.svg" alt="Python 3.10+" />
  <img src="https://img.shields.io/badge/FastAPI-Uvicorn-009688.svg" alt="FastAPI" />
  <img src="https://img.shields.io/badge/Platform-Ubuntu%20%7C%20Debian%20%7C%20Rocky%20%7C%20AlmaLinux-E95420.svg" alt="Ubuntu / Debian / Rocky / AlmaLinux" />
</p>

---

**HaluBox** adalah aplikasi GUI berbasis web yang ringan dan praktis untuk mengelola hypervisor **KVM/QEMU (`libvirt`)** langsung dari browser—tanpa perlu konfigurasi terminal yang rumit dan tanpa harus menginstall ulang sistem operasi Linux Anda.

## Fitur Utama

- **Web Console Terintegrasi**:
  - **VNC Graphical Console (noVNC)** melalui **native WebSocket-to-TCP VNC Proxy** (`/ws/vnc/{name}`) — tanpa perlu daemon `websockify` terpisah. Dilengkapi tombol `Ctrl+Alt+Del`, mode skala (Fit / 1:1), Fullscreen, dan Screenshot.
  - **Serial Console (TTY)** langsung ke `virsh console` via WebSocket (`/ws/serial/{name}`).
- **Manajemen Hardware Lengkap**:
  - **CPU**: vCPU aktif, max vCPU, topologi (`sockets`/`cores`/`threads`), dan mode CPU (`host-passthrough`, `host-model`, `custom`).
  - **Memori**: Alokasi RAM aktif & maksimum, VirtIO Memory Ballooning, dan Hugepages.
  - **Penyimpanan**: Pasang/lepas/resize disk (`qcow2`/`raw`, bus `virtio`/`scsi`/`sata`/`ide`), Mount/Eject ISO, serta manajemen **Storage Pools & Volumes** (termasuk auto-create pool `default`).
  - **Jaringan**: Tambah/hapus NIC (`network`/`bridge`, `virtio`/`e1000e`/`e1000-82545em`/`vmxnet3`), toggle Link State, dan manajemen **Virtual Networks** (`NAT`/`Routed`/`Isolated` + DHCP).
  - **Editor XML Domain**: Lihat & edit konfigurasi XML libvirt langsung dari browser.
- **Preset OS 1-Klik**:
  - **Windows 10 / 11 / Server**: Hyper-V Enlightenments, `localtime` + `hypervclock`, UEFI (OVMF), Secure Boot, TPM 2.0 (`swtpm`), Video QXL, Dual CD-ROM (`virtio-win.iso`), dan tombol optimasi 1-klik untuk VM lama.
  - **OS X / macOS (`x86_64` & `ARM64`)**: Emulasi murni **QEMU TCG (tanpa KVM)** lengkap dengan AppleSMC, SMBIOS, OpenCore bootloader disk, serta dukungan `aarch64` (`virt` + AAVMF + `ramfb`).
- **Import Virtual Machine (`.ova`)**: Ekstrak arsip `.ova` (VirtualBox/VMware), baca `.ovf`, dan konversi otomatis disk (`.vmdk`/`.vhd`) ke `qcow2` via browser atau path lokal server.
- **Snapshot VM**: Buat, kembalikan (*revert*), dan hapus snapshot langsung dari tab Snapshots.
- **Upload File ISO Langsung Lewat Browser**: *Streaming chunked upload* dengan progress bar *real-time*.
- **Cluster Multi-Node & Migrasi VM**: Buat cluster dengan **Join Token**, gabungkan node lain, pantau total resource cluster secara paralel, serta migrasi VM (Live / Offline) antar node via `qemu+ssh`.
- **Autentikasi JWT & Manajemen User**: Login berbasis token **JWT (HS256)** dengan peran `admin`, `operator`, dan `viewer`.
- **Demo Mode Otomatis**: Jika dijalankan di mesin tanpa `libvirt` (mis. Windows/macOS untuk uji coba), aplikasi otomatis berjalan dalam Demo Mode interaktif.

## Instalasi Cepat (Ubuntu / Debian)

### 1. Menggunakan Paket `.deb` (Disarankan)
Unduh file `halubox_1.1.0-1_all.deb` dari halaman **Releases**, lalu install:

```bash
sudo apt update
sudo apt install -y ./halubox_1.1.0-1_all.deb
```

Untuk dukungan penuh **Windows 11 (UEFI + TPM 2.0)** dan **OS X x86/ARM (QEMU TCG)**:
```bash
sudo apt install -y qemu-kvm ovmf swtpm swtpm-tools qemu-system-x86 qemu-system-arm qemu-efi-aarch64
```

Buka browser ke:
```text
http://<IP-SERVER-ANDA>:8000
```

### 2. Menggunakan Paket `.rpm` (Rocky Linux / AlmaLinux / RHEL 9 / Fedora)
```bash
sudo dnf install -y epel-release
sudo dnf install -y ./halubox-1.1.0-1.el9.noarch.rpm
sudo firewall-cmd --permanent --add-port=8000/tcp && sudo firewall-cmd --reload
```
Lihat panduan lengkap & cara build `.rpm` di [RPM.md](RPM.md).

### 3. Menjalankan Manual (Pengembangan / Demo Mode)
```bash
pip install -r requirements.txt
# Untuk Demo Mode tanpa libvirt:
export KVM_DEMO_MODE=1   # Linux/macOS (di Windows gunakan run.bat)
uvicorn backend.main:app --host 0.0.0.0 --port 8000
```

## Akun Login Default & Konfigurasi

Saat pertama kali dijalankan, HaluBox membuat akun administrator awal (tersimpan di `/var/lib/halubox/users.json` atau `data/users.json`):
- **Username**: `admin`
- **Password**: `admin123` *(segera ubah melalui menu **🔑 Password**)*

Konfigurasi layanan pada instalasi `.deb` berada di `/etc/default/halubox` (restart dengan `sudo systemctl restart halubox`).

## Packaging & Launchpad PPA

- **GitHub Actions**: Setiap push/PR otomatis memvalidasi sintaks Python dan membangun `.deb` di Ubuntu 24.04; push tag `v*` (misal `v1.1.0`) otomatis menerbitkan **GitHub Release** berisi `.deb` + `.sha256`.
- **Launchpad PPA**: Lihat panduan lengkap di [LAUNCHPAD.md](LAUNCHPAD.md).
- **Personal Landing Page (GitHub Pages)**: Halaman promosi siap pakai tersedia di folder [`docs/`](docs/index.html) (aktifkan **Settings → Pages → Branch: `main`, Folder: `/docs`**).

## Pengembang & Kontak

- **Website**: [https://planetkode.com](https://planetkode.com)
- **Email**: wagungs@gmail.com
- **Lisensi**: [MIT License](LICENSE)
