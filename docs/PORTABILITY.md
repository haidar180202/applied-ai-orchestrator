# Portabilitas — Pasang di Device Baru

Tujuan: clone repo ini di mesin mana pun, jalankan satu installer, dan perilakunya
sama dengan mesin asal — guard anti-fabrikasi aktif, aturan profil ter-seed, hook export
jalan, CV terpasang benar, dan router terverifikasi.

> **Prinsip:** repo publik hanya berisi *pola*. Nilai pribadi (email, telepon, tanggal lahir,
> gaji, lokasi) tidak pernah ikut ter-commit. Isi sekali di `profile.local.json` yang
> di-gitignore, lalu installer yang menyuntikkannya ke database lokal.

---

## Yang otomatis vs yang diisi pemilik

| Bagian | Otomatis oleh installer | Diisi pemilik (sekali) |
|---|---|---|
| Patch `ORACLE_GUARD` di `session.py` | ✅ | — |
| Hook export Markdown di `session._ended()` | ✅ | — |
| Pre-submit check di `apply.py` + `presubmit.py`/`profile_check.py` | ✅ | — |
| `aihawk/exporter.py` di package | ✅ | — |
| 4 aturan guard + aturan gaji di tabel `answers` | ✅ (dari template) | Nilai placeholder (`{{LOCATION}}`, `{{MIN_SALARY}}`) |
| Identitas (nama, email, telepon, LinkedIn, DOB) | — | `profile.local.json` |
| Gaji minimum, kewarganegaraan, notice, pengalaman | — | `profile.local.json` |
| CV yang di-upload | — | `setup-cv --cv /path/CV.pdf` |
| Router URL / API key | — | environment |

---

## Langkah device baru

### 1. Clone & prasyarat

```bash
git clone https://github.com/haidar180202/applied-ai-orchestrator.git
cd applied-ai-orchestrator
```

Prasyarat: AIHawk terpasang, `~/.aihawk/` berisi `.env` + `cv.md` + `data/jobs.db`,
dan `uv` tersedia.

### 2. Isi profil

```bash
cp profile.example.json profile.local.json
# edit profile.local.json: ganti semua YOUR_... dengan data asli
```

`profile.local.json` sudah masuk `.gitignore`. Jangan pernah commit file ini.

### 3. Set environment

```bash
export NINE_ROUTER_URL="http://localhost:20128/v1"
export NINE_ROUTER_KEY="..."                 # jangan ditulis ke file repo
export AIHAWK_EXPORT_DIR="$HOME/Documents/my-auto-apply"
export AIHAWK_DIR="$HOME/tools/Jobs_Applier_AI_Agent_AIHawk"
export AIHAWK_FORBIDDEN_EMAIL="old-email@example.com"   # opsional, untuk doctor
```

### 4. Install

```bash
# lihat rencana tanpa menulis apa pun
python scripts/install.py install --dry-run

# pasang
python scripts/install.py install
```

Yang dilakukan:

1. Menyuntik `# BEGIN/END ORACLE_GUARD` ke dalam `apply()` — tepat setelah
   `answers = self.store.answers_text()`. **Bukan** setelah
   `answers = self.store.answers()`: baris itu milik `mail()` dan berisi `dict`,
   menambahkan teks di sana akan merusak `mail()`. Installer gagal keras bila
   anchor `answers_text()` tidak ditemukan tepat satu kali.
2. Menyuntik `# BEGIN/END EXPORT_HOOK` ke `_ended()` sebelum `return outcome`.
3. Menyuntik `# BEGIN/END PRE_SUBMIT_GUARD` ke `run_on_page()` di `apply.py`, tepat
   sebelum `submit_and_verify()` dipanggil. Sebelum form dikirim, nilai yang terbaca dari
   halaman dibandingkan dengan profil: typo seperti `Haidar` → `Aidar` memblokir pengiriman,
   bukan sekadar memberi peringatan. Installer juga menyalin `presubmit.py` dan
   `profile_check.py` ke `src/aihawk/` supaya hook itu bisa jalan. Set
   `AIHAWK_PRE_SUBMIT_CHECK=0` untuk mematikan check pada satu run.
