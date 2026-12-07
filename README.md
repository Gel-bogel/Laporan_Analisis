# Analitik Penjualan kWh — PT PLN (Persero) UP3 Medan Utara

Aplikasi Streamlit untuk membaca laporan penjualan kWh bulanan, ETL transaksi AP2T ke database klaster
(DB I / DB B), analitik pertumbuhan, dashboard Cluster KBLI dengan rekonsiliasi, forecasting, dan deteksi
anomali. Berjalan di Windows, Linux, dan Mac; bekerja untuk bulan/tahun berapa pun tanpa mengubah kode.

## Menjalankan

### Pertama kali (Windows)
1. Pasang **Python 3.11 atau 3.12** dari python.org. Saat memasang, centang **"Add python.exe to PATH"**.
2. Ekstrak zip proyek ke folder di luar OneDrive, mis. `C:\proyek\pln_mdu`. Pastikan folder `.streamlit`
   dan `modules` ikut terekstrak.
3. Buka **Command Prompt**, lalu:
   ```bat
   cd C:\proyek\pln_mdu
   python -m venv .venv
   .venv\Scripts\activate
   python -m pip install --upgrade pip
   pip install -r requirements.txt
   ```
   Bila `prophet` atau `xgboost` gagal terpasang, aplikasi tetap jalan (Prophet disembunyikan, XGBoost diganti
   GradientBoosting). Pasang sisanya dengan `pip install streamlit pandas numpy openpyxl lxml xlrd pdfplumber
   plotly scikit-learn jinja2 hijridate convertdate`.

### Setiap kali memakai
```bat
cd C:\proyek\pln_mdu
.venv\Scripts\activate
streamlit run app.py
```
Browser terbuka otomatis di `http://localhost:8501`. Tutup dengan Ctrl+C di Command Prompt.
Rekan satu jaringan kantor bisa membuka `http://<IP-komputer-ini>:8501`.

Linux/Mac: sama, dengan `source .venv/bin/activate`.

## Tampilan (UI)

Tema "Modern Professional": area utama terang (off-white `#F8F9FA`), sidebar navy lembut, aksen biru/cyan PLN
(`#0072BC` / `#00A2E8`), font Inter (teks) dan Plus Jakarta Sans (judul).

- `.streamlit/config.toml` — warna tema, font, dan sudut widget bawaan Streamlit. File ini dibaca bila
  `streamlit run app.py` dijalankan **dari folder proyek**.
- `modules/ui.py` — CSS kustom (`st.html`) dan komponen: branding sidebar, navigasi pill button (ikon Material,
  efek hover, menu aktif disorot), status "Data tersimpan" dengan badge berwarna, banner header tiap menu,
  judul seksi berikon, kartu unggah (ikon, chip format file, dropzone bergaris putus-putus), checklist dan
  statistik mini kartu ETL.
- Semua warna/teks branding ada di `config.py` bagian 11 (`UI_*`). Nama file panjang dipotong di tengah
  (`UI_FILENAME_MAX_CHARS`); nama lengkap muncul sebagai tooltip saat kursor diarahkan.
- Font diambil dari Google Fonts; tanpa internet otomatis memakai Segoe UI/Roboto/sans-serif.
- Butuh Streamlit ≥ 1.50 (tema sidebar terpisah, font kustom, `st.container(key=...)`).

## Format laporan bulanan yang didukung

- **CR_LAP_309_PUSATNEW** (.pdf/.xlsx/.xls): kolom dikenali dari baris kode `1 | 2 | 3 | 4=5+6`.
- **TUL 309** (mis. `Laporan_TUL_309_<tanggal>.xlsx`): tanpa baris kode; kolom dikenali dari header
  `TARIF | PELANGGAN | DAYA (VA) | PEMAKAIAN KWH`, dan kWh diambil dari sub-kolom **JUMLAH** (bukan LWBP/WBP).
  Teks header ada di `config.py` (`REPORT_*_HEADER`).

## Alur pemakaian bulanan

1. **Menu 1** — unggah laporan `CR_LAP_309_PUSATNEW` bulan terbaru dan transaksi AP2T "Medan Utara".
   Unggah ulang master rekap dan database klaster I3I2B2 hanya bila ada versi baru. Klik **Jalankan ETL**,
   lalu unduh Excel hasil ETL.
2. **Menu 2–5** memakai file yang sudah tersimpan (tidak ada uploader lain).

## File acuan tersimpan permanen (tidak perlu unggah ulang)

