"""
Dashboard Monitoring Kualitas Air Minum - Smart Green Campus FILKOM UB
Satu dashboard, dua sumber data:
  - Supabase (REST) : monitoring real-time
  - Hasil HDFS/PySpark (CSV hasil export_for_dashboard.sh) : harian, mingguan, klasifikasi
Jalankan:  streamlit run dashboard_app.py
Rahasia di .streamlit/secrets.toml:
  SUPABASE_URL = "https://xxxx.supabase.co"
  SUPABASE_KEY = "sb_publishable_..."   # jangan pakai service_role / sb_secret_
  SUPABASE_TABLE = "monitoring_air"      # opsional (default monitoring_air)
"""
import os
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="Monitoring Kualitas Air - FILKOM UB", layout="wide")
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
# Folder hasil export HDFS/PySpark: data_spark/ di samping app.py (atau root repo), atau DATA_DIR di secrets
_cands = [os.path.join(BASE_DIR, "data_spark"), BASE_DIR, os.path.expanduser("~/dashboard/data")]
if "DATA_DIR" in st.secrets:
    _cands.insert(0, str(st.secrets["DATA_DIR"]))
DATA_DIR = next((d for d in _cands if os.path.exists(os.path.join(d, "daily_aggregation.csv"))), _cands[0])
LOK_DEV = {"Junction": "esp32-01", "Lantai 7": "esp32-02"}
PARAM = {"ph": ("pH", "ph"), "tds": ("TDS (ppm)", "tds_ppm"), "suhu": ("Suhu (°C)", "suhu_c"),
         "turb": ("Turbidity index", "turbidity_index")}

def load(name):
    p = os.path.join(DATA_DIR, name)
    return pd.read_csv(p) if os.path.exists(p) else None

@st.cache_data(ttl=60)
def fetch_realtime(device_id, limit):
    url, key = str(st.secrets["SUPABASE_URL"]).strip().rstrip("/"), str(st.secrets["SUPABASE_KEY"]).strip()
    tbl = st.secrets.get("SUPABASE_TABLE", "monitoring_air")
    r = requests.get(f"{url}/rest/v1/{tbl}",
                     params={"select": "waktu,device_id,ph,tds_ppm,suhu_c,turbidity_index",
                             "device_id": f"eq.{device_id}", "order": "waktu.desc", "limit": limit},
                     headers={"apikey": key, "Authorization": f"Bearer {key}"}, timeout=15)
    r.raise_for_status()
    df = pd.DataFrame(r.json())
    if df.empty:
        return df
    for _c in ("ph", "tds_ppm", "suhu_c", "turbidity_index"):
        df[_c] = pd.to_numeric(df[_c], errors="coerce") if _c in df.columns else float("nan")
    df["waktu"] = pd.to_datetime(df["waktu"], utc=True).dt.tz_convert("Asia/Jakarta").dt.tz_localize(None)
    return df.sort_values("waktu")

daily, weekly = load("daily_aggregation.csv"), load("weekly_aggregation.csv")
pred, wk_eval = load("daily_prediction.csv"), load("weekly_evaluation.csv")
metrics, cm, clean = load("model_metrics.csv"), load("confusion_matrix.csv"), load("cleaning_report.csv")

st.title("Dashboard Monitoring Kualitas Air Minum")
st.caption("Smart Green Campus FILKOM Universitas Brawijaya. Hasil klasifikasi mengikuti label dataset eksperimental "
           "(bukan uji laboratorium resmi) dan tidak menyatakan air aman diminum. "
           "Junction dan Lantai 7 diamati pada periode berbeda sehingga perbandingan bukan pengamatan simultan.")

with st.sidebar:
    st.header("Filter")
    lokasi = st.multiselect("Lokasi", list(LOK_DEV), default=list(LOK_DEV))
    if daily is not None:
        dts = pd.to_datetime(daily["tanggal_wib"])
        rng = st.date_input("Rentang tanggal", (dts.min().date(), dts.max().date()))
        d0, d1 = (rng if isinstance(rng, tuple) and len(rng) == 2 else (dts.min().date(), dts.max().date()))
    st.caption(f"Sumber historis: {DATA_DIR}")

tabs = st.tabs(["Real-time", "Harian", "Klasifikasi harian", "Mingguan", "Perbandingan", "Model & pipeline"])

with tabs[0]:
    st.subheader("Monitoring real-time (Supabase)")
    n = st.slider("Jumlah pembacaan terakhir", 100, 5000, 600, step=100)
    if not all(k in st.secrets for k in ("SUPABASE_URL", "SUPABASE_KEY")):
        st.info("Isi SUPABASE_URL dan SUPABASE_KEY (publishable key) pada Secrets.")
    else:
        for lok in lokasi:
            try:
                df = fetch_realtime(LOK_DEV[lok], n)
            except Exception as e:
                st.error(f"{lok}: gagal membaca Supabase ({e.__class__.__name__}).")
                continue
            st.markdown(f"**{lok}** ({LOK_DEV[lok]})")
            if df.empty:
                st.warning("Belum ada data.")
                continue
            last = df.iloc[-1]
            st.caption(f"Pembacaan terakhir: {last['waktu']:%d %b %Y %H:%M:%S} WIB")
            cols = st.columns(4)
            for c, (k, (lab, col)) in zip(cols, PARAM.items()):
                v = last[col]
                c.metric(lab, "—" if pd.isna(v) else f"{v:.2f}")
                if pd.isna(v):
                    c.caption("Nilai kosong (NULL) pada pembacaan terakhir")
            st.line_chart(df.set_index("waktu")[[v[1] for v in PARAM.values()]].rename(columns={v[1]: v[0] for v in PARAM.values()}))

