---
name: ai-hawk-cv-tailor-and-router-orchestrator
description: >
  Validates and automatically installs feder-cr/Jobs_Applier_AI_Agent_AIHawk if missing,
  configures local NINE Router integration with tiered model routing (GPT-6.0 / CX-SOL default
  and ChatGPT / CX-Astra 6.0 for complex edge cases), analyzes job requirements against the
  candidate's base CV to identify skill gaps, generates a tailored CV document, and prepares
  or triggers the installed auto-apply workflow for target roles.
  Use this skill whenever the user wants to auto-apply to jobs, tailor a CV/resume for a job description,
  set up AIHawk job applier, configure NINE Router for job automation, analyze skill gaps against a JD,
  or run any LinkedIn/multi-platform auto-apply workflow. Also use when the user wants proof that an
  application was truly submitted (not just marked 'sent' in the TUI), needs the CV upload format fixed
  for ATS forms, or needs identity/contact answers wired into AIHawk.
---

# AIHawk Auto-Apply Orchestrator, NINE Router Configurator & Tailored CV Generator

## Core Target Repository & Model Routing Defaults
- **Target Auto-Apply Repository**: `https://github.com/feder-cr/Jobs_Applier_AI_Agent_AIHawk.git`
- **Default Local Install Path**: `./tools/Jobs_Applier_AI_Agent_AIHawk` (or user-specified)
- **Local LLM Gateway**: **NINE Router** — read existing local config, base URL, API key/auth, and model aliases from local env/config files. Never hardcode secrets.
- **Model Routing Policy**:
  - **Standard tasks** (JD parsing, skill matching, CV bullet tailoring, config formatting): NINE Router → **GPT-6.0 / CX-SOL**
  - **Complex / high-stakes edge cases** (deep skill-gap remediation, ambiguous screening questions, tricky ATS form logic, conflict resolution, retries after failure): NINE Router → **ChatGPT / CX-Astra 6.0**

## Inputs Expected
- **Base CV**: file path or raw text (plus optional master experience/project notes)
- **Job Requirement**: title, platform(s), JD text, or search criteria
- **NINE Router / env context** *(optional)*: local config path, custom install dir, dry-run vs. apply preference

## Execution Protocol

### Phase 1 — Repository Validation & Auto-Installation
1. Check whether `Jobs_Applier_AI_Agent_AIHawk` exists at expected local path.
2. **Missing**: Clone repo → inspect `README.md`, `requirements.txt`, `pyproject.toml`, config templates → set up venv/pip → verify CLI entrypoints.
3. **Present**: Check git status/remote, verify key config files exist.

### Phase 2 — NINE Router Discovery & Model Tier Configuration
1. Detect NINE Router config (env vars, local config files, ports, endpoints, active router settings).
2. Map **GPT-6.0 / CX-SOL** as default model for standard steps.
3. Map **ChatGPT / CX-Astra 6.0** as escalation model for complex/edge cases.
4. Wire model mapping into AIHawk config — no raw secrets in tracked files or output.

### Phase 3 — Job Requirement Extraction & CV Skill Gap Analysis
1. Extract from JD: core skills, tools, frameworks, domain knowledge, years/level, nice-to-haves, responsibilities.
2. Classify each requirement vs. Base CV:
   - **Matched**: directly supported by existing experience/skills
   - **Needs Reframing / Adjacent**: real experience exists, wording/emphasis needs alignment
   - **Skill Gap (Missing)**: not in CV — report explicitly, never fabricate

### Phase 4 — Tailored CV & Application Document Generation
1. Generate requirement-aligned CV (structured Markdown/text, export-ready):
   - Align summary, skills order, experience bullets to target role terminology and priorities
   - Factual accuracy: **never invent** companies, roles, dates, degrees, certs, tools, or metrics
2. Append **Skill Gap & Tailoring Notes** section: gaps found, reframing decisions, suggested proof points/learning items.

### Phase 5 — Auto-Apply Configuration & Execution Handoff
1. Prepare job criteria, platform selection, tailored CV reference, screening params aligned with AIHawk setup.
2. **If shell execution available and user explicitly requests run now**:
   - Pre-flight checks (config validity, browser/session readiness, rate/review settings)
   - Execute repo workflow with prepared params
3. **Otherwise**: Deliver Skill Gap Report + Tailored CV + NINE Router Routing Summary + Exact Run Command/Config.