**Master rekap** dan **database klaster I3I2B2** cukup diunggah sekali, lalu otomatis dimuat setiap kali
aplikasi dibuka. Tempat simpannya dipilih otomatis (`config.PERSIST_BACKEND = "auto"`):

| Kondisi | Tempat simpan |
|---|---|
| Secrets `[gdrive]` diisi (Streamlit Cloud, atau `.streamlit/secrets.toml` di laptop) | **Google Drive** Anda, folder `PLN_MDU_data` (dibuat aplikasi) |
| Tanpa Secrets `[gdrive]` | folder `data_tersimpan/` di folder aplikasi |

- Ganti versi: unggah file baru (file lama ditimpa). Hapus: tombol **Hapus file tersimpan** di kartu file.
- Laporan bulanan dan AP2T tetap per sesi (berganti tiap bulan).
- Bila Google Drive gagal dihubungi, pesannya muncul di panel **Peringatan data**; file tetap bisa
  diunggah manual dan tombol **Coba ambil lagi** tersedia.

### Menyiapkan Google Drive (sekali saja, untuk Streamlit Cloud)

Aplikasi hanya meminta izin `drive.file`: ia **hanya bisa melihat file yang dibuatnya sendiri**, tidak bisa
membaca file lain di Drive Anda. Kunci akses disimpan di Secrets Streamlit, **tidak** di GitHub.

1. Buka https://console.cloud.google.com → buat project baru (mis. "PLN MDU").
2. **APIs & Services → Library** → cari **Google Drive API** → **Enable**.
3. **OAuth consent screen / Google Auth Platform**: tipe **External**, isi nama aplikasi & email.
   Di bagian *Audience*, tambahkan Gmail Anda sebagai *test user*, lalu klik **Publish app** (status
   *In production*). Tanpa *publish*, token berhenti berlaku setelah 7 hari.
4. **Clients / Credentials → Create credentials → OAuth client ID** → tipe **Desktop app** → unduh JSON-nya
   (`client_secret_....json`). Simpan di laptop, **jangan** di-commit (sudah ada di `.gitignore`).
5. Di laptop, dari folder proyek:
   ```bat
   python tools/buat_token_gdrive.py client_secret_xxx.json
   ```
   Browser terbuka → login → izinkan. Bila muncul "Google belum memverifikasi aplikasi ini", klik
   **Lanjutan → Buka … (tidak aman)** — itu aplikasi milik Anda sendiri. Skrip mencetak blok `[gdrive]`.
6. Streamlit Cloud → app Anda → **Settings → Secrets** → tempel blok `[gdrive]` → **Save**. App akan
   dimulai ulang. Untuk memakai Drive yang sama di laptop, jawab `y` saat skrip menawarkan menyimpan ke
   `.streamlit/secrets.toml`.
7. Buka app → Menu 1 → unggah master & database sekali. Sidebar menunjukkan badge **Permanen** dan lokasi
   "Google Drive (folder PLN_MDU_data)".

Bentuk Secrets:
```toml
[gdrive]
client_id = "....apps.googleusercontent.com"
client_secret = "..."
refresh_token = "..."
```

Keamanan: siapa pun yang membuka app bisa memakai master yang tersimpan. Batasi akses app di Streamlit Cloud
(**Share** → hanya email tertentu) dan pakai repo **private** bila memungkinkan.

## Panel "Peringatan data" (semua menu)

Di bawah banner setiap menu ada panel **Peringatan data**, dan sidebar menampilkan ringkasannya
("2 error", "23 perhatian", atau "Bersih"). Aplikasi hanya memberi tahu; file tidak diubah. Isinya:

| Level | Contoh |
|---|---|
| **Error** | Nilai JUMLAH master ≠ jumlah baris tarif; rumus JUMLAH/subtotal tidak menjumlahkan baris yang berisi data (dengan alamat sel & kWh yang kurang); sel #REF!/#DIV/0! di area data; file gagal dibaca |
| **Perhatian** | Rumus JUMLAH/subtotal melewatkan baris yang masih kosong (belum berpengaruh); sel bulan berisi teks; validasi laporan S+R+B+I+P+L ≠ JUMLAH; laporan ≠ master untuk periode yang sama; catatan database/AP2T/ETL |
| **Info** | Sel error di tabel ringkasan/kolom bantu yang tidak dipakai aplikasi; master .xls (rumus tidak bisa diperiksa) |

Pemeriksaan rumus ada di `modules/master_audit.py` (hanya file .xlsx). Panel terbuka otomatis bila ada error.

## Unduh master terbaru (sheet KWH-MDU)

