"""Dashboard Monitoring Kualitas Air Minum - Smart Green Campus FILKOM UB.
 
Membaca tiga tabel Supabase dengan kunci anon/publishable (hak baca saja):
  monitoring_air  -> nilai terkini (F-11, F-16)
  hasil_per_jam   -> riwayat, klasifikasi per jam, detail perubahan (F-12, F-13, F-15)
  agregasi_harian -> agregasi harian dan perbandingan lokasi (F-14)
  log_pipeline    -> catatan eksekusi pipeline (NF-04)
Halaman Ringkasan (F-16) merangkum seluruh halaman di atas dalam satu layar.
Rahasia (.streamlit/secrets.toml atau Secrets di Streamlit Community Cloud):
  SUPABASE_URL = "https://xxxx.supabase.co"
  SUPABASE_KEY = "kunci anon / publishable"   # jangan memakai service role
  WAKTU_ZONA   = "UTC"                         # atau "WIB", sama dengan pipeline
"""
import os
from datetime import timedelta
 
import altair as alt
import pandas as pd
import requests
import streamlit as st
 
st.set_page_config(page_title="Monitoring Kualitas Air Minum FILKOM UB", layout="wide")
 
WIB = "Asia/Jakarta"
LOKASI = {"Junction": "esp32-01", "Lantai 7": "esp32-02"}
PARAM = {"ph": "pH", "tds_ppm": "TDS (ppm)", "suhu_c": "Suhu (°C)", "turbidity_index": "Indeks kekeruhan"}
SUMBER_LOKAL = os.environ.get("DASHBOARD_SUMBER_LOKAL")  # folder CSV untuk uji tanpa Supabase
 
 
def rahasia(k, bawaan=None):
    try:
        return st.secrets.get(k, bawaan)
    except Exception:
        return os.environ.get(k, bawaan)
 
 
ZONA = str(rahasia("WAKTU_ZONA", "UTC")).upper()
 
 
@st.cache_data(ttl=60, show_spinner=False)
def ambil(tabel, params):
    """Membaca tabel Supabase melalui REST dengan pembagian halaman."""
    params = dict(params)
    if SUMBER_LOKAL:
        return _ambil_lokal(tabel, params)
    url, key = str(rahasia("SUPABASE_URL", "")).rstrip("/"), str(rahasia("SUPABASE_KEY", ""))
    hdr = {"apikey": key, "Authorization": f"Bearer {key}"}
    batas = int(params.pop("limit", 100000))
    hasil, offset = [], 0
    while len(hasil) < batas:
        n = min(1000, batas - len(hasil))
        r = requests.get(f"{url}/rest/v1/{tabel}", params=dict(params, limit=n, offset=offset), headers=hdr, timeout=30)
        r.raise_for_status()
        data = r.json()
        hasil += data
        if len(data) < n:
            break
        offset += n
    return pd.DataFrame(hasil)
 
 
def _ambil_lokal(tabel, params):
    df = pd.read_csv(os.path.join(SUMBER_LOKAL, f"{tabel}.csv"))
    for k, v in params.items():
        if k in df.columns and str(v).startswith("eq."):
            df = df[df[k].astype(str) == v[3:]]
    if "order" in params:
        kol, arah = params["order"].split(".")[:2]
        df = df.sort_values(kol, ascending=(arah == "asc"))
    if "limit" in params:
        df = df.head(int(params["limit"]))
    return df
 
 
def waktu_mentah_ke_wib(s):
    t = pd.to_datetime(s, utc=True, format="ISO8601")
    return t.dt.tz_localize(None).dt.tz_localize(WIB) if ZONA == "WIB" else t.dt.tz_convert(WIB)
 
 
def ke_wib(s):
    return pd.to_datetime(s, utc=True, format="ISO8601").dt.tz_convert(WIB)
 
 
@st.cache_data(ttl=300, show_spinner=False)
def per_jam(dev, d0, d1):
    df = ambil("hasil_per_jam", {"select": "*", "device_id": f"eq.{dev}",
                                 "and": f"(tanggal.gte.{d0},tanggal.lte.{d1})", "order": "jam.asc"})
    if not df.empty:
        df["jam"] = ke_wib(df["jam"])
        df = df[(df["jam"].dt.date >= d0) & (df["jam"].dt.date <= d1)]
    return df
 
 
