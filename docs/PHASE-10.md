# Phase 10 — Penjaga Profil & Aplikasi Terjaga

> **Satu aturan:** tidak ada field yang diisi karena model "merasa tahu".
> Setiap jawaban harus punya sumber. Kalau sumbernya tidak ada, berhenti dan tanya.

Fase ini lahir dari satu insiden nyata: AIHawk mengisi form dengan **gaji USD yang mengarang**
dan **kota di luar profil**. Lamaran sempat `submitted` sebelum ada yang menyadarinya.
Sejak itu, setiap langkah dipaksa lewat satu penjaga yang sama — **Profile Oracle**.

Bukan tambahan opsional. Ini gerbang mutu.

---

## Filosofi

| Prinsip | Artinya di lapangan |
|---|---|
| **Sumber dulu, baru kata** | Nilai diambil dari profil terverifikasi. Model tidak boleh menciptakan angka, perusahaan, tahun, atau kota. |
| **Tanya, jangan menebak** | Data yang benar-benar tidak ada → berhenti, tanya pemilik. Data yang sudah ada → pakai, jangan tanya lagi. |
| **Kode yang memutuskan** | Model bisa inkonsisten. Filter deterministik di kode yang menentukan mana pertanyaan sah, mana yang dibuang. |
| **Validasi dua arah** | Dicek sebelum isi (preflight), dicek lagi sesudah isi (validate). `submitted` tanpa validasi = belum selesai. |
| **Jujur lebih kuat dari palsu** | Skill yang tidak ada di profil diakui sebagai *fast adapter*, bukan diklaim sebagai pengalaman. |

---

## Komponen

### `oracle.py` — penjaga profil

Satu file, tiga mode. Semua output JSON, semua kredensial dibaca dari environment.

**`bundle`**
Ringkasan profil tanpa membocorkan nilai: jumlah kata CV, jumlah jawaban `source=person`,
dan aturan pakai. Dipakai untuk memastikan Oracle melihat profil yang benar sebelum kerja dimulai.

**`preflight --jd <file>`**
Membaca job description, lalu memetakan field ATS yang kemungkinan ditanya.
Tiap field dijawab **hanya** dari profil. Yang tidak ada masuk `needs_owner` — bukan tebakan.
Ini yang mengubah "model mengisi form" jadi "model mengisi form yang sudah disetujui".

**`validate --filled <file>`**
Membandingkan apa yang benar-benar tertulis di form dengan profil.
Hasilnya tiga kemungkinan:

- `valid` — semua field pribadi cocok.
- `invalid` — ada nilai yang berbeda atau mengarang (contoh: gaji, lokasi). Ada `corrections`.
- `need_owner` — profil memang tidak punya datanya.

Artefak form — nama file CV, centangan consent, status submit, URL konfirmasi — **bukan data profil**.
Tidak boleh memicu `need_owner`. Ini dibedakan eksplisit supaya validator tidak mengganggu pemilik
untuk hal yang memang bukan urusan pemilik.

---

## Alur lengkap

```
profil lokal
   │
   ▼
[1] PREFLIGHT ──► jawaban dari profil + daftar needs_owner
   │
   ▼
[2] GATE ──► filter deterministik
   │           ├─ material & belum dijawab  → STOP, tanya pemilik
   │           └─ gap skill / sudah dijawab → dibuang, lanjut
   │
   ▼
[3] APPLY ──► Session.send() dengan aturan anti-fabrikasi aktif
   │
   ▼
[4] VALIDATE ──► valid / invalid / need_owner
   │               └─ invalid → defect, jangan dianggap berhasil
   │
   ▼
[5] EXPORT ──► hanya untuk status `submitted`
```

### Langkah 1 — Preflight
JD dibaca, profil dimuat, field diprediksi. Tujuannya bukan menebak isi form, tapi
**mengurangi ruang gerak model** sebelum browser dibuka.

### Langkah 2 — Gate
Di sinilah keputusan diambil, bukan oleh model.

