"""Inject the Profile-Oracle guard and Markdown export hook into AIHawk session.py.

Marker-based and idempotent. A backup ``session.py.bak-<timestamp>`` is written
before any change. If the upstream anchors are missing the patch fails loudly
instead of producing a half-patched library.

Usage:
    python scripts/patch_session.py --file /path/to/src/aihawk/session.py
    python scripts/patch_session.py --file ... --check
    python scripts/patch_session.py --file ... --dry-run
"""

from __future__ import annotations

import argparse
import datetime as dt
import re
import shutil
import sys
from pathlib import Path

GUARD_BEGIN = "# BEGIN ORACLE_GUARD"
GUARD_END = "# END ORACLE_GUARD"
HOOK_BEGIN = "# BEGIN EXPORT_HOOK"
HOOK_END = "# END EXPORT_HOOK"

GUARD_BLOCK = '''__INDENT__# BEGIN ORACLE_GUARD
__INDENT__# Anti-fabrication rules from profile answers (source=person). Not hardcoded.
__INDENT__guard = self.store.answers()
__INDENT__extra = [
__INDENT__    value
__INDENT__    for key, value in guard.items()
__INDENT__    if key.startswith(("form_rules_", "_field_rule", "work_authorization_rule"))
__INDENT__]
__INDENT__if extra:
__INDENT__    answers += "\\n\\n" + "\\n".join(extra)
__INDENT__# END ORACLE_GUARD
'''

HOOK_BLOCK = '''__INDENT__# BEGIN EXPORT_HOOK
__INDENT__# One lightweight Markdown record for a CONFIRMED application only.
__INDENT__try:
__INDENT__    from aihawk.exporter import export_applied_job
__INDENT__
__INDENT__    if outcome.status == "submitted":
__INDENT__        target = export_applied_job(
__INDENT__            item.job,
__INDENT__            outcome.status,
__INDENT__            proof=getattr(outcome, "proof", None),
__INDENT__            sent_at=str(getattr(item, "sent_at", "") or ""),
__INDENT__        )
__INDENT__        if target:
__INDENT__            log(f"Markdown record saved to {target}")
__INDENT__except Exception as export_err:
__INDENT__    log(f"Markdown export note: {export_err}")
__INDENT__# END EXPORT_HOOK
'''

# This is the line inside ``apply()``. Do NOT anchor on ``answers = self.store.answers()``:
# that line lives in ``mail()`` and is a dict, so appending guard text there breaks mail.
GUARD_ANCHOR = re.compile(
    r"^(?P<indent>[ \t]+)answers = self\.store\.answers_text\(\)[ \t]*(?P<eol>\r?\n)",
    re.MULTILINE,
)
HOOK_ANCHOR = re.compile(
    r"^(?P<indent>[ \t]+)return outcome[ \t]*\r?\n\r?\n(?P<next>[ \t]+async def _record\()",
    re.MULTILINE,
)

PRESUBMIT_BEGIN = "# BEGIN PRE_SUBMIT_GUARD"
PRESUBMIT_END = "# END PRE_SUBMIT_GUARD"
PRESUBMIT_BLOCK = '''    # BEGIN PRE_SUBMIT_GUARD
    # The form is filled and the send control is named: check the values against
    # the profile before anything leaves for the employer.
    if os.environ.get("AIHAWK_PRE_SUBMIT_CHECK", "1") != "0":
        try:
            from aihawk.presubmit import check_before_submit

            verdict = await check_before_submit(session, answers, job)
            if verdict is not None and not verdict.ok:
                return Outcome(
                    "blocked",
                    f"pre-submit check: {verdict.summary}",
                    reason="profile_mismatch",
                    steps=report.steps,
                )
        except Exception:  # noqa: BLE001 - a failed check must not lose a good application
            pass
    # END PRE_SUBMIT_GUARD
'''


class PatchError(RuntimeError):
    """Raised when the upstream session.py does not match the expected anchors."""


def has_guard_logic(text: str) -> bool:
    """True when the guard behaviour already exists, with or without our markers."""
    return "ORACLE_GUARD" in text or (
        "form_rules_" in text and "_field_rule" in text and "work_authorization_rule" in text
    )


def has_hook_logic(text: str) -> bool:
    """True when the Markdown export hook already exists, with or without markers."""
    return "export_applied_job" in text and bool(
        re.search(r"outcome\.status\s*==\s*[\"']submitted[\"']", text)
    )


def _one(pattern: re.Pattern[str], text: str, label: str) -> re.Match[str]:
    matches = list(pattern.finditer(text))
    if len(matches) != 1:
        raise PatchError(
            f"{label} anchor: expected exactly 1 match, found {len(matches)}. "
            "AIHawk's session.py changed upstream — review the file manually."
        )
    return matches[0]


def def_offset(text: str, name: str) -> int:
    """Offset of ``def <name>(`` / ``async def <name>(`` at method indentation."""
    match = re.search(rf"^[ \t]+(?:async )?def {re.escape(name)}\(", text, re.MULTILINE)
    return match.start() if match else -1


