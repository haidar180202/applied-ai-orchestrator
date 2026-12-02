"""Install the portable Profile-Oracle behaviour into an AIHawk checkout.

Subcommands
-----------
install    patch session.py, seed profile rules, install the Markdown exporter,
           and check the NINE Router endpoint.
setup-cv   put a PDF where AIHawk uploads it and drop any stale ``.md`` CV.
doctor     verify the 9 invariants. ``--mark-invalid`` re-flags only the
           known-fabricated ``All Cares`` rows; valid applications are untouched.
           ``--dry-run`` reports what mark-invalid would touch without writing.
reapply    re-patch after an AIHawk upgrade (no DB seeding).
verify     doctor without mutation.

Nothing here prints profile values or secrets — only key names and PASS/FAIL.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

try:  # running as ``python scripts/install.py``
    from patch_session import (
        GUARD_BEGIN,
        HOOK_BEGIN,
        PatchError,
        def_offset,
        find_within,
        has_guard_logic,
        has_hook_logic,
        has_presubmit_logic,
        next_def_offset,
        function_offset,
        next_function_offset,
        patch_apply_file,
        patch_file,
        PRESUBMIT_BEGIN,
        verify_presubmit_placement,
    )
except ImportError:  # running as ``python -m scripts.install``
    from scripts.patch_session import (
        GUARD_BEGIN,
        HOOK_BEGIN,
        PatchError,
        def_offset,
        find_within,
        has_guard_logic,
        has_hook_logic,
        has_presubmit_logic,
        next_def_offset,
        function_offset,
        next_function_offset,
        patch_apply_file,
        patch_file,
        PRESUBMIT_BEGIN,
        verify_presubmit_placement,
    )

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_AIHAWK_DIR = Path(
    os.environ.get("AIHAWK_DIR", str(Path.home() / "tools" / "Jobs_Applier_AI_Agent_AIHawk"))
)
DEFAULT_WORKSPACE = Path(os.environ.get("AIHAWK_WORKSPACE", str(Path.home() / ".aihawk")))
DEFAULT_DB = DEFAULT_WORKSPACE / "data" / "jobs.db"
RULES_TEMPLATE = REPO_ROOT / "config" / "rules.example.json"
EXPORTER_SRC = REPO_ROOT / "scripts" / "exporter.py"

RULE_KEYS = (
    "form_rules_never_invent",
    "location_field_rule",
    "salary_field_rule",
    "work_authorization_rule",
    "work_arrangement_rule",
)

IDENTITY_KEYS = (
    "first_name",
    "middle_name",
    "last_name",
    "full_name",
    "first_name_no_middle",
    "last_name_no_middle",
    "phone",
    "email",
    "linkedin",
    "date_of_birth",
    "notice_period",
    "experience_years",
    "location",
    "citizenship",
    "min_salary",
)

BUILTIN_RULES = {
    "form_rules_never_invent": (
        "HARD RULES: NEVER invent or change personal data. Use ONLY the exact values above. "
        "If a field is not in these answers, leave it blank or write Negotiable. "
        "NEVER type USD salary, foreign city, or any city not listed here."
    ),
    "location_field_rule": (
        "For location/city questions write exactly: {{LOCATION}}. Remote worldwide OK. "
        "NEVER select or type a city not in the profile."
    ),
    "salary_field_rule": (
        "For salary questions write exactly: Negotiable based on role and responsibilities, "
        "minimum {{MIN_SALARY}}. NEVER convert to USD and NEVER type a made-up amount."
    ),
    "work_authorization_rule": (
        "{{CITIZENSHIP}}; needs visa sponsorship; open to relocation and remote worldwide."
    ),
}

PLACEHOLDERS = {
    "{{LOCATION}}": "location",
    "{{MIN_SALARY}}": "min_salary",
    "{{CITIZENSHIP}}": "citizenship",
}


def print_header(title: str) -> None:
    print(f"\n== {title} ==")


def load_rules_template() -> dict[str, str]:
    """Read ``config/rules.example.json``; fall back to built-in defaults."""
    if RULES_TEMPLATE.is_file():
        try:
            data = json.loads(RULES_TEMPLATE.read_text(encoding="utf-8"))
            rules = data.get("rules", data)
            if isinstance(rules, dict):
                return {str(k): str(v) for k, v in rules.items() if isinstance(v, str)}
        except (OSError, ValueError) as exc:
            print(f"  warning: cannot read {RULES_TEMPLATE}: {exc}")
    return dict(BUILTIN_RULES)


def resolve_profile_path(explicit: str | None) -> Path | None:
    if explicit:
        return Path(explicit).expanduser()
    for candidate in (REPO_ROOT / "profile.local.json", REPO_ROOT / "scripts" / "profile.local.json"):
        if candidate.is_file():
            return candidate
    return None


def load_profile(path: Path | None) -> dict[str, Any]:
    if path is None or not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"cannot read profile {path}: {exc}")
    if not isinstance(data, dict):
        raise SystemExit(f"profile must be a JSON object: {path}")
    return data


def build_answers(profile: dict[str, Any]) -> dict[str, str]:
    """Turn the owner's profile into rows for the ``answers`` table."""
    values: dict[str, Any] = {}

    answers_section = profile.get("answers")
    if isinstance(answers_section, dict):
        values.update(answers_section)
    for key in IDENTITY_KEYS:
        if key in profile:
            values[key] = profile[key]

    rules = load_rules_template()
    profile_rules = profile.get("rules")
    if isinstance(profile_rules, dict):
        rules.update({str(k): str(v) for k, v in profile_rules.items() if isinstance(v, str)})
    elif isinstance(profile_rules, list):
        print("  note: legacy 'rules' list ignored; use a rules object with explicit keys")

    for token, source_key in PLACEHOLDERS.items():
        if source_key not in values:
            continue
        for name, text in list(rules.items()):
            if token in text:
                rules[name] = text.replace(token, str(values[source_key]))

    values.update(rules)

    clean: dict[str, str] = {}
    for key, raw in values.items():
        text = str(raw).strip()
        if not text or "{{" in text or text.upper().startswith("YOUR_"):
            continue
        clean[str(key)] = text
    return clean


