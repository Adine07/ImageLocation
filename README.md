# ImageLocation

CLI tool berbasis Python untuk mengekstrak koordinat GPS dari teks *watermark* pada foto (seperti **Timemark**, **Timestamp Camera**, atau **Open Camera**) menggunakan OCR (`rapidocr-onnxruntime`) dan menyuntikkannya kembali ke metadata **EXIF GPS** file JPEG secara *lossless* (`piexif`).

Dirancang untuk memulihkan metadata lokasi pada foto lapangan yang kehilangan EXIF GPS akibat kompresi aplikasi pesan (misalnya WhatsApp) atau pembatasan *photo picker* sistem operasi.

## Fitur Utama

- **Deteksi Berbasis ROI**: Memindai 35% area bawah foto terlebih dahulu untuk kecepatan dan akurasi tinggi, dengan *fallback* otomatis ke seluruh gambar jika belum ditemukan.
- **Multi-Format Koordinat**:
  - Format derajat + arah mata angin (contoh Timemark: `7.063562°S, 109.639043°E`)
  - Format DMS (contoh: `7°3'48.8"S 109°38'20.5"E`)
  - Format desimal bertanda (contoh: `-7.063562, 109.639043`)
- **Lossless EXIF Injection**: Menulis tag `GPSLatitude`, `GPSLongitude`, dan `GPSVersionID` ke JPEG tanpa *re-encoding* piksel gambar.
- **Batch Processing & Laporan**: Mendukung pemrosesan satu folder penuh (termasuk subdirektori), mode `--dry-run`, `--in-place`, serta ekspor laporan hasil ke CSV.

## Prasyarat

- **Python 3.10+** (direkomendasikan 3.12)
- `python3-venv` (di Ubuntu/Linux Mint: `sudo apt install python3-venv`)
- *(Opsional)* `exiftool` untuk verifikasi metadata dari terminal (`sudo apt install libimage-exiftool-perl`)

## Instalasi & Setup

Sangat disarankan menggunakan **virtual environment (`venv`)** agar dependensi tetap terisolasi dan tidak bentrok dengan paket Python sistem.

1. Masuk ke direktori proyek:
   ```bash
   cd ~/Projects/ImageLocation
   ```

2. Buat virtual environment dan aktifkan:
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   ```

3. Install seluruh dependensi:
   ```bash
   pip install --upgrade pip
   pip install -r requirements.txt
   ```

> **Catatan:** Setelah `.venv` aktif, kamu bisa langsung menjalankan `python inject_location.py ...`. Jika tidak mengaktifkan `.venv`, gunakan path penuh `.venv/bin/python inject_location.py ...`.

## Cara Penggunaan

### 1. Proses satu atau beberapa file (aman, tersimpan di `./output`)
```bash
python inject_location.py "/path/ke/foto1.jpeg" "/path/ke/foto2.jpeg"
```

### 2. Proses satu folder penuh + ekspor laporan CSV
```bash
python inject_location.py "/path/ke/folder_foto" -o "/path/ke/hasil" --csv "/path/ke/laporan.csv"
```

### 3. Timpa file asli secara langsung (`--in-place`) dan scan subfolder (`-r`)
```bash
python inject_location.py "/path/ke/folder_foto" --in-place -r
```

### 4. Uji ekstraksi tanpa mengubah file (`--dry-run`)
```bash
python inject_location.py "/path/ke/foto.jpeg" --dry-run
```

## Opsi CLI Lengkap

| Opsi | Deskripsi |
| --- | --- |
| `inputs` | Satu atau beberapa file gambar / direktori sumber |
| `-o`, `--output-dir` | Direktori tujuan salinan foto yang sudah di-*inject* (default: `./output`) |
| `--in-place` | Menulis EXIF langsung ke file asli (mengabaikan `--output-dir`) |
| `-r`, `--recursive` | Memindai direktori secara rekursif hingga ke subfolder |
| `--bottom-ratio` | Rasio area bawah foto yang dipindai terlebih dahulu (default: `0.35`) |
| `--dry-run` | Hanya mengekstrak dan menampilkan koordinat tanpa menulis file |
| `--csv` | Menyimpan ringkasan hasil ekstraksi ke file CSV |
| `--failed-dir` | Memindahkan file yang gagal diekstrak ke direktori tertentu |

## Verifikasi Metadata EXIF

Gunakan `exiftool` untuk memastikan koordinat GPS sudah tertanam di file JPEG hasil proses:

```bash
exiftool -GPSLatitude -GPSLongitude -n "/path/ke/hasil/foto.jpeg"
```