## Phase 6 — Proof of Submit (the only thing that counts)
A lamaran dianggap **benar-benar terkirim** hanya bila `status == 'submitted'` di `jobs.db`.
Jangan pernah melaporkan `sent` dari TUI sebagai bukti. Status lain:

| Status | Arti |
|---|---|
| `submitted` | Halaman mengonfirmasi — **nyata kekirim** |
| `unconfirmed` | Tombol diklik, tapi tanpa bukti konfirmasi |
| `blocked` / `failed` / `refused` | Tidak kekirim |

Verifikasi wajib baca 4 sumber, bukan log:
1. `jobs.db` → `status`, `verdict`, `verdict_evidence`, `final_url`, `screenshot`, `sent_at`
2. `applied.csv` → baris dengan `Status=submitted` + `What the page said`
3. File screenshot (jika ada)
4. Export Markdown ringan di folder dokumen Bos

Jalankan lewat jalur yang sama seperti tombol `a` di TUI:
`Session(ws).send([item], log, begin, done, note)` → `done(it, out)` memberi `out.status` dan `out.proof`.

## Phase 7 — Upload Format Fix (critical, learned the hard way)
AIHawk mengirim **dua hal berbeda** yang sering tertukar:
- **Teks untuk model** → `~/.aihawk/cv.md` (dari parsing resume; `.md` dipakai model untuk mengisi form)
- **File yang di-upload ke form** → `~/.aihawk/data/cvs/original-cv.*` (dipilih `_own_cv()`, sorted glob → `kept[0]`)

Mayoritas ATS **menolak `.md`** (hanya terima PDF/DOC/DOCX/RTF). Gejala:
`note = "Resume rejected: site accepts PDF, DOC, DOCX, RTF only; provided file is .md"`

Perbaikan:
```bash
CVS=~/.aihawk/data/cvs
cp "/path/CV.pdf" "$CVS/original-cv.pdf"     # PDF paling ATS-friendly
rm -f "$CVS/original-cv.md"                   # WAJIB: kalau ada, _own_cv() tetap pilih .md
printf '%s' "NamaCV.pdf" > "$CVS/cv-name.txt"
```
Verifikasi: `Session(ws)._own_cv()` harus menunjukkan `.pdf`.
**Jangan** mengubah `cv.md` — parsing tetap pakai itu.

Catatan: ada situs yang tetap `blocked` walau PDF sudah benar, karena form-nya sendiri rusak
(contoh: `careers-page.com`, input upload disembunyikan / label "Choose file" non-fungsi).
Itu bukan salah konfigurasi → pindah ke job lain, jangan diulang-ulang.

## Phase 8 — Identity Fields (source=person, prioritas tertinggi)
AIHawk tidak punya kolom nama tetap; model membaca `answers` sebagai baris `name: value`
dari `store.answers_text()`. Simpan key eksplisit dengan `source='person'` agar tidak ditimpa
CV saat `install_resume()` jalan (`source='cv'`):

| Key | Sumber nilai |
|---|---|
| `first_name`, `middle_name`, `last_name` | `answers source=person` |
| `full_name` | `answers source=person` |
| `first_name_no_middle`, `last_name_no_middle` | `answers source=person` |
| `phone`, `email`, `linkedin`, `date_of_birth` | `answers source=person` |

Nilai asli **tidak ditulis di repo**. Isi lewat AIHawk TUI (`e` → Settings) atau
`store.set_answer(name, value, source="person")` di mesin pemilik.

Aturan nama: form 3 kolom → `first_name` / `middle_name` / `last_name`. Form 2 kolom (First+Last) →
First = `first_name_no_middle`, Last = `last_name_no_middle`.
Skill gap (misal Next.js) diframing sebagai **fast adapter**, TIDAK mengarang pengalaman.
Email lama yang tidak terdaftar di `answers` harus tetap absent dari semua file & DB.

## Phase 9 — Thinking, Clarification & Input-Budget Awareness
Agent **tidak boleh** hanya menjadi eksekutor. Sebelum dan selama auto-apply, lakukan reasoning,
bertanya bila perlu, dan sadar berapa besar input yang dikirim ke model.

### 9.1 Thinking mode (reasoning, bukan eksekutor buta)
Untuk setiap JD, jalankan reasoning pass dulu memakai model eskalasi **ChatGPT / CX-Astra 6.0**
(NINE Router). Prompt minimal:
> "Analyze this job description against the candidate's CV. List: (1) matched skills,
> (2) gaps, (3) reframing strategy, (4) three risks, (5) any question you need answered
> before applying. Do not invent experience."

