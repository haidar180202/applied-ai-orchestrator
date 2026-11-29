#!/usr/bin/env python3
"""Profile Oracle — satu penjaga data profil untuk SETIAP step auto-apply.

Tugasnya:
  1. Tahu SEMUA data profil Bos (cv.md + answers source=person + aturan nama/kontak).
  2. Menjawab pertanyaan form secara online — HANYA dari profil, zero fabrication.
  3. Menandai NEED_OWNER bila data tidak ada → agent wajib bertanya ke Bos.
  4. Memvalidasi apa yang diisi model sebelum/sesudah submit → valid / invalid / need_owner.

Subcommand:
  bundle     Cetak bundle profil (debug; kata kunci saja, bukan rahasia).
  preflight  Prediksi field form dari JD + jawaban tervalidasi → JSON.
  validate   Cek teks "What was filled" vs profil → JSON.

Jalankan via oracle.sh (environment AIHawk + NINE Router). Kredensial tidak pernah dicetak.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
from pathlib import Path
from typing import Any

WS = Path.home() / ".aihawk"
DEFAULT_MODEL = "cx/codex-auto-review"
NEED = "NEED_OWNER"


# ---------------------------------------------------------------- profil
def _answers() -> dict[str, str]:
    con = sqlite3.connect(WS / "data" / "jobs.db")
    rows = con.execute("SELECT name, value, source FROM answers").fetchall()
    con.close()
    return {n: v for n, v, s in rows if s == "person"}


def _local_profile() -> dict[str, Any]:
    """Data & aturan pribadi TIDAK ditanam di kode.

    Dibaca dari file lokal yang SENGAJA di-gitignore:
      1. scripts/profile.local.json   2. ~/.aihawk/profile.local.json
      3. path dari env AIHAWK_PROFILE
    Tanpa file itu, Oracle tetap jalan dengan aturan generik (nol PII).
    """
    candidates = [
        Path(__file__).with_name("profile.local.json"),
        WS / "profile.local.json",
    ]
    env_path = os.environ.get("AIHAWK_PROFILE")
    if env_path:
        candidates.insert(0, Path(env_path))
    for p in candidates:
        if p.is_file():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                pass
    return {}


def _usage_rules(a: dict[str, str]) -> list[str]:
    """Aturan generik + aturan pribadi dari file lokal. Tidak ada nilai hardcode."""
    rules = [
        "Gunakan HANYA nilai dari PERSON ANSWERS untuk field pribadi. Jangan mengarang.",
        "Form 3 kolom nama: first_name, middle_name, last_name dari PERSON ANSWERS. "
        "Form 2 kolom: first_name_no_middle + last_name.",
        "Gunakan HANYA email yang ada di PERSON ANSWERS (jangan email lain). "
        "Phone, LinkedIn, tanggal lahir: ambil persis dari PERSON ANSWERS bila tersedia.",
        "Skill yang tidak ada di CV/Jawaban: katakan tidak ada — jangan mengarang angka tahun, "
        "company, atau metrik.",
        "CV mungkin tidak menyebut angka tahun eksplisit. Jangan mengarang; pakai reframing "
        "'proven experience' + 'fast adapter'.",
        "Untuk gap skill teknis: JANGAN tanya owner dan JANGAN klaim experience. Pakai reframing "
        "jujur: 'Not explicitly in CV; fast adapter with proven experience, quick to learn new "
        "libraries'. Sumber='derived'.",
        "Lokasi/eligibility/gaji/visa/notice/years: pakai nilai dari PERSON ANSWERS. "
        "Jangan tanya owner bila field tersebut sudah ada.",
        "Field yang benar-benar TIDAK ada di profil → needs_owner. Jangan menebak.",
    ]
    # Aturan spesifik pemilik (contoh: minimal gaji) dari file lokal, bukan dari kode.
    rules.extend(str(x) for x in (_local_profile().get("rules") or []))
    answered = ", ".join(sorted(a))
    if answered:
        rules.append(
            "Field berikut SUDAH dijawab owner — JANGAN masuk needs_owner: " + answered
        )
    return rules


def profile_bundle() -> dict[str, Any]:
    cv = (WS / "cv.md").read_text(encoding="utf-8", errors="replace")
    a = _answers()
    return {"cv_text": cv, "person_answers": a, "rules": _usage_rules(a)}


def bundle_text(bundle: dict[str, Any]) -> str:
    a = "\n".join(f"  {k}: {v}" for k, v in bundle["person_answers"].items())
    r = "\n".join(f"  - {x}" for x in bundle["rules"])
    return f"CANDIDATE CV (real facts):\n{bundle['cv_text']}\n\nPERSON ANSWERS:\n{a}\n\nUSAGE RULES:\n{r}"


# ---------------------------------------------------------------- model
def _chat(system: str, user: str, model: str) -> str:
    from openai import OpenAI

    base = os.environ.get("ORCAROUTER_BASE_URL") or "http://localhost:20128/v1"
    key = os.environ.get("ORCAROUTER_API_KEY") or ""
    client = OpenAI(base_url=base, api_key=key, timeout=90.0, max_retries=2)
    local = "localhost" in base or "127.0.0.1" in base
    models = [model]
    if local:
        models += [m.strip() for m in os.environ.get("AIHAWK_FALLBACK_MODELS", "cx/gpt-6-luna,cx/codex-auto-review").split(",") if m.strip()]
    last: Exception | None = None
    for m in dict.fromkeys(models):
        try:
            kw: dict[str, Any] = {
                "model": m,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                "timeout": 90.0,
            }
            if local:
                kw["response_format"] = {"type": "json_object"}
            r = client.chat.completions.create(**kw)
            return (r.choices[0].message.content or "").strip()
        except Exception as exc:  # coba model berikutnya
            last = exc
    raise RuntimeError(f"semua model gagal: {type(last).__name__}: {str(last)[:200]}")


def _json(content: str) -> dict[str, Any]:
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        obj, _ = json.JSONDecoder().raw_decode(content.lstrip())
        return obj


ORACLE_SYSTEM = """You are the candidate's PROFILE ORACLE. You know every verified fact about the
candidate from the profile given to you. You answer ATS form questions online, but ONLY from that
profile. ZERO FABRICATION: never invent a year, company, degree, metric, skill, or tool.