Menu 1 → bagian **Perbarui master**. Aplikasi mengambil file master asli (.xlsx), lalu mengisi bulan yang
masih kosong di sheet KWH-MDU dengan angka per jenis tarif dari laporan bulanan.

- Hasil hanya berisi sheet **KWH-MDU**. Isi sheet disunting langsung di XML file asli, jadi format, warna,
  lebar kolom, merge cell, 9 grafik, dan gambar di sheet itu tetap sama.
- Hanya sel bulan yang **kosong** yang diisi; angka/rumus yang sudah ada tidak pernah ditimpa. Tarif bernilai
  0 dibiarkan kosong (sesuai kebiasaan template).
- Januari tahun baru: blok **Gabungan <tahun>** dibuat otomatis dengan menyalin blok tahun sebelumnya
  (label, format, rumus JUMLAH) dan menyisipkan barisnya tepat setelah blok itu, seperti *Insert rows* di
  Excel. Tabel ringkasan & grafik di bawahnya ikut bergeser.
- Rumus yang merujuk sheet lain (KWH-MDT, KWH-DNI, …) atau file lain diganti nilai terakhirnya supaya tidak
  menjadi #REF!. Rumus di dalam sheet tetap rumus; nilainya dihitung ulang aplikasi dan Excel menghitung
  ulang saat file dibuka.
- Bila rumus JUMLAH di template tidak menjumlahkan semua baris tarif, aplikasi menampilkan peringatan berisi
  alamat sel dan baris yang terlewat (angka per tarif tetap benar).
- **Pembaruan otomatis** (`config.AUTO_UPDATE_MASTER = True`): setiap ada laporan bulanan berisi bulan yang
  belum ada di master, master tersimpan (Google Drive / folder lokal) langsung diganti dengan versi yang sudah
  berisi bulan itu. Master sebelumnya disimpan sebagai cadangan (`pln_mdu_master_prev`) dan bisa dipulihkan
  dengan tombol **Kembalikan master sebelumnya** di Menu 1. Laporan yang bulannya sudah ada tidak mengubah
  apa pun. Hasil dan peringatannya tampil di panel **Peringatan data**.
- Bila pembaruan otomatis dimatikan, tombol **Pakai sebagai master tersimpan** melakukan hal yang sama secara
  manual.
- Master berformat .xls harus disimpan ulang sebagai .xlsx lebih dulu.

## Arsitektur folder

```
pln_mdu/
├── .streamlit/config.toml  # tema warna & font
├── app.py                  # UI Streamlit, 5 menu, session_state & cache
├── config.py               # SEMUA pola teks & parameter teknis (tanpa angka bisnis)
├── requirements.txt
├── hari_besar_template.csv # opsional: tanggal resmi Ramadhan/Idul Fitri (lihat config.HOLIDAY_OVERRIDE_CSV)
├── tools/buat_token_gdrive.py  # buat refresh token Google Drive (sekali, di laptop)
├── modules/
│   ├── column_utils.py     # to_num, normalisasi IDPEL/cluster/teks, parser nama kolom bulan & periode
│   ├── tarif_utils.py      # aturan label tarif: buang " I", sub-baris II/III, golongan, L=C/L/T, TT=I.4
│   ├── data_loader.py      # baca .xlsx (openpyxl) / .xls (xlrd → fallback LibreOffice), tempfile lintas OS
│   ├── pdf_parser.py       # laporan CR_LAP_309 (.pdf via pdfplumber.extract_tables, .xlsx/.xls)
│   ├── master_rekap.py     # master KWH-MDU: blok "Gabungan <tahun>" mulai config.MASTER_START_YEAR
│   ├── etl_merge.py        # parser AP2T, loader DB I/DB B (+pivot), ETL, sd, ekspor Excel
│   ├── growth_calc.py      # gabung master+laporan, MoM/YoY/kumulatif/target, cluster, rekonsiliasi
│   ├── auto_master.py      # pembaruan master otomatis dari laporan bulanan + cadangan master lama
│   ├── master_audit.py     # pemeriksaan rumus JUMLAH/subtotal & sel error di sheet KWH-MDU (panel peringatan)
│   ├── master_export.py    # unduh master terbaru: isi sheet KWH-MDU dari laporan, blok tahun baru
│   ├── gdrive_store.py     # simpan/muat file acuan di Google Drive (REST API, refresh token OAuth)
│   ├── persist.py          # simpan/muat permanen master rekap & database klaster (folder data_tersimpan/)
│   ├── ui.py               # CSS kustom & komponen UI (sidebar, navigasi, badge, banner, kartu)
│   ├── charts.py           # grafik gaya "YOY PENJUALAN" (batang biru/kuning, panah, tabel data) untuk Menu 2
│   ├── forecast.py         # XGBoost/GB + Prophet, fitur Ramadhan/Idul Fitri dari kalender Hijriah
│   └── anomaly.py          # Isolation Forest (MoM) + K-Means (z-score per pelanggan)
└── tests/
    ├── uji_terima.py       # uji terima: nilai acuan independen vs modul aplikasi
    └── uji_halaman.py      # uji semua halaman dengan streamlit.testing (AppTest)
```

