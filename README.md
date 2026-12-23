# 📡 RemoteJobRadar (Radar Loker Remote)

Situs statis satu halaman untuk mencari loker remote dari Indeed, LinkedIn, dan
Upwork. Dibuat untuk kontes **Mindcase Break the Feed**.

- **Live:** <https://getremotejobradar.vercel.app/> (alias: <https://radar-loker-remote.vercel.app/>)
- **Repo:** <https://github.com/utsrale/radar-loker-remote>
- **Data:** 423 loker per 23 Des 2026 — Indeed 251, LinkedIn 97, Upwork 75.
  Angka terbaru selalu ada di `meta` pada `data/jobs.json`.

## Fitur

- Pencarian kata kunci di judul, perusahaan, lokasi, skill, kategori, dan teks gaji.
- Filter cepat wilayah (Semua / Indonesia / Global–Upwork / Amerika Serikat),
  kategori (8 kategori), sumber, tipe kerja, dan "ada info gaji".
- Urutan: terbaru, terlama, judul (A–Z), dan estimasi gaji bulanan tertinggi
  dalam USD. Teks gaji di setiap loker tetap apa adanya dari sumber; urutan gaji
  memakai estimasi konversi (kurs referensi Rp16.000/USD) dan menampilkan
  catatannya.
- Simpan loker (bookmark) di `localStorage` perangkat; ada chip "Tersimpan".
- Tombol **Bagikan** menyalin (atau `navigator.share`) URL yang membawa state
  pencarian: `q`, `wilayah`, `kategori`, `sumber`, `tipe`, `gaji`, `urut`, `lang`.
- Dua bahasa: **English** (default) dan **Bahasa Indonesia**. Pilihan disimpan di
  `localStorage`; browser berbahasa Indonesia otomatis mendapat tampilan Indonesia;
  bisa dipaksa lewat `?lang=id` atau `?lang=en`. Judul dan isi loker tidak
  diterjemahkan.
- Waktu refresh ditampilkan dalam WIB dari `meta.fetched_at`.
- Tema terang dengan identitas "instrumen radar": panel radar hijau-pinus
  beranimasi (nonaktif otomatis bila `prefers-reduced-motion`), tipografi Archivo
  + Instrument Sans, dan daftar loker bergaya ledger. Mobile-first, aksesibel,
  tanpa build step. 30 loker per halaman dengan tombol "tampilkan lebih banyak".
- Analitik Vercel Web Analytics (`/_vercel/insights/script.js`), plus slot Umami
  opsional lewat `UMAMI_WEBSITE_ID` di `index.html`.

## Arsitektur

Dataset diprefetch berkala, bukan panggilan API dari browser. API key Mindcase
tetap di secret/vault (`MINDCASE_API_KEY`) dan tidak pernah masuk ke situs publik.

```
fetch_jobs.py ──(MINDCASE_API_KEY / helper custom.mindcase)──> Mindcase APIs
      │                                                        indeed/jobs
      ▼                                                        linkedin/jobs
data/jobs.json ──> index.html (statis, tanpa build)            upwork/jobs
```

- `fetch_jobs.py` mengambil loker remote untuk 8 kategori (data analyst, web
  developer, designer, customer support, virtual assistant, content writer,
  digital marketing, video editor), menormalisasi ke satu skema, deduplikasi,
  lalu menulis `data/jobs.json` beserta `meta` (waktu fetch, jumlah per sumber,
  estimasi & biaya aktual, ringkasan per query, error).
- Indeed diambil dari negara ID dan US. Lokasi dan syarat wilayah ditampilkan
  apa adanya dari sumber; situs tidak mengklaim sebuah loker bisa dilamar dari
  Indonesia kalau datanya tidak menyatakan begitu.
- LinkedIn disaring ulang di sisi kita: hanya `workplaceType = remote` yang
  disimpan, karena filter API-nya masih meloloskan hybrid.
- `index.html` satu file tanpa build step; semua logika pencarian, filter,
  bookmark, i18n, dan analitik ada di dalamnya.

Skema tiap loker di `data/jobs.json`:
`id, title, company, source, location, remote_type, salary_text,
employment_type, posted, url, skills, category`.

## Menjalankan lokal

```bash
python3 -m http.server 8000     # lalu buka http://localhost:8000
python3 fetch_jobs.py           # refresh data (butuh MINDCASE_API_KEY atau helper lokal)
```

Membuka `index.html` langsung lewat `file://` tidak bisa memuat `data/jobs.json`
karena batasan CORS browser, jadi pakai server lokal di atas. Untuk refresh data
di luar GitHub Actions, set `MINDCASE_API_KEY` di environment; kalau tidak diset,
script mencoba helper lokal `custom.mindcase`.

## Refresh otomatis & deploy

- `.github/workflows/refresh-jobs.yml` berjalan harian pukul 23:00 UTC (06:00 WIB)
  dan bisa dipicu manual (`workflow_dispatch`). Workflow menjalankan
  `fetch_jobs.py` memakai secret `MINDCASE_API_KEY`, lalu commit & push
  `data/jobs.json` hanya bila isinya berubah.
- Vercel terhubung ke repo GitHub (`radar-loker-remote`) dan otomatis deploy
  ulang setiap ada push ke `main`; tidak ada build step.
- Folder `.vercel/` hanya berisi tautan proyek lokal dan di-ignore dari git.

## Estimasi biaya per fetch

Harga per record terverifikasi dari skema API pada 2026-12-23:
Indeed $0.00005/job, LinkedIn $0.001/job + $0.001 flat per run,
Upwork $0.003/job.

| Sumber   | Volume maksimum sekali fetch              | Biaya maks |
|----------|-------------------------------------------|------------|
| Indeed   | 8 kategori × 2 negara × 25 job            | $0.020     |
| LinkedIn | 8 kategori × (20 job × $0.001 + $0.001)   | $0.168     |
| Upwork   | 8 kategori × 10 job                       | $0.240     |
| **Total**|                                           | **~$0.428**|

Fetch terakhir (23 Des 2026): estimasi $0.4243, aktual dari API $0.4246.
Dengan kredit kontes $20, refresh harian selama masa kontes sampai 17 Jan
memakan sekitar $0.43 × 25 hari ≈ $10.75 pada skenario termahal, masih di dalam
kredit gratis.

## Status kontes

- Situs sudah live dan repo publik sejak 23 Des 2026.
- **Submit ke kontes** mulai **26 Desember 2026** lewat
  <https://mindcase.co/break-the-feed>; batas akhir **17 Januari 2027 23.59 PT**.
- Tool harus tetap live dan publik sampai pemenang diumumkan **25 Januari 2027**.