4. Menyalin `scripts/exporter.py` ke `src/aihawk/exporter.py` bila belum ada. Kalau versi
   yang terpasang masih memakai **path export hardcoded**, installer mencadangkannya lalu
   menggantinya dengan versi portabel (`AIHAWK_EXPORT_DIR`, fallback
   `~/Documents/my-auto-apply`). Set `AIHAWK_EXPORT_DIR` bila ingin arsip lama tetap dipakai.
5. Men-seed aturan profil ke `answers` dengan `source=person` (tanpa menimpa yang sudah
   ada, kecuali `--force`).
6. Mengecek endpoint router (`/models`) tanpa mencetak API key.

Patch bersifat **idempoten**: dijalankan dua kali tidak menggandakan blok. Sebelum menulis,
file asli dicadangkan ke `session.py.bak-<timestamp>`.

### 5. Pasang CV

```bash
python scripts/install.py setup-cv --cv "$HOME/CV.pdf"
```

Ini menaruh `~/.aihawk/data/cvs/original-cv.pdf`, menghapus `original-cv.md` yang
bisa membuat AIHawk meng-upload format salah, dan menulis `cv-name.txt`. Header file
diperiksa: file yang berekstensi `.pdf` tapi bukan PDF asli ditolak.

### 6. Verifikasi

```bash
python scripts/install.py doctor
```

Sepuluh invariant (`doctor`):

```
[PASS] guard + export hook      — guard nyangkut di apply(), hook di _ended()
[PASS] profile rules            — 4 key aturan + aturan gaji, source=person
[PASS] identity answers         — email + full_name, source=person
[PASS] forbidden email          — email lama tidak muncul di DB/repo
[PASS] CV upload format         — _own_cv() akan memilih original-cv.pdf
[PASS] pre-submit check         — presubmit.py + profile_check.py ada, guard sebelum kirim
[PASS] export hook              — aihawk/exporter.py portabel (bukan path hardcoded)
[PASS] filter & scoring         — India dikecualikan, worldwide on, formula 1–5
[PASS] router reachable         — /models menjawab
[PASS] no orphan browser        — browser menempel ke AIHawk aktif, bukan orphan
```

`doctor` hanya mencetak nama key & status — tidak pernah nilai profil.

Empat hal yang perlu diingat soal `doctor`:

- **Pemeriksaan CV meniru AIHawk.** AIHawk memakai `sorted(glob("original-cv.*"))[0]`,
  jadi kalau ada `.md` atau `.docx` yang namanya lebih dulu secara alfabet, file itulah
  yang di-upload. `doctor` FAIL bila pilihan pertama bukan `original-cv.pdf` — memperbaiki
  dengan `setup-cv` yang otomatis menghapus sisa CV lama.
- **Pemeriksaan guard memeriksa posisi, bukan cuma teks.** Guard harus berada di dalam
  badan `apply()` — setelah `answers = self.store.answers_text()` dan sebelum
  `apply_to_job()`. Guard di `mail()` (tempat `answers` bertipe `dict`), di `_is_closed()`,
  atau di ekor `apply()` semuanya FAIL. `patch_session.py` menolak menulis file bila
  posisinya salah.
- **Pre-submit check juga diperiksa posisinya.** `doctor` FAIL bila hook tidak berada di
  `run_on_page()`, atau jika letaknya bukan di antara cabang `if trial:` dan
  `submit_and_verify()`. Tanpa posisi yang benar, check bisa berjalan setelah form telanjur
  dikirim.
- **`--dry-run` tidak pernah menulis.** `python scripts/install.py doctor --dry-run --mark-invalid`
  hanya melaporkan berapa baris `All Cares` yang akan ditandai.

### 6b. Uji patcher tanpa menyentuh library

Kalau mau memastikan patcher bekerja sebelum menyentuh checkout, jalankan pada salinan:

```bash
python scripts/selfcheck.py --aihawk-dir "$HOME/tools/Jobs_Applier_AI_Agent_AIHawk"
```

Perintah ini menyalin `session.py` ke direktori sementara, mem-patch, lalu memeriksa 12 hal:
guard ada di dalam `apply()` dan sebelum `apply_to_job()`, `mail()` tidak berubah,
hasil parse valid, jalankan kedua tidak menggandakan blok, dan setiap penempatan yang
salah (di `mail()`, di `_is_closed()`, di ekor `apply()`, hook di `_record()`) ditolak.
Library asli tidak disentuh.

