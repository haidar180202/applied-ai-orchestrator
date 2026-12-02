"""Deterministic profile, salary, and form-field checks.

This module is deliberately dependency-free (stdlib only) because the installer
copies it into the AIHawk library so the browser flow can run the same checks
before a form is submitted.

What it answers:
  * Is the canonical profile complete and consistent?        ``audit_profile``
  * What salary should be asked for this posting?            ``salary_expectation``
  * Does a field value match the canonical profile exactly?   ``verify_field``
  * Does a filled form contain typos or invented values?      ``verify_fields``

The rule for personal fields is exact-after-safe-normalisation. A near match is
reported as ``TYPO_SUSPECT`` and blocks — "Haidar" must never be sent as "Aidar".
Similarity is only used to *detect* a typo, never to auto-correct a value.

Run the built-in checks with:
    python scripts/profile_check.py --selftest
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Iterable

# Fields that identify the person. A mismatch here is never a warning.
CRITICAL_KEYS = (
    "first_name",
    "middle_name",
    "last_name",
    "full_name",
    "first_name_no_middle",
    "last_name_no_middle",
    "email",
    "phone",
    "date_of_birth",
    "location",
    "linkedin",
)

NAME_KEYS = ("full_name", "first_name", "middle_name", "last_name", "first_name_no_middle", "last_name_no_middle")
SALARY_KEYS = ("salary", "expected_salary", "salary_expectation", "compensation", "expected_compensation")

# Near matches at or above this ratio are treated as a typo of the canonical value.
TYPO_RATIO = 0.86

FORM_ARTEFACT_TYPES = {"file", "checkbox", "radio", "hidden", "submit", "button", "reset", "image"}
FORM_ARTEFACT_WORDS = (
    "consent",
    "gdpr",
    "sms",
    "captcha",
    "signature",
    "upload",
    "resume",
    "cover letter",
    "submit",
    "password",
    "account",
    "otp",
    "verification code",
)

ALIASES = {
    "first name": "first_name",    "firstname": "first_name",
    "given name": "first_name",
    "forename": "first_name",
    "middle name": "middle_name",
    "middlename": "middle_name",
    "last name": "last_name",
    "lastname": "last_name",
    "surname": "last_name",
    "family name": "last_name",
    "full name": "full_name",
    "fullname": "full_name",
    "name": "full_name",
    "your name": "full_name",
    "email": "email",
    "e-mail": "email",
    "e mail": "email",
    "email address": "email",
    "phone": "phone",
    "phone number": "phone",
    "mobile": "phone",
    "mobile number": "phone",
    "telephone": "phone",
    "contact number": "phone",
    "date of birth": "date_of_birth",
    "birth date": "date_of_birth",
    "birthday": "date_of_birth",
    "dob": "date_of_birth",
    "location": "location",
    "current location": "location",
    "city": "location",
    "address": "location",
    "where do you live": "location",
    "linkedin": "linkedin",
    "linkedin url": "linkedin",
    "linkedin profile": "linkedin",
    "salary": "salary",
    "current salary": "current_salary",
    "present salary": "current_salary",
    "current compensation": "current_salary",
    "expected salary": "salary",
    "salary expectation": "salary",
    "salary expectations": "salary",
    "expected compensation": "salary",
    "compensation": "salary",
    "desired salary": "salary",
    "notice period": "notice_period",
    "availability": "notice_period",
    "work authorization": "work_authorization",
    "work authorisation": "work_authorization",
    "authorized to work": "work_authorization",
    "visa status": "work_authorization",
}

# Fields whose value is a policy statement, not a verbatim profile fact. The model
# legitimately rephrases them ("Yes, needs sponsorship"), so they are reported as
# advisory and never block a send.
POLICY_KEYS = {"work_authorization", "notice_period", "salary", "current_salary"}

# Job-specific qualifiers: a form asking where you would *prefer* to work, or how
# you would relocate, is not asking for the profile's home city.
POLICY_LABEL_WORDS = (
    "preferred",
    "preference",
    "desired",
    "willing",
    "relocat",
    "work location",
    "office location",
    "onsite location",
    "reason",
    "why ",
    "negotiab",
    "explain",
    "justif",
)


# --------------------------------------------------------------------- text
def fold(value: Any) -> str:
    """Lowercase, accent-folded, single-spaced text for comparison."""
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(char for char in text if not unicodedata.combining(char))
    return " ".join(text.casefold().split())


def norm_name(value: Any) -> str:
    """Letters, digits and single spaces only — punctuation and case do not matter."""
    text = fold(value)
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    return " ".join(text.split())


def norm_email(value: Any) -> str:
    return str(value or "").strip().casefold()


def norm_phone(value: Any) -> str:
    """Digits only, with an Indonesian 0… prefix written as 62…."""
    digits = re.sub(r"\D", "", str(value or ""))
    if digits.startswith("0"):
        digits = "62" + digits[1:]
    return digits


def norm_date(value: Any) -> str:
    """A best-effort ISO date; the original folded text when no format matches."""
    text = str(value or "").strip()
    for pattern in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%d %B %Y", "%B %d, %Y", "%d %b %Y", "%b %d, %Y", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, pattern).date().isoformat()
        except ValueError:
            continue
    return fold(text)


def similarity(left: Any, right: Any) -> float:
    return SequenceMatcher(None, str(left or ""), str(right or "")).ratio()


def _digits(value: Any) -> str:
    return re.sub(r"\D", "", str(value or ""))


# ------------------------------------------------------------------- salary
MONEY_RE = re.compile(
    r"(?:(?P<cur>IDR|Rp|USD|US\$|\$|EUR|€|GBP|£|SGD|MYR|AUD|THB|฿|PHP|₱|VND|₫|JPY|¥|CNY|KRW|₩|HKD|TWD|NT\$|NZD|CAD|CHF|SAR|QAR|AED|INR|₹)\s*)?"
    r"(?P<num>\d[\d.,]*)\s*(?P<scale>juta|jt|million|m|k)?"
    r"(?:\s*(?:-|–|—|to|s/d|sampai)\s*"
    r"(?:(?P<cur2>IDR|Rp|USD|US\$|\$|EUR|€|GBP|£|SGD|MYR|AUD|THB|฿|PHP|₱|VND|₫|JPY|¥|CNY|KRW|₩|HKD|TWD|NT\$|NZD|CAD|CHF|SAR|QAR|AED|INR|₹)\s*)?"
    r"(?P<num2>\d[\d.,]*)\s*(?P<scale2>juta|jt|million|m|k)?)?",
    re.IGNORECASE,
)
CURRENCY_MAP = {
    "rp": "IDR", "idr": "IDR", "us$": "USD", "$": "USD", "usd": "USD",
    "€": "EUR", "eur": "EUR", "£": "GBP", "gbp": "GBP",
    "sgd": "SGD", "myr": "MYR", "aud": "AUD", "thb": "THB", "฿": "THB",
    "php": "PHP", "₱": "PHP", "vnd": "VND", "₫": "VND", "jpy": "JPY", "¥": "JPY",
    "cny": "CNY", "krw": "KRW", "₩": "KRW", "hkd": "HKD", "twd": "TWD", "nt$": "TWD",
    "nzd": "NZD", "cad": "CAD", "chf": "CHF", "sar": "SAR", "qar": "QAR",
    "aed": "AED", "inr": "INR", "₹": "INR",
}


def _number(raw: str, scale: str | None) -> float:
    text = raw.replace(" ", "")
    # 19.000.000 (id) or 19,000,000 (en): the last separator is the decimal one only when it is short.
    if text.count(",") and text.count("."):
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif text.count(","):
        parts = text.split(",")
        text = text.replace(",", "") if len(parts[-1]) == 3 else text.replace(",", ".")
    elif text.count("."):
        parts = text.split(".")
        text = text.replace(".", "") if len(parts[-1]) == 3 else text
    try:
        value = float(text)
    except ValueError:
        return 0.0
    factor = {"juta": 1_000_000, "jt": 1_000_000, "million": 1_000_000, "m": 1_000_000, "k": 1_000}.get((scale or "").lower(), 1)
    return value * factor


TRAILING_CURRENCY_RE = re.compile(r"^[\s)]*(IDR|Rp|USD|US\$|\$|EUR|€|GBP|£|SGD|MYR|AUD|THB|฿|PHP|₱|VND|₫|JPY|¥|CNY|KRW|₩|HKD|TWD|NT\$|NZD|CAD|CHF|SAR|QAR|AED|INR|₹)\b", re.IGNORECASE)


def _currency_after(text: str, pos: int) -> str:
    """A currency written after the amount, as in ``19.000.000 IDR``."""
    match = TRAILING_CURRENCY_RE.match((text or "")[pos : pos + 12])
    return match.group(1) if match else ""


def money_mentions(text: str) -> list[dict[str, Any]]:
    """Every money-looking amount in the text, with its currency when stated."""
    out: list[dict[str, Any]] = []
    for match in MONEY_RE.finditer(text or ""):
        raw = match.group("num")
        scale = match.group("scale")
        currency_token = match.group("cur") or _currency_after(text, match.end())
        if not currency_token and not scale and not match.group("num2"):
            # A bare number is only money when a scale word or a currency says so.
            continue
        currency = CURRENCY_MAP.get(currency_token.lower(), "IDR")
        value = _number(raw, scale)
        if value <= 0:
            continue
        out.append({"currency": currency, "value": value})
    return out


def salary_range(text: str) -> dict[str, Any] | None:
    """The low and high amount of a stated salary range, or a single amount as both.

    A bare ``3-5`` is a years-of-experience range, not money: a currency symbol or
    a scale word (juta/jt/k/million) must be present.
    """
    for match in MONEY_RE.finditer(text or ""):
        if not match.group("num2"):
            continue
        currency_token = match.group("cur") or match.group("cur2") or _currency_after(text, match.end())
        if not (currency_token or match.group("scale") or match.group("scale2")):
            continue
        currency = CURRENCY_MAP.get(currency_token.lower(), "IDR")
        low = _number(match.group("num"), match.group("scale"))
        high = _number(match.group("num2"), match.group("scale2"))
        if low > 0 and high > 0:
            return {"currency": currency, "min": min(low, high), "max": max(low, high)}
    return None


def salary_expectation(
    jd_text: str,
    answers: dict[str, str],
    *,
    remote: bool = False,
    onsite_country: str | None = None,
    market_median: float | None = None,
    market_currency: str = "IDR",
    market_median_idr: float | None = None,
) -> dict[str, Any]:
    """The number to put in a salary field, and why.

    Priority, from the owner's rules:
      1. A stated min-max range in the posting -> the MAXIMUM.
      2. A fully remote role -> may be slightly lower, never below the profile floor.
      3. An onsite role outside the owner's country -> the country's mid-market median,
         but the IDR floor always wins: never accept less than the floor in THP.
    """
    parsed = salary_range(jd_text)
    floor = _float(answers.get("salary_floor_idr") or answers.get("salary_minimum_idr") or answers.get("min_salary") or answers.get("salary_floor"))
    base = {
        "posting_range": parsed,
        "floor_idr": floor,
        "remote": remote,
        "onsite_country": onsite_country,
        "market_median": market_median,
        "market_currency": market_currency,
        "market_median_idr": market_median_idr,
    }
    if parsed:
        return {**base, "expected": parsed["max"], "currency": parsed["currency"], "source": "posting_max", "verdict": "ready"}
    if remote:
        if floor is None:
            return {**base, "expected": None, "currency": "IDR", "source": "remote_floor", "verdict": "need_owner",
                    "reason": "fully remote role but the profile has no salary floor"}
        return {**base, "expected": floor, "currency": "IDR", "source": "remote_floor", "verdict": "ready",
                "reason": "fully remote; the profile floor is the lowest acceptable number"}
    if onsite_country and market_median:
        # Bos's rule: the country's mid median, but never below the IDR floor in THP.
        if market_median_idr and floor and market_median_idr < floor:
            return {**base, "expected": floor, "currency": "IDR", "source": "market_median_floor", "verdict": "ready",
                    "reason": "the local mid median converts below the IDR floor; ask the floor in THP, never less"}
        return {**base, "expected": market_median, "currency": market_currency, "source": "market_median", "verdict": "ready",
                "reason": "onsite outside Indonesia; the country's mid median, neither the cheapest nor the highest"}
    return {**base, "expected": None, "currency": "IDR", "source": "unknown", "verdict": "need_ai",
            "reason": "onsite salary needs a market median for the role and location"}


def _float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(".", "").replace(",", "")) if str(value).replace(".", "").replace(",", "").isdigit() else float(value)
    except (TypeError, ValueError):
        return None


def check_salary(value: Any, context: dict[str, Any]) -> dict[str, Any]:
    """Whether a filled salary follows the owner's rules."""
    mentioned = money_mentions(str(value))
    if not mentioned:
        return {"status": "unknown", "reason": "no amount could be read"}
    amount = mentioned[0]
    currency = amount["currency"]
    number = amount["value"]
    expected = context.get("expected")
    source = context.get("source")
    floor = context.get("floor_idr")

    if source == "posting_max" and expected:
        if currency != context.get("currency", currency):
            return {"status": "invalid", "reason": f"currency {currency} does not match the posting {context.get('currency')}"}
        if number < expected:
            return {"status": "invalid", "reason": f"posting states a maximum of {expected:.0f}; expected that maximum"}
        if number > expected:
            return {"status": "warn", "reason": f"above the posting maximum ({expected:.0f}); use exactly the maximum"}
        return {"status": "ok", "reason": "the posting's maximum"}

    if context.get("remote") and floor:
        if currency != "IDR":
            return {"status": "invalid", "reason": f"remote floor is in IDR, not {currency}"}
        if number < floor:
            return {"status": "invalid", "reason": f"below the profile floor of {floor:.0f} IDR THP"}
        return {"status": "ok", "reason": "fully remote, at or above the profile floor"}

    if source == "market_median_floor" and expected:
        if currency != "IDR":
            return {"status": "invalid", "reason": "the country's median is below the IDR floor, so the answer must be in IDR"}
        if number < expected:
            return {"status": "invalid", "reason": f"below the IDR floor of {expected:.0f} THP; the floor always wins"}
        return {"status": "ok", "reason": "the local median was below the floor, so the floor is used"}

    if source == "market_median" and expected:
        if currency != context.get("currency", currency):
            return {"status": "invalid", "reason": f"currency {currency} does not match the market estimate {context.get('currency')}"}
        ratio = number / expected if expected else 1
        if ratio < 0.7:
            return {"status": "invalid", "reason": "far below the market median; not a realistic onsite expectation"}
        if ratio > 1.6:
            return {"status": "warn", "reason": "far above the market median; likely too expensive"}
        return {"status": "ok", "reason": "near the market median"}
    return {"status": "unknown", "reason": "no salary rule applied"}


