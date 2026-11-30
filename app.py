"""Dashboard read-only kualitas air:
1. Real-Time: ESP32 -> Supabase -> Streamlit
2. Big Data Analytics: Hadoop HDFS -> Apache Spark (MLlib K-Means) -> Streamlit
"""

import os
import pandas as pd
import requests
import streamlit as st

st.set_page_config(
    page_title="Dashboard Monitoring Kualitas Air",
    page_icon="💧",
    layout="wide",
)

st.title("💧 Dashboard Monitoring Kualitas Air")
st.caption(
    "Smart Green Campus FILKOM | ESP32 → Supabase PostgreSQL → Hadoop HDFS & Apache Spark → Streamlit"
)

# Lokasi folder hasil analisis Apache Spark (prioritas folder data_spark/ di repo)
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CANDIDATE_SPARK_DIRS = [
    os.path.join(BASE_DIR, "data_spark"),
    "/mnt/hadoop_storage/skripsi_air/analytics_export",
    "/tmp/data_spark",
]
SPARK_DATA_DIR = next(
    (d for d in CANDIDATE_SPARK_DIRS if os.path.exists(os.path.join(d, "ringkasan_kpi.csv"))),
    os.path.join(BASE_DIR, "data_spark"),
)

DEVICE_ID = "esp32-01"
KOLOM_NUMERIK = [
    "suhu_c",
    "ph",
    "tds_ppm",
    "adc_turbidity",
    "turbidity_voltage_gpio",
    "turbidity_voltage_ao",
    "turbidity_index",
]


# Gunakan Session agar koneksi ke Supabase lebih cepat saat refresh 1 detik
@st.cache_resource
def get_http_session(supabase_key: str) -> requests.Session:
    session = requests.Session()
    session.headers.update({
        "apikey": supabase_key,
        "Accept": "application/json",
    })
    return session


@st.cache_data
def load_spark_analytics(data_dir: str):
    """Membaca 7 file CSV hasil pemrosesan Apache Spark MLlib K-Means."""
    kpi = pd.read_csv(os.path.join(data_dir, "ringkasan_kpi.csv")).iloc[0]
    df_eval_1m = pd.read_csv(os.path.join(data_dir, "evaluasi_kmeans_1m.csv"))
    df_eval_5m = pd.read_csv(os.path.join(data_dir, "evaluasi_kmeans_5m.csv"))
    df_centroid = pd.read_csv(os.path.join(data_dir, "centroid_kmeans_k4.csv"))
    df_titik = pd.read_csv(os.path.join(data_dir, "distribusi_titik_cluster.csv"))
    df_tren = pd.read_csv(
        os.path.join(data_dir, "tren_per_jam.csv"),
        parse_dates=["waktu_jam"],
    )
    df_hasil = pd.read_csv(
        os.path.join(data_dir, "hasil_clustering_1m.csv"),
        parse_dates=["waktu_awal", "waktu_akhir"],
    )
    return kpi, df_eval_1m, df_eval_5m, df_centroid, df_titik, df_tren, df_hasil


st.sidebar.header("Pengaturan Dashboard")
banyak_data = st.sidebar.selectbox(
    "Jumlah data terbaru", [50, 100, 300, 500, 1000], index=1
)
sembunyikan_adc_invalid = st.sidebar.checkbox(
    "Sembunyikan ADC turbidity tidak valid dari tabel/CSV", value=True
)
otomatis = st.sidebar.checkbox(
    "Aktifkan penyegaran otomatis", value=True
)
interval_refresh = st.sidebar.selectbox(
    "Interval penyegaran (detik)",
    [1, 2, 3, 5],
    index=0,  # Default 1 detik mengikuti direct upload ESP32
    disabled=not otomatis,
)
st.sidebar.button("🔄 Muat ulang data sekarang")
st.sidebar.caption(
    "Default: setiap 1 detik (selaras dengan interval pengiriman ESP32). "
    "Naikkan ke 2–3 detik jika koneksi internet melambat."
)