with tabs[1]:
    st.subheader("Ringkasan rata-rata harian (hasil PySpark)")
    if daily is None:
        st.info("Belum ada daily_aggregation.csv. Jalankan export_for_dashboard.sh.")
    else:
        m = daily[daily["lokasi"].isin(lokasi) & (pd.to_datetime(daily["tanggal_wib"]).dt.date.between(d0, d1))]
        show = m[["tanggal_wib", "lokasi", "n_valid", "kelengkapan_pct", "status_data", "avg_ph", "avg_tds", "avg_suhu", "avg_turbidity"]]
        st.dataframe(show, use_container_width=True, hide_index=True)
        p = st.selectbox("Parameter", list(PARAM), format_func=lambda k: PARAM[k][0])
        piv = m.pivot(index="tanggal_wib", columns="lokasi", values=f"avg_{ {'ph':'ph','tds':'tds','suhu':'suhu','turb':'turbidity'}[p] }")
        st.line_chart(piv)
        st.caption("Hari dengan status tidak_memadai (kelengkapan di bawah 80%) tetap ditampilkan tetapi tidak dihitung pada evaluasi mingguan.")

with tabs[2]:
    st.subheader("Hasil klasifikasi harian")
    if pred is None:
        st.info("Belum ada daily_prediction.csv. Jalankan classify_pyspark.py lalu export_for_dashboard.sh.")
    else:
        m = pred[pred["lokasi"].isin(lokasi) & (pd.to_datetime(pred["tanggal_wib"]).dt.date.between(d0, d1))]
        st.dataframe(m[["tanggal_wib", "lokasi", "model", "hasil_klasifikasi", "status_data", "kelengkapan_pct", "ekstrapolasi"]],
                     use_container_width=True, hide_index=True)
        if m["ekstrapolasi"].fillna(False).astype(bool).any():
            st.warning("Sebagian prediksi berada di luar rentang data latih (ekstrapolasi); interpretasikan dengan hati-hati.")
        st.bar_chart(m[m["hasil_klasifikasi"] != "tidak_dinilai"].groupby(["lokasi", "hasil_klasifikasi"]).size().unstack(fill_value=0))

with tabs[3]:
    st.subheader("Rata-rata mingguan dan rekap klasifikasi")
    if weekly is not None:
        st.dataframe(weekly[weekly["lokasi"].isin(lokasi)], use_container_width=True, hide_index=True)
    if wk_eval is not None:
        e = wk_eval[wk_eval["lokasi"].isin(lokasi)]
        for _, r in e.iterrows():
            c = st.columns(4)
            c[0].markdown(f"**{r['lokasi']}**  \n{r['tanggal_awal']} s/d {r['tanggal_akhir']}")
            c[1].metric("Hari memenuhi", int(r["hari_memenuhi"]))
            c[2].metric("Hari tidak memenuhi", int(r["hari_tidak_memenuhi"]))
            c[3].metric("Hari tidak memadai", int(r["hari_tidak_memadai"]))
            st.info(f"Hasil mingguan: **{r['hasil_mingguan'].replace('_', ' ')}** ({r['keterangan_cakupan']}).")
    else:
        st.info("Belum ada weekly_evaluation.csv.")

with tabs[4]:
    st.subheader("Perbandingan Junction vs Lantai 7")
    st.caption("Periode pengamatan berbeda; bukan pengamatan simultan.")
    if weekly is not None:
        w = weekly.set_index("lokasi")[["avg_ph", "avg_tds", "avg_suhu", "avg_turbidity", "n_hari_valid", "n_hari_tidak_memadai"]]
        st.dataframe(w.T, use_container_width=True)
    if daily is not None:
        st.line_chart(daily.pivot(index="tanggal_wib", columns="lokasi", values="kelengkapan_pct").rename_axis(None, axis=1))
        st.caption("Kelengkapan data harian (%). Ambang hari valid: 80%.")

with tabs[5]:
    st.subheader("Kinerja model dan rekonsiliasi pipeline")
    if metrics is not None:
        st.dataframe(metrics, use_container_width=True, hide_index=True)
    if cm is not None:
        for mname, g in cm.groupby("model"):
            st.markdown(f"Confusion matrix: **{mname}**")
            st.dataframe(g.pivot(index="kelas_asli", columns="kelas_prediksi", values="jumlah"), use_container_width=True)
    if clean is not None:
        st.markdown("Jumlah baris tiap tahap pembersihan")
        st.dataframe(clean, use_container_width=True, hide_index=True)
    if metrics is None and clean is None:
        st.info("Belum ada data model/pipeline.")
