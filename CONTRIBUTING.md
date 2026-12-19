# Berkontribusi ke HaluBox

Terima kasih atas minat Anda untuk berkontribusi pada **HaluBox** (*Simple KVM Web-Based Manager*)!

## Cara Berkontribusi

1. **Fork** repositori ini di GitHub.
2. Buat branch baru untuk fitur atau perbaikan Anda:
   ```bash
   git checkout -b feat/nama-fitur
   ```
3. Uji perubahan Anda (dapat menggunakan `KVM_DEMO_MODE=1` untuk uji UI lokal, dan server Linux KVM untuk uji `libvirt`).
4. Pastikan sintaks Python bersih:
   ```bash
   python3 -m py_compile backend/*.py
   ```
5. Commit perubahan Anda dengan pesan yang jelas lalu ajukan **Pull Request**.

## Melaporkan Bug / Saran Fitur

Silakan buka **GitHub Issue** atau hubungi langsung melalui:
- Website: https://planetkode.com
- Email: wagungs@gmail.com