Simpan hasilnya ke `~/.aihawk/data/thinking/<slug>.md`. **Jangan apply** sebelum pertanyaan
material (gaji, visa/lokasi, level, ketersediaan) dijawab oleh Owner Team / Bos Haidar.

### 9.2 Clarification ke Bos
Kalau ada informasi yang tidak ada di `cv.md` maupun `answers`, **pakai tool `question`**
untuk bertanya — jangan nebak, jangan diam-diam pakai default. Contoh: ekspektasi gaji,
 status visa, remote vs onsite, prioritas antara dua role.

### 9.3 Input-budget awareness
Sebelum mengirim prompt ke model, hitung ukuran input:
- `words = len(text.split())`
- `tokens ≈ ceil(len(text) / 4)`
- Laporkan ke Bos bila ada batas: `current: N kata / limit: M kata`.

Kalau melebihi batas (misal diminta maksimal 100 kata):
1. Buang contoh & kalimat berulang.
2. Pertahankan fakta keras: nama perusahaan, role, tahun, skill inti, metrik asli.
3. Kalau pemotongan menghilangkan info material → **tanya dulu**, jangan memotong diam-diam.

Tool: `scripts/assist.py` → `python assist.py budget --file cv.md --limit 100`.

### 9.4 JD ↔ CV-aware model query & update
Setiap JD baru ⇒ prompt ikut di-update. Susunan prompt wajib memuat:
1. Job description terbaru (source of truth untuk requirement).
2. Ringkasan **role experience Bos dari `cv.md`** (bukan CV generik).
3. `answers` dengan `source=person` (nama, kontak, LinkedIn, tanggal lahir).
4. Pertanyaan eksplisit: `"What is missing, and what should be reframed?"`

Keluaran model: `tailored_summary`, `gap_notes`, `questions_for_owner`.
Tulis balik ke `cv.md` / `answers` **hanya setelah disetujui Bos** (zero fabrication).

### 9.5 Thinking saat eksekusi form
Saat model mengisi form ATS, minta dia **berpikir dulu** sebelum mengklik:
`"Before clicking submit, state what this form asked, what you filled, and whether the page
confirmed it. If anything is unclear, say 'unconfirmed' — never guess."`
Ini mencegah `status=sent` palsu; bukti tetap harus `submitted` + evidence (Phase 6).

## Verified Field Notes — setup Bos Haidar (2026-11-29)
- **Gateway**: NINE Router `http://localhost:20128/v1`. Primary `cx/codex-auto-review`.
- **Fallback chain**: `cx/gpt-6-luna,ag/gemini-3.8-flash,ag/claude-sonnet-4-6,ocg/glm-5.3-flash,ocg/kimi-k2.7-code`.
  Trigger: 400/402/403/404/408/409/425/429/5xx atau hang lokal >30 dtk.
- **Gateway lokal pakai `chat.completions` + `response_format=json_object`**. Jangan pakai
  `json_schema strict` / `with_raw_response`. Parse dengan `json.JSONDecoder().raw_decode(content.lstrip())`
  (mengatasi `Extra data: line 1 column ...`).
- **Skor**: `score = round(1 + 4 * certainty, 1)` — biarkan di rentang 1.0–5.0, jangan diubah.
- **Filter**: `exclude=()`, `locations=()`, `countries=()`, `exclude_countries=('IN','India')`,
  `open_worldwide=true`, `max_age_days=15`. India ditolak; `Indiana` (US) tidak false-positive.
  Semua level (junior remote / middle / senior) open.
- **Library**: 82 chunk PAR1; jendela 15 hari. Kalau `readiness() < 100%`, perbaiki lewat
  jalur resmi `lib.sync(manifest, cfg.database)` — jangan hapus chunk paksa. Cek integritas
  dengan magic bytes `PAR1` di awal & akhir file.
- **Browser**: `firefox-70`; `browser_blockers()` harus `[]`; dependency `websockets>=13` wajib
  di `pyproject.toml`.
- **Export**: riwayat apply ditulis ringan ke `.md` (bukan docx) via `exporter.py` + hook di
  `session.py` (method `_ended()`), folder dari env `AIHAWK_EXPORT_DIR` (default: folder dokumen pemilik).
  **Satu file per lamaran yang berhasil**, langsung di folder itu (tanpa sub-folder):
  `<company>_<role>_<timestamp>.md`, timestamp = `YYYYmmdd-HHMMSS` waktu export.
  Contoh: `<company>_<role>_<YYYYmmdd-HHMMSS>.md`.
  Hook HANYA jalan untuk `outcome.status == "submitted"` dan meneruskan `proof`
  (verdict/evidence/final_url/screenshot) + `sent_at`. Isi file: role, status, waktu apply,
  lokasi, gaji (jika ada), posting URL, halaman akhir, CV yang di-upload, verdict, bukti
  halaman, screenshot, dan ringkasan deskripsi job — **tanpa mengarang data**.
  Backfill manual untuk job lama: panggil `export_applied_job(job, 'submitted', proof=..., sent_at=...)`.
