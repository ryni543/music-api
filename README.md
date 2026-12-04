# PulseMusic Backend API

API endpoint untuk **PulseMusicApp** (`GET /`, `GET /search`, `GET /stream`, `GET /download`).

## Deploy di Console / Cloud Hosting (mis. Altare Console)
1. Upload isi folder ini ke repository GitHub atau pilih deployment dari folder/repo.
2. Jika menggunakan **Dockerfile**, port otomatis terbuka di `8000` (atau mengikuti variabel `PORT`).
3. Jika menggunakan **Python / Procfile**, jalankan:
   `uvicorn main:app --host 0.0.0.0 --port $PORT`
4. Setelah URL publik/internal app aktif (misalnya `https://pulsemusic-api.example.com`), buka **PulseMusicApp** -> ketuk banner status API -> tempel URL tersebut lalu tekan **Simpan & Terapkan API**.
