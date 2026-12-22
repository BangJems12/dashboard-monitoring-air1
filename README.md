# Dashboard Monitoring Kualitas Air Minum FILKOM

Alur sistem: perangkat ESP32 → Supabase (`monitoring_air`) → pipeline ETL pada GitHub Actions setiap jam
→ Supabase (`hasil_per_jam`, `agregasi_harian`, `log_pipeline`) → dashboard Streamlit.

Pipeline tidak memakai pembelajaran mesin. Kelayakan dinilai dengan aturan (*rule-based*) dari baku mutu
Permenkes RI No. 2 Tahun 2023: layak minum bila pH 6,5–8,5 dan TDS < 300 mg/L.

## Isi repositori

| Berkas | Fungsi |
|---|---|
| `pipeline/jalankan.py` | Extract dari `monitoring_air`, memanggil transform, lalu load ke tabel hasil dan `log_pipeline` |
| `pipeline/olah.py` | Transform: pembersihan, ringkasan per jam, validasi data, penilaian kelayakan, agregasi harian |
| `app.py` | Dashboard Streamlit (tujuh halaman), hanya membaca data dengan kunci anon |
| `supabase/00_cek_data.sql` | Pemeriksaan data mentah sebelum pipeline pertama kali dijalankan |
| `supabase/01_tabel_hasil.sql` | Skema tabel hasil dan Row Level Security (untuk pemasangan baru) |
| `supabase/02_etl_kelayakan.sql` | Perubahan kolom status data dan status kelayakan (jalankan sekali sebelum pipeline ETL pertama; jangan diulang) |
| `uji/uji_pipeline.py` | Pengujian pipeline (subbab 7.2.3) |
| `.github/workflows/pipeline.yml` | Menjalankan pipeline setiap jam (menit ke-7) dan secara manual |
| `.github/workflows/uji.yml` | Menjalankan pengujian pipeline secara manual |

## Rahasia (GitHub → Settings → Secrets and variables → Actions)

- `SUPABASE_URL`
- `SUPABASE_SERVICE_ROLE_KEY` (hanya untuk pipeline; jangan ditulis di berkas mana pun)

Dashboard memakai `.streamlit/secrets.toml` berisi kunci **anon/publishable**, bukan service role.
Contohnya ada di `.streamlit/secrets.toml.example`.

## Menjalankan

- Pipeline otomatis: berjalan sendiri setiap jam.
- Pipeline manual: tab **Actions** → *Pipeline ETL Monitoring Air Minum* → **Run workflow**.
- Dashboard lokal: `pip install -r requirements.txt` lalu `streamlit run app.py`.