- **Proses background**: tiap kali tool call di-abort (Bos kirim pesan saat tool jalan), child
  process ikut mati. Untuk apply panjang, pakai `setsid ... &` + log ke file, bukan `nohup ... &`
  biar benar-benar detach. Jangan tinggalkan proses AIHawk aktif saat selesai.

## Confirmed Working Path (2026-11-29, Bos Haidar)
- **ATS paling stabil**: Breezy (`*.breezy.hr`). Lamaran pertama yang benar-benar `submitted`
  lewat `https://vigil-global.breezy.hr/p/80505a89809b01-frontend-developer-react-typescript`
  (TXP, Frontend Developer – React/TypeScript, score 3.6).
- Bukti lengkap: `status=submitted`, `verdict=submitted`,
  `verdict_evidence="Application Submitted; URL ends /apply/submitted"`,
  `final_url=.../apply/submitted`, `page_text="Application Submitted — Your application has
  been submitted successfully. Good luck!"`, screenshot di `~/.aihawk/data/proofs/*.png`,
  baris `applied.csv` ber-`Status="sent and confirmed"`.
- Export Markdown otomatis **terverifikasi end-to-end** lewat `Session._ended()`: file
  `TXP_Frontend-Developer-React-TypeScript_<timestamp>.md` muncul di
  folder eksport pemilik dengan pola `company_role_timestamp.md`.
- **Gagal / jangan diulang**: `careers-page.com` (upload input disembunyikan → `blocked`,
  dua kali). `applytojob.com` sempat hang di LLM fallback chain → batasi
  `AIHAWK_FALLBACK_MODELS` ke model sehat (`cx/gpt-6-luna,cx/codex-auto-review`) saat run.
- Urutan trial yang disarankan: Breezy → Teamtailor → Workday → Zoho → applytojob.
- `scripts/assist.py think` **terverifikasi** menghasilkan `matched/gaps/reframing/risks/
  questions_for_owner` + summary ≤100 kata tanpa mengarang. Jalankan via `scripts/assist.sh`
  (bukan `python3` langsung — butuh environment `uv tool run --from aihawk`).
- `scripts/assist.py budget` terverifikasi mendeteksi `cv.md` = 656 kata > limit 100 dan
  menghasilkan ringkasan otomatis dengan fakta keras dipertahankan.

## Phase 10 — Penjaga Profil & Aplikasi Terjaga

> **Satu aturan:** tidak ada field yang diisi karena model "merasa tahu". Setiap jawaban punya
> sumber. Kalau sumbernya absen → berhenti, tanya pemilik. `submitted` tanpa validasi belum selesai.

Fase ini lahir dari insiden nyata: AIHawk mengisi form dengan gaji USD mengarang dan kota di luar
profil. Lamaran sempat `submitted` sebelum terdeteksi. Sejak itu setiap langkah lewat satu penjaga
yang sama — **Profile Oracle**. Bukan opsional; ini gerbang mutu.

**Prinsip:** sumber dulu baru kata · tanya jangan nebak · kode yang memutuskan, bukan model ·
validasi dua arah · jujur lebih kuat dari palsu (*fast adapter*, bukan klaim experience).

**`oracle.py`** (`oracle.sh`) — subcommand, output JSON:
- `bundle` — ringkasan profil tanpa nilai rahasia (cek Oracle melihat profil benar).
- `preflight --jd <file>` — petakan field ATS, jawab HANYA dari profil, sisakan `needs_owner`
  untuk data yang benar-benar absen. Mengubah "model mengisi form" jadi "model mengisi form
  yang sudah disetujui".
- `validate --filled <file>` — `valid|invalid|need_owner` + `checks` (field, status, alasan).
  Artefak form (nama file CV, consent, status, URL) bukan data profil → jangan memicu `need_owner`.
- `profile-check` — Gate A: audit deterministik data kanonik (`source=person` menang,
  `source=cv` isi gap). AI hanya membaca field `ai_review`; tanpa AI, verdict tetap sah.