def read_existing_answer_names(db_path: Path) -> set[str]:
    if not db_path.is_file():
        return set()
    con = sqlite3.connect(db_path)
    try:
        return {row[0] for row in con.execute("SELECT name FROM answers")}
    except sqlite3.OperationalError:
        return set()
    finally:
        con.close()


def seed_answers(db_path: Path, answers: dict[str, str], force: bool, dry_run: bool) -> dict[str, int]:
    counts = {"seeded": 0, "updated": 0, "kept": 0}
    if not answers:
        print("  no answers to seed (profile missing or placeholders unresolved)")
        return counts

    existing = read_existing_answer_names(db_path)

    if dry_run:
        for key in sorted(answers):
            action = "update" if key in existing and force else "keep" if key in existing else "seed"
            print(f"  [{action}] {key}")
        return counts

    db_path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path)
    try:
        con.execute(
            "CREATE TABLE IF NOT EXISTS answers ("
            "name TEXT PRIMARY KEY, value TEXT NOT NULL, source TEXT NOT NULL, updated TEXT NOT NULL)"
        )
        now = datetime.now().isoformat(timespec="seconds")
        for key in sorted(answers):
            if key in existing and not force:
                print(f"  [kept] {key}")
                counts["kept"] += 1
                continue
            con.execute(
                "INSERT INTO answers(name, value, source, updated) VALUES(?, ?, 'person', ?) "
                "ON CONFLICT(name) DO UPDATE SET value=excluded.value, source='person', updated=excluded.updated",
                (key, answers[key], now),
            )
            label = "updated" if key in existing else "seeded"
            print(f"  [{label}] {key}")
            counts[label] += 1
        con.commit()
    finally:
        con.close()
    return counts


EXPORTER_PORTABLE_RE = re.compile(r"EXPORT_BASE_DIR\s*=\s*Path\(\s*os\.environ")


def exporter_is_portable(text: str) -> bool:
    """True only when the exporter reads its directory from the environment at runtime."""
    return EXPORTER_PORTABLE_RE.search(text) is not None


