-- =====================================================================
-- 01_tabel_hasil.sql
-- Skema tabel hasil pipeline ETL (D2, D3, D4) beserta izin baca.
-- Isi berkas ini adalah skema akhir setelah 02_etl_kelayakan.sql diterapkan.
-- Hanya untuk pemasangan baru. Basis data penelitian cukup menjalankan 02.
-- Tabel monitoring_air (D1) TIDAK diubah isinya.
-- =====================================================================

-- D2: ringkasan per jam, status data, dan status kelayakan
create table if not exists public.hasil_per_jam (
  device_id text not null,
  lokasi text not null,
  jam timestamptz not null,              -- awal jam (disimpan UTC, ditampilkan WIB)
  tanggal date not null,                 -- tanggal WIB
  n_pengukuran integer not null,
  kelengkapan double precision not null, -- n_pengukuran / 3600
  ph_mean double precision,
  ph_min double precision,
  ph_max double precision,
  ph_std double precision,
  tds_ppm_mean double precision,
  tds_ppm_min double precision,
  tds_ppm_max double precision,
  tds_ppm_std double precision,
  suhu_c_mean double precision,
  suhu_c_min double precision,
  suhu_c_max double precision,
  suhu_c_std double precision,
  turbidity_index_mean double precision,
  turbidity_index_min double precision,
  turbidity_index_max double precision,
  turbidity_index_std double precision,
  adc_ph_min_mean double precision,
  adc_ph_min_min double precision,
  adc_ph_min_max double precision,
  adc_ph_min_std double precision,
  adc_ph_max_mean double precision,
  adc_ph_max_min double precision,
  adc_ph_max_max double precision,
  adc_ph_max_std double precision,
  adc_tds_mean double precision,
  adc_tds_min double precision,
  adc_tds_max double precision,
  adc_tds_std double precision,
  adc_turbidity_mean double precision,
  adc_turbidity_min double precision,
  adc_turbidity_max double precision,
  adc_turbidity_std double precision,
  status_data text not null default 'valid'
    check (status_data in ('valid','tidak valid')),
  status_kelayakan text not null default 'tidak dinilai'
    check (status_kelayakan in ('layak minum','tidak layak minum','tidak dinilai')),
  keterangan text,
  diproses_pada timestamptz not null default now(),
  primary key (device_id, jam)
);
create index if not exists hasil_per_jam_tanggal_idx on public.hasil_per_jam (device_id, tanggal);

-- D3: agregasi harian dari jam dengan data valid beserta rekap kelayakan
create table if not exists public.agregasi_harian (
  device_id text not null,
  lokasi text not null,
  tanggal date not null,
  jam_tercatat integer not null,
  jam_valid integer not null default 0,
  jam_tidak_valid integer not null default 0,
  jam_layak integer not null default 0,
  jam_tidak_layak integer not null default 0,
  n_pengukuran integer not null,
  n_pengukuran_valid integer not null default 0,
  kelengkapan double precision not null,
  ph_mean double precision,
  ph_min double precision,
  ph_max double precision,
  tds_ppm_mean double precision,
  tds_ppm_min double precision,
  tds_ppm_max double precision,
  suhu_c_mean double precision,
  suhu_c_min double precision,
  suhu_c_max double precision,
  turbidity_index_mean double precision,
  turbidity_index_min double precision,
  turbidity_index_max double precision,
  status_kelayakan text not null default 'tidak dinilai'
    check (status_kelayakan in ('layak minum','tidak layak minum','tidak dinilai')),
  status text not null check (status in ('sementara','final')),
  diperbarui_pada timestamptz not null default now(),
  primary key (device_id, tanggal)
);

-- D4: catatan setiap eksekusi pipeline (NF-04)
create table if not exists public.log_pipeline (
  id bigint generated always as identity primary key,
  waktu timestamptz not null default now(),
  status text not null,
  jam_diproses integer,
  baris_mentah integer,
  hari_diperbarui integer,
  durasi_detik double precision,
  pesan text,
  run_id text
);

-- Row Level Security: dashboard (kunci anon/publishable) hanya boleh membaca.
-- Pipeline menulis memakai kunci service role yang melewati RLS.
alter table public.hasil_per_jam   enable row level security;
alter table public.agregasi_harian enable row level security;
alter table public.log_pipeline    enable row level security;

drop policy if exists "baca_publik" on public.hasil_per_jam;
create policy "baca_publik" on public.hasil_per_jam   for select to anon, authenticated using (true);
drop policy if exists "baca_publik" on public.agregasi_harian;
create policy "baca_publik" on public.agregasi_harian for select to anon, authenticated using (true);
drop policy if exists "baca_publik" on public.log_pipeline;
create policy "baca_publik" on public.log_pipeline    for select to anon, authenticated using (true);

-- Izin baca data mentah untuk kedua perangkat (F-11, F-12).
-- Kebijakan INSERT untuk ESP32 yang sudah ada tidak diubah.
-- (RLS monitoring_air tidak diubah di sini agar INSERT dari ESP32 tetap berjalan.)
drop policy if exists "baca_publik_mentah" on public.monitoring_air;
create policy "baca_publik_mentah" on public.monitoring_air for select to anon, authenticated
  using (device_id in ('esp32-01','esp32-02'));
