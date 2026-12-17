import pandas as pd
import numpy as np

NUMERIC_COLS = [
    "ph", "tds_ppm", "suhu_c", "turbidity_index",
    "adc_ph_min", "adc_ph_max", "adc_tds", "adc_turbidity"
]

LOKASI_MAP = {
    "esp32-01": "Junction",
    "esp32-02": "Lantai 7"
}

def bersihkan_data(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    df = df.drop_duplicates(subset=["id"]).drop_duplicates(subset=["device_id", "waktu"])
    df["waktu"] = pd.to_datetime(df["waktu"], utc=True, format="ISO8601", errors="coerce")
    for col in NUMERIC_COLS:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["waktu"] + NUMERIC_COLS)

    # Filter batas fisik (sesuai Tabel 5.7)
    df = df[
        (df["ph"].between(0, 14)) &
        (df["suhu_c"].between(0, 100)) &
        (df["tds_ppm"] >= 0) &
        (df["turbidity_index"] >= 0) &
        (df["adc_ph_min"].between(0, 4095)) &
        (df["adc_ph_max"].between(0, 4095)) &
        (df["adc_tds"].between(0, 4095)) &
        (df["adc_turbidity"].between(0, 4095))
    ]
    # Konversi ke WIB (UTC+7)
    df["waktu_wib"] = df["waktu"].dt.tz_convert("Asia/Jakarta")
    df["detik_wib"] = df["waktu_wib"].dt.floor("s")

    # Rata-ratakan pengukuran pada detik yang sama
    df_detik = (
        df.groupby(["device_id", "detik_wib"], as_index=False)[NUMERIC_COLS]
        .mean()
    )
    df_detik["jam"] = df_detik["detik_wib"].dt.floor("h")
    df_detik["tanggal"] = df_detik["detik_wib"].dt.date.astype(str)
    return df_detik

def ringkas_per_jam(df_detik: pd.DataFrame) -> pd.DataFrame:
    if df_detik.empty:
        return pd.DataFrame()
    agg_dict = {col: ["mean", "min", "max", "std"] for col in NUMERIC_COLS}
    agg_dict["detik_wib"] = "count"

    jam_df = df_detik.groupby(["device_id", "jam", "tanggal"]).agg(agg_dict)
    jam_df.columns = [
        f"{c}_{s}" if c != "detik_wib" else "n_pengukuran"
        for c, s in jam_df.columns
    ]
    jam_df = jam_df.reset_index()
    jam_df["lokasi"] = jam_df["device_id"].map(LOKASI_MAP).fillna(jam_df["device_id"])
    jam_df["kelengkapan"] = jam_df["n_pengukuran"] / 3600.0
    jam_df = jam_df.fillna(0.0)
    return jam_df

def klasifikasi_per_jam(jam_df: pd.DataFrame, model, feature_names: list, model_name: str) -> pd.DataFrame:
    if jam_df.empty:
        return jam_df
    X = jam_df[feature_names]
    preds = model.predict(X)
    probs = model.predict_proba(X)[:, 1] if hasattr(model, "predict_proba") else np.zeros(len(X))

    jam_df = jam_df.copy()
    jam_df["status"] = np.where(preds == 1, "anomali", "normal")
    jam_df["prob_anomali"] = probs.round(6)
    jam_df["model"] = model_name
    return jam_df

def susun_agregasi_harian(jam_df: pd.DataFrame, now_wib: pd.Timestamp) -> pd.DataFrame:
    if jam_df.empty:
        return pd.DataFrame()
    rows = []
    for (device_id, tanggal), grp in jam_df.groupby(["device_id", "tanggal"]):
        jam_tercatat = len(grp)
        grp_norm = grp[grp["status"] == "normal"]
        jam_normal = len(grp_norm)
        jam_anomali = int((grp["status"] == "anomali").sum())
        n_total = int(grp["n_pengukuran"].sum())
        n_norm = int(grp_norm["n_pengukuran"].sum())

        tgl_dt = pd.Timestamp(tanggal, tz="Asia/Jakarta")
        if tgl_dt.date() < now_wib.date():
            status_hari = "final"
            kelengkapan = jam_tercatat / 24.0
        else:
            status_hari = "sementara"
            jam_berlalu = max(1, now_wib.hour)
            kelengkapan = jam_tercatat / jam_berlalu

        row = {
            "device_id": device_id,
            "lokasi": LOKASI_MAP.get(device_id, device_id),
            "tanggal": tanggal,
            "jam_tercatat": jam_tercatat,
            "jam_normal": jam_normal,
            "jam_anomali": jam_anomali,
            "n_pengukuran": n_total,
            "n_pengukuran_normal": n_norm,
            "kelengkapan": round(float(kelengkapan), 4),
            "status": status_hari,
        }
        for p in ["ph", "tds_ppm", "suhu_c", "turbidity_index"]:
            if jam_normal > 0 and n_norm > 0:
                row[f"{p}_mean"] = round(float(np.average(grp_norm[f"{p}_mean"], weights=grp_norm["n_pengukuran"])), 4)
                row[f"{p}_min"] = round(float(grp_norm[f"{p}_min"].min()), 4)
                row[f"{p}_max"] = round(float(grp_norm[f"{p}_max"].max()), 4)
            else:
                row[f"{p}_mean"] = row[f"{p}_min"] = row[f"{p}_max"] = None
        rows.append(row)
    return pd.DataFrame(rows)
