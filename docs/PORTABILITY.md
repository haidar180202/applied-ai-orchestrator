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
| `aihawk/exporter.py` di package | ✅ | — |
| 4 aturan guard di tabel `answers` | ✅ (dari template) | Nilai placeholder (`{{LOCATION}}`, dll.) |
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
3. Menyalin `scripts/exporter.py` ke `src/aihawk/exporter.py` bila belum ada. Kalau versi
   yang terpasang masih memakai **path export hardcoded**, installer mencadangkannya lalu
   menggantinya dengan versi portabel (`AIHAWK_EXPORT_DIR`, fallback
   `~/Documents/my-auto-apply`). Set `AIHAWK_EXPORT_DIR` bila ingin arsip lama tetap dipakai.
4. Men-seed aturan profil ke `answers` dengan `source=person` (tanpa menimpa yang sudah
   ada, kecuali `--force`).
5. Mengecek endpoint router (`/models`) tanpa mencetak API key.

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

Sembilan invariant (`doctor`):

```
[PASS] guard + export hook      — guard nyangkut di apply(), hook di _ended()
[PASS] profile rules            — 4 key aturan, source=person
[PASS] identity answers         — email + full_name, source=person
[PASS] forbidden email          — email lama tidak muncul di DB/repo
[PASS] CV upload format         — _own_cv() akan memilih original-cv.pdf
[PASS] export hook              — aihawk/exporter.py portabel (bukan path hardcoded)
[PASS] filter & scoring         — India dikecualikan, worldwide on, formula 1–5
[PASS] router reachable         — /models menjawab
[PASS] no orphan browser        — browser menempel ke AIHawk aktif, bukan orphan
```

`doctor` hanya mencetak nama key & status — tidak pernah nilai profil.

Tiga hal yang perlu diingat soal `doctor`:

- **Pemeriksaan CV meniru AIHawk.** AIHawk memakai `sorted(glob("original-cv.*"))[0]`,
  jadi kalau ada `.md` atau `.docx` yang namanya lebih dulu secara alfabet, file itulah
  yang di-upload. `doctor` FAIL bila pilihan pertama bukan `original-cv.pdf` — memperbaiki
  dengan `setup-cv` yang otomatis menghapus sisa CV lama.
- **Pemeriksaan guard memeriksa posisi, bukan cuma teks.** Guard harus berada di dalam
  badan `apply()` — setelah `answers = self.store.answers_text()` dan sebelum
  `apply_to_job()`. Guard di `mail()` (tempat `answers` bertipe `dict`), di `_is_closed()`,
  atau di ekor `apply()` semuanya FAIL. `patch_session.py` menolak menulis file bila
  posisinya salah.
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