@st.cache_data(ttl=300, show_spinner=False)
def harian(dev, d0, d1):
    df = ambil("agregasi_harian", {"select": "*", "device_id": f"eq.{dev}",
                                   "and": f"(tanggal.gte.{d0},tanggal.lte.{d1})", "order": "tanggal.asc"})
    if not df.empty:
        df["tanggal"] = pd.to_datetime(df["tanggal"]).dt.date
        df = df[(df["tanggal"] >= d0) & (df["tanggal"] <= d1)]
    return df
 
 
def gabung(fungsi, lokasi, d0, d1):
    bag = []
    for lok in lokasi:
        df = fungsi(LOKASI[lok], d0, d1)
        if not df.empty:
            bag.append(df.assign(lokasi=lok))
    return pd.concat(bag, ignore_index=True) if bag else pd.DataFrame()
 
 
# ------------------------------------------------------------------ header & filter
st.title("Dashboard Monitoring Kualitas Air Minum")
st.caption("Smart Green Campus FILKOM Universitas Brawijaya. Nilai berasal dari sensor IoT dan bukan hasil uji "
           "laboratorium, sehingga tidak menyatakan air layak atau tidak layak diminum. Status anomali menandai jam "
           "dengan pembacaan sensor yang tidak wajar. Junction dan Lantai 7 diamati pada periode yang berbeda.")
 
rentang = {}
for lok, dev in LOKASI.items():
    try:
        a = ambil("agregasi_harian", {"select": "tanggal", "device_id": f"eq.{dev}", "order": "tanggal.asc", "limit": 1})
        b = ambil("agregasi_harian", {"select": "tanggal", "device_id": f"eq.{dev}", "order": "tanggal.desc", "limit": 1})
        if not a.empty:
            rentang[lok] = (pd.to_datetime(a["tanggal"].iloc[0]).date(), pd.to_datetime(b["tanggal"].iloc[0]).date())
    except Exception as e:
        st.error(f"Gagal membaca Supabase: {e.__class__.__name__}. Periksa SUPABASE_URL dan SUPABASE_KEY.")
        st.stop()
 
with st.sidebar:
    st.header("Filter")
    lokasi = st.multiselect("Lokasi", list(LOKASI), default=list(LOKASI))
    if rentang:
        tmin = min(v[0] for v in rentang.values())
        tmax = max(v[1] for v in rentang.values())
    else:
        tmin = tmax = pd.Timestamp.now(tz=WIB).date()
    pilih = st.date_input("Rentang tanggal (WIB)", (tmin, tmax), min_value=tmin, max_value=tmax)
    d0, d1 = pilih if isinstance(pilih, (tuple, list)) and len(pilih) == 2 else (tmin, tmax)
    param = st.selectbox("Parameter", list(PARAM), format_func=PARAM.get)
    for lok, (a, b) in rentang.items():
        st.caption(f"{lok}: data {a:%d %b %Y} – {b:%d %b %Y}")
 
if not lokasi:
    st.info("Pilih minimal satu lokasi.")
    st.stop()
 
def terkini(dev):
    return ambil("monitoring_air", {"select": "waktu,ph,tds_ppm,suhu_c,turbidity_index", "device_id": f"eq.{dev}",
                                    "order": "waktu.desc", "limit": 1})


def jam_terakhir(dev):
    return ambil("hasil_per_jam", {"select": "jam,status", "device_id": f"eq.{dev}", "order": "jam.desc", "limit": 1})


hj = gabung(per_jam, lokasi, d0, d1)
hr = gabung(harian, lokasi, d0, d1)
log = ambil("log_pipeline", {"select": "*", "order": "waktu.desc", "limit": 48})

tab = st.tabs(["Ringkasan", "Terkini", "Riwayat", "Klasifikasi per jam", "Harian & perbandingan", "Detail perubahan",
               "Pipeline"])

