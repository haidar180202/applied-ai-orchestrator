"""GUARDED apply flow — every step passes through the Profile Oracle.

Flow per job:
  1. PREFLIGHT  : Oracle predicts form fields from JD + full profile.
                  -> answers from profile only; needs_owner flagged if data is absent.
  2. GATE       : if NEED_OWNER is material (exact years / salary / visa / legal),
                  STOP and write needs_owner.md. Do NOT let the form model guess.
                  Soft gaps (skills) are handled by the 'fast adapter' reframing rule.
  3. APPLY      : Session.send() — the exact path of the TUI 'a' key.
  4. VALIDATE   : Oracle checks "What was filled" against the profile.
                  -> valid / invalid / need_owner. Invalid is logged as a defect.
  5. EXPORT     : only for status == 'submitted' (hook in session._ended()).

All output goes to data/guarded_apply.log so it survives tool-call interruptions.
Run with: setsid uv tool run --from aihawk python -u ~/.aihawk/apply_guarded.py &
"""
import asyncio
import json
import os
import sys
from pathlib import Path

from aihawk.session import Session

WS = Path.home() / ".aihawk"
# Oracle ada di satu folder dengan script ini — tidak bergantung path skill mesin tertentu.
SKILL = Path(__file__).resolve().parent
sys.path.insert(0, str(SKILL))
import profile_check  # noqa: E402  (satu folder, stdlib saja)

LOG = WS / "data" / "guarded_apply.log"
NEEDS = WS / "data" / "needs_owner.md"
CORRECTION = WS / "data" / "needs_correction.md"
PREFER = ("breezy", "teamtailor", "myworkdayjobs", "zohorecruit", "lenovo", "applytojob", "workable", "greenhouse", "lever")

# Pertanyaan yang WAJIB dijawab Bos sebelum form diisi (tidak boleh ditebak model).
# CATATAN: "year" sengaja TIDAK termasuk — total experience sudah 4+ di profil, dan
# "years of <skill tertentu>" adalah gap skill → direframing "fast adapter", bukan tanya Bos.
MATERIAL = ("current salary", "expected salary", "salary expectation", "desired salary",
            "visa", "work authorization", "date of birth", "nationality", "citizenship",
            "earliest start", "start date", "notice period")

# Pola yang SUDAH dijawab Bos / bukan data material → buang dari needs_owner secara deterministik.
SUDAH_DIJAWAB = ("onsite", "hybrid", "remote", "office", "client site", "work location",
                 "work arrangement", "relocation", "relocat", "four days", "4 days",
                 "visa sponsorship", "currency", "willing to work", "interview availability",
                 "salary currency")
GAP_SKILL = ("years of", "experience with", "app store", "play store", "java", "kotlin",
             "red team", "offensive security", "agile", "scrum", "english", "vitest", "router")


def material_needs(needs: list[str], answered_names: set[str]) -> list[str]:
    """Filter deterministik: hanya pertanyaan material yang benar-benar belum dijawab."""
    out = []
    for q in needs:
        ql = q.lower()
        if any(x in ql for x in SUDAH_DIJAWAB):
            continue
        if any(x in ql for x in GAP_SKILL):
            continue
        # Field yang nama-nya sudah ada di PERSON ANSWERS → tidak perlu tanya lagi.
        if any(k.replace("_", " ") in ql for k in answered_names):
            continue
        # Pertanyaan yang memetakan ke key yang sudah dijawab (mis. "current salary").
        mapped = profile_check.canonical_key(q, "")
        if mapped and mapped in answered_names:
            continue
        if any(k in ql for k in MATERIAL):
            out.append(q)
    return out


def salary_label(context: dict) -> str:
    """What actually went into the salary field, in words a person can read.

    The exporter writes this next to the posting's own wording: a posting that
    never states a range must not make the archive look as if no figure was sent.
    """
    expected = context.get("expected")
    currency = context.get("currency") or "IDR"
    source = context.get("source")
    try:
        number = f"{float(expected):,.0f}"
    except (TypeError, ValueError):
        return ""
    if source == "market_median":
        return f"{number} {currency}/bulan (median lokal)"
    if source == "market_median_floor":
        return f"IDR {number}/bulan (floor; median lokal di bawah floor)"
    if source == "posting_max":
        return f"{number} {currency}/bulan (maksimum range posting)"
    if source == "remote_floor":
        return f"IDR {number}/bulan (floor remote)"
    return ""