# ---------------------------------------------------------------- canonical
def canonical_answers(db_path: Path) -> dict[str, str]:
    """Every verified answer: ``person`` values win, ``cv`` fills the gaps."""
    if not Path(db_path).is_file():
        return {}
    con = sqlite3.connect(db_path)
    try:
        rows = con.execute(
            "SELECT name, value, source FROM answers WHERE source IN ('person','cv') "
            "ORDER BY CASE source WHEN 'person' THEN 0 ELSE 1 END"
        ).fetchall()
    finally:
        con.close()
    out: dict[str, str] = {}
    for name, value, _source in rows:
        out.setdefault(str(name), str(value))
    return out


# ------------------------------------------------------------------- audit
@dataclass
class Check:
    field: str
    status: str  # ok | warn | fail | ai_review
    detail: str = ""


@dataclass
class Report:
    verdict: str  # ready | need_ai | need_owner | invalid
    checks: list[Check] = field(default_factory=list)
    needs_owner: list[str] = field(default_factory=list)
    checked: int = 0

    def add(self, check: Check) -> None:
        self.checks.append(check)

    def counts(self) -> dict[str, int]:
        out = {"ok": 0, "warn": 0, "fail": 0, "ai_review": 0}
        for check in self.checks:
            out[check.status] = out.get(check.status, 0) + 1
        return out

    def as_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "checks": [check.__dict__ for check in self.checks],
            "needs_owner": self.needs_owner,
            "checked": self.checked,
            "counts": self.counts(),
        }