Kalau struktur upstream tidak punya method terkait (mis. tanpa `_is_closed()`), check itu
dilaporkan `SKIP`, bukan `PASS` — jadi ringkasannya selalu jujur soal apa yang benar-benar
diuji. Ringkasan wajib 12 baris; kalau ada yang hilang, perintah keluar dengan status 1.
Butuh checkout yang **belum** dipatch, baik bertanda `# BEGIN ORACLE_GUARD` maupun patch
lama tanpa marker — keduanya ditolak dengan pesan jelas.

Kalau job lama perlu ditandai ulang (mis. hasil fabrikasi), jalankan:

```bash
python scripts/install.py doctor --mark-invalid
```

Perintah ini **hanya** menyentuh baris `company = 'All Cares'`. Lamaran valid lain
(tidak cocok dengan nama itu) tidak diubah.

### 7. Pakai

```bash
# TUI
aihawk

# atau alur berjaga
setsid uv tool run --from aihawk python -u ./scripts/apply_guarded.py &
tail -f ~/.aihawk/data/guarded_apply.log
```

Alur tetap: **preflight → gate → apply → validate → export**. Hanya `submitted` yang
dianggap berhasil dan diekspor.

---

## Tiga gate sebelum lamaran dianggap layak

Sebelum form dikirim, `apply_guarded.py` menjalankan tiga gate. Masing-masing punya satu
pertanyaan dan satu jawaban yang jelas — bukan "model merasa sudah benar".

| Gate | Pertanyaan | Alat | Gagal = |
|---|---|---|---|
| **A — Profil** | Apakah data kanonik lengkap dan konsisten? | `profile_check.audit_profile` + `oracle profile-check` | STOP, tulis `data/needs_owner.md` |
| **B — Kecocokan** | Apakah JD benar-benar cocok dengan CV? | `oracle ats-match` | `weak` → SKIP job |
| **C — Isian** | Apakah yang diisi persis data profil (bukan typo/fabrikasi)? | `profile_check.verify_fields` + `presubmit.py` | `invalid` → blokir kirim |

Hasil ketiganya di DB lokal (`tmp_profile_check.json`, `tmp_ats.json`, `tmp_validate.json`)
dan log `~/.aihawk/data/guarded_apply.log`. Tidak ada nilai profil yang dicetak ke terminal.

### Gate A — profil kanonik

Sumber kebenaran: `answers` di `jobs.db` (`source='person'` menang, `source='cv'` mengisi
gap seperti `location`) + `cv.md`. Pemeriksaan deterministik dulu; AI hanya membaca field
yang ditandai `ai_review` (mis. dua tanggal lahir yang berbeda). Kalau AI tidak tersedia,
verdict tetap sah — hanya `needs_owner` yang bertambah.

```bash
./scripts/oracle.sh profile-check --out tmp_profile_check.json
# stdout: "profile-check: ready|invalid|need_owner"
```

Yang dicek: field wajib (`first_name`, `last_name`, `full_name`, `email`, `phone`,
`location`), placeholder `YOUR_*`, format email, panjang telepon internasional, konsistensi
`full_name` vs bagian nama, dan ada/tidaknya `salary_minimum_idr`.

### Gate B — kecocokan JD vs CV + risiko ATS

```bash
./scripts/oracle.sh ats-match --jd jd.txt --location "Dubai, UAE" --out tmp_ats.json
# stderr: "ats-match: 61.3/100 (borderline) | missing critical: 2"
```

- `must_have` dan `nice_to_have` diekstrak dari JD; tiap `matched` **wajib** menyertakan
  kutipan verbatim dari CV. Klaim tanpa bukti dibuang dan dicatat sebagai risiko.
- Skor = `0.65 × must_ratio + 0.25 × nice_ratio + 0.10`. Band: `strong` ≥ 75,
  `borderline` ≥ 55, `weak` < 55. `weak` = SKIP, kecuali `AIHAWK_FORCE_FIT=1`.