# ------------------------------------------------------------------ F-16 ringkasan
with tab[0]:
    st.subheader("Ringkasan kondisi air minum")
    # (1) status perangkat dan pipeline
    sekarang = pd.Timestamp.now(tz=WIB)
    status_bar, akhir = [], {}
    for lok in lokasi:
        dev = LOKASI[lok]
        df = terkini(dev)
        if df.empty:
            status_bar.append(f"○ {lok}: belum ada data")
            continue
        t = waktu_mentah_ke_wib(df["waktu"]).iloc[0]
        akhir[lok] = (t, df.iloc[0])
        aktif = sekarang - t <= timedelta(minutes=10)
        jt = jam_terakhir(dev)
        sj = f", jam terakhir **{jt['status'].iloc[0]}**" if not jt.empty else ""
        status_bar.append(f"{'●' if aktif else '○'} {lok}: {'aktif' if aktif else 'tidak mengirim data lebih dari 10 menit'}{sj}")
    if not log.empty:
        status_bar.append(f"⟳ Pipeline terakhir: {ke_wib(log['waktu']).iloc[0]:%d %b %Y %H.%M} WIB, {log['status'].iloc[0]}")
    st.info("  \n".join(status_bar))

    # (2) nilai terkini keempat parameter per lokasi
    for lok in lokasi:
        if lok not in akhir:
            continue
        t, baris = akhir[lok]
        st.markdown(f"**{lok}** ({LOKASI[lok]}), pembacaan terakhir {t:%d %b %Y %H.%M} WIB")
        ref = None
        if not hr.empty:
            sebelum = hr[(hr["lokasi"] == lok) & (hr["tanggal"] < t.date())]
            if not sebelum.empty:
                ref = sebelum.iloc[-1]
        g24 = hj[hj["lokasi"] == lok].tail(24) if not hj.empty else pd.DataFrame()
        kol = st.columns(4)
        for c, (k, lab) in zip(kol, PARAM.items()):
            v = float(baris[k])
            d = None
            if ref is not None and pd.notna(ref[f"{k}_mean"]):
                d = f"{v - float(ref[f'{k}_mean']):+.2f}"
            c.metric(lab, f"{v:.2f}", d, delta_color="off")
            if not g24.empty:
                c.altair_chart(alt.Chart(g24).mark_line(strokeWidth=1.5).encode(
                    x=alt.X("jam:T", axis=None), y=alt.Y(f"{k}_mean:Q", axis=None, scale=alt.Scale(zero=False)),
                    tooltip=[alt.Tooltip("jam:T", format="%d %b %H.%M"), alt.Tooltip(f"{k}_mean:Q", format=".2f")]
                ).properties(height=50))
    st.caption("Selisih = nilai terkini dikurangi rata-rata harian hari sebelumnya. Grafik kecil = rata-rata per jam "
               "pada 24 jam terakhir dalam rentang terpilih. Rincian pada tab Terkini.")

    if hj.empty:
        st.info("Tidak ada data hasil pengolahan pada rentang ini.")
    else:
        # (3) tren per jam keempat parameter
        st.markdown("**Tren per jam keempat parameter**")
        anom = hj[hj["status"] == "anomali"]
        g2 = st.columns(2)
        for i, (k, lab) in enumerate(PARAM.items()):
            garis = alt.Chart(hj).mark_line(strokeWidth=1.5).encode(
                x=alt.X("jam:T", title=None), y=alt.Y(f"{k}_mean:Q", title=lab, scale=alt.Scale(zero=False)),
                color=alt.Color("lokasi:N", title="Lokasi"))
            titik = alt.Chart(anom).mark_circle(size=30, color="#E45756").encode(
                x="jam:T", y=f"{k}_mean:Q",
                tooltip=[alt.Tooltip("jam:T", format="%d %b %H.%M"), "lokasi:N", alt.Tooltip(f"{k}_mean:Q", format=".2f")])
            g2[i % 2].altair_chart((garis + titik).properties(height=200, title=lab))
        st.caption("Garis = rata-rata per jam; titik merah = jam berstatus anomali. Rincian pada tab Riwayat dan "
                   "Klasifikasi per jam.")

        # (4) ringkasan klasifikasi dan (5) ringkasan harian
        ka, kb = st.columns(2)
        with ka:
            st.markdown("**Ringkasan klasifikasi**")
            n, nn, na = len(hj), int((hj["status"] == "normal").sum()), int((hj["status"] == "anomali").sum())
            m = st.columns(3)
            m[0].metric("Jam diproses", n)
            m[1].metric("Normal", nn)
            m[2].metric("Anomali", na, f"{na / n * 100:.1f}% jam diproses" if n else None, delta_color="off")
            if anom.empty:
                st.caption("Tidak ada jam anomali pada rentang terpilih.")
            else:
                ak = anom.sort_values("jam").iloc[-1]
                st.caption(f"Hari terakhir dengan anomali: {ak['jam']:%d %b %Y} ({ak['lokasi']}). "
                           "Rincian pada tab Klasifikasi per jam.")
        with kb:
            st.markdown("**Ringkasan harian (7 hari terakhir)**")
            if hr.empty:
                st.caption("Belum ada agregasi harian pada rentang ini.")
            else:
                r7 = hr.sort_values("tanggal").groupby("lokasi").tail(7).sort_values(["tanggal", "lokasi"], ascending=[False, True])
                r7 = r7[["tanggal", "lokasi", "status", "ph_mean", "tds_ppm_mean", "suhu_c_mean", "turbidity_index_mean"]]
                st.dataframe(r7.rename(columns={"ph_mean": "pH", "tds_ppm_mean": "TDS", "suhu_c_mean": "suhu",
                                                "turbidity_index_mean": "kekeruhan"}).round(2), hide_index=True)
                st.caption("Rata-rata dihitung dari jam berstatus normal. Rincian pada tab Harian & perbandingan.")

        # (6) sorotan perubahan hari terakhir
        st.markdown("**Sorotan perubahan hari terakhir**")
        sorot = []
        for lok, g in hj.groupby("lokasi"):
            tgl = g["jam"].dt.date.max()
            h = g[g["jam"].dt.date == tgl]
            rh = hr[(hr["lokasi"] == lok) & (hr["tanggal"] == tgl)] if not hr.empty else pd.DataFrame()
            for k, lab in PARAM.items():
                i0, i1 = h[f"{k}_min"].idxmin(), h[f"{k}_max"].idxmax()
                rata = None if rh.empty or pd.isna(rh[f"{k}_mean"].iloc[0]) else round(float(rh[f"{k}_mean"].iloc[0]), 2)
                sorot.append({"tanggal": tgl, "lokasi": lok, "parameter": lab,
                              "terendah (jam)": f"{h.loc[i0, f'{k}_min']:.2f} ({h.loc[i0, 'jam']:%H.%M})",
                              "tertinggi (jam)": f"{h.loc[i1, f'{k}_max']:.2f} ({h.loc[i1, 'jam']:%H.%M})",
                              "rata-rata harian": rata})
        st.dataframe(pd.DataFrame(sorot), hide_index=True)
        st.caption("Nilai terendah dan tertinggi pada tanggal terakhir dalam rentang terpilih. Rincian pada tab Detail perubahan.")
 
