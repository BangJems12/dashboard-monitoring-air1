"""Pipeline Monitoring Air Minum (dijalankan GitHub Actions setiap jam).
 
Setiap eksekusi hanya memproses jam yang belum diproses:
  1. membaca jam terakhir pada hasil_per_jam untuk setiap perangkat,
  2. mengambil data mentah sejak jam tersebut dari monitoring_air (per jendela 6 jam, memakai indeks device_id, waktu),
  3. membersihkan data, meringkas per jam, dan mengklasifikasikan dengan model terpilih,
  4. menyimpan hasil per jam, menyusun ulang agregasi harian tanggal yang terdampak, lalu mencatat log.
Pipeline berhenti dengan status gagal bila ada data yang tidak terbaca, sehingga tidak ada data yang terlewat.
 
Variabel lingkungan: SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY,
MAKS_JAM (jam per perangkat per eksekusi, bawaan 48), JAM_ULANG (bawaan 2).
"""
import json
import os
import sys
import time
 
import joblib
import pandas as pd
import requests
 
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from olah import LOKASI_MAP, NUMERIC_COLS, bersihkan_data, ringkas_per_jam, susun_agregasi_harian  # noqa: E402
 
AKAR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WIB = "Asia/Jakarta"
MAKS_JAM = int(os.environ.get("MAKS_JAM") or 48)
JAM_ULANG = int(os.environ.get("JAM_ULANG") or 2)
SUBJENDELA = pd.Timedelta(hours=1)  # jendela kecil agar setiap permintaan ringan di paket FREE
PERCOBAAN = 8
BATAS_LT7 = pd.Timestamp("2026-11-23 13:30", tz=WIB)  # subbab 5.1.4
 
 
class Supabase:
    def __init__(self):
        self.url = os.environ["SUPABASE_URL"].rstrip("/")
        key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or os.environ["SUPABASE_SERVICE_KEY"]
        self.hdr = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}
        self.sesi = requests.Session()  # memakai ulang koneksi agar tidak membuka koneksi baru setiap permintaan
 
    def _minta(self, metode, tabel, params=None, body=None, prefer=None):
        hdr = dict(self.hdr, **({"Prefer": prefer} if prefer else {}))
        for coba in range(PERCOBAAN):
            try:
                r = self.sesi.request(metode, f"{self.url}/rest/v1/{tabel}", headers=hdr, params=params,
                                      data=None if body is None else json.dumps(body, default=str), timeout=(10, 120))
                if r.status_code < 400:
                    return r
                pesan = f"{r.status_code} {r.text[:300]}"
                if r.status_code < 500:  # kesalahan permintaan, tidak perlu diulang
                    break
            except requests.RequestException as e:
                pesan = repr(e)
            print(f"  {metode} {tabel} gagal (percobaan {coba + 1}/{PERCOBAAN}): {pesan}")
            self.sesi.close()
            self.sesi = requests.Session()
            time.sleep(min(60, 5 * 2 ** coba))
        raise RuntimeError(f"{metode} {tabel} gagal: {pesan}")
 
    def get(self, tabel, params, batas=None):
        """Membaca seluruh baris yang cocok (atau paling banyak `batas` baris) per halaman 1.000 baris."""
        hasil = []
        while batas is None or len(hasil) < batas:
            n = 1000 if batas is None else min(1000, batas - len(hasil))
            d = self._minta("GET", tabel, dict(params, limit=n, offset=len(hasil))).json()
            hasil += d
            if len(d) < n:
                break
        return hasil
 
    def upsert(self, tabel, baris, kunci):
        for i in range(0, len(baris), 50):  # batch kecil agar penulisan ringan di paket FREE
            self._minta("POST", tabel, {"on_conflict": kunci}, baris[i:i + 50],
                        "resolution=merge-duplicates,return=minimal")
 
    def insert(self, tabel, baris):
        self._minta("POST", tabel, None, baris, "return=minimal")
 
    def kolom(self):
        """Daftar kolom setiap tabel dari skema OpenAPI PostgREST (None bila tidak tersedia)."""
        try:
            r = requests.get(f"{self.url}/rest/v1/", headers=dict(self.hdr, Accept="application/openapi+json"), timeout=60)
            r.raise_for_status()
            return {t: set(d.get("properties", {})) for t, d in r.json().get("definitions", {}).items()}
        except Exception as e:
            print("Skema tabel tidak terbaca, semua kolom dikirim:", e)
            return None
 
 
def iso_utc(t):
    return t.tz_convert("UTC").isoformat()
 
 
def saring(baris, tabel, kolom):
    if not kolom or tabel not in kolom:
        return baris
    return [{k: v for k, v in r.items() if k in kolom[tabel]} for r in baris]
 
 
def bersih_json(df):
    return json.loads(df.to_json(orient="records", date_format="iso"))
 
 
def jendela(db, dev, batas):
    """Jam awal dan akhir (WIB) yang perlu diproses untuk satu perangkat, atau None bila tidak ada data baru."""
    akhir = db.get("hasil_per_jam", {"select": "jam", "device_id": f"eq.{dev}", "order": "jam.desc"}, batas=1)
    dari = pd.Timestamp(akhir[0]["jam"]).tz_convert(WIB) + pd.Timedelta(hours=1) if akhir else pd.Timestamp("2000-01-01", tz=WIB)
    berikut = db.get("monitoring_air", {"select": "waktu", "device_id": f"eq.{dev}", "order": "waktu.asc",
                                        "waktu": f"gte.{iso_utc(dari)}"}, batas=1)
    if not berikut:
        return None
    jam_berikut = pd.to_datetime(berikut[0]["waktu"], utc=True, format="ISO8601").tz_convert(WIB).floor("h")
    mulai = jam_berikut
    if akhir and jam_berikut <= dari:  # tidak ada jeda: proses ulang jam terakhir untuk data yang terlambat masuk
        mulai = dari - pd.Timedelta(hours=JAM_ULANG)
    selesai = min(batas, mulai + pd.Timedelta(hours=MAKS_JAM))
    return (mulai, selesai) if mulai < selesai else None
 
 