def function_offset(text: str, name: str) -> int:
    """Offset of a module-level ``def <name>(`` / ``async def <name>(``."""
    match = re.search(rf"^(?:async )?def {re.escape(name)}\(", text, re.MULTILINE)
    return match.start() if match else -1


def next_function_offset(text: str, offset: int) -> int:
    """Offset of the next module-level definition after ``offset``."""
    for match in re.finditer(r"^(?:async )?def \w+\(", text, re.MULTILINE):
        if match.start() > offset:
            return match.start()
    return len(text)


def next_def_offset(text: str, offset: int) -> int:
    """Offset of the next method definition after ``offset`` (start of its end boundary)."""
    for match in re.finditer(r"^[ \t]+(?:async )?def \w+\(", text, re.MULTILINE):
        if match.start() > offset:
            return match.start()
    return len(text)


def find_within(text: str, needles: tuple[str, ...], start: int, stop: int) -> int:
    """First occurrence of any needle inside ``text[start:stop]``, as an absolute offset.

    Searching inside the method body matters: a healthy file may import
    ``export_applied_job`` at module top, and a global search would then point at
    the import instead of the call site.
    """
    body = text[start:stop]
    hits = [body.find(needle) for needle in needles]
    hits = [hit for hit in hits if hit >= 0]
    return start + min(hits) if hits else -1


def verify_placement(text: str) -> None:
    """Raise when the guard or hook sits outside the method that needs it.

    The guard appends to ``answers``, which is a ``str`` in ``apply()`` but a
    ``dict`` in ``mail()``. Text-level markers alone cannot tell the difference,
    so placement is checked before anything is written.
    """
    apply_at = def_offset(text, "apply")
    ended_at = def_offset(text, "_ended")
    record_at = def_offset(text, "_record")
    if min(apply_at, ended_at, record_at) < 0:
        raise PatchError(
            "cannot find apply()/_ended()/_record() in session.py; upstream layout changed"
        )

    apply_stop = next_def_offset(text, apply_at)
    ended_stop = next_def_offset(text, ended_at)

    guard_at = find_within(text, (GUARD_BEGIN, "ORACLE_GUARD", "form_rules_"), apply_at, apply_stop)
    if guard_at < 0:
        raise PatchError(
            "guard text not found inside apply(); it must sit right after "
            "'answers = self.store.answers_text()'"
        )

    # Sitting inside apply() is not enough: it has to run before the answers are used.
    used_at = find_within(text, ("apply_to_job(",), apply_at, apply_stop)
    if used_at >= 0 and guard_at > used_at:
        raise PatchError("guard sits after apply_to_job(); it would never reach the form")

    hook_at = find_within(text, (HOOK_BEGIN, "export_applied_job"), ended_at, ended_stop)
    if hook_at < 0:
        raise PatchError("export hook text not found inside _ended()")


def patch_text(text: str) -> tuple[str, dict[str, str]]:
    """Return ``(patched_text, statuses)`` without touching the filesystem."""
    statuses: dict[str, str] = {}

    if has_guard_logic(text):
        statuses["guard"] = "already" if GUARD_BEGIN in text else "already (unmarked)"
    else:
        match = _one(GUARD_ANCHOR, text, "ORACLE_GUARD")
        block = GUARD_BLOCK.replace("__INDENT__", match.group("indent"))
        text = text[: match.end()] + block + text[match.end() :]
        statuses["guard"] = "patched"

    if has_hook_logic(text):
        statuses["hook"] = "already" if HOOK_BEGIN in text else "already (unmarked)"
    else:
        match = _one(HOOK_ANCHOR, text, "EXPORT_HOOK")
        block = HOOK_BLOCK.replace("__INDENT__", match.group("indent"))
        text = text[: match.start()] + block + text[match.start() :]
        statuses["hook"] = "patched"

    verify_placement(text)
    return text, statuses


def has_presubmit_logic(text: str) -> bool:
    return PRESUBMIT_BEGIN in text or "check_before_submit" in text


def verify_presubmit_placement(text: str) -> None:
    """The pre-submit check must sit inside run_on_page(), after the form is ready
    and before either the trial return or the send. A trial must be checked too:
    a test that skips the check proves nothing."""
    run_at = function_offset(text, "run_on_page")
    if run_at < 0:
        raise PatchError("cannot find run_on_page() in apply.py; upstream layout changed")
    run_stop = next_function_offset(text, run_at)

    guard_at = find_within(text, (PRESUBMIT_BEGIN, "check_before_submit"), run_at, run_stop)
    if guard_at < 0:
        raise PatchError("pre-submit guard not found inside run_on_page()")
    trial_at = find_within(text, ("if trial:",), run_at, run_stop)
    send_at = find_within(text, ("sent = await submit_and_verify(",), run_at, run_stop)
    if trial_at < 0 or send_at < 0:
        raise PatchError("run_on_page() no longer has the 'if trial:' / submit boundary")
    ready_at = find_within(text, ('report.status != "ready"',), run_at, run_stop)
    if ready_at < 0:
        raise PatchError("run_on_page() no longer has the form-ready check")
    if "\n    sent = await submit_and_verify(" not in text:
        raise PatchError("the submit call must stay at function level (4 spaces), not inside the trial branch")

    if not (ready_at < guard_at < trial_at < send_at):
        raise PatchError("pre-submit guard must sit after the ready check and before the trial return / submit")