def ambil_data(supabase_url: str, supabase_key: str, limit: int) -> pd.DataFrame:
    """Baca data sensor melalui REST API dengan izin SELECT/RLS."""
    session = get_http_session(supabase_key)
    endpoint = f"{supabase_url}/rest/v1/monitoring_air"
    params = {
        "select": (
            "id,device_id,waktu,suhu_c,ph,tds_ppm,ph_warning,"
            "adc_turbidity,turbidity_voltage_gpio,turbidity_voltage_ao,"
            "turbidity_index,turbidity_status"
        ),
        "device_id": f"eq.{DEVICE_ID}",
        "order": "waktu.desc",
        "limit": str(limit),
    }

    response = session.get(endpoint, params=params, timeout=10)
    response.raise_for_status()
    rows = response.json()
    if not isinstance(rows, list):
        raise ValueError("Respons Supabase bukan array JSON.")
    if not rows:
        return pd.DataFrame()

    df = pd.DataFrame(rows)
    df["waktu_wib"] = (
        pd.to_datetime(df["waktu"], errors="coerce", utc=True)
        .dt.tz_convert("Asia/Jakarta")
        .dt.tz_localize(None)
    )
    for kolom in KOLOM_NUMERIK:
        if kolom in df.columns:
            df[kolom] = pd.to_numeric(df[kolom], errors="coerce")
        else:
            df[kolom] = pd.NA

    df["ph_warning"] = df["ph_warning"].fillna(False).astype(bool)

    # Validasi ADC mengikuti batas firmware ESP32 (6 s/d 4089)
    df["turbidity_adc_valid"] = df["adc_turbidity"].between(6, 4089)
    index_valid = df["turbidity_index"].between(0, 100)
    df["turbidity_index_grafik"] = df["turbidity_index"].where(
        df["turbidity_adc_valid"] & index_valid
    )

    if df["waktu_wib"].isna().all():
        raise ValueError("Kolom waktu pada respons Supabase tidak berisi timestamp valid.")

    df = df.dropna(subset=["waktu_wib"]).sort_values("waktu_wib")
    return df


def angka_terbaru(value, unit="", digit=2) -> str:
    if value is None or pd.isna(value):
        return "—"
    return f"{value:.{digit}f}{unit}"


def kategori_turbidity(adc, indeks, status_db=None) -> str:
    """Menampilkan status langsung dari ESP32 jika ada, atau menghitung cadangannya."""
    if pd.isna(adc):
        return "Belum ada data / Tidak valid"
    if adc <= 5:
        return "ADC mendekati 0 (tidak valid)"
    if adc >= 4090:
        return "ADC jenuh (tidak valid)"
    if pd.isna(indeks) or not (0 <= indeks <= 100):
        return "Indeks tidak valid"

    # Prioritaskan status resmi yang dikirim oleh firmware ESP32 ("BERSIH" / "KERUH")
    if isinstance(status_db, str) and status_db.strip() != "":
        return f"{status_db.strip().upper()} (indeks relatif)"

    # Cadangan perhitungan sesuai BATAS_TURBIDITY_KERUH = 21.0 di ESP32
    if indeks > 21.0:
        return "KERUH (indeks relatif)"
    return "BERSIH (indeks relatif)"


def grafik(df: pd.DataFrame, kolom: str, judul: str, satuan: str) -> None:
    st.markdown(f"**{judul}**")
    data_grafik = df[["waktu_wib", kolom]].dropna()
    if data_grafik.empty:
        st.info(f"Belum ada data {judul.lower()} yang valid untuk grafik.")
    else:
        st.line_chart(
            data_grafik,
            x="waktu_wib",
            y=kolom,
            x_label="Waktu (WIB)",
            y_label=satuan,
            height=250,
        )


