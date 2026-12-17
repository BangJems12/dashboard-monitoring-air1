import os
import json
import time
import joblib
import requests
import numpy as np
import pandas as pd
import sklearn
from sklearn.tree import DecisionTreeClassifier
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import (
    accuracy_score,
    precision_score,
    recall_score,
    f1_score,
    confusion_matrix,
)

from olah import bersihkan_data, ringkas_per_jam, NUMERIC_COLS

# 33 fitur masukan sesuai Tabel 5.8 & Subbab 6.1.1 (32 statistik + kelengkapan)
FITUR_33 = [
    f"{col}_{stat}"
    for col in NUMERIC_COLS
    for stat in ("mean", "min", "max", "std")
] + ["kelengkapan"]


def ambil_data_mentah() -> pd.DataFrame:
    """Ambil seluruh data mentah dari Supabase (monitoring_air) dengan keyset pagination."""
    url = os.environ["SUPABASE_URL"].rstrip("/")
    key = os.environ["SUPABASE_SERVICE_ROLE_KEY"]
    headers = {
        "apikey": key,
        "Authorization": f"Bearer {key}",
    }

    rows = []
    last_id = 0
    limit = 500
    batch_gagal = 0
    print("Mengambil data dari Supabase (monitoring_air)...")

    while True:
        params = {
            "order": "id.asc",
            "limit": limit,
            "id": f"gt.{last_id}",
        }

        batch = None
        for percobaan in range(1, 4):
            try:
                r = requests.get(
                    f"{url}/rest/v1/monitoring_air",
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
                print(f"Gagal mengambil batch id > {last_id} (percobaan {percobaan}/3): {e}")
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
        print(f"Terkumpul {len(rows)} baris (id terakhir: {last_id})")

        if len(batch) < limit:
            break

    print(f"Total baris mentah diterima: {len(rows)}")
    return pd.DataFrame(rows)


def beri_label_anomali(jam_df: pd.DataFrame) -> pd.DataFrame:
    """
    Pelabelan otomatis sesuai catatan lapangan (Tabel 5.9 Bab 5):
    - Masa stabilisasi: Junction 17 Nov 2026 18:00 - 19:59 WIB
    - Gangguan sensor TDS: Junction 17 Nov 2026 20:00 - 18 Nov 2026 22:59 WIB
    """
    df = jam_df.copy()
    mulai_anomali = pd.Timestamp("2026-11-17 18:00:00", tz="Asia/Jakarta")
    akhir_anomali = pd.Timestamp("2026-11-18 22:59:59", tz="Asia/Jakarta")

    is_junction = df["device_id"] == "esp32-01"
    in_periode = (df["jam"] >= mulai_anomali) & (df["jam"] <= akhir_anomali)

    df["label"] = np.where(is_junction & in_periode, 1, 0)
    return df


def buat_model(nama: str):
    if nama == "DecisionTree":
        return DecisionTreeClassifier(
            class_weight="balanced",
            criterion="gini",
            max_depth=None,
            random_state=42,
        )
    return RandomForestClassifier(
        n_estimators=100,
        class_weight="balanced",
        criterion="gini",
        max_depth=None,
        random_state=42,
    )


def evaluasi_lodo(df: pd.DataFrame, nama_model: str) -> dict:
    """Validasi silang per hari (leave-one-day-out) per kombinasi device_id + tanggal."""
    grup = df["device_id"] + "_" + df["tanggal"].astype(str)
    y_true_all, y_pred_all = [], []

    for g in grup.unique():
        mask_uji = grup == g
        X_train, y_train = df.loc[~mask_uji, FITUR_33], df.loc[~mask_uji, "label"]
        X_test, y_test = df.loc[mask_uji, FITUR_33], df.loc[mask_uji, "label"]

        clf = buat_model(nama_model)
        clf.fit(X_train, y_train)
        pred = clf.predict(X_test)

        y_true_all.extend(y_test.tolist())
        y_pred_all.extend(pred.tolist())

    tn, fp, fn, tp = confusion_matrix(y_true_all, y_pred_all, labels=[0, 1]).ravel()
    return {
        "model": nama_model,
        "tp": int(tp),
        "fn": int(fn),
        "fp": int(fp),
        "tn": int(tn),
        "accuracy": round(float(accuracy_score(y_true_all, y_pred_all)), 4),
        "precision_anomali": round(float(precision_score(y_true_all, y_pred_all, zero_division=0)), 4),
        "recall_anomali": round(float(recall_score(y_true_all, y_pred_all, zero_division=0)), 4),
        "f1_anomali": round(float(f1_score(y_true_all, y_pred_all, zero_division=0)), 4),
    }


def main():
    df_raw = ambil_data_mentah()
    df_detik = bersihkan_data(df_raw)

    # Hapus data Lantai 7 yang tumpang tindih sebelum 23 Nov 2026 13:30 WIB (Subbab 5.1.4)
    batas_lt7 = pd.Timestamp("2026-11-23 13:30:00", tz="Asia/Jakarta")
    tumpang_tindih = (df_detik["device_id"] == "esp32-02") & (df_detik["detik_wib"] < batas_lt7)
    df_detik = df_detik[~tumpang_tindih]

    jam_df = ringkas_per_jam(df_detik)
    jam_df = beri_label_anomali(jam_df)

    total_jam = len(jam_df)
    total_anomali = int(jam_df["label"].sum())
    print(f"Dataset siap: {total_jam} jam ({total_jam - total_anomali} normal, {total_anomali} anomali)")

    # Evaluasi kedua kandidat model (Decision Tree & Random Forest)
    hasil_dt = evaluasi_lodo(jam_df, "DecisionTree")
    hasil_rf = evaluasi_lodo(jam_df, "RandomForest")

    print("\n--- Hasil Validasi Silang per Hari ---")
    print("Decision Tree :", hasil_dt)
    print("Random Forest :", hasil_rf)

    # Pilih model terbaik berdasarkan recall & F1 kelas anomali
    kandidat = [hasil_dt, hasil_rf]
    terbaik = max(kandidat, key=lambda x: (x["f1_anomali"], x["recall_anomali"]))
    nama_terpilih = terbaik["model"]
    print(f"\nModel terpilih: {nama_terpilih}")

    # Latih ulang model terpilih menggunakan seluruh data
    model_final = buat_model(nama_terpilih)
    model_final.fit(jam_df[FITUR_33], jam_df["label"])

    # Simpan ke folder models/
    os.makedirs("models", exist_ok=True)
    joblib.dump(model_final, "models/model.joblib")

    info = {
        "model_name": nama_terpilih,
        "sklearn_version": sklearn.__version__,
        "n_train": int(total_jam),
        "n_normal": int(total_jam - total_anomali),
        "n_anomali": int(total_anomali),
        "features": FITUR_33,
        "evaluasi_lodo": {
            "DecisionTree": hasil_dt,
            "RandomForest": hasil_rf,
        },
    }
    with open("models/model_info.json", "w", encoding="utf-8") as f:
        json.dump(info, f, indent=2)

    print("Berhasil membuat: models/model.joblib dan models/model_info.json")


if __name__ == "__main__":
    main()