- `reframes` hanya untuk skill adjacent yang punya bukti di CV — mis. "GraphQL di CV" bisa
  menjawab "REST/API", tapi tidak pernah mengarang tahun, perusahaan, gelar, atau metrik.
- `risks` menyebut gap yang tidak bisa ditutup jujur. **ATS bukan jaminan lolos** — ini skor
  + bukti, bukan prediksi kelulusan.

Karena gate ini memakai model, biayanya nyata: satu panggilan per job. Batch kecil dulu.

### Gate C — validasi isian (anti-typo, anti-fabrikasi)

Dua lapis:

1. **Preflight** (`apply_guarded.py`): jawaban prediksi dari `preflight` dibandingkan dengan
   profil lewat `verify_fields`. Nilai yang tidak cocok menghentikan job sebelum apply.
2. **Pre-submit hook** (`presubmit.py`, dipasang di `apply.py`): setelah form siap dan
   selector kirim diketahui, field **dibaca dari DOM** (`browser_evaluate`), lalu dibandingkan
   dengan profil. `Haidar` → `Aidar` **memblokir** pengiriman (`profile_mismatch`), bukan
   sekadar warning. Set `AIHAWK_PRE_SUBMIT_CHECK=0` untuk mematikan pada satu run.

Aturan banding untuk field personal: **exact setelah normalisasi aman** (huruf, aksen,
spasi, tanda baca, prefix telepon `0…`/`62…`). Kemiripan ≥ 0.86 hanya dipakai untuk
*medeteksi* typo (`TYPO_SUSPECT`), tidak pernah untuk mengoreksi otomatis. Email dan telepon
selalu exact — satu digit beda = `MISMATCH`..file CV, consent, checkbox, dan tombol bukan
data profil, jadi tidak memicu mismatch.

Sesudah submit (`status=submitted`), catatan "What was filled" dibaca dari DB dan diverifikasi
lagi dengan `oracle verify-filled`. Kalau `invalid`, lamaran **dilaporkan ke pemilik**, bukan
dianggap sukses.

### Aturan gaji

`profile_check.salary_expectation()` memutuskan angka, bukan model:

| Situasi | Ekspektasi | Batas |
|---|---|---|
| Posting menyebut range min–max | **angka maksimum** range itu | di bawah max = `invalid`; di atas max = `warn` |
| Fully remote, tanpa range | `salary_minimum_idr` (floor) | < floor = `invalid`; mata uang wajib IDR |
| Onsite di luar Indonesia | **median tengah negara tujuan**, diminta ke model khusus | kalau ekuivalen IDR < floor, floor yang dipakai |
| Onsite dalam negeri tanpa data | `need_ai` | minta median, jangan menebak |

Aturan floor tidak pernah kalah: **Rp 19.000.000 THP adalah batas bawah mutlak.** Kalau median lokal
negara tujuan ternyata di bawah itu setelah dikonversi, sistem memakai floor dalam IDR, bukan angka lokal.

Median diminta lewat model terpisah (`oracle median`, `AIHAWK_MEDIAN_MODEL`), bukan dari model yang
mengisi form:

```bash
./scripts/oracle.sh median --role "Full Stack Developer" --country Thailand --seniority "2-3 years"
# -> {currency: THB, min: 45000, median: 60000, max: 80000, median_idr: 27000000, basis: ...}

./scripts/oracle.sh salary-plan --jd jd.txt --location "Bangkok, TH" --role "Full Stack Developer"
# -> expected 60000 THB, source market_median (atau market_median_floor)
```

Suhu model dipin ke 0 supaya angkanya stabil antar run. Untuk job berjalan, aturan gaji khusus job
(`_field_rule_salary_this_job`) dipasang sebelum preflight lalu dihapus setelah apply, sehingga model
form menulis angka yang sama dengan rencana — termasuk alasan kenaikan gaji (standar negara tujuan +
biaya hidup) tanpa pernah turun di bawah floor.

### Arsip lamaran mencatat angka yang benar-benar dikirim

Posting yang tidak menyebut gaji tidak boleh membuat arsip terbaca seolah tidak ada angka yang
dikirim. `apply_guarded.py` menaruh nilai final di `AIHAWK_SALARY_LABEL` sebelum apply, dan
`exporter.py` menuliskannya di samping kata posting:

