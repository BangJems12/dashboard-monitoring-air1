import os
import json
import time
from datetime import datetime, timezone
import joblib
import requests
import pandas as pd

from olah import bersihkan_data, ringkas_per_jam, NUMERIC_COLS

FITUR_33 = [
    f"{col}_{stat}"
    for col in NUMERIC_COLS
    for stat in ("mean", "min", "max", "std")
] + ["kelengkapan"]


def get_env():
    url = os.environ["SUPABASE_URL"].rstrip("/")
    key = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    headers = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    return url, headers


def fetch_all(table: str, params_awal: dict = None) -> list:
    """Ambil seluruh data dari Supabase menggunakan keyset pagination (anti-timeout offset)."""
    url, headers = get_env()

    rows = []
    last_id = 0
    limit = 500
    batch_gagal = 0
    base_params = dict(params_awal) if params_awal else {}

    while True:
        params = dict(base_params)
        params["order"] = "id.asc"
        params["limit"] = limit
        params["id"] = f"gt.{last_id}"

        batch = None
        for percobaan in range(1, 4):
            try:
                r = requests.get(
                    f"{url}/rest/v1/{table}",
                    headers=headers,
                    params=params,
                    timeout=60,
                )
                if r.status_code >= 400:
                    print(f"Detail error Supabase ({r.status_code}): {r.text}")
                r.raise_for_status()
                batch = r.json()
                break
            except requests.RequestException as e:
                print(f"Gagal mengambil {table} id > {last_id} (percobaan {percobaan}/3): {e}")
                time.sleep(3 * percobaan)

        if batch is None:
            batch_gagal += 1
            print(f"PERINGATAN: Melewati batch id > {last_id} sampai {last_id + limit}")
            last_id += limit
            if batch_gagal >= 5:
                print("Terlalu banyak batch gagal berturut-turut, berhenti mengambil data.")
                break
            continue

        batch_gagal = 0
        if not batch:
            break

        rows.extend(batch)
        last_id = batch[-1]["id"]
        print(f"Terkumpul {len(rows)} baris dari {table} (id terakhir: {last_id})")

        if len(batch) < limit:
            break

    return rows


def upsert_batch(table: str, records: list, on_conflict: str = None, batch_size: int = 200):
    """Kirim data ke Supabase dalam potongan kecil."""
    if not records:
        return
    url, headers = get_env()
    req_headers = dict(headers)
    req_headers["Prefer"] = "resolution=merge-duplicates"

    params = {}
    if on_conflict:
        params["on_conflict"] = on_conflict

    for i in range(0, len(records), batch_size):
        chunk = records[i : i + batch_size]
        r = requests.post(
            f"{url}/rest/v1/{table}",
            headers=req_headers,
            params=params,
            json=chunk,
            timeout=60,
        )
        if r.status_code >= 400:
            print(f"Detail error upsert {table} ({r.status_code}): {r.text}")
        r.raise_for_status()


def catat_log(status: str, pesan: str, jumlah_mentah: int = 0, jumlah_jam: int = 0):
    """Catat status eksekusi ke tabel log_pipeline."""
    url, headers = get_env()
    payload = {
        "waktu_eksekusi": datetime.now(timezone.utc).isoformat(),
        "status": status,
        "jumlah_data_mentah": int(jumlah_mentah),
        "jumlah_hasil_jam": int(jumlah_jam),
        "pesan": pesan,
    }
    try:
        requests.post(f"{url}/rest/v1/log_pipeline", headers=headers, json=payload, timeout=30)
    except Exception as e:
        print(f"Gagal mencatat log_pipeline: {e}")


def main():
    print("Memulai Pipeline Monitoring Air Minum...")
    raw = fetch_all("monitoring_air", {"order": "id.asc"})
    print(f"Total baris mentah diterima: {len(raw)}")

    if not raw:
        catat_log("gagal", "Tidak ada data di tabel monitoring_air", 0, 0)
        return

    df_raw = pd.DataFrame(raw)
    df_detik = bersihkan_data(df_raw)

    # Hapus data Lantai 7 yang tumpang tindih sebelum 23 Nov 2026 13:30 WIB
    batas_lt7 = pd.Timestamp("2026-11-23 13:30:00", tz="Asia/Jakarta")
    tumpang_tindih = (df_detik["device_id"] == "esp32-02") & (df_detik["detik_wib"] < batas_lt7)
    df_detik = df_detik[~tumpang_tindih]

    jam_df = ringkas_per_jam(df_detik)
    print(f"Total baris hasil per jam: {len(jam_df)}")

    # Muat model Random Forest yang sudah dilatih
    model = joblib.load("models/model.joblib")
    with open("models/model_info.json", "r", encoding="utf-8") as f:
        info = json.load(f)
    fitur = info.get("features", FITUR_33)

    # Prediksi anomali & isi kolom status (huruf kecil sesuai constraint)
    jam_df["prediksi_anomali"] = model.predict(jam_df[fitur]).astype(int)
    jam_df["status"] = jam_df["prediksi_anomali"].map({1: "anomali", 0: "normal"})

    # Konversi kolom waktu ke string ISO agar aman untuk JSON Supabase
    hasil_df = jam_df.copy()
    if "jam" in hasil_df.columns:
        hasil_df["jam"] = hasil_df["jam"].astype(str)
    if "tanggal" in hasil_df.columns:
        hasil_df["tanggal"] = hasil_df["tanggal"].astype(str)

    records_jam = json.loads(hasil_df.to_json(orient="records"))
    upsert_batch("hasil_per_jam", records_jam, on_conflict="device_id,jam")
    print(f"Berhasil menyimpan {len(records_jam)} baris ke hasil_per_jam.")

    # Agregasi harian
    agregasi = (
        jam_df.groupby(["device_id", "tanggal"], as_index=False)
        .agg(
            total_jam=("prediksi_anomali", "count"),
            jumlah_anomali=("prediksi_anomali", "sum"),
        )
    )
    agregasi["tanggal"] = agregasi["tanggal"].astype(str)
    agregasi["total_jam"] = agregasi["total_jam"].astype(int)
    agregasi["jumlah_anomali"] = agregasi["jumlah_anomali"].astype(int)
    agregasi["jumlah_normal"] = agregasi["total_jam"] - agregasi["jumlah_anomali"]

    records_harian = json.loads(agregasi.to_json(orient="records"))
    upsert_batch("agregasi_harian", records_harian, on_conflict="device_id,tanggal")
    print(f"Berhasil menyimpan {len(records_harian)} baris ke agregasi_harian.")

    catat_log(
        "sukses",
        f"Pipeline selesai dengan model {info.get('model_name', 'RandomForest')}",
        jumlah_mentah=len(raw),
        jumlah_jam=len(records_jam),
    )
    print("Pipeline selesai tanpa error!")


if __name__ == "__main__":
    main()