def patch_targets(aihawk_dir: Path, dry_run: bool) -> dict[str, str]:
    session = aihawk_dir / "src" / "aihawk" / "session.py"
    statuses: dict[str, str] = {}
    try:
        statuses.update(patch_file(session, dry_run=dry_run))
    except PatchError as exc:
        raise SystemExit(f"patch failed: {exc}")

    apply_py = aihawk_dir / "src" / "aihawk" / "apply.py"
    try:
        statuses.update(patch_apply_file(apply_py, dry_run=dry_run))
    except PatchError as exc:
        raise SystemExit(f"pre-submit patch failed: {exc}")

    # The pre-submit check imports these two modules from inside the package.
    for source in (REPO_ROOT / "scripts" / "presubmit.py", REPO_ROOT / "scripts" / "profile_check.py"):
        target = aihawk_dir / "src" / "aihawk" / source.name
        if source.resolve() == target.resolve():
            continue
        if dry_run:
            statuses[source.name] = "would copy"
            continue
        shutil.copy2(source, target)
        statuses[source.name] = "copied"

    destination = aihawk_dir / "src" / "aihawk" / "exporter.py"
    wanted = EXPORTER_SRC.read_text(encoding="utf-8", errors="ignore")
    if destination.is_file():
        existing = destination.read_text(encoding="utf-8", errors="ignore")
        if existing == wanted:
            statuses["exporter"] = "present (up to date)"
        elif exporter_is_portable(existing):
            # Portable but out of date: an improvement would never reach the library otherwise.
            if dry_run:
                statuses["exporter"] = "would update (portable, content changed)"
            else:
                stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
                backup = destination.with_name(destination.name + f".bak-{stamp}")
                shutil.copy2(destination, backup)
                shutil.copy2(EXPORTER_SRC, destination)
                statuses["exporter"] = "updated (portable, content changed)"
                statuses["backup"] = str(backup)
        elif dry_run:
            statuses["exporter"] = "would replace (hardcoded export path)"
        else:
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            backup = destination.with_name(destination.name + f".bak-{stamp}")
            shutil.copy2(destination, backup)
            shutil.copy2(EXPORTER_SRC, destination)
            statuses["exporter"] = "replaced (was hardcoded)"
            statuses["backup"] = str(backup)
            print("  note: set AIHAWK_EXPORT_DIR to keep writing where the old hardcoded path pointed")
    elif dry_run:
        statuses["exporter"] = "would copy"
    else:
        shutil.copy2(EXPORTER_SRC, destination)
        statuses["exporter"] = "copied"

    for key in ("guard", "hook", "presubmit", "presubmit.py", "profile_check.py", "exporter", "backup", "write"):
        if key in statuses:
            print(f"  {key}: {statuses[key]}")
    return statuses


def check_presubmit(aihawk_dir: Path) -> tuple[str, str]:
    """The pre-submit check must be installed *and* sit before the send call."""
    package = aihawk_dir / "src" / "aihawk"
    missing = [str(package / name) for name in ("presubmit.py", "profile_check.py") if not (package / name).is_file()]
    if missing:
        return "FAIL", "missing: " + ", ".join(missing)

    apply_py = package / "apply.py"
    if not apply_py.is_file():
        return "FAIL", f"not found: {apply_py}"
    text = apply_py.read_text(encoding="utf-8")
    if not has_presubmit_logic(text):
        return "FAIL", "pre-submit guard missing; rerun install"
    try:
        verify_presubmit_placement(text)
    except PatchError as exc:
        return "FAIL", str(exc)

    run_at = function_offset(text, "run_on_page")
    stop = next_function_offset(text, run_at)
    ready_at = find_within(text, ('report.status != "ready"',), run_at, stop)
    guard_at = find_within(text, (PRESUBMIT_BEGIN, "check_before_submit"), run_at, stop)
    trial_at = find_within(text, ("if trial:",), run_at, stop)
    send_at = find_within(text, ("sent = await submit_and_verify(",), run_at, stop)
    if not (run_at < ready_at < guard_at < trial_at < send_at < stop):
        return "FAIL", "pre-submit guard must sit after the ready check and before the trial return / send"
    if os.environ.get("AIHAWK_PRE_SUBMIT_CHECK", "1") == "0":
        return "SKIP", "AIHAWK_PRE_SUBMIT_CHECK=0 disables the check"
    return "PASS", f"presubmit + profile_check copied; guard before submit at {guard_at}"


