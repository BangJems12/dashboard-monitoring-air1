import os, json, time
from datetime import datetime, timezone
import joblib
import requests
import pandas as pd
from olah import bersihkan_data, ringkas_per_jam, klasifikasi_per_jam, susun_agregasi_harian

SUPABASE_URL = os.environ["SUPABASE_URL"].rstrip("/")
SERVICE_KEY = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
RUN_ID = os.environ.get("GITHUB_RUN_ID", "manual")

HEADERS = {
    "apikey": SERVICE_KEY,
    "Authorization": f"Bearer {SERVICE_KEY}",
    "Content-Type": "application/json",
    "Prefer": "resolution=merge-duplicates"
}

def fetch_all(table: str, params: dict) -> list:
    rows, offset, limit = [], 0, 1000
    while True:
        p = {**params, "limit": limit, "offset": offset}
        r = requests.get(f"{SUPABASE_URL}/rest/v1/{table}", headers=HEADERS, params=p, timeout=60)
        r.raise_for_status()
        batch = r.json()
        rows.extend(batch)
        if len(batch) < limit:
            break
        offset += limit
    return rows

def upsert_rows(table: str, rows: list, on_conflict: str):
    if not rows:
        return
    for i in range(0, len(rows), 200):
        chunk = rows[i:i+200]
        r = requests.post(
            f"{SUPABASE_URL}/rest/v1/{table}?on_conflict={on_conflict}",
            headers=HEADERS,
            json=chunk,
            timeout=60
        )
        r.raise_for_status()

def catat_log(status, jam_diproses, baris_mentah, hari_diperbarui, durasi, pesan):
    payload = {
        "status": status,
        "jam_diproses": jam_diproses,
        "baris_mentah": baris_mentah,
        "hari_diperbarui": hari_diperbarui,
        "durasi_detik": round(durasi, 2),
        "pesan": pesan,
        "run_id": RUN_ID
    }
    requests.post(f"{SUPABASE_URL}/rest/v1/log_pipeline", headers=HEADERS, json=payload, timeout=30)

def main():
    t0 = time.time()
    now_wib = pd.Timestamp.now(tz="Asia/Jakarta").floor("h")
    try:
        model = joblib.load("models/model.joblib")
        with open("models/model_info.json", "r") as f:
            info = json.load(f)
        features = info["features"]
        model_name = info.get("model_name", "RandomForest")

        raw = fetch_all("monitoring_air", {"order": "id.asc"})
        df_raw = pd.DataFrame(raw)
        df_detik = bersihkan_data(df_raw)

        # Hanya proses jam yang sudah selesai (< now_wib)
        df_detik = df_detik[df_detik["jam"] < now_wib]
        jam_df = ringkas_per_jam(df_detik)
        jam_df = klasifikasi_per_jam(jam_df, model, features, model_name)

        now_iso = datetime.now(timezone.utc).isoformat()
        jam_df["jam"] = jam_df["jam"].dt.strftime("%Y-%m-%dT%H:%M:%S%z")
        jam_df["diproses_pada"] = now_iso
        upsert_rows("hasil_per_jam", jam_df.to_dict(orient="records"), "device_id,jam")

        harian_df = susun_agregasi_harian(jam_df, now_wib)
        harian_df["diperbarui_pada"] = now_iso
        upsert_rows("agregasi_harian", harian_df.to_dict(orient="records"), "device_id,tanggal")

        catat_log("berhasil", len(jam_df), len(df_raw), len(harian_df), time.time() - t0, "Pipeline selesai")
        print(f"Sukses: {len(jam_df)} jam, {len(harian_df)} hari")
    except Exception as e:
        catat_log("gagal", 0, 0, 0, time.time() - t0, str(e))
        raise

if __name__ == "__main__":
    main()
