-- =====================================================================
-- 02_etl_kelayakan.sql
-- Menyesuaikan kolom tabel hasil versi awal menjadi kolom status data,
-- status kelayakan, dan keterangan berdasarkan baku mutu pH dan TDS
-- (Permenkes RI No. 2 Tahun 2023), serta rekap kelayakan harian.
-- Jalankan SEKALI di Supabase (SQL Editor -> New query -> tempel -> Run)
-- sebelum pipeline versi ETL pertama kali dijalankan. Perintah truncate
-- mengosongkan hasil_per_jam dan agregasi_harian; isinya dihitung ulang
-- oleh pipeline dari monitoring_air. Jangan dijalankan lagi setelahnya.
-- Tabel monitoring_air (data mentah) TIDAK disentuh.
-- hasil_per_jam dan agregasi_harian dikosongkan karena seluruh isinya
-- dapat dihitung ulang oleh pipeline dari monitoring_air.
-- =====================================================================

truncate table public.hasil_per_jam;
truncate table public.agregasi_harian;

-- hasil_per_jam: hapus kolom model, tambah kolom ETL
alter table public.hasil_per_jam drop column if exists status;
alter table public.hasil_per_jam drop column if exists prob_anomali;
alter table public.hasil_per_jam drop column if exists prediksi_anomali;
alter table public.hasil_per_jam drop column if exists model;
alter table public.hasil_per_jam
  add column if not exists status_data text not null default 'valid'
    check (status_data in ('valid','tidak valid')),
  add column if not exists status_kelayakan text not null default 'tidak dinilai'
    check (status_kelayakan in ('layak minum','tidak layak minum','tidak dinilai')),
  add column if not exists keterangan text;

-- agregasi_harian: ganti kolom jumlah jam versi awal dengan rekap validitas dan kelayakan
alter table public.agregasi_harian drop column if exists jam_normal;
alter table public.agregasi_harian drop column if exists jam_anomali;
alter table public.agregasi_harian drop column if exists n_pengukuran_normal;
alter table public.agregasi_harian drop column if exists total_jam;
alter table public.agregasi_harian drop column if exists jumlah_normal;
alter table public.agregasi_harian drop column if exists jumlah_anomali;
alter table public.agregasi_harian
  add column if not exists jam_valid integer not null default 0,
  add column if not exists jam_tidak_valid integer not null default 0,
  add column if not exists jam_layak integer not null default 0,
  add column if not exists jam_tidak_layak integer not null default 0,
  add column if not exists n_pengukuran_valid integer not null default 0,
  add column if not exists status_kelayakan text not null default 'tidak dinilai'
    check (status_kelayakan in ('layak minum','tidak layak minum','tidak dinilai'));

-- Supaya PostgREST langsung mengenali kolom baru
notify pgrst, 'reload schema';