def tampilkan_dashboard() -> None:
    # Gunakan publishable key; jangan masukkan service_role atau sb_secret_ ke dashboard.
    try:
        supabase_url = str(st.secrets["SUPABASE_URL"]).strip().rstrip("/")
        supabase_key = str(st.secrets["SUPABASE_KEY"]).strip()
    except (KeyError, FileNotFoundError):
        st.error(
            "Secrets belum dikonfigurasi. Isi SUPABASE_URL dan SUPABASE_KEY "
            "melalui .streamlit/secrets.toml atau Streamlit Community Cloud."
        )
        return

    if not supabase_url.startswith("https://") or not supabase_key.startswith(
        "sb_publishable_"
    ):
        st.error("Gunakan URL proyek Supabase (https://) dan publishable key (sb_publishable_).")
        return

    try:
        df = ambil_data(supabase_url, supabase_key, banyak_data)
    except requests.HTTPError as exc:
        kode = exc.response.status_code if exc.response is not None else "?"
        st.error(f"Gagal mengambil data Supabase (HTTP {kode}).")
        if exc.response is not None:
            try:
                pesan_server = exc.response.json()
                if isinstance(pesan_server, dict):
                    st.code(str(pesan_server.get("message", pesan_server)), language="text")
            except ValueError:
                st.caption("Respons kesalahan server bukan JSON.")
        if kode == 400:
            st.info(
                "Pastikan tabel public.monitoring_air memiliki kolom: "
                "adc_turbidity, turbidity_voltage_gpio, turbidity_voltage_ao, "
                "turbidity_index, dan turbidity_status."
            )
        elif kode in (401, 403):
            st.info("Periksa publishable key dan kebijakan SELECT/RLS tabel monitoring_air.")
        return
    except (requests.RequestException, ValueError) as exc:
        st.error(f"Tidak dapat membaca data Supabase: {exc}")
        return
    except (KeyError, TypeError) as exc:
        st.error(f"Struktur data dari Supabase tidak sesuai: {exc}")
        return

    if df.empty:
        st.warning(f"Supabase REST API mengembalikan 0 baris untuk {DEVICE_ID}.")
        st.info(
            "Periksa apakah role anon mempunyai hak SELECT dan kebijakan RLS SELECT "
            "pada tabel monitoring_air."
        )
        return

    terbaru = df.iloc[-1]
    waktu_terakhir = terbaru["waktu_wib"].strftime("%d %b %Y, %H:%M:%S WIB")
    st.caption(
        f"Pengukuran terbaru: {waktu_terakhir} · Perangkat: "
        f"{terbaru['device_id']} · {len(df)} data ditampilkan"
    )

    kolom_ph, kolom_tds, kolom_suhu, kolom_turbidity = st.columns(4)
    with kolom_ph:
        st.metric("pH terbaru", angka_terbaru(terbaru["ph"]))
        st.caption("Status: ⚠️ Peringatan ADC" if bool(terbaru["ph_warning"]) else "Status: Normal")

    with kolom_tds:
        st.metric("TDS terbaru", angka_terbaru(terbaru["tds_ppm"], " ppm"))
        st.caption("Kalibrasi: Bawaan pabrik")

    with kolom_suhu:
        st.metric("Suhu terbaru", angka_terbaru(terbaru["suhu_c"], " °C"))
        st.caption("Sensor: DS18B20")

    with kolom_turbidity:
        st.metric(
            "Turbidity (indeks)",
            angka_terbaru(terbaru["turbidity_index_grafik"], " %", 1),
        )
        status_terbaru = kategori_turbidity(
            terbaru["adc_turbidity"],
            terbaru["turbidity_index"],
            terbaru.get("turbidity_status"),
        )
        st.caption(
            f"ADC: {angka_terbaru(terbaru['adc_turbidity'], digit=0)} · {status_terbaru.split(' ')[0]}"
        )

    if bool(terbaru["ph_warning"]):
        st.warning("pH terbaru memiliki peringatan rentang ADC; periksa kestabilan dan kalibrasinya.")

    if pd.isna(terbaru["adc_turbidity"]):
        st.warning(
            "Pembacaan turbidity terbaru bernilai NULL (tidak valid/fluktuatif pada ESP32). "
            "Pastikan probe tercelup stabil tanpa gelembung udara."
        )
    elif not bool(terbaru["turbidity_adc_valid"]):
        st.warning("ADC turbidity terbaru di luar rentang valid (6–4089) dan dikecualikan dari grafik.")

    jumlah_adc_invalid = int(
        (df["adc_turbidity"].isna() | ~df["turbidity_adc_valid"]).sum()
    )
    if jumlah_adc_invalid:
        st.caption(
            f"{jumlah_adc_invalid} sampel turbidity tidak valid/NULL "
            "dikecualikan dari grafik indeks; data sensor lain tetap ditampilkan."
        )

    st.subheader("Grafik historis")
    st.caption("Seluruh waktu grafik ditampilkan dalam WIB (Asia/Jakarta).")
    kiri_atas, kanan_atas = st.columns(2)
    with kiri_atas:
        grafik(df, "ph", "pH", "pH")
    with kanan_atas:
        grafik(df, "tds_ppm", "TDS", "ppm")

    kiri_bawah, kanan_bawah = st.columns(2)
    with kiri_bawah:
        grafik(df, "suhu_c", "Suhu air", "°C")
    with kanan_bawah:
        grafik(df, "turbidity_index_grafik", "Turbidity", "Indeks relatif (%)")

    st.subheader("Riwayat pengukuran")
    riwayat = df.copy()
    if sembunyikan_adc_invalid:
        riwayat = riwayat[
            riwayat["adc_turbidity"].notna() & riwayat["turbidity_adc_valid"]
        ]

    riwayat["status_turbidity_tampil"] = riwayat.apply(
        lambda baris: kategori_turbidity(
            baris["adc_turbidity"],
            baris["turbidity_index"],
            baris.get("turbidity_status"),
        ),
        axis=1,
    )
    riwayat = riwayat[
        [
            "waktu_wib",
            "device_id",
            "ph",
            "tds_ppm",
            "suhu_c",
            "adc_turbidity",
            "turbidity_voltage_ao",
            "turbidity_index",
            "status_turbidity_tampil",
            "ph_warning",
        ]
    ].copy()
    riwayat.columns = [
        "Waktu (WIB)",
        "Perangkat",
        "pH",
        "TDS (ppm)",
        "Suhu (°C)",
        "ADC Turbidity",
        "Tegangan AO (V)",
        "Indeks Turbidity (%)",
        "Status Turbidity",
        "Peringatan pH",
    ]
    riwayat = riwayat.sort_values("Waktu (WIB)", ascending=False)
    st.dataframe(riwayat, hide_index=True, use_container_width=True)
    st.download_button(
        "⬇️ Unduh riwayat CSV",
        data=riwayat.to_csv(index=False).encode("utf-8-sig"),
        file_name="riwayat_monitoring_air_4_sensor.csv",
        mime="text/csv",
    )

    st.caption(
        "Indeks turbidity adalah skala relatif hasil kalibrasi sensor (BERSIH ≤ 21%, KERUH > 21%), bukan NTU. "
        "Dashboard tidak membuktikan kelayakan air minum."
    )


