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

sys.path.insert(0, str(Path(__file__).resolve().parent))
import profile_check  # noqa: E402  (same folder, stdlib-only)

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
def _chat(system: str, user: str, model: str, temperature: float | None = None) -> str:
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
            if temperature is not None:
                kw["temperature"] = temperature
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


SALARY_PLAN_SYSTEM = """You are a compensation analyst. Estimate the MID-MARKET monthly gross salary
for the given role in the given country, in the local currency AND its IDR equivalent.

Return ONE JSON object:
{
  "currency": "THB|SGD|AED|USD|...",
  "min": 0,
  "median": 0,
  "max": 0,
  "median_idr": 0,
  "basis": "<one short line: what you based the estimate on>"
}
Rules:
- Use the country's own currency. Never answer only in USD unless the country uses USD.
- median is the middle of the realistic range for this seniority — not the cheapest, not the highest.
- median_idr is that median converted to Indonesian rupiah, at a realistic exchange rate.
- If the role or country is too vague to estimate, return {"currency":"","median":0,"median_idr":0,"basis":"insufficient information"}.
- Never inflate to please the candidate; never lowball."""

def _fold(value: Any) -> str:
    return profile_check.fold(value)


_STOP = {
    "the", "and", "for", "with", "that", "this", "from", "have", "has", "are", "you", "your", "our",
    "will", "can", "all", "any", "not", "but", "job", "role", "work", "team", "years", "year", "must",
    "required", "preferred", "plus", "nice", "have", "strong", "good", "able", "using", "used", "etc",
}


def _tokens(value: Any) -> set[str]:
    return {token for token in re.findall(r"[a-z0-9+#.]{2,}", _fold(value)) if token not in _STOP}


def _requirement_matches(left: Any, right: Any) -> bool:
    a, b = _tokens(left), _tokens(right)
    if not a or not b:
        return _fold(left) == _fold(right)
    return len(a & b) / len(a) >= 0.6


def _remote_country(jd: str, answers: dict[str, str], job_location: str = "") -> tuple[bool, str | None]:
    haystack = _fold(f"{jd}\n{job_location}")
    remote = any(word in haystack for word in ("fully remote", "remote", "work from home", "wfh", "anywhere"))
    location = str(job_location or answers.get("location", ""))
    country = None
    if location and "indonesia" not in _fold(location):
        country = location.split(",")[-1].strip()
    return remote, country


def _fallback_ats(jd: str, cv: str) -> dict[str, Any]:
    lines = [line.strip().lstrip("-*• ").strip() for line in jd.splitlines() if line.strip()]
    must: list[str] = []
    nice: list[str] = []
    for line in lines:
        low = line.casefold()
        if any(word in low for word in ("required", "must have", "must-have", "wajib", "minimum")):
            must.append(line[:180])
        elif any(word in low for word in ("preferred", "nice to have", "bonus", "plus")):
            nice.append(line[:180])
    if not must:
        must = [line[:180] for line in lines if len(line) > 24][:8]
    if not nice:
        nice = [line[:180] for line in lines if len(line) > 24][8:14]
    matched = [{"requirement": item, "evidence": ""} for item in must + nice if _requirement_matches(item, cv)]
    return {
        "must_have": must,
        "nice_to_have": nice,
        "matched": matched,
        "missing_critical": [item for item in must if not _requirement_matches(item, cv)],
        "missing_nice": [item for item in nice if not _requirement_matches(item, cv)],
        "reframes": [],
        "risks": ["AI extraction unavailable; requirements were read with a line heuristic"],
        "salary_median_estimate": {},
        "seniority": "",
        "location": "",
    }