def ambil_mentah(db, dev, mulai, selesai):
    kol = "id,device_id,waktu," + ",".join(NUMERIC_COLS)
    hasil, t = [], mulai
    while t < selesai:
        u = min(selesai, t + SUBJENDELA)
        hasil += db.get("monitoring_air", {"select": kol, "device_id": f"eq.{dev}",
                                           "and": f"(waktu.gte.{iso_utc(t)},waktu.lt.{iso_utc(u)})",
                                           "order": "waktu.asc,id.asc"})
        t = u
        if t.hour % 6 == 0 or t >= selesai:
            print(f"  {dev}: data sampai {t:%d %b %H.%M} WIB terbaca, {len(hasil):,} baris", flush=True)
    return pd.DataFrame(hasil)
 
 
def proses(db, model, info, sekarang=None):
    sekarang = sekarang or pd.Timestamp.now(tz=WIB)
    batas = sekarang.floor("h")  # jam yang sedang berjalan belum diproses
    fitur = info.get("features")
    nama_model = info.get("model_name", "RandomForest")
    kolom = db.kolom()
    c = {"jam_diproses": 0, "baris_mentah": 0, "hari_diperbarui": 0, "detail": {}}
    terdampak, batas_dev = {}, {}
    for dev in LOKASI_MAP:
        j = jendela(db, dev, batas)
        if j is None:
            continue
        mulai, selesai = j
        batas_dev[dev] = selesai - pd.Timedelta(hours=1)
        mentah = ambil_mentah(db, dev, mulai, selesai)
        print(f"{dev}: {mulai:%Y-%m-%d %H.%M} s.d. {selesai:%Y-%m-%d %H.%M} WIB, {len(mentah):,} baris mentah")
        if mentah.empty:
            continue
        detik = bersihkan_data(mentah)
        detik = detik[~((detik["device_id"] == "esp32-02") & (detik["detik_wib"] < BATAS_LT7))]
        jam = ringkas_per_jam(detik)
        if jam.empty:
            continue
        pred = model.predict(jam[fitur])
        jam["prediksi_anomali"] = pred.astype(int)
        jam["status"] = ["anomali" if p == 1 else "normal" for p in pred]
        jam["prob_anomali"] = model.predict_proba(jam[fitur])[:, 1] if hasattr(model, "predict_proba") else None
        jam["model"] = nama_model
        jam["diproses_pada"] = pd.Timestamp.now(tz="UTC").isoformat()
        rec = jam.copy()
        rec["jam"] = rec["jam"].map(iso_utc)
        db.upsert("hasil_per_jam", saring(bersih_json(rec), "hasil_per_jam", kolom), "device_id,jam")
        c["jam_diproses"] += len(jam)
        c["baris_mentah"] += len(mentah)
        c["detail"][dev] = {"dari": str(mulai), "sampai": str(selesai), "baris": len(mentah), "jam": len(jam),
                            "anomali": int(pred.sum())}
        terdampak.setdefault(dev, set()).update(jam["tanggal"])
    for r in db.get("agregasi_harian", {"select": "device_id,tanggal", "status": "eq.sementara"}):
        terdampak.setdefault(r["device_id"], set()).add(str(r["tanggal"]))
    for dev, tgl in terdampak.items():
        hj = pd.DataFrame(db.get("hasil_per_jam", {"select": "*", "device_id": f"eq.{dev}",
                                                   "tanggal": f"in.({','.join(sorted(tgl))})"}))
        if hj.empty:
            continue
        for k in hj.columns:
            if k.endswith(("_mean", "_min", "_max")) or k == "n_pengukuran":
                hj[k] = pd.to_numeric(hj[k], errors="coerce")
        hj["tanggal"] = hj["tanggal"].astype(str)
        sampai = batas_dev.get(dev, batas - pd.Timedelta(hours=1))
        ag = susun_agregasi_harian(hj, sampai + pd.Timedelta(hours=1))
        ag["total_jam"], ag["jumlah_normal"], ag["jumlah_anomali"] = ag["jam_tercatat"], ag["jam_normal"], ag["jam_anomali"]
        ag["diperbarui_pada"] = pd.Timestamp.now(tz="UTC").isoformat()
        db.upsert("agregasi_harian", saring(bersih_json(ag), "agregasi_harian", kolom), "device_id,tanggal")
        c["hari_diperbarui"] += len(ag)
    return c
 
 
def main():
    model = joblib.load(os.path.join(AKAR, "models", "model.joblib"))
    info = json.load(open(os.path.join(AKAR, "models", "model_info.json"), encoding="utf-8"))
    db = Supabase()
    t0, status, pesan = time.time(), "gagal", ""
    c = {"jam_diproses": 0, "baris_mentah": 0, "hari_diperbarui": 0}
    try:
        c = proses(db, model, info)
        status, pesan = "berhasil", json.dumps(c["detail"])
    except Exception as e:
        pesan = repr(e)
        raise
    finally:
        log = {"status": status, "jam_diproses": c["jam_diproses"], "baris_mentah": c["baris_mentah"],
               "hari_diperbarui": c["hari_diperbarui"], "durasi_detik": round(time.time() - t0, 1),
               "pesan": pesan[:4000], "run_id": os.environ.get("GITHUB_RUN_ID")}
        print(json.dumps(log, indent=1))
        db.insert("log_pipeline", [log])
 
 
if __name__ == "__main__":
    main()
 