def salary_instruction(context: dict) -> str:
    """One rule for this job's salary field, so the form model writes the right number."""
    expected = context.get("expected")
    currency = context.get("currency")
    source = context.get("source")
    floor = context.get("floor_idr")
    if not expected:
        return ""
    number = f"{expected:,.0f}"
    if source == "market_median":
        return (
            f"For THIS job's salary question, answer exactly: {number} {currency} per month "
            f"(the local mid-market median for this role and country). If asked why, say honestly: "
            f"relocating to the destination country means aligning with its market standard and cost of living, "
            f"and never below IDR {floor:,.0f} THP. Never write a different currency."
            if floor else
            f"For THIS job's salary question, answer exactly: {number} {currency} per month. Never write a different currency."
        )
    if source == "market_median_floor":
        return (
            f"For THIS job's salary question, answer exactly: IDR {number} per month THP. "
            f"The country's local median converts below this floor, so the floor is the answer. "
            f"If asked why, say honestly: aligning with the destination country's cost of living while keeping this minimum."
        )
    if source == "posting_max":
        return f"For THIS job's salary question, answer exactly the posting's maximum: {number} {currency} per month. Never the minimum."
    if source == "remote_floor":
        return f"For THIS job's salary question, answer exactly: IDR {number} per month THP (the profile floor). Never below it."
    return ""


def w(msg: str = "") -> None:
    with LOG.open("a", encoding="utf-8") as f:
        f.write(msg + "\n")
        f.flush()


def oracle(sub: str, *args: str, timeout: int = 150) -> dict | None:
    """Panggil Oracle lewat wrapper skill; kembalikan JSON parsed."""
    import subprocess
    import os
    env = os.environ.copy()
    cmd = [str(SKILL / "oracle.sh"), sub, *args]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
        out = (r.stdout or "").strip()
        # wrapper mencetak "ditulis: <path>" — baca file hasil bila ada
        for line in out.splitlines():
            if line.startswith("ditulis: "):
                p = Path(line.split("ditulis: ", 1)[1])
                if p.is_file():
                    return json.loads(p.read_text(encoding="utf-8"))
        return json.loads(out) if out.startswith("{") else None
    except Exception as exc:
        w(f"  [oracle:{sub}] ERROR {type(exc).__name__}: {str(exc)[:160]}")
        return None