def cmd_profile_check(args: argparse.Namespace) -> int:
    answers = profile_check.canonical_answers(WS / "data" / "jobs.db")
    report = profile_check.audit_profile(answers)
    reviews = [check for check in report.checks if check.status == "ai_review"]
    if reviews:
        check_lines = "\n".join(f"- {c.field}: {c.detail}" for c in reviews)
        user = (
            f"CHECKS:\n{check_lines}\n\nCANONICAL ANSWERS:\n"
            + "\n".join(f"  {key}: {value}" for key, value in sorted(answers.items()))
            + "\n\nDecide each check. Return the JSON now."
        )
        try:
            out = _json(_chat(PROFILE_AUDIT_SYSTEM, user, args.model))
            decisions = {str(item.get("field", "")): item for item in (out.get("decisions") or [])}
            for item in reviews:
                decision = decisions.get(item.field, {})
                verdict = str(decision.get("verdict", "")).lower()
                reason = str(decision.get("reason", ""))
                if verdict == "ok":
                    item.status, item.detail = "ok", (reason or "accepted by AI review")
                elif verdict == "typo":
                    item.status, item.detail = "fail", reason or "AI review found a typo"
                elif verdict == "ambiguous":
                    item.status = "need_owner"
                    report.needs_owner.append(f"{item.field}: {reason or item.detail}")
            report.needs_owner.extend(str(q) for q in (out.get("needs_owner") or []))
        except Exception as exc:  # noqa: BLE001 - the report still stands without the AI opinion
            report.needs_owner.append(f"AI profile review unavailable: {type(exc).__name__}: {str(exc)[:120]}")

    statuses = {check.status for check in report.checks}
    if "fail" in statuses:
        report.verdict = "invalid"
    elif "need_owner" in statuses or "ai_review" in statuses or report.needs_owner:
        report.verdict = "need_owner"
    else:
        report.verdict = "ready"

    text = json.dumps(report.as_dict(), ensure_ascii=False, indent=2)
    dest = Path(args.out) if args.out else None
    if dest:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
        print(f"ditulis: {dest}")
    else:
        print(text)
    print(f"\nprofile-check: {report.verdict}", file=sys.stderr)
    return 0 if report.verdict == "ready" else 1


def cmd_ats_match(args: argparse.Namespace) -> int:
    bundle = profile_bundle()
    jd = Path(args.jd).read_text(encoding="utf-8", errors="replace")
    answers = bundle["person_answers"]
    cv_fold = _fold(bundle["cv_text"])

    try:
        out = _json(_chat(
            ATS_SYSTEM,
            f"JOB DESCRIPTION:\n{jd}\n\nPROFILE:\n{bundle_text(bundle)}\n\nReturn the JSON now.",
            args.model,
        ))
    except Exception as exc:  # noqa: BLE001 - a heuristic still gives the owner a signal
        out = _fallback_ats(jd, bundle["cv_text"])
        out["risks"].append(f"AI extraction failed: {type(exc).__name__}: {str(exc)[:120]}")

    # Evidence must be a verbatim substring of the CV; a claim without it is dropped.
    matched: list[dict[str, Any]] = []
    for item in out.get("matched") or []:
        evidence = str(item.get("evidence", "")).strip()
        if evidence and _fold(evidence) in cv_fold:
            matched.append(item)
        else:
            out.setdefault("risks", []).append(f"dropped a match with no CV evidence: {item.get('requirement')}")
    out["matched"] = matched

    reframes: list[dict[str, Any]] = []
    for item in out.get("reframes") or []:
        evidence = str(item.get("evidence", "")).strip()
        if evidence and _fold(evidence) in cv_fold:
            reframes.append(item)
        else:
            out.setdefault("risks", []).append(f"dropped a reframe with no CV evidence: {item.get('keyword')}")
    out["reframes"] = reframes

    must = [str(item) for item in (out.get("must_have") or []) if str(item).strip()]
    nice = [str(item) for item in (out.get("nice_to_have") or []) if str(item).strip()]

    def hit(requirement: str) -> bool:
        return any(_requirement_matches(requirement, str(item.get("requirement", ""))) for item in matched)

    must_hits = [item for item in must if hit(item)]
    nice_hits = [item for item in nice if hit(item)]
    must_ratio = len(must_hits) / len(must) if must else 1.0
    nice_ratio = len(nice_hits) / len(nice) if nice else 1.0
    score = round(100 * (0.65 * must_ratio + 0.25 * nice_ratio + 0.10), 1)
    band = "strong" if score >= args.strong else "borderline" if score >= args.borderline else "weak"

    out["score"] = score
    out["band"] = band
    out["must_have"] = must
    out["nice_to_have"] = nice
    out["missing_critical"] = [item for item in must if not hit(item)]
    out["missing_nice"] = [item for item in nice if not hit(item)]
    out["verdict"] = "stop" if band == "weak" else "review" if band == "borderline" else "ready"
    out["thresholds"] = {"strong": args.strong, "borderline": args.borderline}

    remote, country = _remote_country(jd, answers, args.location or "")
    estimate = out.get("salary_median_estimate") or {}
    median = None
    try:
        median = float(estimate.get("value")) if estimate.get("value") else None
    except (TypeError, ValueError):
        median = None
    out["salary"] = profile_check.salary_expectation(
        jd, answers, remote=remote and not country, onsite_country=country,
        market_median=median, market_currency=str(estimate.get("currency") or "IDR").upper(),
    )

    text = json.dumps(out, ensure_ascii=False, indent=2)
    dest = Path(args.out) if args.out else None
    if dest:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
        print(f"ditulis: {dest}")
    else:
        print(text)
    print(f"\nats-match: {score}/100 ({band}) | missing critical: {len(out['missing_critical'])}", file=sys.stderr)
    return 0 if band != "weak" else 1


