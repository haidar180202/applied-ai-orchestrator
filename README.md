# applied-ai-orchestrator

CLI ringan untuk mengorkestrasi auto-apply AIHawk dengan **Profile Oracle**: setiap field form dijawab hanya dari profil terverifikasi, ditanya bila data kurang, divalidasi sebelum/sesudah submit, dan lamaran `submitted` diekspor otomatis ke Markdown.

> Repo ini **hanya kode**. Tidak ada API key, CV, database, riwayat lamaran, atau data pribadi yang di-commit — semuanya dibaca dari mesin lokal saat runtime.

## Isi

| File | Fungsi |
|---|---|
| `scripts/oracle.py` | Profile Oracle: `bundle` (ringkasan profil), `preflight` (prediksi field + jawaban dari profil), `validate` (cek isian vs profil) |
| `scripts/oracle.sh` | Wrapper Oracle di environment AIHawk + NINE Router |
| `scripts/assist.py` / `.sh` | Helper: `budget` (hitung token), `think` (analisis JD vs CV), `ask` (tanya ke model) |
| `scripts/apply_guarded.py` | Alur apply berjaga: preflight → gate → apply → validate → export |
| `scripts/proof_apply.py` | Harness apply yang membuktikan satu lamaran benar-benar `submitted` |
| `scripts/exporter.py` | Exporter satu-file Markdown untuk status `submitted` |
| `scripts/install.py` | Installer portabel: patch guard, seed rules, setup CV, `doctor` |
| `scripts/patch_session.py` | Injector marker-based untuk `ORACLE_GUARD` + hook export (idempoten) |
| `scripts/selfcheck.py` | Uji patcher pada salinan `session.py`: posisi guard/hook, idempotensi, penolakan salah tempat |
| `config/rules.example.json` | Template 4 aturan guard dengan placeholder |
| `config/aihawk.example.yaml` | Referensi router/filter/scoring (tanpa secret) |
| `docs/PORTABILITY.md` | Panduan pasang di device baru + 9 invariant `doctor` |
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

python scripts/install.py install               # patch guard + hook + seed rules
python scripts/install.py setup-cv --cv "$HOME/CV.pdf"
python scripts/install.py doctor                # 9 invariant PASS/FAIL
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

# 4. Helper
./scripts/assist.sh budget --file cv.md
./scripts/assist.sh think --jd path/ke/jd.txt

# 5. Apply berjaga (jalankan terpisah; log ke ~/.aihawk/data/guarded_apply.log)
setsid uv tool run --from aihawk python -u ./scripts/apply_guarded.py &
```

## Prinsip

1. **Zero fabrication** — Oracle hanya menjawab dari profil; tidak mengarang tahun, perusahaan, metrik, atau skill.
2. **Need-owner gate** — data material yang absen (gaji, visa, tanggal lahir, dll.) menghentikan alur dan ditanyakan ke pemilik, bukan ditebak model.
3. **Fast-adapter reframing** — gap skill teknis diakui jujur, bukan diklaim sebagai pengalaman.
4. **Validasi dua arah** — isian dicek sebelum.submit (preflight) dan sesudah submit (validate).
5. **Submitted only** — yang dianggap berhasil hanya status `submitted`; `unconfirmed`/`blocked`/`failed` tidak dihitung dan tidak diekspor.

## Model

Default `cx/codex-auto-review`, fallback `cx/gpt-6-luna`. Bisa diubah lewat env `AIHAWK_FALLBACK_MODELS`. Hindari `ag/*` dan `ocg/*` saat apply — rentan `CLOSE-WAIT`/timeout pada gateway lokal.

## Lisensi

Penggunaan pribadi.