def check_router() -> tuple[str, str]:
    base = os.environ.get("NINE_ROUTER_URL") or os.environ.get("ORCAROUTER_BASE_URL")
    if not base:
        return "SKIP", "NINE_ROUTER_URL not set"
    key = os.environ.get("NINE_ROUTER_KEY") or os.environ.get("OPENAI_API_KEY")
    url = base.rstrip("/") + "/models"
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=4) as response:
            return "PASS", f"HTTP {response.status} from {url}"
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            return "PASS", f"HTTP {exc.code} (endpoint reachable, auth required)"
        return "FAIL", f"HTTP {exc.code} from {url}"
    except Exception as exc:  # noqa: BLE001 - report any transport problem
        return "FAIL", f"{type(exc).__name__}: {exc}"


def check_markers(aihawk_dir: Path) -> tuple[str, str]:
    """Both hooks must exist *and* sit in the right method body.

    Substring checks alone once passed while the guard was injected into
    ``mail()``; placement is the part that actually breaks applications.
    """
    session = aihawk_dir / "src" / "aihawk" / "session.py"
    if not session.is_file():
        return "FAIL", f"not found: {session}"
    text = session.read_text(encoding="utf-8")
    guard = has_guard_logic(text)
    hook = has_hook_logic(text)

    missing = []
    if not guard:
        missing.append("guard")
    if not hook:
        missing.append("export hook")
    if missing:
        return "FAIL", "missing: " + ", ".join(missing)

    apply_at = def_offset(text, "apply")
    ended_at = def_offset(text, "_ended")
    record_at = def_offset(text, "_record")
    if min(apply_at, ended_at, record_at) < 0:
        return "FAIL", "apply()/_ended()/_record() not found; upstream layout changed"

    guard_at = find_within(
        text,
        (GUARD_BEGIN, "ORACLE_GUARD", "form_rules_"),
        apply_at,
        next_def_offset(text, apply_at),
    )
    if guard_at < 0:
        return "FAIL", "guard is not inside apply(); it would not see form answers"

    used_at = find_within(text, ("apply_to_job(",), apply_at, next_def_offset(text, apply_at))
    if used_at >= 0 and guard_at > used_at:
        return "FAIL", "guard sits after apply_to_job(); it would never reach the form"

    hook_at = find_within(
        text, (HOOK_BEGIN, "export_applied_job"), ended_at, next_def_offset(text, ended_at)
    )
    if hook_at < 0:
        return "FAIL", "export hook is not inside _ended()"

    marked = GUARD_BEGIN in text and HOOK_BEGIN in text
    return "PASS", "guard in apply(), hook in _ended()" + ("" if marked else " (unmarked, behaviour active)")


def check_rules(db_path: Path) -> tuple[str, str]:
    if not db_path.is_file():
        return "FAIL", f"not found: {db_path}"
    con = sqlite3.connect(db_path)
    try:
        rows = {row[0]: row[1] for row in con.execute("SELECT name, source FROM answers")}
    except sqlite3.OperationalError as exc:
        return "FAIL", str(exc)
    finally:
        con.close()

    missing = [key for key in RULE_KEYS if key not in rows]
    wrong_source = [key for key in RULE_KEYS if key in rows and rows[key] != "person"]
    if missing:
        return "FAIL", "missing: " + ", ".join(missing)
    if wrong_source:
        return "FAIL", "source != person: " + ", ".join(wrong_source)
    salary_rules = sum(1 for key in rows if key.startswith(("_field_rule_salary_", "salary_field_rule")))
    return "PASS", f"{len(RULE_KEYS)} rules with source=person; {salary_rules} salary rule(s)"


def check_identity(db_path: Path) -> tuple[str, str]:
    required = ("email", "full_name")
    if not db_path.is_file():
        return "FAIL", f"not found: {db_path}"
    con = sqlite3.connect(db_path)
    try:
        rows = {row[0]: row[1] for row in con.execute("SELECT name, source FROM answers")}
    except sqlite3.OperationalError as exc:
        return "FAIL", str(exc)
    finally:
        con.close()
    missing = [key for key in required if key not in rows]
    wrong = [key for key in required if key in rows and rows[key] != "person"]
    if missing:
        return "FAIL", "missing: " + ", ".join(missing)
    if wrong:
        return "FAIL", "source != person: " + ", ".join(wrong)
    return "PASS", "identity answers present"