## Diagram alur data

```mermaid
flowchart LR
  subgraph Unggah["Menu 1 — Upload (sekali, disimpan di session_state)"]
    A[CR_LAP_309 .pdf/.xlsx/.xls]:::f
    B[Master rekap KWH-MDU]:::f
    C[I3I2B2 DB I / DB B]:::f
    D[AP2T Medan Utara .xls]:::f
  end
  A -->|pdf_parser| A1[golongan S R B I P L TT JUMLAH\n+ jenis tarif + validasi]
  B -->|master_rekap| B1[deret bulanan mulai Gabungan tahun awal\n+ rincian jenis tarif]
  A1 & B1 -->|growth_calc.combine_sources\nmaster acuan, laporan hanya isi periode kosong| G[Data gabungan]
  G --> M2[Menu 2 Analitik Pertumbuhan]
  G --> M4[Menu 4 Forecasting]
  D -->|etl_merge.parse_ap2t\nheader dicari lewat teks| D1[IDPEL, TARIF, kWh JUMLAH]
  C -->|etl_merge.load_cluster_db| C1[DB I, DB B, pivot]
  D1 & C1 -->|run_etl: rute I*→DB I, B*→DB B\nisi KWH bulan AP2T, hitung sd| E[Hasil ETL / pratinjau]
  E --> X[Excel hasil ETL]
  E --> M3[Menu 3 Cluster KBLI + rekonsiliasi]
  E --> M5[Menu 5 Deteksi anomali]
  classDef f fill:#e3f2fd,stroke:#1565c0
```

Versi teks:

```
CR_LAP_309 ─pdf_parser──┐
                        ├─combine_sources (master menang)─► Menu 2, Menu 4
Master KWH-MDU ─master_rekap┘
AP2T ─parse_ap2t──┐
                  ├─run_etl (IDPEL, rute I/B, sd dihitung ulang)─► Excel ETL, Menu 3, Menu 5
I3I2B2 ─load_cluster_db┘
```

## Aturan penting yang diterapkan

- **Tidak ada angka bisnis di kode.** kWh, IDPEL, tahun, bulan, target, posisi kolom/baris berasal dari
  file/input. Parameter teknis (horizon, hold-out, contamination, K, toleransi, tahun awal master) ada di
  `config.py` atau input UI. `tests/uji_terima.py` memeriksa bahwa `app.py` dan `modules/` tidak memuat
  tahun/angka besar.
- **Laporan tidak menimpa master.** Bila periode laporan sudah ada di master, master dipakai dan muncul
  keterangan "periode X sudah ada di master; data laporan tidak menimpa" beserta tabel cek silang selisih.
- **sd dihitung aplikasi** = Σ KWH Januari s.d. bulan itu. Kolom sd di file hanya dipakai untuk menjelaskan
  selisih di Menu 3.
- **IDPEL ganda** di database dihitung sekali pada analisis cluster (`config.DEDUP_IDPEL_IN_CLUSTER`);
  di Excel hasil ETL kedua baris tetap diisi dan dilaporkan.
- **Pelanggan database yang tidak ada di AP2T** tidak diubah (nilai bulan itu tetap dari file / kosong).

## Grafik Menu 2 (gaya laporan "YOY PENJUALAN")

Semua grafik Menu 2 memakai bentuk laporan "YOY PENJUALAN": dua batang per kategori (pembanding dan
realisasi), panah naik/turun berlabel persen, tabel data (pembanding, realisasi, persen) di bawah grafik,
dan legenda di bawah tabel. TOTAL/JUMLAH ditaruh di panel kanan dengan sumbu sendiri supaya golongan kecil
tetap terbaca tanpa memotong sumbu. Deret bulanan dipecah satu grafik per tahun kalender.

Warna menyesuaikan aplikasi: latar grafik transparan (menyatu dengan latar Streamlit), tinta teks dan garis
kisi lembut, dan palet otomatis mengikuti tema terang/gelap (`st.context.theme`, Streamlit ≥ 1.46; versi lama
memakai palet terang). Pasangan warna biru (pembanding) dan hijau-toska (realisasi) sudah dicek aman untuk
buta warna di kedua tema. Semua warna, ukuran, dan jarak diatur di `config.py` (`YOY_THEME` dan `YOY_*`).