def cmd_salary(args: argparse.Namespace) -> int:
    answers = profile_check.canonical_answers(WS / "data" / "jobs.db")
    jd = Path(args.jd).read_text(encoding="utf-8", errors="replace")
    result = profile_check.salary_expectation(
        jd, answers, remote=args.remote, onsite_country=args.country, market_median=args.median
    )
    text = json.dumps(result, ensure_ascii=False, indent=2)
    dest = Path(args.out) if args.out else None
    if dest:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
        print(f"ditulis: {dest}")
    else:
        print(text)
    return 0


def cmd_median(args: argparse.Namespace) -> int:
    """Ask a dedicated model for the mid-market salary in that country."""
    prompt = (
        f"ROLE: {args.role}\nCOUNTRY: {args.country}\n"
        f"SENIORITY: {args.seniority or 'as stated by the role title'}\n"
        f"CONTEXT: {(args.context or '')[:600]}\n\nReturn the JSON now."
    )
    try:
        out = _json(_chat(SALARY_PLAN_SYSTEM, prompt, args.model, temperature=0))
    except Exception as exc:  # noqa: BLE001 - no estimate is better than a fake one
        out = {"currency": "", "median": 0, "median_idr": 0,
               "basis": f"median model unavailable: {type(exc).__name__}: {str(exc)[:120]}"}
    out.setdefault("currency", "")
    out.setdefault("median", 0)
    out.setdefault("median_idr", 0)
    text = json.dumps(out, ensure_ascii=False, indent=2)
    dest = Path(args.out) if args.out else None
    if dest:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
        print(f"ditulis: {dest}")
    else:
        print(text)
    print(f"\nmedian: {out.get('median')} {out.get('currency')} (~{out.get('median_idr')} IDR)", file=sys.stderr)
    return 0 if out.get("median") else 1


