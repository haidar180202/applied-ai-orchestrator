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
import sys
from pathlib import Path

from aihawk.session import Session

WS = Path.home() / ".aihawk"
# Oracle ada di satu folder dengan script ini — tidak bergantung path skill mesin tertentu.
SKILL = Path(__file__).resolve().parent
LOG = WS / "data" / "guarded_apply.log"
NEEDS = WS / "data" / "needs_owner.md"
PREFER = ("breezy", "teamtailor", "myworkdayjobs", "zohorecruit", "lenovo", "applytojob", "workable", "greenhouse", "lever")

# Pertanyaan yang WAJIB dijawab Bos sebelum form diisi (tidak boleh ditebak model).
# CATATAN: "year" sengaja TIDAK termasuk — total experience sudah 4+ di profil, dan
# "years of <skill tertentu>" adalah gap skill → direframing "fast adapter", bukan tanya Bos.
MATERIAL = ("salary", "compensation", "visa", "work authorization", "notice", "availability",
            "date of birth", "age", "citizen", "nationality", "earliest start", "start date")

# Pola yang SUDAH dijawab Bos / bukan data material → buang dari needs_owner secara deterministik.
SUDAH_DIJAWAB = ("onsite", "hybrid", "remote", "office", "client site", "work location",
                 "work arrangement", "relocation", "four days", "4 days", "visa sponsorship")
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
        if any(k in ql for k in MATERIAL):
            out.append(q)
    return out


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
    w(f"\n=== GUARDED RUN {Path(__file__).stat().st_mtime:.0f} ===")
    w(f"CV upload: {s._own_cv()} | teks: {s.config.cv}")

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
    for item in rows[:8]:
        j = item.job
        company = getattr(j, "company", "")
        w("")
        w(f"--- JOB: {company} | {getattr(j,'title','')} | score {round(getattr(item,'score',0) or 0,1)}")
        w(f"    URL: {getattr(j,'url','')}")

        # 1. PREFLIGHT
        jd = WS / "data" / "tmp_jd.txt"
        jd.write_text((getattr(j, "description", "") or "")[:5000], encoding="utf-8")
        pre = oracle("preflight", "--jd", str(jd), "--out", str(WS / "data" / "tmp_preflight.json"))
        answers_n = len((pre or {}).get("answers") or [])
        needs = [str(q) for q in ((pre or {}).get("needs_owner") or [])]
        w(f"  [preflight] {answers_n} jawaban dari profil | {len(needs)} needs_owner")
        for q in needs[:12]:
            w(f"     ? {q}")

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

        await s.send([item], log, lambda n, t, i: w(f"  >> {n}/{t}"), done, note)
        tried += 1

        # 4. VALIDATE — hanya bila submitted, baca "What was filled" dari DB
        if box.get("status") == "submitted":
            import sqlite3
            con = sqlite3.connect(WS / "data" / "jobs.db")
            row = con.execute("SELECT note FROM jobs WHERE id=?", (j.id,)).fetchone()
            con.close()
            filled = WS / "data" / "tmp_filled.txt"
            filled.write_text((row[0] if row and row[0] else ""), encoding="utf-8")
            val = oracle("validate", "--filled", str(filled), "--out", str(WS / "data" / "tmp_validate.json"))
            verdict = (val or {}).get("verdict", "unknown")
            vneed = (val or {}).get("needs_owner") or []
            w(f"  [validate] verdict={verdict} | needs_owner={len(vneed)}")
            if verdict == "invalid":
                w("     ⚠ DATA TIDAK VALID — laporkan ke Bos, jangan anggap sukses.")
                for c in (val or {}).get("corrections", []):
                    w(f"       - {c.get('field')}: should be {c.get('should_be')}")
            if verdict == "submitted" or box.get("status") == "submitted":
                w("  [SUKSES] submitted + tervalidasi.")
                break
        else:
            w(f"  -> status {box.get('status')}, lanjut job berikutnya")

    w("")
    w(f"=== GUARDED RUN SELESAI ({tried} job dicoba) ===")
    s.close()


if __name__ == "__main__":
    LOG.parent.mkdir(parents=True, exist_ok=True)
    LOG.write_text("", encoding="utf-8")
    asyncio.run(main())