```
- **Gaji**: Not disclosed / Negotiable | diisi: 80,000 THB/bulan (median lokal)
- **Gaji**: Salary: THB 60,000 - 90,000 per month | diisi: 80,000 THB/bulan (median lokal)
```

Label mengikuti sumber aturan supaya bisa diaudit: `median lokal`, `floor; median lokal di bawah
floor`, `maksimum range posting`, atau `floor remote`.

Pembacaan angka sengaja konservatif: `3-5 years` **bukan** range uang. Range hanya sah bila
ada simbol mata uang (`Rp`, `$`, `€`, …) atau kata skala (`juta`, `jt`, `k`, `million`).
Estimasi median dari model diberi label sumbernya di JSON supaya bisa diaudit.

### Bukti cepat (tanpa menyentuh DB asli)

```bash
# 33 kasus: nama, email, telepon, range max, remote floor, median overseas,
# currency THB, advisory fields, dan floor yang selalu menang
python scripts/profile_check.py --selftest

# patcher pada salinan apply.py (tidak menyentuh library)
python scripts/patch_session.py --file /tmp/apply.py --dry-run
```

`--selftest` wajib hijau sebelum commit yang menyentuh `profile_check.py`. Test suite-nya
mencakup `Haidar`/`Aidar` (typo → `TYPO_SUSPECT` → `invalid`), email berbeda, telepon beda
satu digit, posting range, remote di bawah floor, median overseas, mata uang THB, serta
field advisory (preferred location, work authorization, alasan gaji) yang tidak boleh memblokir.

### Uji satu lamaran, bukan delapan

```bash
AIHAWK_MAX_JOBS=1 AIHAWK_DRY_RUN=1 AIHAWK_PRE_SUBMIT_LOG=1 \
  uv tool run --from aihawk python -u scripts/apply_guarded.py
```

Dry run mengisi form, menjalankan pre-submit check, lalu berhenti tanpa mengirim. Setelah itu
jalankan tanpa `AIHAWK_DRY_RUN` untuk mengirim satu lamaran. `AIHAWK_PRE_SUBMIT_LOG=1` menulis
satu baris `ok=... fields=N checked=N` ke `~/.aihawk/data/presubmit.log` — tanpa nilai pribadi.

---

## Setelah AIHawk upgrade

Upstream bisa menggeser anchor. Jalankan:

```bash
python scripts/install.py reapply
python scripts/install.py doctor
```

Kalau anchor tidak ditemukan, `patch_session.py` **gagal keras** dengan pesan jelas —
tidak menulis file setengah jadi. Periksa `session.py` manual, lalu sesuaikan anchor
di `scripts/patch_session.py` bila struktur upstream berubah.

---

## Troubleshooting

| Gejala | Penyebab | Tindakan |
|---|---|---|
| `patch failed: anchor expected exactly 1 match` | `session.py` upstream berubah | Bandingkan manual, update regex anchor, jalankan `reapply` |
| `answers` kosong / aturan tidak ter-seed | `profile.local.json` belum diisi | Isi placeholder, `install` (tanpa `--force` tetap mengisi yang kosong) |
| Doctor: `missing original-cv.pdf` | CV belum dipasang | `setup-cv --cv ...` |
| Doctor: `remove ... original-cv.md` | Sisa CV lama | Hapus file itu atau jalankan `setup-cv` lagi |
| Apply gagal di `careers-page.com` | Form situs rusak (upload disembunyikan) | Pindah job; jangan ulangi |
| Model 403 / reset | Rate limit gateway | Ganti model sehat (`cx/codex-auto-review`, `cx/gpt-6-luna`) |

---

## Keamanan

- `profile.local.json`, `.env`, `cv.md`, `*.db`, `*.csv`, `data/`, `proofs/`, `screenshots/`,
  `exports/` sudah di-gitignore.
- Installer tidak mencetak nilai profil atau API key.
- Scan PII/token sebelum commit:

```bash
grep -rnIE "YOUR_REAL_PHONE|YOUR_REAL_EMAIL|ghp_|sk-" \
  --exclude-dir=.git . || echo "bersih"
```
