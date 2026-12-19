# Panduan Upload Paket Debian HaluBox ke Launchpad.net (PPA)

Proyek **HaluBox** (*Simple KVM Web-Based Manager*) sudah dilengkapi struktur packaging Debian standar (`debian/` dengan `debhelper-compat (= 13)` dan format `3.0 (quilt)`) sehingga siap dibangun dan diunggah ke **Launchpad PPA**.

## 1. Persiapan di Akun Launchpad.net

1. Buat akun di [https://launchpad.net](https://launchpad.net) jika belum punya.
2. Buat PPA baru di halaman profil Launchpad Anda → **Create a new PPA** (misal nama PPA: `kvm-web-manager`).
3. Siapkan kunci **GPG** di mesin Linux/WSL Ubuntu:
   ```bash
   sudo apt update
   sudo apt install -y devscripts debhelper dput gnupg lintian
   gpg --full-generate-key
   ```
   *(Pilih RSA 4096-bit, masukkan Nama & Email yang sama dengan akun Launchpad Anda).*
4. Kirim public key GPG ke Ubuntu Keyserver:
   ```bash
   gpg --list-secret-keys --keyid-format=long
   # Salin KEY_ID (16 karakter setelah rsa4096/)
   gpg --keyserver keyserver.ubuntu.com --send-keys <KEY_ID>
   ```
5. Daftarkan fingerprint GPG di Launchpad → **OpenPGP keys** (`gpg --fingerprint <KEY_ID>`), lalu konfirmasi email terenkripsi dari Launchpad.

## 2. Build & Sign Source Package untuk Launchpad

Masuk ke folder `halubox` di Ubuntu/WSL, lalu jalankan script `build-ppa.sh`:

```bash
chmod +x build-ppa.sh
./build-ppa.sh \
  --name "Nama Lengkap Anda" \
  --email "email-launchpad@anda.com" \
  --series noble \
  --ppa ppa:<username-launchpad>/halubox
```

> **Catatan target rilis (`--series`)**:
> - `noble` = Ubuntu 24.04 LTS (default)
> - `jammy` = Ubuntu 22.04 LTS
> - `oracular` = Ubuntu 24.10
> - `plucky` = Ubuntu 25.04

Script akan otomatis:
1. Memperbarui `debian/control` & `debian/changelog` sesuai nama/email GPG Anda.
2. Membuat upstream tarball `../halubox_1.1.0.orig.tar.gz`.
3. Menjalankan `debuild -S -sa` untuk menghasilkan `../halubox_1.1.0-1~ppa1_source.changes` yang sudah ditandatangani GPG.
4. Menjalankan validasi `lintian`.

## 3. Upload ke Launchpad PPA

Jalankan perintah `dput` (atau tambahkan flag `--upload` saat menjalankan `build-ppa.sh`):

```bash
dput ppa:<username-launchpad>/halubox ../halubox_1.1.0-1~ppa1_source.changes
```

Setelah Launchpad menerima upload (beberapa menit), Launchpad build farm akan otomatis membangun paket `.deb` untuk Anda.

## 4. Cara Pengguna Menginstall dari PPA Anda

Setelah build di Launchpad selesai:

```bash
sudo add-apt-repository ppa:<username-launchpad>/halubox
sudo apt update
sudo apt install halubox
```

Layanan `halubox.service` otomatis berjalan di port `8000` (`http://<IP-SERVER>:8000`) dengan:
- Config: `/etc/default/halubox`
- Data user & JWT secret: `/var/lib/halubox`
- Offline noVNC otomatis terhubung dari paket Ubuntu `novnc` (`/usr/share/novnc`)
- Login awal: `admin` / `admin123`