def check_forbidden_email(db_path: Path) -> tuple[str, str]:
    needle = os.environ.get("AIHAWK_FORBIDDEN_EMAIL", "").strip()
    if not needle:
        return "SKIP", "AIHAWK_FORBIDDEN_EMAIL not set"

    hits: list[str] = []
    if db_path.is_file():
        con = sqlite3.connect(db_path)
        try:
            found = con.execute("SELECT name FROM answers WHERE value LIKE ?", (f"%{needle}%",)).fetchall()
            hits.extend(f"answers.{row[0]}" for row in found)
        except sqlite3.OperationalError:
            pass
        finally:
            con.close()

    for path in REPO_ROOT.rglob("*"):
        if ".git" in path.parts or not path.is_file():
            continue
        try:
            if needle in path.read_text(encoding="utf-8", errors="ignore"):
                hits.append(str(path.relative_to(REPO_ROOT)))
        except OSError:
            continue

    if hits:
        return "FAIL", "found in: " + ", ".join(hits[:5])
    return "PASS", "forbidden email absent"


def check_cv(workspace: Path) -> tuple[str, str]:
    cvs = workspace / "data" / "cvs"
    candidates = sorted(cvs.glob("original-cv.*")) if cvs.is_dir() else []
    if not candidates:
        return "FAIL", f"missing {cvs / 'original-cv.pdf'}"
    picked = candidates[0]  # AIHawk's _own_cv() picks the first sorted glob match
    if picked.name != "original-cv.pdf":
        return "FAIL", f"AIHawk would upload {picked.name}; keep only original-cv.pdf"
    return "PASS", str(picked)


def check_export(aihawk_dir: Path) -> tuple[str, str]:
    exporter = aihawk_dir / "src" / "aihawk" / "exporter.py"
    if not exporter.is_file():
        return "FAIL", f"missing {exporter}"
    text = exporter.read_text(encoding="utf-8", errors="ignore")
    # The env var must be read at runtime, not mentioned in a docstring.
    if not exporter_is_portable(text):
        return "FAIL", "installed exporter has a hardcoded export path; rerun install"
    target = os.environ.get("AIHAWK_EXPORT_DIR")
    if target:
        return "PASS", f"exporter present; dir={target}"
    return "PASS", "exporter present; dir falls back to ~/Documents/my-auto-apply"


def check_filters(workspace: Path, aihawk_dir: Path) -> tuple[str, str]:
    """Filter config + the scoring formula that AIHawk actually uses.

    The formula lives in ``src/aihawk/scoring.py``, not in YAML — checking the
    repo template alone would pass even if the library drifted.
    """
    missing: list[str] = []

    config = workspace / "aihawk.yaml"
    if not config.is_file():
        missing.append(f"{config}")
    else:
        text = config.read_text(encoding="utf-8", errors="ignore")
        if "open_worldwide: true" not in text:
            missing.append("open_worldwide: true")
        if "exclude_countries:" not in text:
            missing.append("exclude_countries")
        else:
            block = text.split("exclude_countries:", 1)[1].split("\n\n", 1)[0]
            if not any(token in block for token in ("IN", "India")):
                missing.append("IN/India in exclude_countries")

    scoring = aihawk_dir / "src" / "aihawk" / "scoring.py"
    if not scoring.is_file():
        missing.append(f"{scoring}")
    else:
        code = scoring.read_text(encoding="utf-8", errors="ignore")
        if not re.search(r"round\(\s*1\s*\+\s*4\s*\*", code):
            missing.append("score formula round(1 + 4 * certainty)")

    if missing:
        return "FAIL", "missing: " + ", ".join(missing)
    return "PASS", "India excluded, worldwide on, score 1.0-5.0 intact"


