"""Pengujian pipeline (subbab 7.2.3) pada Supabase.

Skrip ini berdiri sendiri: perhitungan ulang ditulis terpisah dari kode pipeline,
lalu dibandingkan dengan isi tabel hasil_per_jam, agregasi_harian, dan log_pipeline.

  python uji/uji_pipeline.py sidik     -> simpan sidik data mentah ke uji/sidik_sebelum.json
  python uji/uji_pipeline.py periksa   -> jalankan 9 pemeriksaan Tabel 7.7
Variabel lingkungan: SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY (atau SUPABASE_KEY).
"""
import hashlib
import json
import os
import sys
import time

import numpy as np
import pandas as pd
import requests

WIB = "Asia/Jakarta"
PARAM = ["ph", "tds_ppm", "suhu_c", "turbidity_index", "adc_ph_min", "adc_ph_max", "adc_tds", "adc_turbidity"]
STAT = ["mean", "min", "max", "std"]
HARIAN = ["ph", "tds_ppm", "suhu_c", "turbidity_index"]
TOL = 0.01
# Aturan kelayakan ditulis ulang di sini (terpisah dari pipeline/olah.py) untuk pemeriksaan nomor 9.
PH_MIN, PH_MAX, TDS_MAKS = 6.5, 8.5, 300.0
PERIODE_TIDAK_VALID = [("esp32-01", "2026-11-17 18:00", "2026-11-18 23:00")]  # catatan lapangan (Tabel 5.9)
AKAR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BERKAS_SIDIK = os.path.join(AKAR, "uji", "sidik_sebelum.json")
BATAS_LT7 = pd.Timestamp("2026-11-23 13:30", tz=WIB)  # subbab 5.1.4

URL = os.environ.get("SUPABASE_URL", "").rstrip("/")
KEY = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ.get("SUPABASE_KEY", "")
HDR = {"apikey": KEY, "Authorization": f"Bearer {KEY}"}


def ambil_id(tabel, select):
    """Membaca seluruh tabel per 1.000 baris berdasarkan id. Berhenti (gagal) bila ada halaman yang tidak terbaca."""
    hasil, akhir = [], 0
    while True:
        for coba in range(5):
            r = requests.get(f"{URL}/rest/v1/{tabel}", headers=HDR, timeout=90,
                             params={"select": select, "order": "id.asc", "limit": 1000, "id": f"gt.{akhir}"})
            if r.status_code < 400:
                break
            print(f"  percobaan {coba + 1}: {r.status_code} {r.text[:200]}")
            time.sleep(5 * (coba + 1))
        else:
            sys.exit(f"Gagal membaca {tabel} setelah id {akhir}; pengujian dihentikan agar tidak ada data terlewat.")
        d = r.json()
        if not d:
            return pd.DataFrame(hasil)
        hasil += d
        akhir = d[-1]["id"]
        if len(hasil) % 100000 < 1000:
            print(f"  {tabel}: {len(hasil):,} baris")


def ambil_semua(tabel):
    hasil = []
    while True:
        r = requests.get(f"{URL}/rest/v1/{tabel}", headers=HDR, timeout=90,
                         params={"select": "*", "limit": 1000, "offset": len(hasil)})
        r.raise_for_status()
        d = r.json()
        hasil += d
        if len(d) < 1000:
            return pd.DataFrame(hasil)


def sidik(m):
    m = m.sort_values("id").reset_index(drop=True)
    h = hashlib.sha256(pd.util.hash_pandas_object(m.astype(str), index=False).values.tobytes()).hexdigest()
    return {"waktu_sidik": pd.Timestamp.now(tz=WIB).isoformat(), "jumlah_baris": int(len(m)),
            "per_perangkat": {k: int(v) for k, v in m.groupby("device_id").size().items()},
            "id_min": int(m["id"].min()), "id_max": int(m["id"].max()), "sha256": h}


def hitung_ulang(m):
    """Perhitungan ulang independen sesuai Bab 5: duplikat, tipe, batas fisik, WIB, per detik, per jam."""
    m = m.drop_duplicates("id").drop_duplicates(["device_id", "waktu"]).copy()
    for c in PARAM:
        m[c] = pd.to_numeric(m[c], errors="coerce")
    m = m.dropna(subset=PARAM)
    ok = (m.ph.between(0, 14) & m.suhu_c.between(0, 100) & (m.tds_ppm >= 0) & (m.turbidity_index >= 0)
          & m[["adc_ph_min", "adc_ph_max", "adc_tds", "adc_turbidity"]].apply(lambda s: s.between(0, 4095)).all(axis=1))
    m = m[ok]
    m["t"] = pd.to_datetime(m["waktu"], utc=True, format="ISO8601").dt.tz_convert(WIB)
    m = m[~((m.device_id == "esp32-02") & (m.t < BATAS_LT7))]
    m["detik"] = m["t"].dt.floor("s")
    d = m.groupby(["device_id", "detik"])[PARAM].mean().reset_index()
    d["jam"] = d["detik"].dt.floor("h")
    j = d.groupby(["device_id", "jam"]).agg(n=("ph", "size"), **{f"{c}_{s}": (c, s) for c in PARAM for s in STAT}).reset_index()
    return d, j