# ------------------------------------------------------------------ F-11 nilai terkini
with tab[1]:
    st.subheader("Nilai pengukuran terkini")
    for lok in lokasi:
        dev = LOKASI[lok]
        df = terkini(dev)
        st.markdown(f"**{lok}** ({dev})")
        if df.empty:
            st.warning("Belum ada data.")
            continue
        t = waktu_mentah_ke_wib(df["waktu"]).iloc[0]
        umur = pd.Timestamp.now(tz=WIB) - t
        kol = st.columns(4)
        for c, (k, lab) in zip(kol, PARAM.items()):
            c.metric(lab, f"{float(df[k].iloc[0]):.2f}")
        jam = jam_terakhir(dev)
        status = f"; status jam terakhir yang diproses: **{jam['status'].iloc[0]}** ({ke_wib(jam['jam']).iloc[0]:%d %b %H.%M} WIB)" if not jam.empty else ""
        catatan = " Perangkat tidak mengirim data lebih dari 10 menit." if umur > timedelta(minutes=10) else ""
        st.caption(f"Pembacaan terakhir {t:%d %b %Y %H.%M.%S} WIB{status}.{catatan}")
 
# ------------------------------------------------------------------ F-12 riwayat & grafik
with tab[2]:
    st.subheader(f"Riwayat {PARAM[param]} per jam")
    if hj.empty:
        st.info("Tidak ada data pada rentang ini.")
    else:
        dasar = alt.Chart(hj).encode(x=alt.X("jam:T", title="Jam (WIB)"), color=alt.Color("lokasi:N", title="Lokasi"))
        pita = dasar.mark_area(opacity=0.2).encode(y=alt.Y(f"{param}_min:Q", title=PARAM[param], scale=alt.Scale(zero=False)),
                                                  y2=f"{param}_max:Q")
        garis = dasar.mark_line(strokeWidth=2).encode(y=f"{param}_mean:Q", tooltip=[
            alt.Tooltip("jam:T", format="%d %b %H.%M"), "lokasi:N",
            alt.Tooltip(f"{param}_mean:Q", format=".2f", title="rata-rata"),
            alt.Tooltip(f"{param}_min:Q", format=".2f", title="minimum"),
            alt.Tooltip(f"{param}_max:Q", format=".2f", title="maksimum"), "status:N"])
        st.altair_chart((pita + garis).interactive())
        st.caption("Garis = rata-rata per jam; pita = rentang minimum–maksimum dalam jam tersebut.")
        tabel = hj[["lokasi", "jam", "n_pengukuran", f"{param}_mean", f"{param}_min", f"{param}_max", "status"]].copy()
        tabel["jam"] = tabel["jam"].dt.strftime("%Y-%m-%d %H.%M")
        st.dataframe(tabel, hide_index=True)
        st.download_button("Unduh CSV", tabel.to_csv(index=False).encode(), "riwayat_per_jam.csv", "text/csv")
 