def check_orphans() -> tuple[str, str]:
    try:
        completed = subprocess.run(
            ["ps", "-eo", "pid,ppid,cmd"], capture_output=True, text=True, timeout=5, check=False
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return "SKIP", f"ps unavailable: {exc}"

    commands: dict[str, str] = {}
    browsers: list[tuple[str, str]] = []
    for line in completed.stdout.splitlines():
        parts = line.split(None, 2)
        if len(parts) != 3 or parts[0] == "PID":
            continue
        pid, ppid, cmd = parts
        commands[pid] = cmd
        if "invisible_playwright" in cmd:
            browsers.append((pid, ppid))

    if not browsers:
        return "PASS", "no invisible_playwright process"

    orphans: list[str] = []
    attached: list[str] = []
    for pid, ppid in browsers:
        parent = commands.get(ppid, "")
        if "aihawk" in parent.lower():
            attached.append(pid)
        else:
            orphans.append(pid)

    if orphans:
        return "FAIL", f"{len(orphans)} orphan browser process(es): pid " + ", ".join(orphans)
    return "PASS", f"browser attached to active AIHawk (pid {', '.join(attached)})"


def mark_invalid(db_path: Path, dry_run: bool) -> None:
    if not db_path.is_file():
        print("  mark-invalid: jobs.db not found, skipped")
        return
    con = sqlite3.connect(db_path)
    try:
        where = "company = ? AND status IN ('submitted','sent','unconfirmed','scored','new')"
        # PRAGMA does not raise for a missing table, so the first real query decides.
        try:
            columns = {row[1] for row in con.execute("PRAGMA table_info(jobs)")}
            count = con.execute(f"SELECT count(*) FROM jobs WHERE {where}", ("All Cares",)).fetchone()[0]
        except sqlite3.OperationalError as exc:
            print(f"  mark-invalid: jobs table unusable ({exc}), skipped")
            return

        if dry_run:
            print(f"  mark-invalid: would mark {count} All Cares row(s)")
            return

        if not count:
            print("  mark-invalid: 0 All Cares row(s) to mark")
            return

        assignments = ["status='invalid'"]
        params: list[Any] = []
        if "verdict" in columns:
            assignments.append("verdict='invalid'")
        if "verdict_evidence" in columns:
            assignments.append("verdict_evidence='marked invalid by installer: invented data'")
        if "updated" in columns:
            assignments.append("updated=?")
            params.append(datetime.now().isoformat(timespec="seconds"))
        params.append("All Cares")
        try:
            cursor = con.execute(f"UPDATE jobs SET {', '.join(assignments)} WHERE {where}", params)
            con.commit()
        except sqlite3.OperationalError as exc:
            print(f"  mark-invalid: update failed ({exc}), database unchanged")
            return
        print(f"  mark-invalid: {cursor.rowcount} All Cares row(s) marked invalid")
    finally:
        con.close()


def run_doctor(args: argparse.Namespace) -> int:
    aihawk_dir = Path(args.aihawk_dir).expanduser()
    workspace = Path(args.workspace).expanduser()
    db_path = Path(args.db).expanduser()

    checks = [
        ("guard + export hook", *check_markers(aihawk_dir)),
        ("profile rules", *check_rules(db_path)),
        ("identity answers", *check_identity(db_path)),
        ("forbidden email", *check_forbidden_email(db_path)),
        ("CV upload format", *check_cv(workspace)),
        ("pre-submit check", *check_presubmit(aihawk_dir)),
        ("export hook", *check_export(aihawk_dir)),
        ("filter & scoring", *check_filters(workspace, aihawk_dir)),
        ("router reachable", *check_router()),
        ("no orphan browser", *check_orphans()),
    ]

    print_header("doctor")
    passes = skips = failures = 0
    for label, status, detail in checks:
        print(f"  [{status}] {label}: {detail}")
        if status == "PASS":
            passes += 1
        elif status == "SKIP":
            skips += 1
        else:
            failures += 1

    if getattr(args, "mark_invalid", False):
        mark_invalid(db_path, dry_run=getattr(args, "dry_run", False))

    print(f"\n  {passes} PASS, {skips} SKIP, {failures} FAIL (total {len(checks)})")
    return 1 if failures else 0


def run_install(args: argparse.Namespace) -> int:
    aihawk_dir = Path(args.aihawk_dir).expanduser()
    workspace = Path(args.workspace).expanduser()
    db_path = Path(args.db).expanduser()

    if not (aihawk_dir / "src" / "aihawk" / "session.py").is_file():
        print(f"ERROR: AIHawk checkout not found at {aihawk_dir}", file=sys.stderr)
        return 2

    profile_path = resolve_profile_path(args.profile)
    profile = load_profile(profile_path)
    answers = build_answers(profile)

    print_header("install")
    print(f"  repo      : {REPO_ROOT}")
    print(f"  aihawk    : {aihawk_dir}")
    print(f"  workspace : {workspace}")
    print(f"  profile   : {profile_path or '(none — pass --profile)'}")
    if args.dry_run:
        print("  mode      : dry-run (no writes)")

    print_header("patch session.py")
    patch_targets(aihawk_dir, dry_run=args.dry_run)

    print_header("seed answers")
    counts = seed_answers(db_path, answers, force=args.force, dry_run=args.dry_run)

    if not args.skip_router:
        print_header("router")
        status, detail = check_router()
        print(f"  [{status}] {detail}")

    print_header("summary")
    print(f"  answers: {counts['seeded']} seeded, {counts['updated']} updated, {counts['kept']} kept")
    print("  next   : aio doctor   (atau: python scripts/install.py doctor)")

    status, detail = check_rules(db_path)
    print(f"  rules  : [{status}] {detail}")
    if not profile:
        print("  warning: no profile found; rules with {{...}} were skipped")
    # A machine that already has the rules seeded is fine without a profile file.
    return 0 if status == "PASS" else 1


def run_setup_cv(args: argparse.Namespace) -> int:
    source = Path(args.cv).expanduser()
    workspace = Path(args.workspace).expanduser()
    if not source.is_file():
        print(f"ERROR: CV not found: {source}", file=sys.stderr)
        return 2
    if source.suffix.lower() != ".pdf" and not args.allow_non_pdf:
        print("ERROR: upload the PDF version (or pass --allow-non-pdf)", file=sys.stderr)
        return 2
    if source.suffix.lower() == ".pdf" and source.read_bytes()[:5] != b"%PDF-":
        print(f"ERROR: {source.name} is not a real PDF (header mismatch)", file=sys.stderr)
        return 2

    cvs = workspace / "data" / "cvs"
    cvs.mkdir(parents=True, exist_ok=True)
    destination = cvs / ("original-cv.pdf" if source.suffix.lower() == ".pdf" else f"original-cv{source.suffix}")
    if source.resolve() != destination.resolve():
        shutil.copy2(source, destination)

    # AIHawk sorts the glob and picks the first file; drop every other CV so the
    # chosen format is the one that gets uploaded.
    for stale in cvs.glob("original-cv.*"):
        if stale.is_file() and stale.name != destination.name:
            stale.unlink()
            print(f"  removed stale {stale.name}")

    (cvs / "cv-name.txt").write_text(source.name, encoding="utf-8")
    print(f"  copied {source} -> {destination}")
    print(f"  cv-name.txt = {source.name}")
    return 0


def run_reapply(args: argparse.Namespace) -> int:
    aihawk_dir = Path(args.aihawk_dir).expanduser()
    if not (aihawk_dir / "src" / "aihawk" / "session.py").is_file():
        print(f"ERROR: AIHawk checkout not found at {aihawk_dir}", file=sys.stderr)
        return 2
    print_header("reapply")
    patch_targets(aihawk_dir, dry_run=args.dry_run)
    if not args.skip_router:
        print_header("router")
        status, detail = check_router()
        print(f"  [{status}] {detail}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--aihawk-dir", default=str(DEFAULT_AIHAWK_DIR))
        sp.add_argument("--workspace", default=str(DEFAULT_WORKSPACE))
        sp.add_argument("--db", default=str(DEFAULT_DB))

    install = sub.add_parser("install", help="patch AIHawk, seed rules, check router")
    common(install)
    install.add_argument("--profile", help="path to profile.local.json")
    install.add_argument("--force", action="store_true", help="overwrite existing person answers")
    install.add_argument("--dry-run", action="store_true")
    install.add_argument("--skip-router", action="store_true")
    install.set_defaults(func=run_install)

    setup_cv = sub.add_parser("setup-cv", help="copy a PDF CV where AIHawk uploads it")
    setup_cv.add_argument("--cv", required=True)
    setup_cv.add_argument("--workspace", default=str(DEFAULT_WORKSPACE))
    setup_cv.add_argument("--allow-non-pdf", action="store_true")
    setup_cv.set_defaults(func=run_setup_cv)

    doctor = sub.add_parser("doctor", help="verify the 9 invariants")
    common(doctor)
    doctor.add_argument("--mark-invalid", action="store_true", help="re-flag known fabricated jobs")
    doctor.add_argument("--dry-run", action="store_true", help="report only; never mutate")
    doctor.set_defaults(func=run_doctor)

    verify = sub.add_parser("verify", help="doctor without mutation")
    common(verify)
    verify.set_defaults(func=run_doctor, mark_invalid=False)

    reapply = sub.add_parser("reapply", help="re-patch after an AIHawk upgrade")
    common(reapply)
    reapply.add_argument("--dry-run", action="store_true")
    reapply.add_argument("--skip-router", action="store_true")
    reapply.set_defaults(func=run_reapply)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