def cmd_salary_plan(args: argparse.Namespace) -> int:
    """One answer: what to type in the salary field for this posting, and why."""
    answers = profile_check.canonical_answers(WS / "data" / "jobs.db")
    jd = Path(args.jd).read_text(encoding="utf-8", errors="replace")
    remote, country = _remote_country(jd, answers, args.location or "")

    # A stated range is a fact: no model call needed.
    if profile_check.salary_range(jd):
        result = profile_check.salary_expectation(jd, answers, remote=remote and not country, onsite_country=country)
    elif remote and not country:
        result = profile_check.salary_expectation(jd, answers, remote=True)
    elif country and "indonesia" not in _fold(country):
        estimate: dict[str, Any] = {}
        try:
            estimate = _json(_chat(
                SALARY_PLAN_SYSTEM,
                f"ROLE: {args.role or ''}\nCOUNTRY: {country}\n"
                f"CONTEXT: {jd[:800]}\n\nReturn the JSON now.",
                args.model,
                temperature=0,
            ))
        except Exception as exc:  # noqa: BLE001 - a missing estimate becomes need_owner
            estimate = {"basis": f"median model unavailable: {type(exc).__name__}: {str(exc)[:120]}"}
        median = _positive(estimate.get("median"))
        median_idr = _positive(estimate.get("median_idr"))
        if not median:
            result = profile_check.salary_expectation(jd, answers, onsite_country=country)
            result["basis"] = estimate.get("basis", "")
        else:
            result = profile_check.salary_expectation(
                jd, answers, onsite_country=country, market_median=median,
                market_currency=str(estimate.get("currency") or "IDR").upper(),
                market_median_idr=median_idr or None,
            )
            result["median_range"] = {k: estimate.get(k) for k in ("min", "median", "max", "currency", "basis")}
    else:
        result = profile_check.salary_expectation(jd, answers)

    text = json.dumps(result, ensure_ascii=False, indent=2)
    dest = Path(args.out) if args.out else None
    if dest:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
        print(f"ditulis: {dest}")
    else:
        print(text)
    print(f"\nsalary-plan: {result.get('expected')} {result.get('currency')} ({result.get('source')})", file=sys.stderr)
    return 0


