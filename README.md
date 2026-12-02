# applied-ai-orchestrator

CLI ringan untuk mengorkestrasi auto-apply AIHawk dengan **Profile Oracle**: setiap field form dijawab hanya dari profil terverifikasi, ditanya bila data kurang, divalidasi sebelum/sesudah submit, dan lamaran `submitted` diekspor otomatis ke Markdown.

> Repo ini **hanya kode**. Tidak ada API key, CV, database, riwayat lamaran, atau data pribadi yang di-commit — semuanya dibaca dari mesin lokal saat runtime.

## Isi

| File | Fungsi |
|---|---|
| `scripts/oracle.py` | Profile Oracle: `bundle` (ringkasan profil), `preflight` (prediksi field + jawaban dari profil), `validate` (cek isian vs profil), `profile-check` (audit profil), `ats-match` (skor JD vs CV + risiko ATS), `salary` (angka gaji sesuai aturan), `verify-filled` (isian vs profil, typo = block) |
| `scripts/oracle.sh` | Wrapper Oracle di environment AIHawk + NINE Router |
| `scripts/profile_check.py` | Cek deterministik: normalisasi, audit profil, exact-match field, aturan gaji, `--selftest` 17 kasus |
| `scripts/presubmit.py` | Hook pre-submit: baca field dari DOM, blokir kirim bila ada typo/mismatch |
| `scripts/assist.py` / `.sh` | Helper: `budget` (hitung token), `think` (analisis JD vs CV), `ask` (tanya ke model) |
| `scripts/apply_guarded.py` | Alur apply berjaga: Gate A (profil) → Gate B (ATS) → Gate C (isian) → apply → validate → export |
| `scripts/proof_apply.py` | Harness apply yang membuktikan satu lamaran benar-benar `submitted` |
| `scripts/exporter.py` | Exporter satu-file Markdown untuk status `submitted`; kolom **Gaji** menampilkan kata posting *dan* angka yang benar-benar dikirim |
| `scripts/install.py` | Installer portabel: patch `session.py` + `apply.py`, seed rules, setup CV, `doctor` 10 invariant |
| `scripts/patch_session.py` | Injector marker-based untuk `ORACLE_GUARD`, hook export, dan `PRE_SUBMIT_GUARD` (idempoten, gagal keras) |
| `scripts/selfcheck.py` | Uji patcher pada salinan `session.py`: posisi guard/hook, idempotensi, penolakan salah tempat |
| `config/rules.example.json` | Template aturan guard + aturan gaji (range/remote/overseas) dengan placeholder |
| `config/aihawk.example.yaml` | Referensi router/filter/scoring (tanpa secret) |
| `docs/PORTABILITY.md` | Panduan pasang di device baru, tiga gate, aturan gaji, 10 invariant `doctor` |
| `profile.example.json` | Template aturan pribadi — salin ke `profile.local.json` (di-ignore) |

## Prasyarat

- AIHawk terpasang (cek `aihawk --version`) dan `~/.aihawk/` berisi `.env`, `cv.md`, `data/jobs.db`.
- NINE Router aktif di `ORCAROUTER_BASE_URL` (default `http://localhost:20128/v1`).
- Jawaban profil disimpan di `jobs.db` dengan `source=person` — **bukan** di repo ini.
- `uv` tersedia (wrapper memakai `uv tool run --from aihawk`).

## Instalasi

```bash
git clone https://github.com/haidar180202/applied-ai-orchestrator.git
cd applied-ai-orchestrator
cp profile.example.json profile.local.json      # lalu isi semua YOUR_...

export NINE_ROUTER_URL="http://localhost:20128/v1"
export NINE_ROUTER_KEY="..."                    # jangan ditulis ke repo
export AIHAWK_EXPORT_DIR="$HOME/Documents/my-auto-apply"

python scripts/install.py install               # patch session.py + apply.py + seed rules
python scripts/install.py setup-cv --cv "$HOME/CV.pdf"
python scripts/install.py doctor                # 10 invariant PASS/FAIL
```