# ------------------------------------------------------------------ F-13 klasifikasi & rekap anomali
with tab[3]:
    st.subheader("Hasil klasifikasi per jam")
    if hj.empty:
        st.info("Tidak ada data pada rentang ini.")
    else:
        k = st.columns(3)
        k[0].metric("Jam diproses", len(hj))
        k[1].metric("Jam normal", int((hj["status"] == "normal").sum()))
        k[2].metric("Jam anomali", int((hj["status"] == "anomali").sum()))
        titik = alt.Chart(hj).mark_circle(size=40).encode(
            x=alt.X("jam:T", title="Jam (WIB)"), y=alt.Y(f"{param}_mean:Q", title=PARAM[param], scale=alt.Scale(zero=False)),
            color=alt.Color("status:N", scale=alt.Scale(domain=["normal", "anomali"], range=["#4C78A8", "#E45756"])),
            shape="lokasi:N", tooltip=[alt.Tooltip("jam:T", format="%d %b %H.%M"), "lokasi:N", "status:N"])
        st.altair_chart(titik.interactive())
        st.markdown("**Rekap jam anomali per hari**")
        rekap = hj.assign(tanggal=hj["jam"].dt.date).groupby(["tanggal", "lokasi"])["status"].agg(
            jam_normal=lambda s: int((s == "normal").sum()), jam_anomali=lambda s: int((s == "anomali").sum())).reset_index()
        st.dataframe(rekap[rekap["jam_anomali"] > 0] if st.toggle("Hanya hari yang memiliki anomali", True) else rekap, hide_index=True)
        an = hj[hj["status"] == "anomali"][["lokasi", "jam", "n_pengukuran", "tds_ppm_mean", "tds_ppm_std", "ph_mean", "model"]].copy()
        an["jam"] = an["jam"].dt.strftime("%Y-%m-%d %H.%M")
        st.markdown("**Daftar jam anomali**")
        st.dataframe(an, hide_index=True)
 
# ------------------------------------------------------------------ F-14 harian & perbandingan
with tab[4]:
    st.subheader("Agregasi harian")
    st.caption("Rata-rata harian dihitung hanya dari jam berstatus normal. Status sementara berarti hari masih berjalan.")
    if hr.empty:
        st.info("Tidak ada data pada rentang ini.")
    else:
        kol = ["tanggal", "lokasi", "status", "jam_tercatat", "jam_normal", "jam_anomali", "kelengkapan",
               "ph_mean", "tds_ppm_mean", "suhu_c_mean", "turbidity_index_mean"]
        t = hr[kol].copy()
        t["kelengkapan"] = (t["kelengkapan"] * 100).round(1)
        st.dataframe(t.rename(columns={"kelengkapan": "kelengkapan (%)"}), hide_index=True)
        st.altair_chart(alt.Chart(hr).mark_line(point=True).encode(
            x=alt.X("tanggal:T", title="Tanggal"), y=alt.Y(f"{param}_mean:Q", title=f"{PARAM[param]} rata-rata harian",
                                                           scale=alt.Scale(zero=False)),
            color="lokasi:N", tooltip=["tanggal:T", "lokasi:N", alt.Tooltip(f"{param}_mean:Q", format=".2f"), "status:N"]))
        st.markdown("**Perbandingan antarlokasi pada rentang terpilih**")
        bar = []
        for lok, g in hr.groupby("lokasi"):
            w = g["n_pengukuran_normal"]
            r = {"lokasi": lok, "hari": len(g), "jam normal": int(g["jam_normal"].sum()), "jam anomali": int(g["jam_anomali"].sum())}
            for p, lab in PARAM.items():
                ok = g[f"{p}_mean"].notna()
                r[f"{lab} rata-rata"] = round(float((g.loc[ok, f"{p}_mean"] * w[ok]).sum() / w[ok].sum()), 2) if ok.any() else None
                r[f"{lab} min"] = g[f"{p}_min"].min()
                r[f"{lab} maks"] = g[f"{p}_max"].max()
            bar.append(r)
        st.dataframe(pd.DataFrame(bar).set_index("lokasi").T)
        st.caption("Kedua lokasi diamati pada waktu berbeda, sehingga perbedaan nilai juga dapat dipengaruhi waktu pengamatan.")
 
