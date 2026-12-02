"""Check a filled form against the profile before the send control is clicked.

Installed into ``src/aihawk/`` by ``scripts/install.py`` and called from
``run_on_page`` in ``apply.py`` after the form says it is ready. The values are
read from the page itself, compared with the canonical answers, and a critical
mismatch stops the send instead of letting "Aidar" reach an employer.

Set ``AIHAWK_PRE_SUBMIT_CHECK=0`` to disable the check for one run.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any

try:  # installed into the AIHawk package
    from aihawk.profile_check import Report, salary_expectation, verify_fields
except ImportError:  # running from a checkout
    from profile_check import Report, salary_expectation, verify_fields

FIELDS_JS = """(() => Array.from(document.querySelectorAll('input, textarea, select'))
  .filter(el => !el.disabled && String(el.type || '').toLowerCase() !== 'hidden')
  .map(el => {
    let label = (el.labels && el.labels[0] && el.labels[0].innerText) || el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.name || el.id || '';
    label = String(label).replace(/\\s+/g, ' ').replace(/\\u2731/g, '').trim().slice(0, 120);
    let value = el.value || '';
    if (String(el.tagName).toLowerCase() === 'select' && el.selectedIndex >= 0) {
      value = (el.options[el.selectedIndex] && el.options[el.selectedIndex].text) || value;
    }
    if (String(el.type || '').toLowerCase() === 'checkbox' || String(el.type || '').toLowerCase() === 'radio') {
      value = el.checked ? (el.value || 'checked') : '';
    }
    return {label: label, name: el.name || el.id || '', value: String(value), type: String(el.type || el.tagName).toLowerCase()};
  }))()"""


@dataclass
class PreSubmitVerdict:
    ok: bool
    summary: str
    report: Report | None = None


def _tool_text(result: Any) -> str:
    parts = getattr(result, "content", None) or []
    return "\n".join(str(getattr(part, "text", "")) for part in parts if getattr(part, "text", ""))


def _fields(result: Any) -> list[dict[str, Any]]:
    text = _tool_text(result).strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except ValueError:
        start, end = text.find("["), text.rfind("]")
        if start < 0 or end <= start:
            return []
        try:
            parsed = json.loads(text[start:end + 1])
        except ValueError:
            return []
    return [item for item in parsed if isinstance(item, dict)] if isinstance(parsed, list) else []


def _answers_from_text(answers: str) -> dict[str, str]:
    """The canonical answers AIHawk already sends to the model: ``name: value`` lines."""
    out: dict[str, str] = {}
    for raw in (answers or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        name, value = line.split(":", 1)
        name = name.strip()
        if name and not name.startswith(("HARD RULES", "For ", "Gunakan", "Form ")):
            out[name] = value.strip()
    return out


def _salary_context(job: Any, answers: dict[str, str]) -> dict[str, Any]:
    description = str(getattr(job, "description", "") or "")
    location = str(getattr(job, "location", "") or "")
    haystack = f"{description}\n{location}".casefold()
    remote = any(word in haystack for word in ("fully remote", "remote", "work from home", "wfh", "anywhere"))
    country = None
    if location and "indonesia" not in location.casefold():
        country = location.split(",")[-1].strip()
    return salary_expectation(description, answers, remote=remote and not country, onsite_country=country)


def _log(ok: bool, report: Report | None, total: int = 0) -> None:
    """A one-line trace with no profile values, for proving the check actually ran."""
    if os.environ.get("AIHAWK_PRE_SUBMIT_LOG", "") != "1":
        return
    from datetime import datetime

    path = os.path.expanduser("~/.aihawk/data/presubmit.log")
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        statuses = sorted({check.status for check in (report.checks if report else [])})
        with open(path, "a", encoding="utf-8") as handle:
            checked = report.checked if report else 0
            handle.write(f"{datetime.now().isoformat(timespec='seconds')} ok={ok} fields={total} checked={checked} "
                         f"statuses={','.join(statuses) or 'none'}\n")
    except OSError:
        pass


async def check_before_submit(session: Any, answers: str, job: Any) -> PreSubmitVerdict | None:
    """Read the page's fields and return a verdict; None when the page cannot be read."""
    if os.environ.get("AIHAWK_PRE_SUBMIT_CHECK", "1") == "0":
        return None
    result = await session.call_tool("browser_evaluate", {"expression": FIELDS_JS})
    if getattr(result, "isError", False):
        return None
    fields = _fields(result)
    if not fields:
        return None

    canonical = _answers_from_text(answers)
    if not canonical:
        return None
    report = verify_fields(fields, canonical, _salary_context(job, canonical))
    if report.verdict == "invalid":
        detail = "; ".join(f"{check.field}: {check.detail}" for check in report.checks[:4])
        _log(False, report, len(fields))
        return PreSubmitVerdict(False, f"profile mismatch — {detail}", report)
    if report.verdict == "need_owner":
        detail = "; ".join(report.needs_owner[:4])
        _log(False, report, len(fields))
        return PreSubmitVerdict(False, f"missing profile data — {detail}", report)
    _log(True, report, len(fields))
    return PreSubmitVerdict(True, "form values match the profile", report)
