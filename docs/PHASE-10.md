## Phase 10 — Profile Oracle & Guarded Apply (setiap step, bukan ad-hoc)
Bos Haidar minta: **jangan pernah asal isi form**. Setiap langkah harus lewat satu "Profile Oracle"
yang tahu seluruh profil, menanya bila data kurang, dan memvalidasi apa yang diisi sebelum/sesudah submit.

- **Komponen** `scripts/oracle.py` (wrapper `oracle.sh`):
  - `bundle` — ringkasan profil (jumlah kata CV + keys jawaban; aman, tanpa nilai rahasia).
  - `preflight --jd <file> [--out <json>]` — baca JD + profil, prediksi field ATS, jawab HANYA
    dari profil, dan kembalikan `needs_owner` untuk data yang benar-benar absen.
  - `validate --filled <file> [--out <json>]` — bandingkan isian vs profil → `valid|invalid|need_owner`
    + `checks` + `corrections`. Artefak form (nama file CV, consent, status, URL) **bukan** data
    profil → tidak boleh memicu `need_owner`.
- **Sumber profil**: `~/.aihawk/cv.md` + `answers` dengan `source=person` dari `~/.aihawk/data/jobs.db`.
  Data material yang dikonfirmasi Bos (2026-11-29) sudah disimpan di DB: gaji minimum IDR 19jt,
  visa sponsorship + remote worldwide, notice 1 bulan, pengalaman total 4+ tahun. Aturan turunan
  (nama 2 vs 3 kolom, email/phone/LinkedIn/DOB) dibaca dari DB — **jangan hardcode di kode**.
- **Gap skill** (React Router, MUI, Vitest, Agile, English, dll): jangan tanya Bos, jangan klaim
  experience. Pakai reframing jujur "fast adapter" + `source=derived`.
- **Guardrail deterministik** di `oracle.py`: kalau model tetap memasukkan gap skill yang sudah
  direframing ke `needs_owner`, kode yang membuang — keputusan ada pada agent/orchestrator,
  bukan model yang inkonsisten. Hasil uji: `needs_owner` 12 → 5 → 0 untuk gap skill teknis.
- **Alur `apply_guarded.py`**: preflight → GATE (data material absen ⇒ STOP, tulis
  `data/needs_owner.md`, tanya Bos) → apply via `Session.send()` → validate isian → export
  (hanya `submitted`, hook `session._ended()`). Jalankan dengan `setsid ... &` + log
  `data/guarded_apply.log`.
- **Repo CLI publik**: `https://github.com/haidar180202/applied-ai-orchestrator` (commit `e80d4b1`).
  Berisi kode + `profile.example.json` saja. `profile.local.json`, `.env`, `cv.md`, DB, CSV, dan
  folder `data/` di-gitignore — **nol PII/token di remote**. Wrapper portable via env `AIHAWK_DIR`.
  Identitas commit: `haidar180202 <gshaidar6@gmail.com>`.