Return ONE JSON object with exactly:
{
  "answers": [{"field": "<form field>", "value": "<exact value>", "source": "profile|derived", "confidence": 0-1}],
  "needs_owner": ["<question for the owner, only when the profile truly lacks the answer>"],
  "notes": "<short reasoning: what was reframed, what is missing>"
}
Rules:
- If a fact is absent, DO NOT guess. Put the question in needs_owner and omit the answer.
- "derived" means assembled from two known facts (e.g. first_name_no_middle + last_name), never invented.
- For years of experience: the CV has no explicit number. Do NOT state a number. Use 'proven experience' / 'fast adapter' phrasing and flag needs_owner if the form demands a number."""


VALIDATE_SYSTEM = """You are a STRICT VALIDATOR of an auto-filled ATS form. Compare what the agent
filled against the candidate's verified profile. Return ONE JSON object:
{
  "verdict": "valid|invalid|need_owner",
  "checks": [{"field": "...", "filled": "...", "in_profile": true|false, "verdict": "ok|wrong|unknown", "reason": "..."}],
  "corrections": [{"field": "...", "should_be": "..."}],
  "needs_owner": ["<question only if profile lacks the fact>"],
  "summary": "<one line>"
}
Rules:
- Validate ONLY candidate-personal fields (name, email, phone, location, links, years, skills, consent-to-data if a preference exists).
- Form mechanics are NOT profile facts and must NOT trigger need_owner: uploaded filename, GDPR/SMS consent tick, submission status, confirmation URL, screenshot path. Mark those verdict "ok" (or "n/a") with reason "form artefact, not profile data".
- An email/phone/name that differs from PERSON ANSWERS, invented years, or any personal value not in profile => verdict invalid.
- need_owner is ONLY for a candidate-personal fact genuinely absent from the profile (e.g. exact years, salary expectation, visa status). Do NOT guess a replacement.
- Be concise. Only list fields that were actually filled."""


# ---------------------------------------------------------------- commands
def cmd_bundle(args: argparse.Namespace) -> int:
    b = profile_bundle()
    print(f"cv: {len(b['cv_text'].split())} kata | person answers: {len(b['person_answers'])} | rules: {len(b['rules'])}")
    print("keys:", ", ".join(sorted(b["person_answers"])))
    return 0


def cmd_preflight(args: argparse.Namespace) -> int:
    b = profile_bundle()
    jd = Path(args.jd).read_text(encoding="utf-8", errors="replace")
    user = (
        f"JOB DESCRIPTION:\n{jd}\n\nPROFILE:\n{bundle_text(b)}\n\n"
        "List every ATS form field this JD likely asks, answer each from the profile only, "
        "and flag anything missing. Return the JSON now."
    )
    out = _json(_chat(ORACLE_SYSTEM, user, args.model))
    # Guardrail deterministik: model kadang tetap menandai gap skill sebagai needs_owner
    # walau sudah dijawab lewat reframing 'fast adapter' di `answers`. Buang duplikat itu —
    # keputusan ada pada agent/orchestrator, bukan pada model yang inkonsisten.
    answered = {str(a.get("field", "")).lower() for a in (out.get("answers") or [])}
    reframed = {"react_router_experience", "vitest_experience", "agile_scrum_experience",
                "communication_english", "mui_experience", "primereact_experience",
                "ui_component_library_experience", "vite_experience"}
    keep = []
    for q in (out.get("needs_owner") or []):
        ql = str(q).lower()
        if any(k in ql for k in ("router", "mui", "primereact", "component librar", "vitest", "agile", "scrum", "english", "vite")) and (
            answered & reframed
        ):
            continue
        keep.append(q)
    out["needs_owner"] = keep
    dest = Path(args.out) if args.out else None
    text = json.dumps(out, ensure_ascii=False, indent=2)
    if dest:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
        print(f"ditulis: {dest}")
    else:
        print(text)
    need = out.get("needs_owner") or []
    print(f"\nneeds_owner: {len(need)}", file=sys.stderr)
    for q in need:
        print(f"  - {q}", file=sys.stderr)
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    b = profile_bundle()
    filled = Path(args.filled).read_text(encoding="utf-8", errors="replace") if args.filled else sys.stdin.read()
    user = f"WHAT THE AGENT FILLED:\n{filled}\n\nPROFILE:\n{bundle_text(b)}\n\nValidate now. Return the JSON."
    out = _json(_chat(VALIDATE_SYSTEM, user, args.model))
    text = json.dumps(out, ensure_ascii=False, indent=2)
    dest = Path(args.out) if args.out else None
    if dest:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
        print(f"ditulis: {dest}")
    else:
        print(text)
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    p.set_defaults(func=cmd_bundle)

    b = sub.add_parser("bundle", help="ringkasan profil (debug)")
    b.set_defaults(func=cmd_bundle)

    pf = sub.add_parser("preflight", help="prediksi field form + jawaban dari profil")
    pf.add_argument("--jd", required=True)
    pf.add_argument("--model", default=DEFAULT_MODEL)
    pf.add_argument("--out")
    pf.set_defaults(func=cmd_preflight)

    v = sub.add_parser("validate", help="validasi apa yang diisi vs profil")
    v.add_argument("--filled", help="file berisi 'What was filled'; default stdin")
    v.add_argument("--model", default=DEFAULT_MODEL)
    v.add_argument("--out")
    v.set_defaults(func=cmd_validate)
    return p


if __name__ == "__main__":
    args = build_parser().parse_args()
    raise SystemExit(args.func(args))
