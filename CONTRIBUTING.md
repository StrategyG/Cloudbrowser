# Kontribusi — Cloudbrowser

Cloudbrowser adalah bagian dari ekosistem
[StrategyG](https://github.com/StrategyG). Repositori ini dorman sejak
November 2026, merupakan kandidat REVIVE Tier 2 bersyarat gerbang keamanan,
dan **belum production-ready** (lihat catatan status di `README.md`).

## Lisensi

Kode berlisensi MIT (lihat `LICENSE`). Kontribusi yang diterima tunduk pada
lisensi yang sama.

## Aturan kontribusi

1. Kerja lewat branch + pull request; jangan push langsung ke `main`, dan
   jangan merge/deploy tanpa persetujuan eksplisit pemilik.
2. Jangan commit rahasia: file `.env`, API key, token bot Telegram,
   kata sandi dashboard, atau data sesi/browser nyata. Repositori ini belum
   punya `.env.example`; jangan menempel nilai rahasia sebagai contoh.
3. Jaga CI yang ada tetap hijau (`Verify Cloudbrowser` di
   `.github/workflows/ci.yml`) dan tuliskan jujur di PR apa yang diuji dan
   apa yang belum. CI hijau pada kode dorman bukan klaim production-ready.
4. Permukaan Telegram + browser/agent adalah risiko tertinggi repo ini:
   jangan melemahkan gerbang persetujuan pemilik, batas akses di
   `SECURITY.md`, atau redaksi rahasia tanpa keputusan tertulis pemilik.
5. Laporkan kerentanan secara privat sesuai `SECURITY.md`, bukan issue
   publik berisi detail eksploitasi atau kredensial.