def _positive(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def cmd_verify_filled(args: argparse.Namespace) -> int:
    answers = profile_check.canonical_answers(WS / "data" / "jobs.db")
    filled = Path(args.filled).read_text(encoding="utf-8", errors="replace") if args.filled else sys.stdin.read()
    context: dict[str, Any] = {}
    if args.salary_context and Path(args.salary_context).is_file():
        context = json.loads(Path(args.salary_context).read_text(encoding="utf-8"))
    report = profile_check.verify_text(filled, answers, context)

    # The deterministic verdict wins; the model only reads fields the checks could not.
    if report.verdict in ("unverified", "need_owner") and args.ai:
        try:
            out = _json(_chat(VALIDATE_SYSTEM, f"WHAT THE AGENT FILLED:\n{filled}\n\nPROFILE:\n{bundle_text(profile_bundle())}\n\nValidate now.", args.model))
            ai_checks = out.get("checks") or []
            known = {check.field for check in report.checks}
            for item in ai_checks:
                field = str(item.get("field", ""))
                if field and field not in known and item.get("verdict") in ("wrong",):
                    report.add(profile_check.Check(field, "MISMATCH", str(item.get("reason", "AI review"))))
                    report.verdict = "invalid"
            report.needs_owner.extend(str(q) for q in (out.get("needs_owner") or []))
        except Exception as exc:  # noqa: BLE001 - the deterministic report still stands
            report.needs_owner.append(f"AI validator unavailable: {type(exc).__name__}: {str(exc)[:120]}")

    statuses = {check.status for check in report.checks}
    if "TYPO_SUSPECT" in statuses or "MISMATCH" in statuses or "invalid" in statuses:
        report.verdict = "invalid"
    elif report.needs_owner or "need_owner" in statuses:
        report.verdict = "need_owner"

    text = json.dumps(report.as_dict(), ensure_ascii=False, indent=2)
    dest = Path(args.out) if args.out else None
    if dest:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
        print(f"ditulis: {dest}")
    else:
        print(text)
    print(f"\nverify-filled: {report.verdict}", file=sys.stderr)
    return 0 if report.verdict == "valid" else 1


PROFILE_AUDIT_SYSTEM = """You check a candidate profile for consistency before it is used to fill job forms.
You receive the canonical answers. Return ONE JSON object:
{
  "decisions": [{"field": "...", "verdict": "ok|typo|ambiguous", "reason": "..."}],
  "needs_owner": ["<question only when the profile itself conflicts>"]
}
Rules:
- Judge only the fields listed under CHECKS.
- "typo" when a value differs from another profile value by one or two characters and is clearly the same fact.
- "ambiguous" only when two profile values genuinely conflict (e.g. two different birth dates).
- Never invent a value. Never suggest a replacement that is not already in the profile."""

ATS_SYSTEM = """You compare a job description with a candidate's CV and verified answers.
Return ONE JSON object:
{
  "must_have": ["<requirement the posting says is required>"],
  "nice_to_have": ["<preferred/plus requirement>"],
  "matched": [{"requirement": "<must_have or nice_to_have item>", "evidence": "<verbatim substring of the CV>"}],
  "missing_critical": ["<must-have with no CV evidence>"],
  "missing_nice": ["<nice-to-have with no CV evidence>"],
  "reframes": [{"keyword": "<adjacent skill>", "evidence": "<verbatim substring of the CV>", "framing": "<honest phrasing>"}],
  "risks": ["<short ATS or fit risk>"],
  "salary_median_estimate": {"currency": "IDR|USD|SGD|...", "value": 0, "reason": "<one line>"},
  "seniority": "<level the posting asks for>",
  "location": "<location/remote the posting states>"
}
Rules:
- evidence MUST be a verbatim substring of the CV. If you cannot quote it, do not claim the requirement as matched.
- reframes are ONLY for adjacent skills backed by real CV evidence. Never claim experience, years, companies, degrees or metrics that the CV does not state.
- A keyword the posting requires but the CV lacks belongs in missing_critical, not in matched.
- salary_median_estimate is a mid-market number for this role, seniority and location — neither the cheapest nor the highest."""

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

    pc = sub.add_parser("profile-check", help="cek konsistensi profil sebelum apply")
    pc.add_argument("--model", default=DEFAULT_MODEL)
    pc.add_argument("--out")
    pc.set_defaults(func=cmd_profile_check)

    ats = sub.add_parser("ats-match", help="skor kecocokan JD vs CV + risiko ATS")
    ats.add_argument("--jd", required=True)
    ats.add_argument("--location", default="", help="the posting's location, when it has one")
    ats.add_argument("--model", default=DEFAULT_MODEL)
    ats.add_argument("--strong", type=float, default=75.0)
    ats.add_argument("--borderline", type=float, default=55.0)
    ats.add_argument("--out")
    ats.set_defaults(func=cmd_ats_match)

    sal = sub.add_parser("salary", help="angka gaji yang harus diisi untuk posting ini")
    sal.add_argument("--jd", required=True)
    sal.add_argument("--remote", action="store_true")
    sal.add_argument("--country")
    sal.add_argument("--median", type=float)
    sal.add_argument("--out")
    sal.set_defaults(func=cmd_salary)

    med = sub.add_parser("median", help="tanya model khusus: median gaji role + negara")
    med.add_argument("--role", required=True)
    med.add_argument("--country", required=True)
    med.add_argument("--seniority", default="")
    med.add_argument("--context", default="")
    med.add_argument("--model", default=os.environ.get("AIHAWK_MEDIAN_MODEL", DEFAULT_MODEL))
    med.add_argument("--out")
    med.set_defaults(func=cmd_median)

    plan = sub.add_parser("salary-plan", help="angka gaji final: range posting > remote floor > median negara")
    plan.add_argument("--jd", required=True)
    plan.add_argument("--location", default="")
    plan.add_argument("--role", default="")
    plan.add_argument("--model", default=os.environ.get("AIHAWK_MEDIAN_MODEL", DEFAULT_MODEL))
    plan.add_argument("--out")
    plan.set_defaults(func=cmd_salary_plan)

    vf = sub.add_parser("verify-filled", help="cek isian form vs profil, typo = block")
    vf.add_argument("--filled", help="file berisi 'What was filled'; default stdin")
    vf.add_argument("--salary-context")
    vf.add_argument("--model", default=DEFAULT_MODEL)
    vf.add_argument("--ai", action="store_true", help="minta AI membaca field yang tidak dikenali")
    vf.add_argument("--out")
    vf.set_defaults(func=cmd_verify_filled)
    return p


if __name__ == "__main__":
    args = build_parser().parse_args()
    raise SystemExit(args.func(args))