| Pertanyaan | Keputusan | Alasan |
|---|---|---|
| Gaji minimum, visa, tanggal lahir, mulai kerja | **STOP — tanya pemilik** | Material, tidak boleh ditebak |
| "Berapa tahun React Router?" | **Lanjut** | Gap skill → reframing *fast adapter* |
| "Onsite 4 hari?" (sudah dijawab) | **Lanjut** | Field sudah ada di profil |
| Pertanyaan ATS umum tanpa data spesifik | **Lanjut** | Tidak ada yang perlu diputuskan pemilik |

Filter ini deterministik. Kalau model tetap memasukkan gap skill ke `needs_owner`, kode yang
membuangnya. Hasil uji: daftar pertanyaan menyusut 12 → 5 → 0 untuk gap skill teknis.

### Langkah 3 — Apply
`apply_guarded.py` memanggil `Session.send()` — jalur yang sama dengan tombol `a` di TUI.
Sebelum form diisi, aturan anti-fabrikasi dari `answers` sudah disuntikkan ke model:
dilarang menulis angka gaji yang tidak ada, dilarang memilih kota yang tidak ada di profil.

### Langkah 4 — Validate
Isian form dibandingkan lagi terhadap profil. Di sini insiden tadi tertangkap:
nama/email/phone benar, tapi gaji dan lokasi salah → `invalid`.
Lamaran seperti ini **tidak dihitung sebagai keberhasilan**, walau server mengatakan `submitted`.

### Langkah 5 — Export
Hanya `submitted` yang diekspor, lewat hook `session._ended()`.
Satu file Markdown per lamaran, pola `company_role_timestamp.md`.
Status `unconfirmed`, `blocked`, `failed`, `refused`, `invalid` → tidak diekspor.

---

## Sumber profil

Oracle tidak menyimpan data pribadi di kode. Semuanya dibaca saat runtime:

- `~/.aihawk/cv.md` — fakta dari CV.
- `~/.aihawk/data/jobs.db`, tabel `answers` dengan `source=person` — jawaban terverifikasi.
- `profile.local.json` (opsional, **di-gitignore**) — aturan khusus pemilik.

Batas gaji, status visa, notice period, dan total pengalaman sudah disimpan di DB.
Nama 2 kolom vs 3 kolom, email, phone, LinkedIn, dan tanggal lahir juga dibaca dari DB.
**Tidak ada yang di-hardcode di repo ini.**

---

## Hasil yang sudah dibuktikan

- Oracle menjawab 50 field dari profil dengan `needs_owner = 0` untuk job tanpa data baru.
- Gate STOP benar-benar menahan apply saat pertanyaan material muncul, lalu menulis `data/needs_owner.md`.
- Validasi menangkap dua kasus pengarangan gaji/lokasi oleh model form sebelum sempat dianggap sukses.
- Lamaran valid: dua company Breezy dengan `verdict=submitted` + bukti URL/screenshot + export otomatis.

---

## Pakai di mesin lain

```bash
git clone https://github.com/haidar180202/applied-ai-orchestrator.git
cd applied-ai-orchestrator
cp profile.example.json scripts/profile.local.json   # isi sesuai pemilik

./scripts/oracle.sh bundle
./scripts/oracle.sh preflight --jd jd.txt --out preflight.json
./scripts/oracle.sh validate --filled isian.txt --out validate.json

setsid uv tool run --from aihawk python -u ./scripts/apply_guarded.py &
```

Environment AIHawk dibaca otomatis dari `~/.aihawk/.env`.
Lokasi checkout AIHawk bisa ditentukan lewat `AIHAWK_DIR`.
Model: `cx/codex-auto-review` dengan fallback `cx/gpt-6-luna`.
Hindari `ag/*` dan `ocg/*` saat apply — gateway lokal rentan `CLOSE-WAIT`.

---

## Repo

`https://github.com/haidar180202/applied-ai-orchestrator`
Branch `main`. Berisi kode, template, dan dokumentasi saja.
`.env`, `profile.local.json`, `cv.md`, DB, CSV, folder `data/`, proofs, dan screenshot **sengaja di-gitignore**.
Nol kredensial dan nol data pribadi di remote.
