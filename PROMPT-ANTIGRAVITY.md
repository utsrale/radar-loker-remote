# Prompt penyempurnaan Radar Loker Remote (tempel ke Antigravity)

Kamu menyempurnakan prototipe situs statis "Radar Loker Remote" di folder ini.
Baca README.md dulu. Situsnya satu file index.html + data/jobs.json (428 loker
remote dari Indeed, LinkedIn, Upwork via Mindcase APIs), bahasa Indonesia,
mobile-first, tanpa login, tanpa build step.

Tugasmu hanya menyempurnakan tampilan dan pengalaman pengguna index.html.
Jangan mengubah skema data/jobs.json, jangan menyentuh fetch_jobs.py,
jangan memasukkan API key apa pun ke kode, jangan publish/deploy apa pun.

Yang perlu diperbaiki:
1. Waktu "terakhir diperbarui" tampil salah zona waktu (menunjukkan UTC).
   Tampilkan dalam WIB (Asia/Jakarta) dari metadata fetch di jobs.json.
2. Tambahkan mode terang/gelap dengan tombol, ingat pilihan pengguna.
3. Kartu loker: buat lebih ringkas di HP, badge gaji dan sumber lebih jelas,
   loker tanpa gaji jangan menampilkan badge kosong.
4. Tambahkan filter "hanya yang ada gaji" dan urutan "gaji tertinggi" bila
   datanya memungkinkan, tanpa mengarang angka gaji.
5. Keadaan kosong yang ramah saat pencarian tidak menemukan loker, dengan
   tombol reset filter.
6. SEO dan berbagi: title, meta description, Open Graph, favicon sederhana.
7. Aksesibilitas: label form, fokus keyboard terlihat, kontras cukup.
8. Pertahankan: pencarian kata kunci, filter kategori/sumber/tipe, tombol
   Bagikan yang menyalin URL berisi query, atribusi Mindcase, disclaimer
   bahwa lokasi/eligibility ditampilkan apa adanya dari sumber.
9. Dua bahasa ID/EN: default Bahasa Indonesia, tombol ganti ke English,
   ingat pilihan pengguna, dan bahasa ikut terbawa di URL berbagi
   (mis. ?lang=en). Semua teks antarmuka diterjemahkan, termasuk label
   filter, badge, keadaan kosong, dan disclaimer. Judul dan isi loker
   tetap apa adanya dari sumber, jangan diterjemahkan. Deteksi awal:
   kalau bahasa browser bukan Indonesia, tampilkan English.

Setelah selesai, jalankan server lokal, screenshot tampilan mobile dan
desktop, dan laporkan perubahanmu. Jangan mengubah data lokernya.