- `ats-match --jd <file> [--location]` — Gate B: skor `0.65×must + 0.25×nice + 0.10`,
  band `strong≥75 / borderline≥55 / weak<55`. Setiap `matched` wajib punya kutipan verbatim
  dari CV; klaim tanpa bukti dibuang. `weak` = SKIP kecuali `AIHAWK_FORCE_FIT=1`.
- `salary --jd <file> [--remote|--country|--median]` — angka gaji dari aturan, bukan tebakan.
- `median --role <role> --country <negara>` — model terpisah: min/median/max lokal + ekuivalen IDR.
- `salary-plan --jd <file> --location <lokasi> --role <role>` — angka final: range posting > floor remote > median negara, dengan floor IDR 19jt selalu menang.
- `verify-filled --filled <file>` — Gate C: isian vs profil; typo = `invalid` (block).

**Aturan gaji** (`profile_check.salary_expectation`):
| Situasi | Ekspektasi | Gagal bila |
|---|---|---|
| Posting punya range min–max | **angka maksimum** | di bawah max → `invalid` |
| Fully remote | `salary_minimum_idr` (floor) | < floor → `invalid`; non-IDR → `invalid` |
| Onsite luar Indonesia | median tengah negara (model khusus) | ekuivalen IDR < floor → pakai floor IDR |
| Alasan minta naik | standar negara tujuan + biaya hidup | tidak boleh turun di bawah floor |

Median diminta dengan `temperature=0` supaya stabil. Untuk job berjalan, aturan gaji khusus job
dipasang sebelum preflight lalu dihapus setelah apply, jadi model form menulis angka yang sama.
Floor **Rp 19.000.000 THP tidak pernah kalah**, termasuk saat median lokal lebih rendah.

`3-5 years` bukan range uang — range hanya sah bila ada simbol mata uang atau kata skala
(`juta`, `jt`, `k`, `million`).

**Alur `apply_guarded.py`:**
```
GATE A (profil) → GATE B (ATS) → GATE C (isian) → PREFLIGHT → APPLY → VALIDATE/EXPORT
```
| Pertanyaan | Keputusan | Alasan |
|---|---|---|
| Gaji, visa, DOB, mulai kerja | **STOP**, tanya pemilik | Material, tak boleh ditebak |
| "Tahun React Router / MUI / Vitest" | Lanjut | Gap skill → reframing *fast adapter* |
| "Onsite 4 hari" (sudah dijawab) | Lanjut | Field sudah di profil |
| ATS umum tanpa data spesifik | Lanjut | Tak ada yang diputuskan pemilik |
| Skor ATS `weak` | SKIP job | Buang waktu + risiko ditolak |

Filter deterministik di kode yang membuang duplikat `needs_owner` — bukan model yang inkonsisten.
Uji: 12 → 5 → 0 untuk gap skill teknis. Gate STOP menulis `data/needs_owner.md`.
Apply lewat `Session.send()` dengan aturan anti-fabrikasi dari `answers` disuntikkan ke model form.
Export hanya `submitted` (hook `session._ended()`); `invalid`/`blocked`/`failed` tak diekspor.

**Sumber profil:** `~/.aihawk/cv.md` + `answers source=person` di `~/.aihawk/data/jobs.db` +
opsional `profile.local.json` (di-gitignore). Batas gaji, visa, notice, total tahun, dan aturan
nama/kontak dibaca dari DB — **jangan hardcode**. Nilai profil asli tidak pernah ditulis di repo.

**Bukti:** 50 field terjawab dengan `needs_owner=0`; gate STOP terverifikasi; validasi menangkap
dua kasus pengarangan gaji/lokasi sebelum dianggap sukses; dua lamaran Breezy `valid` + bukti.

**Repo:** `https://github.com/haidar180202/applied-ai-orchestrator` branch `main` — kode +
template + dokumentasi saja. Nol PII/token di remote; wrapper portable via env `AIHAWK_DIR`.
Panduan lengkap: `docs/PHASE-10.md` di repo.

## Guardrails
- **Zero Fabrication**: prohibit inventing experience, skills, or metrics
- **Secret Hygiene**: never expose API keys, tokens, or credentials in generated files or logs
- **Safe Automation**: respect platform rate limits, session/login requirements, and confirmation/review safeguards before submitting live applications
- **Proof over appearance**: `submitted` + bukti, bukan sekadar baris di TUI
- **No orphan process**: matikan proses background sebelum melaporkan selesai