def _remove_presubmit_block(text: str) -> str:
    start = text.find(PRESUBMIT_BEGIN)
    end = text.find(PRESUBMIT_END, start)
    if start < 0 or end < 0:
        raise PatchError("pre-submit markers are incomplete; fix apply.py manually")
    start = text.rfind("\n", 0, start) + 1  # include the block's own indentation
    end += len(PRESUBMIT_END)
    if text[end : end + 1] == "\n":
        end += 1
    return text[:start] + text[end:]


def patch_apply_text(text: str) -> tuple[str, dict[str, str]]:
    """Insert (or move) the pre-submit check into ``apply.py``; idempotent."""
    statuses: dict[str, str] = {}
    anchor = "\n    if trial:\n"
    first = text.find(anchor)
    if first < 0:
        raise PatchError("PRE_SUBMIT anchor: 'if trial:' not found in apply.py")
    if text.find(anchor, first + 1) >= 0:
        raise PatchError("PRE_SUBMIT anchor: expected one 'if trial:' in run_on_page(), found more")
    insert_at = first + 1  # start of the '    if trial:' line

    if has_presubmit_logic(text):
        try:
            verify_presubmit_placement(text)
            statuses["presubmit"] = "already" if PRESUBMIT_BEGIN in text else "already (unmarked)"
            return text, statuses
        except PatchError:
            if PRESUBMIT_BEGIN not in text:
                raise
            # An older install put the guard after the trial return: move it.
            text = _remove_presubmit_block(text)
            insert_at = text.find(anchor) + 1
            statuses["presubmit"] = "moved before the trial return"

    text = text[:insert_at] + PRESUBMIT_BLOCK + text[insert_at:]
    statuses.setdefault("presubmit", "patched")
    verify_presubmit_placement(text)
    return text, statuses


def patch_apply_file(path: Path, dry_run: bool = False) -> dict[str, str]:
    """Patch one apply.py, backing it up first when a change is needed."""
    if not path.is_file():
        raise PatchError(f"apply.py not found: {path}")
    original = path.read_text(encoding="utf-8")
    updated, statuses = patch_apply_text(original)
    if updated == original:
        return statuses
    if dry_run:
        statuses["presubmit"] = "would patch"
        statuses["write"] = "dry-run (no change written)"
        return statuses
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(path.name + f".bak-{stamp}")
    shutil.copy2(path, backup)
    path.write_text(updated, encoding="utf-8")
    statuses["backup"] = str(backup)
    return statuses


def patch_file(path: Path, dry_run: bool = False) -> dict[str, str]:
    """Patch one session.py, backing it up first when a change is needed."""
    if not path.is_file():
        raise PatchError(f"session.py not found: {path}")

    original = path.read_text(encoding="utf-8")
    updated, statuses = patch_text(original)

    if updated == original:
        return statuses

    if dry_run:
        statuses["write"] = "dry-run (no change written)"
        return statuses

    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(path.name + f".bak-{stamp}")
    shutil.copy2(path, backup)
    path.write_text(updated, encoding="utf-8")
    statuses["backup"] = str(backup)
    return statuses


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", required=True, help="path to session.py or apply.py")
    parser.add_argument("--check", action="store_true", help="exit 0 only if the expected hooks exist")
    parser.add_argument("--dry-run", action="store_true", help="show what would change")
    args = parser.parse_args(argv)

    path = Path(args.file).expanduser()
    is_apply = path.name == "apply.py"

    if args.check:
        if not path.is_file():
            print(f"FAIL: not found: {path}")
            return 2
        text = path.read_text(encoding="utf-8")
        if is_apply:
            present = has_presubmit_logic(text)
            print(f"pre-submit guard: {'PASS' if present else 'FAIL'}")
            return 0 if present else 1
        guard = has_guard_logic(text)
        hook = has_hook_logic(text)
        print(f"guard: {'PASS' if guard else 'FAIL'}")
        print(f"export hook: {'PASS' if hook else 'FAIL'}")
        return 0 if guard and hook else 1

    try:
        statuses = patch_apply_file(path, dry_run=args.dry_run) if is_apply else patch_file(path, dry_run=args.dry_run)
    except PatchError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    for key in ("guard", "hook", "presubmit", "backup", "write"):
        if key in statuses:
            print(f"{key}: {statuses[key]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
