# 📡 Radar Loker Remote

Prototipe tool untuk kontes **Mindcase Break the Feed**: satu halaman pencarian
loker remote dari Indeed, LinkedIn, dan Upwork, berbahasa Indonesia, tanpa login.

## Arsitektur

Dataset diprefetch berkala, bukan panggilan API dari browser. API key Mindcase
tetap di Secure Vault (`custom.mindcase`) dan tidak pernah masuk ke situs publik.

```
fetch_jobs.py ──(helper custom.mindcase)──> Mindcase APIs
      │                                        indeed/jobs
      ▼                                        linkedin/jobs
data/jobs.json ──> index.html (statis)         upwork/jobs
```

- `fetch_jobs.py` mengambil loker remote untuk 8 kategori (data analyst,
  web developer, designer, customer support, virtual assistant, content writer,
  digital marketing, video editor), menormalisasi ke satu skema, deduplikasi,
  lalu menulis `data/jobs.json` beserta metadata (waktu fetch, jumlah per
  sumber, estimasi biaya, error per query).
- Indeed diambil dari negara ID dan US dengan filter remote. Lokasi dan syarat
  wilayah ditampilkan apa adanya dari data; situs tidak mengklaim sebuah loker
  bisa dilamar dari Indonesia kalau datanya tidak menyatakan begitu.
- LinkedIn disaring ulang di sisi kita: hanya `workplaceType = remote` yang
  disimpan, karena filter API-nya masih meloloskan hybrid.
- `index.html` satu file tanpa build step: pencarian kata kunci, filter
  kategori/sumber/tipe, urut terbaru, kartu loker dengan tautan lamar, dan
  tombol bagikan yang menyalin URL berisi query pencarian
  (`?q=...&kategori=...&sumber=...`), jadi hasil pencarian bisa disebar.

Skema tiap loker di `data/jobs.json`:
`id, title, company, source, location, remote_type, salary_text,
employment_type, posted, url, skills, category`.

## Menjalankan lokal

```bash
cd ~/workspace/radar-loker-remote
python3 fetch_jobs.py            # refresh data (butuh helper custom.mindcase)
python3 -m http.server 8000      # lalu buka http://localhost:8000
```

Membuka `index.html` langsung lewat `file://` tidak bisa memuat
`data/jobs.json` karena batasan CORS browser, jadi pakai server lokal di atas.

## Estimasi biaya per fetch

Harga per record terverifikasi dari skema API pada 2026-12-23:
Indeed $0.00005/job, LinkedIn $0.001/job + $0.001 flat per run,
Upwork $0.003/job.

| Sumber   | Volume maksimum sekali fetch      | Biaya maks |
|----------|-----------------------------------|------------|
| Indeed   | 8 kategori × 2 negara × 25 job    | $0.020     |
| LinkedIn | 8 kategori × (20 job + flat)      | $0.168     |
| Upwork   | 8 kategori × 10 job               | $0.240     |
| **Total**|                                   | **~$0.43** |

Biaya aktual biasanya lebih kecil karena tidak semua query mengembalikan kuota
penuh dan sebagian baris gugur saat deduplikasi/penyaringan. Angka estimasi
fetch terakhir tercatat di `meta.estimated_cost_usd` pada `data/jobs.json`.
Dengan kredit kontes $20, refresh harian selama masa kontes (sampai 17 Jan)
memakan kira-kira $0.43 × 25 hari ≈ $10.75 pada skenario termahal, masih di
dalam kredit gratis.

## Langkah deploy (butuh persetujuan Pancar)

Belum ada yang dipublish. Urutan yang diusulkan:

1. **Buat repo GitHub** di akun `utsrale` (mis. `radar-loker-remote`), push
   folder ini. Perlu persetujuan Pancar untuk membuat repo publik.
2. **Aktifkan GitHub Pages** dari branch utama, situs langsung publik di
   `https://utsrale.github.io/radar-loker-remote/`.
3. **Jadwal refresh data**: jalankan `fetch_jobs.py` berkala (mis. 1×/hari)
   lalu commit `data/jobs.json` terbaru. Karena API key ada di Secure Vault
   Muse, refresh dijalankan dari sini (cron Muse), bukan GitHub Actions,
   kecuali Pancar memutuskan menaruh key sebagai GitHub secret.
4. **Sebarkan** tautannya lewat X @realitated dan Threads @strahltaus
   (teks posting tetap butuh persetujuan Pancar atas teks persisnya).
5. **Submit ke kontes** mulai **26 Desember 2026**: masukkan link publik tool
   di mindcase.co/break-the-feed, batas akhir 17 Januari 2027 23.59 PT.
   Tool harus tetap live dan publik sampai pemenang diumumkan 25 Januari 2027.