def audit_profile(answers: dict[str, str]) -> Report:
    """Check the canonical profile before it is used for an application."""
    report = Report(verdict="ready")

    required = ("first_name", "last_name", "full_name", "email", "phone", "location")
    for key in required:
        if not str(answers.get(key, "")).strip():
            report.add(Check(key, "fail", "missing; the form will be filled blind"))

    for key in ("first_name", "last_name", "full_name", "first_name_no_middle", "last_name_no_middle", "middle_name",
                "email", "phone", "location", "linkedin", "date_of_birth"):
        value = answers.get(key)
        if value is None:
            continue
        if "YOUR_" in str(value).upper():
            report.add(Check(key, "fail", "still a placeholder from the template"))

    email = str(answers.get("email", "")).strip()
    if email and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        report.add(Check("email", "fail", "not a valid address"))
    phone = norm_phone(answers.get("phone"))
    if answers.get("phone") and len(phone) < 9:
        report.add(Check("phone", "fail", "too short for an international number"))
    dob = str(answers.get("date_of_birth", "")).strip()
    if dob:
        parsed = norm_date(dob)
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", parsed):
            report.add(Check("date_of_birth", "ai_review", f"could not read {dob!r} as a date"))

    first = norm_name(answers.get("first_name"))
    middle = norm_name(answers.get("middle_name"))
    last = norm_name(answers.get("last_name"))
    full = norm_name(answers.get("full_name"))
    if first and full and first not in full:
        report.add(Check("full_name", "ai_review", "does not contain first_name"))
    if last and full and last not in full:
        report.add(Check("full_name", "ai_review", "does not contain last_name"))
    expected_no_middle = " ".join(part for part in (first, middle) if part)
    if answers.get("first_name_no_middle") and expected_no_middle:
        if norm_name(answers["first_name_no_middle"]) != expected_no_middle:
            report.add(Check("first_name_no_middle", "ai_review",
                             f"expected {expected_no_middle!r} from first+middle"))

    if not (answers.get("salary_floor_idr") or answers.get("salary_minimum_idr") or answers.get("min_salary") or answers.get("salary_floor")):
        report.add(Check("salary_floor_idr", "ai_review", "no salary floor; remote salary cannot be checked"))

    statuses = {check.status for check in report.checks}
    if "fail" in statuses:
        report.verdict = "invalid"
    elif "ai_review" in statuses:
        report.verdict = "need_ai"
    return report