# ------------------------------------------------------------------ F-15 detail perubahan
with tab[5]:
    st.subheader(f"Detail perubahan {PARAM[param]}")
    if hj.empty:
        st.info("Tidak ada data pada rentang ini.")
    else:
        c1, c2 = st.columns(2)
        lok = c1.selectbox("Lokasi", sorted(hj["lokasi"].unique()))
        g0 = hj[hj["lokasi"] == lok]
        tgl = c2.selectbox("Tanggal", sorted(g0["jam"].dt.date.unique()), format_func=lambda d: d.strftime("%d %b %Y"))
        g = g0[g0["jam"].dt.date == tgl].sort_values("jam").copy()
        imin, imax = g[f"{param}_min"].idxmin(), g[f"{param}_max"].idxmax()
        k = st.columns(3)
        k[0].metric("Terendah", f"{g.loc[imin, f'{param}_min']:.2f}", f"pukul {g.loc[imin, 'jam']:%H.%M}–{g.loc[imin, 'jam'] + timedelta(minutes=59):%H.%M}", delta_color="off")
        k[1].metric("Tertinggi", f"{g.loc[imax, f'{param}_max']:.2f}", f"pukul {g.loc[imax, 'jam']:%H.%M}–{g.loc[imax, 'jam'] + timedelta(minutes=59):%H.%M}", delta_color="off")
        k[2].metric("Rata-rata harian (jam normal)", "–" if (g["status"] == "normal").sum() == 0 else
                    f"{(g.loc[g.status == 'normal', f'{param}_mean'] * g.loc[g.status == 'normal', 'n_pengukuran']).sum() / g.loc[g.status == 'normal', 'n_pengukuran'].sum():.2f}")
        g["selisih"] = g[f"{param}_mean"].diff()
        g["arah"] = g["selisih"].apply(lambda v: "–" if pd.isna(v) else ("naik" if v > 0 else ("turun" if v < 0 else "tetap")))
        kr = g[["jam", f"{param}_mean", "selisih", "arah", "status"]].copy()
        kr["jam"] = kr["jam"].dt.strftime("%H.%M")
        st.markdown("**Kronologi naik dan turun rata-rata per jam**")
        st.dataframe(kr.round(3), hide_index=True)
        st.altair_chart(alt.Chart(g).mark_line(point=True).encode(
            x=alt.X("jam:T", title="Jam (WIB)"), y=alt.Y(f"{param}_mean:Q", title=PARAM[param], scale=alt.Scale(zero=False)),
            color=alt.value("#4C78A8")))
 
# ------------------------------------------------------------------ catatan pipeline (NF-04)
with tab[6]:
    st.subheader("Catatan eksekusi pipeline")
    if log.empty:
        st.info("Belum ada catatan pipeline.")
    else:
        lg = log.copy()
        lg["waktu"] = ke_wib(lg["waktu"]).dt.strftime("%Y-%m-%d %H.%M")
        kol = [c for c in ["waktu", "status", "jam_diproses", "baris_mentah", "hari_diperbarui", "durasi_detik", "pesan", "run_id"] if c in lg.columns]
        st.dataframe(lg[kol], hide_index=True)
 