def main(aksi):
    if not URL or not KEY:
        sys.exit("SUPABASE_URL dan kunci Supabase belum diisi.")
    print("Membaca monitoring_air ...")
    mentah = ambil_id("monitoring_air", "id,device_id,waktu," + ",".join(PARAM))
    s = sidik(mentah)
    if aksi == "sidik":
        os.makedirs(os.path.dirname(BERKAS_SIDIK), exist_ok=True)
        json.dump(s, open(BERKAS_SIDIK, "w"), indent=1)
        print(json.dumps(s, indent=1))
        return 0
    hj, ah, lg = ambil_semua("hasil_per_jam"), ambil_semua("agregasi_harian"), ambil_semua("log_pipeline")
    hasil = []

    def cek(no, nama, ok, rinci):
        status = "Sesuai" if ok else "Tidak sesuai"
        hasil.append((no, nama, status, rinci))
        print(f"{no}. [{status}] {nama}: {rinci}")

    per_detik, ref = hitung_ulang(mentah)
    hj["jam_wib"] = pd.to_datetime(hj["jam"], utc=True, format="ISO8601").dt.tz_convert(WIB)
    batas = hj["jam_wib"].max()
    ref = ref[ref["jam"] <= batas]
    per_detik = per_detik[per_detik["jam"] <= batas]
    g = ref.merge(hj, left_on=["device_id", "jam"], right_on=["device_id", "jam_wib"], how="outer", indicator=True)

    n_hj = int(pd.to_numeric(hj["n_pengukuran"]).sum())
    cek(1, "Pengukuran per detik vs total n_pengukuran", len(per_detik) == n_hj,
        f"perhitungan ulang {len(per_detik):,}, hasil_per_jam {n_hj:,} (dari {len(mentah):,} baris mentah)")
    ganda = int(hj.duplicated(["device_id", "jam"]).sum())
    cek(2, "Setiap jam yang memiliki data tercatat", bool((g["_merge"] == "both").all()) and ganda == 0,
        f"{len(ref)} jam perhitungan ulang, {len(hj)} baris hasil_per_jam, {ganda} baris ganda, "
        f"{int((g['_merge'] == 'left_only').sum())} jam tidak tercatat, {int((g['_merge'] == 'right_only').sum())} jam berlebih")

    perlu = ["jam_tercatat", "jam_layak", "jam_tidak_layak", "jam_tidak_valid"]
    if all(c in ah.columns for c in perlu):
        hj["tanggal"] = hj["tanggal"].astype(str)
        ah["tanggal"] = ah["tanggal"].astype(str)
        rk = hj.groupby(["device_id", "tanggal"]).agg(
            jt=("jam", "size"), jl=("status_kelayakan", lambda s: int((s == "layak minum").sum())),
            jtl=("status_kelayakan", lambda s: int((s == "tidak layak minum").sum())),
            jtv=("status_data", lambda s: int((s != "valid").sum()))).reset_index().merge(ah, on=["device_id", "tanggal"])
        ok3 = (len(rk) == len(ah) and bool((rk.jt == rk.jam_tercatat).all()) and bool((rk.jl == rk.jam_layak).all())
               and bool((rk.jtl == rk.jam_tidak_layak).all()) and bool((rk.jtv == rk.jam_tidak_valid).all()))
        cek(3, "Rekonsiliasi agregasi harian", ok3,
            f"{int(ah['jam_tercatat'].sum())} jam pada {len(ah)} hari, hasil_per_jam {len(hj)} jam; jam layak, "
            f"tidak layak, dan tidak valid setiap hari dibandingkan dengan hasil_per_jam")
    else:
        cek(3, "Rekonsiliasi agregasi harian", False, f"kolom jumlah jam tidak ditemukan: {list(ah.columns)}")

    k32 = [f"{c}_{s}" for c in PARAM for s in STAT]
    b = g[g["_merge"] == "both"]
    sel = np.nanmax(np.abs(b[[k + "_x" for k in k32]].astype(float).values - b[[k + "_y" for k in k32]].astype(float).values))
    cek(4, "Selisih 32 statistik per jam", sel <= TOL, f"selisih maksimum {sel:.6f}")

    kh = [f"{p}_{x}" for p in HARIAN for x in ["mean", "min", "max"]]
    if all(k in ah.columns for k in kh):
        st = hj.set_index(["device_id", "jam_wib"])["status_data"]
        per_detik["status_data"] = st.reindex(list(zip(per_detik.device_id, per_detik.jam))).values
        per_detik["tanggal"] = per_detik["jam"].dt.date.astype(str)
        rh = per_detik[per_detik.status_data == "valid"].groupby(["device_id", "tanggal"]).agg(
            **{f"{p}_{x}": (p, x) for p in HARIAN for x in ["mean", "min", "max"]}).reset_index()
        ah["tanggal"] = ah["tanggal"].astype(str)
        g2 = rh.merge(ah, on=["device_id", "tanggal"])
        sel2 = np.nanmax(np.abs(g2[[k + "_x" for k in kh]].astype(float).values - g2[[k + "_y" for k in kh]].astype(float).values))
        cek(5, "Selisih rata-rata, minimum, maksimum harian", sel2 <= TOL and len(g2) == len(rh),
            f"{len(g2)} dari {len(rh)} hari dibandingkan, selisih maksimum {sel2:.6f}")
    else:
        cek(5, "Selisih rata-rata, minimum, maksimum harian", False,
            "agregasi_harian tidak memiliki kolom rata-rata, minimum, dan maksimum harian")

    if os.path.exists(BERKAS_SIDIK):
        s0 = json.load(open(BERKAS_SIDIK))
        cek(6, "Sidik data mentah sebelum dan sesudah", s0["sha256"] == s["sha256"],
            f"sidik {s0['waktu_sidik'][:16]}: {s0['jumlah_baris']:,} baris; sekarang: {s['jumlah_baris']:,} baris")
    else:
        cek(6, "Sidik data mentah sebelum dan sesudah", False, "belum ada uji/sidik_sebelum.json; jalankan mode sidik dulu")

    hari_ini = pd.Timestamp.now(tz=WIB).date()
    if "status" in ah.columns:
        lewat = ah[pd.to_datetime(ah["tanggal"]).dt.date < hari_ini]
        cek(7, "Status hari yang telah berakhir", bool((lewat["status"] == "final").all()),
            f"{int((lewat['status'] == 'final').sum())} dari {len(lewat)} hari berstatus final")
    else:
        cek(7, "Status hari yang telah berakhir", False, "agregasi_harian tidak memiliki kolom status")

    kw = next((c for c in ["waktu", "waktu_eksekusi", "created_at"] if c in lg.columns), None)
    if kw and len(lg):
        lg["t"] = pd.to_datetime(lg[kw], utc=True, format="ISO8601").dt.tz_convert(WIB)
        akhir = pd.Timestamp.now(tz=WIB).floor("h")
        jam24 = set(pd.date_range(akhir - pd.Timedelta(hours=23), akhir, freq="h"))
        ok_jam = set(lg[lg["status"].isin(["berhasil", "sukses"])]["t"].dt.floor("h"))
        ada = len(jam24 & ok_jam)
        cek(8, "Eksekusi berhasil setiap jam (24 jam terakhir)", ada == 24, f"{ada} dari 24 jam; total {len(lg)} catatan log")
    else:
        cek(8, "Eksekusi berhasil setiap jam (24 jam terakhir)", False, f"log_pipeline kosong atau tanpa kolom waktu ({len(lg)} baris)")

    # 9. penilaian kelayakan dihitung ulang dari data per detik, terpisah dari kode pipeline
    ref9 = per_detik.groupby(["device_id", "jam"]).agg(ph_min=("ph", "min"), ph_max=("ph", "max"),
                                                      tds_max=("tds_ppm", "max")).reset_index()
    tv = pd.Series(False, index=ref9.index)
    for dev, a, b_ in PERIODE_TIDAK_VALID:
        tv |= (ref9.device_id == dev) & (ref9.jam >= pd.Timestamp(a, tz=WIB)) & (ref9.jam < pd.Timestamp(b_, tz=WIB))
    memenuhi = (ref9.ph_min >= PH_MIN) & (ref9.ph_max <= PH_MAX) & (ref9.tds_max < TDS_MAKS)
    ref9["harap"] = np.where(tv, "tidak dinilai", np.where(memenuhi, "layak minum", "tidak layak minum"))
    g9 = ref9.merge(hj[["device_id", "jam_wib", "status_kelayakan"]], left_on=["device_id", "jam"],
                    right_on=["device_id", "jam_wib"])
    beda = int((g9.harap != g9.status_kelayakan).sum())
    rek = g9.status_kelayakan.value_counts().to_dict()
    cek(9, "Status kelayakan per jam sesuai aturan baku mutu", beda == 0 and len(g9) == len(hj),
        f"{len(g9)} jam dibandingkan, {beda} berbeda; rekap {rek}")

    os.makedirs(os.path.join(AKAR, "uji", "keluaran"), exist_ok=True)
    pd.DataFrame(hasil, columns=["no", "pemeriksaan", "hasil", "rincian"]).to_csv(
        os.path.join(AKAR, "uji", "keluaran", "hasil_uji_pipeline.csv"), index=False)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "periksa"))