# -------------------------------------------------------------- field match
def canonical_key(label: str, name: str = "") -> str | None:
    """Map a form label or input name to a canonical answer key.

    Matching is per word: ``Relocation`` must not be read as ``location``. Longer
    aliases win, so ``work location`` beats ``location``.
    """
    aliases = sorted(ALIASES, key=len, reverse=True)
    for raw in (label, name):
        key = fold(raw).replace("_", " ").replace("*", "").strip(" :")
        key = re.sub(r"\s+", " ", key)
        if key in ALIASES:
            return ALIASES[key]
        for alias in aliases:
            if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", key):
                return ALIASES[alias]
    return None


def is_policy_label(label: str) -> bool:
    """True when the label asks about preference/relocation, not the profile's own value."""
    folded = fold(label)
    return any(word in folded for word in POLICY_LABEL_WORDS)


def compare_value(key: str, expected: str, filled: str) -> tuple[str, str]:
    """``(status, reason)`` for one personal field. Exact after safe normalisation."""
    if key in NAME_KEYS:
        left, right = norm_name(expected), norm_name(filled)
    elif key == "email":
        left, right = norm_email(expected), norm_email(filled)
    elif key == "phone":
        left, right = norm_phone(expected), norm_phone(filled)
    elif key == "date_of_birth":
        left, right = norm_date(expected), norm_date(filled)
    elif key == "location":
        left, right = fold(expected), fold(filled)
        if left != right and re.search(rf"(?<![a-z0-9]){re.escape(left)}(?![a-z0-9])", right):
            # The profile city is there verbatim; extra qualifiers ("Remote worldwide OK") are fine.
            return "ok", "canonical location plus qualifiers"
    elif key == "linkedin":
        left = re.sub(r"^https?://(www\.)?", "", norm_email(expected)).rstrip("/")
        right = re.sub(r"^https?://(www\.)?", "", norm_email(filled)).rstrip("/")
    elif key == "salary":
        return "salary", "handled by the salary rule"
    else:
        left, right = fold(expected), fold(filled)

    if not right:
        return "ok", "empty"
    if left == right:
        return "ok", "exact"
    ratio = similarity(left, right)
    if ratio >= TYPO_RATIO:
        return "TYPO_SUSPECT", f"close to {expected!r} but not equal (similarity {ratio:.2f})"
    return "MISMATCH", f"expected {expected!r}"