def tampilkan_analisis_spark() -> None:
    """Menampilkan hasil pemrosesan Big Data Hadoop HDFS & Apache Spark K-Means."""
    if not os.path.exists(os.path.join(SPARK_DATA_DIR, "ringkasan_kpi.csv")):
        st.warning(
            "Folder `data_spark/` belum ditemukan pada repositori GitHub. "
            "Unggah ketujuh file CSV hasil analisis Apache Spark ke folder `data_spark/` terlebih dahulu."
        )
        return

    kpi, df_eval_1m, df_eval_5m, df_centroid, df_titik, df_tren, df_hasil = load_spark_analytics(
        SPARK_DATA_DIR
    )

    st.caption(
        "Pipeline Big Data: Hadoop HDFS (`/user/DataAir`) → Apache Spark MLlib (K-Means Clustering) → Streamlit"
    )

    # 1. Kartu KPI Utama
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Dataset Mentah (1 Detik)", f"{int(kpi['total_rekaman_mentah']):,} baris")
    c2.metric("Agregasi (1 Menit)", f"{int(kpi['total_rekaman_1menit']):,} baris", "-98.21% reduksi")
    c3.metric("Titik Monitoring Aktif", f"{int(kpi['jumlah_titik_aktif'])} Titik")
    c4.metric(
        "Cluster Optimal (K)",
        f"K = {int(kpi['k_optimal'])}",
        f"Silhouette: {kpi['silhouette_k4']:.4f}",
    )
    c5.metric("Memenuhi Baku Mutu", f"{kpi['persen_memenuhi_baku_mutu']:.2f}%")

    st.divider()

    # 2. Evaluasi Penentuan Jumlah Cluster Optimal (K = 2..6)
    st.subheader("1. Evaluasi K-Means Clustering (Elbow Method & Silhouette Score)")
    pilih_interval = st.radio(
        "Pilih skenario interval agregasi evaluasi:",
        [
            "Interval 1 Menit (Dataset Utama - 18.040 baris)",
            "Interval 5 Menit (Pembanding - 3.660 baris)",
        ],
        horizontal=True,
    )
    df_eval_aktif = df_eval_1m if "1 Menit" in pilih_interval else df_eval_5m

    col_elbow, col_sil = st.columns(2)
    with col_elbow:
        st.markdown("**Kurva Elbow Method (WSSSE)**")
        st.line_chart(
            df_eval_aktif,
            x="k",
            y="wssse",
            x_label="Jumlah Cluster (K)",
            y_label="WSSSE",
            height=260,
        )
    with col_sil:
        st.markdown("**Kurva Silhouette Score**")
        st.line_chart(
            df_eval_aktif,
            x="k",
            y="silhouette_score",
            x_label="Jumlah Cluster (K)",
            y_label="Silhouette Score",
            height=260,
        )

    st.dataframe(df_eval_aktif, hide_index=True, use_container_width=True)

    st.divider()

    # 3. Profil Centroid K = 4
    st.subheader("2. Profil Centroid & Interpretasi Kualitas Air (K = 4)")
    df_centroid_tampil = df_centroid[
        [
            "cluster",
            "label_cluster",
            "kategori_kondisi",
            "jumlah_data",
            "persentase",
            "avg_suhu_c",
            "avg_ph",
            "avg_tds_ppm",
            "avg_turbidity",
        ]
    ].copy()
    df_centroid_tampil.columns = [
        "Cluster",
        "Label Karakteristik",
        "Kategori",
        "Jumlah Sampel",
        "Proporsi (%)",
        "Rata-rata Suhu (°C)",
        "Rata-rata pH",
        "Rata-rata TDS (ppm)",
        "Rata-rata Turbidity (%)",
    ]
    st.dataframe(df_centroid_tampil, hide_index=True, use_container_width=True)

    col_scat1, col_scat2 = st.columns(2)
    with col_scat1:
        st.markdown("**Sebaran Cluster: TDS (ppm) vs pH**")
        st.scatter_chart(
            df_hasil,
            x="tds_ppm",
            y="ph",
            color="label_cluster",
            x_label="TDS (ppm)",
            y_label="pH",
            height=300,
        )
    with col_scat2:
        st.markdown("**Sebaran Cluster: Suhu (°C) vs Turbidity (%)**")
        st.scatter_chart(
            df_hasil,
            x="suhu_c",
            y="turbidity_index",
            color="label_cluster",
            x_label="Suhu (°C)",
            y_label="Indeks Turbidity (%)",
            height=300,
        )

    st.divider()

    # 4. Distribusi Cluster Berdasarkan Titik Monitoring
    st.subheader("3. Distribusi Cluster Berdasarkan Titik Monitoring")
    col_t1, col_t2 = st.columns([1.2, 1])
    with col_t1:
        pivot_titik = df_titik.pivot_table(
            index="titik_monitoring",
            columns="label_cluster",
            values="jumlah_data",
            fill_value=0,
        )
        st.bar_chart(pivot_titik, height=300)
    with col_t2:
        df_titik_tampil = df_titik[
            [
                "titik_monitoring",
                "device_id",
                "label_cluster",
                "jumlah_data",
                "avg_suhu_c",
                "avg_ph",
                "avg_tds_ppm",
                "avg_turbidity",
            ]
        ].copy()
        df_titik_tampil.columns = [
            "Titik Monitoring",
            "Perangkat",
            "Cluster",
            "Jumlah Sampel",
            "Suhu (°C)",
            "pH",
            "TDS (ppm)",
            "Turbidity (%)",
        ]
        st.dataframe(df_titik_tampil, hide_index=True, use_container_width=True)

    st.divider()

    # 5. Tren Historis Per Jam & Eksplorasi Hasil Clustering
    st.subheader("4. Tren Kualitas Air Per Jam & Eksplorasi Data Clustering")
    daftar_titik = ["Semua Titik"] + sorted(df_hasil["titik_monitoring"].unique().tolist())
    daftar_kondisi = ["Semua Kategori"] + sorted(df_hasil["kategori_kondisi"].unique().tolist())

    f1, f2 = st.columns(2)
    pilih_titik = f1.selectbox("Filter Titik Monitoring:", daftar_titik)
    pilih_kondisi = f2.selectbox("Filter Kategori Kondisi:", daftar_kondisi)

    df_tren_filt = df_tren.copy()
    df_hasil_filt = df_hasil.copy()

    if pilih_titik != "Semua Titik":
        df_tren_filt = df_tren_filt[df_tren_filt["titik_monitoring"] == pilih_titik]
        df_hasil_filt = df_hasil_filt[df_hasil_filt["titik_monitoring"] == pilih_titik]

    if pilih_kondisi != "Semua Kategori":
        df_hasil_filt = df_hasil_filt[df_hasil_filt["kategori_kondisi"] == pilih_kondisi]

    t_col1, t_col2 = st.columns(2)
    with t_col1:
        st.markdown("**Tren Rata-rata TDS Per Jam (ppm)**")
        st.line_chart(
            df_tren_filt,
            x="waktu_jam",
            y="tds_ppm",
            color="titik_monitoring",
            x_label="Waktu (Jam)",
            y_label="TDS (ppm)",
            height=240,
        )
    with t_col2:
        st.markdown("**Tren Rata-rata pH Per Jam**")
        st.line_chart(
            df_tren_filt,
            x="waktu_jam",
            y="ph",
            color="titik_monitoring",
            x_label="Waktu (Jam)",
            y_label="pH",
            height=240,
        )

    st.markdown(
        f"**Tabel Hasil Clustering (Menampilkan {len(df_hasil_filt):,} rekaman agregasi 1 menit)**"
    )
    kolom_tampil = [
        "id_pengukuran",
        "titik_monitoring",
        "waktu_awal",
        "suhu_c",
        "ph",
        "tds_ppm",
        "turbidity_index",
        "label_cluster",
        "kategori_kondisi",
        "status_baku_mutu",
    ]
    st.dataframe(
        df_hasil_filt[kolom_tampil].head(500),
        hide_index=True,
        use_container_width=True,
    )
    st.download_button(
        "⬇️ Unduh Hasil Analisis Clustering Spark (CSV)",
        data=df_hasil_filt[kolom_tampil].to_csv(index=False).encode("utf-8-sig"),
        file_name="hasil_kmeans_clustering_spark.csv",
        mime="text/csv",
    )


# ==============================================================================
# NAVIGASI UTAMA 2 TAB
# ==============================================================================
tab_realtime, tab_analytics = st.tabs(
    [
        "📡 Monitoring Real-Time (Supabase)",
        "📊 Analisis Historis & K-Means Clustering (Hadoop & Spark)",
    ]
)

with tab_realtime:
    if otomatis:
        if hasattr(st, "fragment"):
            st.fragment(run_every=f"{interval_refresh}s")(tampilkan_dashboard)()
        else:
            st.warning("Versi Streamlit belum mendukung st.fragment; memakai mode manual.")
            tampilkan_dashboard()
    else:
        tampilkan_dashboard()

with tab_analytics:
    tampilkan_analisis_spark()
