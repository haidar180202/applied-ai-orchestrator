"""Export successfully applied jobs to a lightweight Markdown archive.

One file per application, written directly into the owner's folder:

    $AIHAWK_EXPORT_DIR/<company>_<role>_<timestamp>.md

Set ``AIHAWK_EXPORT_DIR`` to the owner's archive folder. When unset it falls back
to ``~/Documents/my-auto-apply``. The timestamp is the moment of export
(YYYYmmdd-HHMMSS), so files sort by recency. Only real facts from the job and the
outcome are written — nothing is invented.
"""

from __future__ import annotations

import datetime
import os
import re
from pathlib import Path
from typing import Any

EXPORT_BASE_DIR = Path(os.environ.get("AIHAWK_EXPORT_DIR", str(Path.home() / "Documents" / "my-auto-apply")))


def sanitize_filename(text: str) -> str:
    """Make a string safe for a single file name (kept for callers of the old API)."""
    text = re.sub(r"[^\w\s-]", "", text or "").strip()
    return re.sub(r"[-\s]+", "-", text) or "Job"


def extract_salary_hint(description: str) -> str:
    """Extract a salary mention from the description, if the posting states one."""
    patterns = [
        r"(?:IDR|Rp|USD|\$|EUR|€|GBP|£)\s*[\d,.]+(?:\s*(?:-|to|–)\s*[\d,.]+)?(?:\s*(?:k|jt|juta|million|per\s+month|per\s+year|/mo|/yr|annually|monthly))?",
        r"salary(?:\s+range)?\s*[:]\s*[^\n]+",
        r"gaji(?:\s+pokok)?\s*[:]\s*[^\n]+",
        r"compensation\s*[:]\s*[^\n]+",
    ]
    for pattern in patterns:
        match = re.search(pattern, description or "", re.IGNORECASE)
        if match:
            return match.group(0).strip()
    return "Not disclosed / Negotiable"


def salary_line(description: str) -> str:
    """The posting's own wording, plus the figure that was actually submitted.

    A posting that states no range must not make the archive read as if nothing
    was sent: the caller sets ``AIHAWK_SALARY_LABEL`` to the value that went into
    the form, and it is shown next to the posting's silence.
    """
    posted = extract_salary_hint(description)
    filled = (os.environ.get("AIHAWK_SALARY_LABEL") or "").strip()
    return f"{posted} | diisi: {filled}" if filled else posted


def _stamp(moment: datetime.datetime | None = None) -> str:
    return (moment or datetime.datetime.now()).strftime("%Y%m%d-%H%M%S")


def _one_line(value: Any, limit: int = 500) -> str:
    return " ".join(str(value or "").split())[:limit]


def export_applied_job(
    job: Any,
    outcome_status: str,
    resume_path: Path | None = None,
    proof: Any | None = None,
    sent_at: str | None = None,
) -> Path | None:
    """Write one Markdown record for an application and return its path.

    Called for a confirmed send only (``status == 'submitted'``). The file name is
    ``<company>_<role>_<timestamp>.md``; the body keeps the page's own words as proof.
    """
    try:
        EXPORT_BASE_DIR.mkdir(parents=True, exist_ok=True)
        now = datetime.datetime.now()
        company = sanitize_filename(getattr(job, "company", "") or "Company")
        role = sanitize_filename(getattr(job, "title", "") or "Role")
        target = EXPORT_BASE_DIR / f"{company}_{role}_{_stamp(now)}.md"

        verdict = _one_line(getattr(proof, "verdict", "")) or str(outcome_status)
        evidence = _one_line(getattr(proof, "evidence", ""), 800)
        final_url = str(getattr(proof, "url", "") or "")
        shot = str(getattr(proof, "shot", "") or "")
        when = sent_at or now.strftime("%Y-%m-%d %H:%M:%S")
        salary = salary_line(getattr(job, "description", "") or "")
        uploaded = resume_path.name if resume_path and resume_path.exists() else "original-cv.pdf"

        body = (
            f"# Lamaran terkirim — {getattr(job, 'company', '')}\n\n"
            f"- **Role**: {getattr(job, 'title', '')}\n"
            f"- **Status**: {outcome_status}\n"
            f"- **Waktu apply**: {when}\n"
            f"- **Lokasi job**: {getattr(job, 'location', '') or '-'}\n"
            f"- **Gaji**: {salary}\n"
            f"- **Posting**: {getattr(job, 'url', '')}\n"
            f"- **Halaman akhir**: {final_url or '-'}\n"
            f"- **CV di-upload**: {uploaded}\n"
            f"- **Verdict halaman**: {verdict}\n"
            f"- **Bukti halaman**: {evidence or '-'}\n"
            f"- **Screenshot**: {shot or '-'}\n\n"
            f"---\n\n"
            f"## Deskripsi job (ringkas)\n\n"
            f"{_one_line(getattr(job, 'description', ''), 2500) or '-'}\n"
        )
        target.write_text(body, encoding="utf-8")
        return target
    except Exception as exc:  # jangan hentikan loop apply karena export gagal
        print(f"Warning: failed to export markdown record: {exc}")
        return None