`profile.local.json`, `.env`, `cv.md`, `*.db`, `*.csv`, dan folder `data/` **sengaja di-gitignore**.
Panduan lengkap device baru: [`docs/PORTABILITY.md`](docs/PORTABILITY.md).

## Pemakaian

```bash
# 1. Ringkasan profil (aman, tanpa nilai rahasia)
./scripts/oracle.sh bundle

# 2. Prediksi field form dari job description → JSON + daftar needs_owner
./scripts/oracle.sh preflight --jd path/ke/jd.txt --out hasil_preflight.json

# 3. Validasi isian form vs profil → valid | invalid | need_owner
./scripts/oracle.sh validate --filled path/ke/what_was_filled.txt --out hasil_validate.json

# 4. Tiga gate + gaji
./scripts/oracle.sh profile-check --out hasil_profil.json          # Gate A: profil siap?
./scripts/oracle.sh ats-match --jd path/ke/jd.txt --location "Dubai, UAE" --out hasil_ats.json
./scripts/oracle.sh median --role "Full Stack Developer" --country Thailand   # median negara (model khusus)
./scripts/oracle.sh salary-plan --jd path/ke/jd.txt --location "Bangkok, TH" --role "Full Stack Developer"
./scripts/oracle.sh verify-filled --filled path/ke/filled.txt --out hasil_verify.json
python scripts/profile_check.py --selftest                          # 33 kasus, harus hijau

# 5. Helper
./scripts/assist.sh budget --file cv.md
./scripts/assist.sh think --jd path/ke/jd.txt

# 6. Apply berjaga (jalankan terpisah; log ke ~/.aihawk/data/guarded_apply.log)
setsid uv tool run --from aihawk python -u ./scripts/apply_guarded.py &
```

`apply_guarded.py` menjalankan **Gate A → B → C** sebelum apply:

- **A** — profil tidak konsisten → STOP, tulis `data/needs_owner.md`.
- **B** — skor `weak` (< 55) → SKIP job. `AIHAWK_FORCE_FIT=1` untuk memaksa.
- **C** — isian tidak cocok dengan profil → blokir. Di form nyata, `presubmit.py`
  membaca DOM dan menolak kirim bila `Haidar` tertulis `Aidar`.

Gaji tidak ditebak model form: range posting → maksimum; remote → floor; onsite luar negeri →
median negara dari model terpisah (`oracle median`), dan **floor Rp 19.000.000 THP selalu menang**.
Uji satu lamaran: `AIHAWK_MAX_JOBS=1`, tambah `AIHAWK_DRY_RUN=1` untuk latihan tanpa kirim.

## Prinsip

1. **Zero fabrication** — Oracle hanya menjawab dari profil; tidak mengarang tahun, perusahaan, metrik, atau skill.
2. **Need-owner gate** — data material yang absen (gaji, visa, tanggal lahir, dll.) menghentikan alur dan ditanyakan ke pemilik, bukan ditebak model.
3. **Fast-adapter reframing** — gap skill teknis diakui jujur, bukan diklaim sebagai pengalaman.
4. **Validasi dua arah** — isian dicek sebelum submit (Gate C + hook pre-submit) dan sesudah submit (`verify-filled`). Typo pada nama/email/telepon = blokir, bukan peringatan.
5. **Gaji dari aturan, bukan perasaan** — range posting → angka maksimum; remote → floor IDR THP; onsite luar negeri → median pasar.
6. **Submitted only** — yang dianggap berhasil hanya status `submitted`; `unconfirmed`/`blocked`/`failed` tidak dihitung dan tidak diekspor.

## Model

Default `cx/codex-auto-review`, fallback `cx/gpt-6-luna`. Bisa diubah lewat env `AIHAWK_FALLBACK_MODELS`. Hindari `ag/*` dan `ocg/*` saat apply — rentan `CLOSE-WAIT`/timeout pada gateway lokal.

## Lisensi

Penggunaan pribadi.
