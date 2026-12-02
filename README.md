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

- Linux/macOS/WSL.
- Python 3.10+.
- `uv` untuk jalur utama. `get.sh` memasangnya bila belum ada.
- Router lokal aktif saat menjalankan `aio config`.

## Instalasi

### Jalur utama: satu perintah

```bash
uv tool install git+https://github.com/haidar180202/applied-ai-orchestrator
aio config      # router, folder, profil; belum menyentuh AIHawk
aio install     # patch AIHawk + seed rules
aio doctor      # 10 invariant
```

Untuk mesin tanpa `uv`, bootstrap sekali:

```bash
curl -fsSL https://raw.githubusercontent.com/haidar180202/applied-ai-orchestrator/main/get.sh | bash
```

Pin versi dengan `AIO_REF=v1.1.0`. `get.sh` hanya memasang CLI. Ia tidak membaca atau menulis
profil, tidak menambal AIHawk, dan tidak meminta secret.

### Konfigurasi

`aio config` menyimpan konfigurasi ke `~/.config/applied-ai-orchestrator/config.json` dengan
permission `600`, lalu memperbarui `~/.aihawk/.env` dengan backup. API key selalu disamarkan di
output. Jika AIHawk belum ditemukan, CLI **menawarkan** clone; tidak clone diam-diam.

```bash
aio config
aio config show
aio config path
aio config set paths.export_dir "$HOME/Documents/my-auto-apply"
```

Profil lama di DB lokal (`source=person`) dideteksi dan tidak ditanya ulang. Profil baru dapat
diisi lewat wizard; data langsung masuk DB lokal, bukan repo. `aio install` menolak jalan sebelum
`aio config` lengkap.

### Skill

`skill/SKILL.md` ikut terbawa sebagai dokumentasi referensi saat package dipasang. Namun,
`aio config` dan `aio install` **tidak** menyalin atau mengaktifkannya ke
`~/.config/opencode/skills/` secara otomatis.

Guardrail runtime tetap dijalankan oleh kode di `scripts/`, terutama:

- `profile_check.py` — validasi profil dan aturan gaji;
- `presubmit.py` — blokir typo/mismatch sebelum submit;
- `apply_guarded.py` — orkestrasi Gate A/B/C;
- `oracle.py` — analisis profil, ATS, gaji, dan verifikasi isian.

Jadi skill adalah acuan agent/operator, sedangkan proteksi aplikasi berasal dari kode yang
dijalankan. Aktivasi skill global OpenCode merupakan langkah terpisah dan manual setelah review.

### Perintah utama

| Perintah | Fungsi |
|---|---|
| `aio config` | wizard konfigurasi |
| `aio install` | patch AIHawk + seed rules |
| `aio doctor` | cek 10 invariant |
| `aio setup-cv --cv FILE.pdf` | pasang CV |
| `aio apply` | apply berjaga Gate A/B/C |
| `aio oracle <subcommand>` | teruskan ke Oracle |
| `aio status` | status config, AIHawk, profil, gate |
| `aio upgrade` | upgrade CLI lalu reapply |

Jalur lama tetap didukung: `python scripts/install.py ...`, `scripts/oracle.sh`, dan
`scripts/assist.sh`.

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

Default router model mengikuti konfigurasi lokal. `aio config` menyimpan fallback dan median model;
secret tidak masuk repo. Provider mati `ag/*` dan `ocg/*` tidak direkomendasikan. Untuk data pribadi,
gunakan model zero-retention sesuai `skills/model-routing`.

## Lisensi

Penggunaan pribadi.
