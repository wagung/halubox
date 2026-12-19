# Panduan Instalasi & Build RPM HaluBox (Rocky Linux / AlmaLinux / RHEL / Fedora)

**HaluBox** (*Simple KVM Web-Based Manager*) menyediakan paket `.rpm` standar untuk distribusi berbasis Red Hat seperti **Rocky Linux 9**, **AlmaLinux 9**, **RHEL 9**, dan **Fedora**.

## 1. Instalasi Paket `.rpm` di Rocky Linux / AlmaLinux 9

```bash
# (Opsional tapi disarankan) Aktifkan repo EPEL agar paket novnc & swtpm tersedia
sudo dnf install -y epel-release

# Install HaluBox dari file .rpm
sudo dnf install -y ./halubox-1.1.0-1.el9.noarch.rpm
```

### Buka Port Firewall (`firewalld`)
Secara default, Rocky Linux & AlmaLinux mengaktifkan `firewalld`. Buka port `8000/tcp` agar Web UI HaluBox dapat diakses dari jaringan:

```bash
sudo firewall-cmd --permanent --add-port=8000/tcp
sudo firewall-cmd --reload
```

### Dukungan Opsional Windows 11 (UEFI + TPM 2.0)
```bash
sudo dnf install -y qemu-kvm edk2-ovmf swtpm swtpm-tools novnc
```

### Cek Status Layanan
```bash
sudo systemctl status halubox
sudo journalctl -u halubox -n 30 --no-pager
```

Buka browser ke `http://<IP-SERVER-ANDA>:8000` dan login menggunakan akun awal **`admin` / `admin123`**.

Konfigurasi layanan tersimpan di `/etc/sysconfig/halubox`, dan data persisten (`users.json`, `cluster.json`, JWT secret) tersimpan di `/var/lib/halubox`.

## 2. Build Sendiri Paket `.rpm` & `.src.rpm` di Rocky / AlmaLinux

```bash
sudo dnf install -y rpm-build rpmdevtools tar
chmod +x build-rpm.sh
./build-rpm.sh
```

Hasil paket akan tersimpan di:
- Binary RPM: `~/rpmbuild/RPMS/noarch/halubox-1.1.0-1.*.noarch.rpm`
- Source RPM: `~/rpmbuild/SRPMS/halubox-1.1.0-1.*.src.rpm` (siap untuk COPR Fedora/EPEL)