## Aturan pembacaan angka

Semua sel yang seharusnya angka (kWh di master, laporan, AP2T, database klaster) dibaca dengan aturan:
data selain angka (`-`, teks, `#VALUE!`, `#N/A`) → **0** (`config.NON_NUMERIC_AS_ZERO`). Sel yang benar-benar
kosong dianggap "tidak ada data": di Menu 3 ditampilkan 0, di Menu 2 pembanding yang belum ada tampil "–".
Jumlah sel teks yang diubah menjadi 0 dilaporkan di Menu 1.

## Menu 3 — arti kolom

- **SELISIH** = sd bulan yang dibandingkan − sd bulan pembanding.
- **PERSENTASE (%)** = SELISIH ÷ sd pembanding cluster × 100 (pertumbuhan cluster itu sendiri).
- **Kontribusi thd pertumbuhan (poin %)** = SELISIH cluster ÷ TOTAL sd pembanding semua cluster × 100.
  Jumlah kontribusi semua cluster = PERSENTASE baris TOTAL.
- Panel *Rincian perhitungan per pelanggan* menampilkan kWh tiap bulan, sd, SELISIH, dan PERSENTASE
  per IDPEL untuk cluster yang dipilih, untuk dicocokkan dengan hitungan manual.
- **Urutan menurut PERSENTASE:** pilihan *Urutkan tabel & grafik menurut PERSENTASE (%)* (bawaan / terbesar→terkecil /
  terkecil→terbesar) mengurutkan tabel dan ketiga grafik sekaligus; baris TOTAL tetap di bawah. Klik header kolom
  pada tabel hanya mengurutkan tabel di browser dan tidak bisa memberi tahu grafik (batasan `st.dataframe`).
- **Tampilkan grafik dalam bentuk**: pilihan *Persentase selisih (%)* atau *Selisih kWh*. Pilihan ini mengubah
  label batang sd terbaru pada grafik pertama dan isi grafik **GROWTH YoY** (nilai batang dan urutan terbesar →
  terkecil). Grafik **GROWTH CLUSTER** tetap dalam poin %.
- Nilai kosong / "-" ditampilkan dan diekspor sebagai 0 (`config.CLUSTER_EMPTY_AS_ZERO`); PERSENTASE
  cluster yang pembandingnya 0 juga ditampilkan 0.

## Rekonsiliasi Menu 3 (penjelasan selisih dengan file I3I2B2 asli)

Untuk tiap periode: `File − Aplikasi = (1) + (3) + (5) + (8) + sisa`. Sisa 0 berarti seluruh selisih
terjelaskan. Alasan:

| No | Alasan | Mengubah selisih? |
|----|--------|-------------------|
| 1 | sd di file ≠ Σ KWH (mis. di-nol-kan untuk pelanggan mutasi) | ya |
| 2 | Pelanggan ada di AP2T, belum ada di database | tidak (belum dihitung di kedua sisi) |
| 3 | IDPEL ganda di database (file/pivot menghitung dua kali) | ya |
| 4 | Pelanggan database tidak ada di AP2T bulan itu | tidak |
| 5 | Bulan AP2T kosong/0 di file, diisi dari AP2T | ya |
| 5b | Sel KWH bulan lain kosong/0 | tidak (menjelaskan pertumbuhan) |
| 6 | Ejaan cluster berbeda digabung | tidak pada total, ya per cluster |
| 7 | Pivot ≠ Σ kolom sd di file (pivot belum di-refresh) | pivot vs file |
| 8 | Nilai KWH bulan AP2T di file ≠ AP2T (ditimpa) | ya |

## Menjalankan uji

```bash
python tests/uji_terima.py  "<folder berisi file contoh>"
python tests/uji_halaman.py "<folder berisi file contoh>"
python tests/uji_simpan.py  "<folder berisi file contoh>"
python tests/uji_master_export.py "<folder berisi file contoh>"   # pakai LibreOffice bila ada
python tests/uji_gdrive.py         # Google Drive tiruan (tanpa internet)
python tests/uji_auto_master.py "<folder berisi file contoh>"
python tests/uji_tul309.py "<folder berisi file TUL 309>"
```

Nama file yang dicari: `*CR_LAP_309*.pdf`, `*REKAP*.xlsx`, `*I3I2B2*.xlsx`, `*Medan_Utara*.xls`.