async def main() -> None:
    s = Session(WS)
    # Bersihkan aturan gaji sisa run sebelumnya (kalau proses terhenti di tengah).
    try:
        s.store.set_answer("_field_rule_salary_this_job", "")
    except Exception:  # noqa: BLE001 - a missing key is already clean
        pass
    w(f"\n=== GUARDED RUN {Path(__file__).stat().st_mtime:.0f} ===")
    w(f"CV upload: {s._own_cv()} | teks: {s.config.cv}")

    # 0. GATE A — profil kanonik. Deterministik dulu; AI hanya untuk yang meragukan.
    checked = oracle("profile-check", "--out", str(WS / "data" / "tmp_profile_check.json"))
    verdict = (checked or {}).get("verdict", "unknown")
    w(f"  [profile] verdict={verdict}")
    if verdict != "ready":
        questions = (checked or {}).get("needs_owner") or []
        lines = [f"- {q}" for q in questions] or ["- profil belum konsisten; periksa tmp_profile_check.json"]
        NEEDS.write_text("# Profil perlu diperbaiki sebelum apply\n\n" + "\n".join(lines) + "\n", encoding="utf-8")
        w("  [GATE A] STOP — profil belum siap, lihat data/needs_owner.md")
        s.close()
        return

    rows = [
        b for b in s.store.all()
        if getattr(b.job, "company", "").strip()
        and b.status not in ("submitted", "failed", "blocked", "refused", "unconfirmed", "invalid")
        and any(p in getattr(b.job, "url", "").lower() for p in PREFER)
    ]

    def rank(b):
        url = getattr(b.job, "url", "").lower()
        tier = next((i for i, p in enumerate(PREFER) if p in url), len(PREFER))
        return (tier, -(getattr(b, "score", 0) or 0))
    rows.sort(key=rank)
    w(f"Kandidat: {len(rows)}")

    tried = 0
    # Uji terkendali: AIHAWK_MAX_JOBS=1 mencoba satu job saja.
    try:
        limit = max(1, int(os.environ.get("AIHAWK_MAX_JOBS", "8")))
    except ValueError:
        limit = 8
    for item in rows[:limit]:
        j = item.job
        company = getattr(j, "company", "")
        w("")
        w(f"--- JOB: {company} | {getattr(j,'title','')} | score {round(getattr(item,'score',0) or 0,1)}")
        w(f"    URL: {getattr(j,'url','')}")

        # 1. PREFLIGHT
        jd = WS / "data" / "tmp_jd.txt"
        jd.write_text((getattr(j, "description", "") or "")[:5000], encoding="utf-8")

        # 1b. GATE B — kecocokan + risiko ATS. Ketat: weak = jangan apply.
        match = oracle("ats-match", "--jd", str(jd), "--location", str(getattr(j, "location", "") or ""),
                       "--out", str(WS / "data" / "tmp_ats.json"))
        band = (match or {}).get("band", "unknown")
        score = (match or {}).get("score", 0)
        missing = (match or {}).get("missing_critical") or []
        w(f"  [ats] {score}/100 ({band}) | missing critical: {len(missing)}")
        for req in missing[:5]:
            w(f"     gap: {str(req)[:120]}")
        if band == "weak" and os.environ.get("AIHAWK_FORCE_FIT", "0") != "1":
            w("  [GATE B] SKIP — kecocokan lemah; set AIHAWK_FORCE_FIT=1 untuk memaksa.")
            continue

        salary_path = WS / "data" / "tmp_salary.json"
        # Gaji: range posting > remote floor > median negara dari model khusus (bukan model form).
        plan = oracle("salary-plan", "--jd", str(jd),
                      "--location", str(getattr(j, "location", "") or ""),
                      "--role", f"{getattr(j, 'title', '')}",
                      "--out", str(salary_path))
        salary_ctx = plan or (match or {}).get("salary") or {}
        salary_path.write_text(json.dumps(salary_ctx, ensure_ascii=False), encoding="utf-8")
        w(f"  [salary] {salary_ctx.get('expected')} {salary_ctx.get('currency')} ({salary_ctx.get('source')})")

        # Aturan gaji untuk job ini dipasang SEBELUM preflight, supaya prediksi dan form memakai angka yang sama.
        salary_key = "_field_rule_salary_this_job"
        instruction = salary_instruction(salary_ctx)
        if instruction:
            try:
                s.store.set_answer(salary_key, instruction)
                w(f"  [salary-rule] {instruction[:90]}...")
            except Exception as exc:  # noqa: BLE001 - the run continues with the generic rules
                w(f"  [salary-rule] gagal dipasang: {type(exc).__name__}")
        # Diekspor ke arsip Markdown: angka yang benar-benar dikirim, bukan tebakan dari posting.
        os.environ["AIHAWK_SALARY_LABEL"] = salary_label(salary_ctx)

        pre = oracle("preflight", "--jd", str(jd), "--out", str(WS / "data" / "tmp_preflight.json"))
        answers_n = len((pre or {}).get("answers") or [])
        needs = [str(q) for q in ((pre or {}).get("needs_owner") or [])]
        w(f"  [preflight] {answers_n} jawaban dari profil | {len(needs)} needs_owner")
        for q in needs[:12]:
            w(f"     ? {q}")

        # 1c. GATE C (pre-submit bundle) — prediksi jawaban harus cocok dengan profil.
        predicted = [
            {"label": str(a.get("field", "")), "name": str(a.get("field", "")),
             "value": str(a.get("value", "")), "type": "text"}
            for a in ((pre or {}).get("answers") or []) if a.get("field") and a.get("value")
        ]
        if predicted:
            canonical = profile_check.canonical_answers(WS / "data" / "jobs.db")
            audit = profile_check.verify_fields(predicted, canonical, salary_ctx)
            if audit.verdict == "invalid":
                detail = "; ".join(f"{c.field}: {c.detail}" for c in audit.checks[:4])
                w(f"  [GATE C] STOP — preflight mengisi nilai yang tidak cocok: {detail}")
                CORRECTION.write_text("# Isian pra-submit tidak cocok dengan profil\n\n" + detail + "\n", encoding="utf-8")
                if instruction:
                    s.store.set_answer(salary_key, "")
                continue

        # 2. GATE — material need => stop, tanya Bos (filter deterministik, bukan keyword mentah)
        import sqlite3 as _sq
        _con = _sq.connect(WS / "data" / "jobs.db")
        answered_names = {r[0] for r in _con.execute("SELECT name FROM answers WHERE source='person'")}
        _con.close()
        material = material_needs(needs, answered_names)
        if material:
            w("  [GATE] MATERIAL need_owner -> STOP, menunggu jawaban Bos.")
            NEEDS.write_text(
                "# Pertanyaan untuk Bos Haidar — sebelum apply lanjut\n\n"
                + "\n".join(f"- {q}" for q in material)
                + "\n", encoding="utf-8")
            if instruction:
                s.store.set_answer(salary_key, "")
            break

        # 3. APPLY
        def log(m): w("  [apply] " + m)
        def note(m):
            if m: w("     ... " + m)
        box = {}

        def done(it, out):
            box["status"] = out.status
            p = getattr(out, "proof", None)
            w(f"  [selesai] status={out.status}")

        # Satu aturan gaji khusus job ini sudah dipasang sebelum preflight; tidak perlu dipasang lagi.
        try:
            await s.send([item], log, lambda n, t, i: w(f"  >> {n}/{t}"), done, note)
        finally:
            if instruction:
                try:
                    s.store.set_answer(salary_key, "")
                except Exception:  # noqa: BLE001 - a leftover rule is harmless
                    pass
        tried += 1

        # 4. VALIDATE — hanya bila submitted, baca "What was filled" dari DB
        if box.get("status") == "submitted":
            import sqlite3
            con = sqlite3.connect(WS / "data" / "jobs.db")
            row = con.execute("SELECT note FROM jobs WHERE id=?", (j.id,)).fetchone()
            con.close()
            filled = WS / "data" / "tmp_filled.txt"
            filled.write_text((row[0] if row and row[0] else ""), encoding="utf-8")
            val = oracle("verify-filled", "--filled", str(filled), "--salary-context", str(salary_path),
                         "--ai", "--out", str(WS / "data" / "tmp_validate.json"))
            verdict = (val or {}).get("verdict", "unknown")
            vneed = (val or {}).get("needs_owner") or []
            w(f"  [validate] verdict={verdict} | needs_owner={len(vneed)}")
            if verdict == "invalid":
                detail = "; ".join(f"{c.get('field')}: {c.get('detail')}" for c in ((val or {}).get("checks") or [])[:5])
                CORRECTION.write_text("# Isian terkirim tidak cocok dengan profil\n\n" + (detail or "lihat tmp_validate.json") + "\n",
                                      encoding="utf-8")
                w("     ⚠ DATA TIDAK VALID — laporkan ke Bos, jangan anggap sukses.")
                for c in (val or {}).get("checks", []):
                    w(f"       - {c.get('field')}: {c.get('detail')}")
                break
            if verdict == "valid":
                w("  [SUKSES] submitted + tervalidasi.")
                break
            w("  [PERIKSA] submitted, tetapi isian belum bisa diverifikasi penuh.")
            break
        else:
            w(f"  -> status {box.get('status')}, lanjut job berikutnya")

    try:
        s.store.set_answer("_field_rule_salary_this_job", "")
    except Exception:  # noqa: BLE001 - nothing to clean
        pass
    os.environ.pop("AIHAWK_SALARY_LABEL", None)
    w("")
    w(f"=== GUARDED RUN SELESAI ({tried} job dicoba) ===")
    s.close()


if __name__ == "__main__":
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text("", encoding="utf-8")
    asyncio.run(main())
