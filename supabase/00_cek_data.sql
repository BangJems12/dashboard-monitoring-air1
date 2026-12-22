-- Jalankan di SQL Editor sebelum pipeline pertama kali dijalankan.

-- 1) Tipe kolom waktu (timestamp with time zone atau tanpa zona)
select column_name, data_type
from information_schema.columns
where table_schema = 'public' and table_name = 'monitoring_air' and column_name = 'waktu';

-- 2) Rentang waktu dan jumlah baris per perangkat.
--    Data asli Junction dimulai 2026-11-17 11:01:09+00 (= 18.01 WIB).
--    Jika baris esp32-01 pertama tertulis 2026-11-17 11:01 -> kolom waktu masih UTC  -> WAKTU_ZONA = UTC
--    Jika tertulis 2026-11-17 18:01                       -> jam sudah diubah ke WIB -> WAKTU_ZONA = WIB
select device_id, count(*) as jumlah_baris, min(waktu) as pertama, max(waktu) as terakhir
from public.monitoring_air
group by device_id
order by device_id;
-- Hasil yang diharapkan setelah pembersihan: esp32-01 = 468823 baris, esp32-02 = 518968 baris.

-- 3) Pastikan tidak ada lagi nilai ADC di luar pola (lonjakan >= 2500)
select device_id, count(*) as baris_adc_tinggi
from public.monitoring_air
where adc_tds >= 2500 or adc_ph_max >= 2500 or adc_turbidity >= 2500
group by device_id;
