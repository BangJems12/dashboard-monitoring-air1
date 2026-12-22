"""Fungsi Transform pada ETL: pembersihan, ringkasan per jam, validasi, penilaian kelayakan, agregasi harian."""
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

# ---------------------------------------------------------------- Transform: penilaian kelayakan
# Baku mutu air minum Permenkes RI No. 2 Tahun 2023 untuk parameter yang menjadi penentu.
# Kekeruhan dan suhu tidak menjadi penentu: sensor kekeruhan menghasilkan indeks, bukan NTU,
# dan baku mutu suhu (suhu udara +-3 C) memerlukan suhu udara yang tidak diukur.
PH_MIN, PH_MAX = 6.5, 8.5          # pH
TDS_MAKS = 300.0                   # TDS < 300 mg/L (1 ppm = 1 mg/L)

LAYAK, TIDAK_LAYAK, TIDAK_DINILAI = "layak minum", "tidak layak minum", "tidak dinilai"

# Validasi data berdasarkan catatan lapangan (Tabel 5.9): jam pada periode ini tidak mewakili kondisi air
# sehingga berstatus data tidak valid dan tidak dinilai kelayakannya. Rentang [mulai, selesai) dalam WIB.
PERIODE_TIDAK_VALID = [
    ("esp32-01", "2026-11-17 18:00", "2026-11-17 20:00", "masa stabilisasi sensor setelah pemasangan"),
    ("esp32-01", "2026-11-17 20:00", "2026-11-18 23:00", "gangguan sensor TDS (air masuk ke sensor)"),
]
BATAS_KELENGKAPAN = 0.5  # di bawah 50% detik terisi: jam ditandai kelengkapan rendah (tetap dinilai)


def validasi_jam(jam_df: pd.DataFrame) -> pd.DataFrame:
    """Menandai status data setiap jam: valid atau tidak valid (periode pada catatan lapangan)."""
    df = jam_df.copy()
    df["status_data"] = "valid"
    df["keterangan"] = ""
    for dev, mulai, selesai, alasan in PERIODE_TIDAK_VALID:
        m = ((df["device_id"] == dev) & (df["jam"] >= pd.Timestamp(mulai, tz="Asia/Jakarta"))
             & (df["jam"] < pd.Timestamp(selesai, tz="Asia/Jakarta")))
        df.loc[m, "status_data"] = "tidak valid"
        df.loc[m, "keterangan"] = alasan
    rendah = (df["status_data"] == "valid") & (df["kelengkapan"] < BATAS_KELENGKAPAN)
    df.loc[rendah, "keterangan"] = "kelengkapan data rendah"
    return df


def nilai_kelayakan(jam_df: pd.DataFrame) -> pd.DataFrame:
    """Menilai setiap jam valid terhadap baku mutu pH dan TDS.

    Layak minum bila seluruh pengukuran pada jam tersebut memenuhi 6,5 <= pH <= 8,5 dan TDS < 300 mg/L,
    yaitu pH minimum >= 6,5, pH maksimum <= 8,5, dan TDS maksimum < 300. Jam tidak valid berstatus tidak dinilai.
    """
    if jam_df.empty:
        return jam_df
    df = validasi_jam(jam_df)
    pelanggaran = pd.Series([[] for _ in range(len(df))], index=df.index)
    for i in df.index:
        p = []
        if df.at[i, "ph_min"] < PH_MIN:
            p.append("pH di bawah 6,5")
        if df.at[i, "ph_max"] > PH_MAX:
            p.append("pH di atas 8,5")
        if df.at[i, "tds_ppm_max"] >= TDS_MAKS:
            p.append("TDS 300 mg/L atau lebih")
        pelanggaran[i] = p
    valid = df["status_data"] == "valid"
    df["status_kelayakan"] = TIDAK_DINILAI
    df.loc[valid, "status_kelayakan"] = [TIDAK_LAYAK if pelanggaran[i] else LAYAK for i in df.index[valid]]
    for i in df.index[valid]:
        if pelanggaran[i]:
            df.at[i, "keterangan"] = "; ".join(pelanggaran[i] + ([df.at[i, "keterangan"]] if df.at[i, "keterangan"] else []))
    return df


# ---------------------------------------------------------------- Transform: agregasi harian
def susun_agregasi_harian(jam_df: pd.DataFrame, now_wib: pd.Timestamp) -> pd.DataFrame:
    """Agregasi harian dari jam berstatus data valid beserta rekap kelayakan per hari."""
    if jam_df.empty:
        return pd.DataFrame()
    rows = []
    for (device_id, tanggal), grp in jam_df.groupby(["device_id", "tanggal"]):
        jam_tercatat = len(grp)
        grp_valid = grp[grp["status_data"] == "valid"]
        jam_valid = len(grp_valid)
        jam_layak = int((grp["status_kelayakan"] == LAYAK).sum())
        jam_tidak_layak = int((grp["status_kelayakan"] == TIDAK_LAYAK).sum())
        n_total = int(grp["n_pengukuran"].sum())
        n_valid = int(grp_valid["n_pengukuran"].sum())

        tgl_dt = pd.Timestamp(tanggal, tz="Asia/Jakarta")
        if tgl_dt.date() < now_wib.date():
            status_hari = "final"
            kelengkapan = jam_tercatat / 24.0
        else:
            status_hari = "sementara"
            jam_berlalu = max(1, now_wib.hour)
            kelengkapan = jam_tercatat / jam_berlalu

        if jam_valid == 0:
            kelayakan_hari = TIDAK_DINILAI
        elif jam_tidak_layak > 0:
            kelayakan_hari = TIDAK_LAYAK
        else:
            kelayakan_hari = LAYAK

        row = {
            "device_id": device_id,
            "lokasi": LOKASI_MAP.get(device_id, device_id),
            "tanggal": tanggal,
            "jam_tercatat": jam_tercatat,
            "jam_valid": jam_valid,
            "jam_tidak_valid": jam_tercatat - jam_valid,
            "jam_layak": jam_layak,
            "jam_tidak_layak": jam_tidak_layak,
            "n_pengukuran": n_total,
            "n_pengukuran_valid": n_valid,
            "kelengkapan": round(float(kelengkapan), 4),
            "status_kelayakan": kelayakan_hari,
            "status": status_hari,
        }
        for p in ["ph", "tds_ppm", "suhu_c", "turbidity_index"]:
            if jam_valid > 0 and n_valid > 0:
                row[f"{p}_mean"] = round(float(np.average(grp_valid[f"{p}_mean"], weights=grp_valid["n_pengukuran"])), 4)
                row[f"{p}_min"] = round(float(grp_valid[f"{p}_min"].min()), 4)
                row[f"{p}_max"] = round(float(grp_valid[f"{p}_max"].max()), 4)
            else:
                row[f"{p}_mean"] = row[f"{p}_min"] = row[f"{p}_max"] = None
        rows.append(row)
    return pd.DataFrame(rows)