def verify_field(field: dict[str, Any], answers: dict[str, str], salary_context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Check one form field against the canonical profile."""
    label = str(field.get("label") or "")
    name = str(field.get("name") or "")
    value = str(field.get("value") or "")
    kind = str(field.get("type") or "").lower()
    key = canonical_key(label, name)
    record = {"field": label or name, "key": key, "filled": value, "status": "ok", "reason": ""}

    if kind in FORM_ARTEFACT_TYPES or any(word in fold(label) for word in FORM_ARTEFACT_WORDS):
        record["reason"] = "form artefact, not profile data"
        return record
    if not value.strip():
        record["reason"] = "empty"
        return record
    if not key:
        record["reason"] = "not a personal field"
        return record
    if is_policy_label(label):
        record.update(status="advisory", reason="job-specific preference, not the profile's own value")
        return record
    if key == "salary":
        context = salary_context or {}
        verdict = check_salary(value, context)
        if context.get("source") not in ("posting_max", "remote_floor", "market_median", "market_median_floor") \
                and verdict["status"] == "invalid":
            # Without a rule there is nothing to enforce: report it, never block on a guess.
            record.update(status="advisory", reason=f"no salary rule applied — {verdict.get('reason', '')}")
            return record
        record.update(status=verdict["status"], reason=verdict.get("reason", ""))
        return record
    if key in POLICY_KEYS:
        record.update(status="advisory", reason="policy answer; wording may legitimately differ")
        return record
    expected = answers.get(key)
    if expected in (None, ""):
        record.update(status="need_owner", reason=f"{key} is not in the profile")
        return record
    status, reason = compare_value(key, str(expected), value)
    record.update(status=status, reason=reason)
    return record


def _pairs(text: str) -> list[dict[str, str]]:
    """Read ``label: value`` lines from a free-form 'What was filled' note."""
    out: list[dict[str, str]] = []
    for raw in (text or "").splitlines():
        line = raw.strip().lstrip("-*• ").strip()
        if not line or line.startswith("#"):
            continue
        separator = ":" if ":" in line else ("=" if "=" in line else "")
        if not separator:
            continue
        label, value = line.split(separator, 1)
        label, value = label.strip(), value.strip()
        if not label or not value or "://" in label:
            continue
        out.append({"label": label, "name": label, "value": value, "type": "text"})
    return out


def verify_fields(fields: Iterable[dict[str, Any]], answers: dict[str, str],
                  salary_context: dict[str, Any] | None = None) -> Report:
    """Check every field the form says it filled."""
    report = Report(verdict="valid")
    checked = 0
    for item in fields:
        result = verify_field(item, answers, salary_context)
        if result["status"] == "ok":
            checked += 1
            continue
        checked += 1
        report.add(Check(result["field"], result["status"], result["reason"]))
        if result["status"] == "need_owner":
            report.needs_owner.append(f"{result['field']}: {result['reason']}")

    report.checked = checked
    statuses = {check.status for check in report.checks}
    if "TYPO_SUSPECT" in statuses or "MISMATCH" in statuses or "invalid" in statuses:
        report.verdict = "invalid"
    elif "need_owner" in statuses:
        report.verdict = "need_owner"
    elif "warn" in statuses or "unknown" in statuses:
        report.verdict = "valid"
    elif checked == 0:
        report.verdict = "unverified"
    return report


def verify_text(text: str, answers: dict[str, str], salary_context: dict[str, Any] | None = None) -> Report:
    """Check a free-form 'What was filled' note, including names anywhere in it."""
    report = verify_fields(_pairs(text), answers, salary_context)
    canonical_tokens: dict[str, str] = {}
    for key in ("full_name", "first_name", "middle_name", "last_name"):
        for token in norm_name(answers.get(key)).split():
            if len(token) >= 4:
                canonical_tokens[token] = key
    if not canonical_tokens:
        return report
    for token in re.findall(r"[A-Za-z][A-Za-z'\-]{3,}", text):
        token_norm = norm_name(token)
        if not token_norm or token_norm in canonical_tokens:
            continue
        # Compare a filled token to each canonical name token: "Aidar" against "Haidar".
        for canonical, key in canonical_tokens.items():
            ratio = similarity(token_norm, canonical)
            if ratio >= TYPO_RATIO:
                report.add(Check(key, "TYPO_SUSPECT",
                                 f"the filled text has {token!r}, close to {answers.get(key)!r} (similarity {ratio:.2f})"))
                report.verdict = "invalid"
                return report
    return report


# ---------------------------------------------------------------- selftest
def _fixture() -> dict[str, str]:
    return {
        "first_name": "Haidar",
        "middle_name": "Pratama",
        "last_name": "Nugroho",
        "full_name": "Haidar Pratama Nugroho",
        "first_name_no_middle": "Haidar Pratama",
        "last_name_no_middle": "Nugroho",
        "email": "owner@example.com",
        "phone": "+62 812-3456-7890",
        "date_of_birth": "18 February 2002",
        "location": "Jakarta, Indonesia",
        "linkedin": "https://linkedin.com/in/example",
        "salary_floor_idr": "19000000",
    }


def selftest() -> int:
    answers = _fixture()
    cases: list[tuple[str, bool, str]] = []

    def check(name: str, condition: bool, detail: str = "") -> None:
        cases.append((name, condition, detail))

    audit = audit_profile(answers)
    check("clean profile is ready", audit.verdict == "ready", str(audit.as_dict()))

    good = verify_text("First name: Haidar\nLast name: Nugroho\nEmail: owner@example.com", answers)
    check("exact fields pass", good.verdict == "valid", str(good.as_dict()))

    typo = verify_text("First name: Aidar\nLast name: Nugroho", answers)
    check("Haidar -> Aidar blocks", typo.verdict == "invalid" and any(c.status == "TYPO_SUSPECT" for c in typo.checks),
          str(typo.as_dict()))

    email = verify_text("Email: wrong@example.com", answers)
    check("different email blocks", email.verdict == "invalid", str(email.as_dict()))

    phone = verify_text("Phone: +62 812-3456-7891", answers)
    check("one digit off in phone blocks", phone.verdict == "invalid", str(phone.as_dict()))

    free_text = verify_text("The form was filled for Haidar Aidar Nugroho.", answers)
    check("typo anywhere in the note blocks", free_text.verdict == "invalid", str(free_text.as_dict()))

    rng = salary_range("Salary: Rp 15.000.000 - Rp 25.000.000 per month")
    check("salary range max is read", bool(rng) and rng["max"] == 25_000_000, str(rng))

    context = salary_expectation("Salary: Rp 15.000.000 - Rp 25.000.000", answers)
    check("posting max becomes the expectation", context["expected"] == 25_000_000, str(context))
    check("posting max: below max blocks", check_salary("Rp 20.000.000", context)["status"] == "invalid")
    check("posting max: exact max passes", check_salary("Rp 25.000.000", context)["status"] == "ok")

    remote = salary_expectation("No salary stated.", answers, remote=True)
    check("remote floor is the profile floor", remote["expected"] == 19_000_000, str(remote))
    check("remote below floor blocks", check_salary("Rp 18.000.000", remote)["status"] == "invalid")
    check("remote at floor passes", check_salary("Rp 19.000.000", remote)["status"] == "ok")
    est = verify_field({"label": "Expected salary", "value": "Negotiable, minimum 19.000.000 IDR"},
                       answers, {"source": "market_median", "currency": "THB", "expected": 80000,
                                 "floor_idr": 19_000_000})
    check("median in the wrong currency blocks", est["status"] == "invalid", str(est))
    guess = verify_field({"label": "Expected salary", "value": "Negotiable"},
                         answers, {"source": "unknown"})
    check("a guess with no rule is advisory", guess["status"] in ("advisory", "unknown"), str(guess))
    stated = verify_field({"label": "Expected salary", "value": "Rp 20.000.000"}, answers, context)
    check("stated range still blocks", stated["status"] == "invalid", str(stated))

    overseas = salary_expectation("No salary stated.", answers, onsite_country="Singapore", market_median=30_000_000)
    check("overseas uses the median", overseas["expected"] == 30_000_000, str(overseas))
    check("overseas far below median blocks", check_salary("Rp 8.000.000", overseas)["status"] == "invalid")
    check("overseas at median passes", check_salary("Rp 30.000.000", overseas)["status"] == "ok")

    low = salary_expectation("No salary stated.", answers, onsite_country="Thailand", market_median=12_000,
                             market_currency="THB", market_median_idr=5_400_000)
    check("overseas median below floor falls back to the floor",
          low["expected"] == 19_000_000 and low["currency"] == "IDR" and low["source"] == "market_median_floor",
          str(low))
    check("floor fallback rejects a lower number", check_salary("Rp 15.000.000", low)["status"] == "invalid")
    check("floor fallback accepts the floor", check_salary("Rp 19.000.000", low)["status"] == "ok")

    bad = _fixture()
    bad["email"] = "not-an-email"
    check("invalid email fails the audit", audit_profile(bad).verdict == "invalid")

    check("Relocation is not read as location", canonical_key("Relocation", "relocation") is None)
    check("current salary maps to its own key", canonical_key("Current salary", "") == "current_salary")
    why = verify_field({"label": "salary_reason",
                        "value": "Relocating means aligning with the local standard, never below IDR 19,000,000 THP."},
                       answers, {"source": "market_median", "currency": "THB", "expected": 75000, "floor_idr": 19_000_000})
    check("a salary explanation is advisory", why["status"] == "advisory", str(why))
    check("baht is read as money", money_mentions("80,000 THB per month") == [{"currency": "THB", "value": 80000.0}])
    neg = verify_field({"label": "salary_negotiability", "value": "Negotiable, minimum IDR 19,000,000"},
                       answers, {"source": "market_median", "currency": "THB", "expected": 80000, "floor_idr": 19_000_000})
    check("negotiability is advisory", neg["status"] == "advisory", str(neg))
    pref = verify_field({"label": "Preferred work location", "value": "Bangkok, Thailand"}, answers)
    check("preferred location is advisory", pref["status"] == "advisory", str(pref))
    plain = verify_field({"label": "Location", "value": "Bandung, Indonesia"}, answers)
    check("plain location still blocks", plain["status"] == "MISMATCH", str(plain))
    qual = verify_field({"label": "location", "value": "Jakarta, Indonesia. Remote worldwide OK."}, answers)
    check("canonical location with qualifiers passes", qual["status"] == "ok", str(qual))
    policy = verify_field({"label": "Work authorization", "value": "Yes, needs sponsorship"}, answers)
    check("work authorization is advisory", policy["status"] == "advisory", str(policy))
    mixed = verify_fields([
        {"label": "Full name", "value": "Haidar Pratama Nugroho", "type": "text"},
        {"label": "Preferred work location", "value": "Bangkok, Thailand", "type": "text"},
        {"label": "Work authorization", "value": "Yes, needs sponsorship", "type": "text"},
    ], answers)
    check("advisory fields do not block", mixed.verdict == "valid", str(mixed.as_dict()))

    passed = sum(1 for _, ok, _ in cases if ok)
    for name, ok, detail in cases:
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f": {detail}" if not ok else ""))
    print(f"\n  {passed}/{len(cases)} PASS, {len(cases) - passed} FAIL")
    return 1 if passed != len(cases) else 0


# --------------------------------------------------------------------- CLI
def _load_json(path: str | None) -> dict[str, Any]:
    if not path:
        return {}
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--selftest", action="store_true", help="run the built-in cases")
    sub = parser.add_subparsers(dest="cmd")

    audit = sub.add_parser("audit", help="check the canonical profile")
    audit.add_argument("--db", default=str(Path.home() / ".aihawk" / "data" / "jobs.db"))
    audit.add_argument("--json", action="store_true")

    salary = sub.add_parser("salary", help="what to ask for this posting")
    salary.add_argument("--jd", required=True)
    salary.add_argument("--db", default=str(Path.home() / ".aihawk" / "data" / "jobs.db"))
    salary.add_argument("--remote", action="store_true")
    salary.add_argument("--country")
    salary.add_argument("--median", type=float)
    salary.add_argument("--out")

    verify = sub.add_parser("verify-text", help="check a 'What was filled' note")
    verify.add_argument("--filled", required=True)
    verify.add_argument("--db", default=str(Path.home() / ".aihawk" / "data" / "jobs.db"))
    verify.add_argument("--salary-context")
    verify.add_argument("--out")

    verify_fields_cmd = sub.add_parser("verify-fields", help="check structured form fields (JSON)")
    verify_fields_cmd.add_argument("--fields", required=True)
    verify_fields_cmd.add_argument("--db", default=str(Path.home() / ".aihawk" / "data" / "jobs.db"))
    verify_fields_cmd.add_argument("--salary-context")
    verify_fields_cmd.add_argument("--out")

    args = parser.parse_args(argv)
    if args.selftest:
        return selftest()

    if args.cmd == "audit":
        report = audit_profile(canonical_answers(Path(args.db)))
        print(json.dumps(report.as_dict(), ensure_ascii=False, indent=2))
        return 0 if report.verdict == "ready" else 1

    if args.cmd == "salary":
        jd = Path(args.jd).read_text(encoding="utf-8", errors="replace")
        result = salary_expectation(jd, canonical_answers(Path(args.db)), remote=args.remote,
                                    onsite_country=args.country, market_median=args.median)
        text = json.dumps(result, ensure_ascii=False, indent=2)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
            print(f"ditulis: {args.out}")
        else:
            print(text)
        return 0

    if args.cmd == "verify-text":
        report = verify_text(Path(args.filled).read_text(encoding="utf-8", errors="replace"),
                             canonical_answers(Path(args.db)), _load_json(args.salary_context))
        text = json.dumps(report.as_dict(), ensure_ascii=False, indent=2)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
            print(f"ditulis: {args.out}")
        else:
            print(text)
        return 0 if report.verdict == "valid" else 1

    if args.cmd == "verify-fields":
        fields = json.loads(Path(args.fields).read_text(encoding="utf-8"))
        report = verify_fields(fields, canonical_answers(Path(args.db)), _load_json(args.salary_context))
        text = json.dumps(report.as_dict(), ensure_ascii=False, indent=2)
        if args.out:
            Path(args.out).write_text(text, encoding="utf-8")
            print(f"ditulis: {args.out}")
        else:
            print(text)
        return 0 if report.verdict == "valid" else 1

    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
