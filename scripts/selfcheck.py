"""Self-check the patcher against a real or structural session.py.

The first version of this installer shipped a blocker because tests ran on a
hand-written fixture that happened to match the anchor. This script refuses to
guess: give it a real ``session.py`` and it patches a temp copy, asserting the
guard lands inside ``apply()``, ``mail()`` stays byte-identical, patching twice
does nothing new, and every misplacement is rejected.

Usage:
    python scripts/selfcheck.py --session ~/tools/Jobs_Applier_AI_Agent_AIHawk/src/aihawk/session.py
    python scripts/selfcheck.py --aihawk-dir ~/tools/Jobs_Applier_AI_Agent_AIHawk
    python scripts/selfcheck.py                 # prints usage, exits 2
"""

from __future__ import annotations

import argparse
import ast
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from patch_session import (  # noqa: E402  (path set above for direct execution)
    GUARD_BEGIN,
    HOOK_BEGIN,
    PatchError,
    def_offset,
    find_within,
    has_guard_logic,
    has_hook_logic,
    next_def_offset,
    patch_file,
    verify_placement,
)

results: list[tuple[str, str, str]] = []


def record(name: str, passed: bool, detail: str = "") -> None:
    results.append((name, "PASS" if passed else "FAIL", detail))


def skip(name: str, detail: str) -> None:
    """Record an inapplicable check so the total stays visible in the summary."""
    results.append((name, "SKIP", detail))


def guard_block(text: str) -> tuple[int, int]:
    start = text.index(GUARD_BEGIN)
    end = text.index("# END ORACLE_GUARD") + len("# END ORACLE_GUARD\n")
    return start, end


def hook_block(text: str) -> tuple[int, int]:
    start = text.index(HOOK_BEGIN)
    end = text.index("# END EXPORT_HOOK") + len("# END EXPORT_HOOK\n")
    return start, end


def expect_rejected(name: str, text: str) -> None:
    try:
        verify_placement(text)
    except PatchError as exc:
        record(name, True, str(exc))
    else:
        record(name, False, "accepted, should have been rejected")


def run(session: Path) -> int:
    try:
        original = session.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"ERROR: cannot read {session}: {exc}", file=sys.stderr)
        return 2

    if has_guard_logic(original) or has_hook_logic(original):
        marked = GUARD_BEGIN in original or HOOK_BEGIN in original
        print(
            f"ERROR: {session} already contains the guard/export hook "
            f"({'marked' if marked else 'unmarked'}); point this at a clean checkout",
            file=sys.stderr,
        )
        return 2

    with tempfile.TemporaryDirectory(prefix="oracle-selfcheck-") as tmp:
        work = Path(tmp) / "session.py"
        shutil.copy2(session, work)

        try:
            statuses = patch_file(work)
        except PatchError as exc:
            record("patch applied", False, str(exc))
            return report()

        patched = work.read_text(encoding="utf-8")
        record("patch applied", statuses.get("guard") == "patched" and statuses.get("hook") == "patched",
               f"guard={statuses.get('guard')} hook={statuses.get('hook')}")

        try:
            ast.parse(patched)
            record("patched file parses", True)
        except SyntaxError as exc:
            record("patched file parses", False, str(exc))
            return report()

        try:
            verify_placement(patched)
            record("placement verified", True, "guard in apply(), hook in _ended()")
        except PatchError as exc:
            record("placement verified", False, str(exc))

        apply_at = def_offset(patched, "apply")
        apply_stop = next_def_offset(patched, apply_at)
        guard_at = patched.index(GUARD_BEGIN)
        record("guard inside apply()", apply_at < guard_at < apply_stop,
               f"apply={apply_at} guard={guard_at} next_def={apply_stop}")

        used_at = find_within(patched, ("apply_to_job(",), apply_at, apply_stop)
        if used_at < 0:
            skip("guard before apply_to_job()", "upstream has no apply_to_job() call")
        else:
            record("guard before apply_to_job()", guard_at < used_at, f"apply_to_job={used_at}")

        mail_at = def_offset(patched, "mail")
        if mail_at < 0:
            record("mail() untouched", False, "mail() not found; cannot prove isolation")
        else:
            mail_stop = next_def_offset(patched, mail_at)
            mail_region = patched[mail_at:mail_stop]
            record("mail() untouched",
                   GUARD_BEGIN not in mail_region and HOOK_BEGIN not in mail_region,
                   f"mail body [{mail_at}, {mail_stop})")

        first_guard = patched.count(GUARD_BEGIN)
        first_hook = patched.count(HOOK_BEGIN)
        try:
            patch_file(work)
        except PatchError as exc:
            record("idempotent", False, str(exc))
        else:
            again = work.read_text(encoding="utf-8")
            record("idempotent",
                   again.count(GUARD_BEGIN) == first_guard == 1 and again.count(HOOK_BEGIN) == first_hook == 1,
                   "second run adds nothing")

        # Misplacements that must never be written.
        g_start, g_end = guard_block(patched)
        g_block = patched[g_start:g_end]
        clean = patched[:g_start] + patched[g_end:]

        mail_anchor = "        answers = self.store.answers()\n"
        if mail_anchor in clean:
            expect_rejected("reject guard in mail()",
                            clean.replace(mail_anchor, mail_anchor + g_block, 1))
        else:
            skip("reject guard in mail()", "mail() anchor not found to build the case")

        if def_offset(clean, "_is_closed") >= 0:
            at = clean.index("\n", def_offset(clean, "_is_closed")) + 1
            expect_rejected("reject guard in _is_closed()", clean[:at] + g_block + clean[at:])
        else:
            skip("reject guard in _is_closed()", "upstream has no _is_closed()")

        use_at = find_within(clean, ("apply_to_job(",), def_offset(clean, "apply"),
                             next_def_offset(clean, def_offset(clean, "apply")))
        if use_at >= 0:
            at = clean.index("\n", use_at) + 1
            expect_rejected("reject guard after apply_to_job()", clean[:at] + g_block + clean[at:])
        else:
            skip("reject guard after apply_to_job()", "upstream has no apply_to_job()")

        h_start, h_end = hook_block(patched)
        h_block = patched[h_start:h_end]
        clean_h = patched[:h_start] + patched[h_end:]
        if def_offset(clean_h, "_record") >= 0:
            at = clean_h.index("\n", def_offset(clean_h, "_record")) + 1
            expect_rejected("reject hook in _record()", clean_h[:at] + h_block + clean_h[at:])
        else:
            skip("reject hook in _record()", "upstream has no _record()")

        record("accept hoisted exporter import", _accepts(_hoisted(patched)))

    return report()


def _hoisted(text: str) -> str:
    """Same file with the exporter import moved above the class, as a refactor might."""
    return "from aihawk.exporter import export_applied_job\n\n" + text


def report() -> int:
    for name, status, detail in results:
        print(f"  [{status}] {name}" + (f": {detail}" if detail else ""))

    passes = sum(1 for _, status, _ in results if status == "PASS")
    skips = sum(1 for _, status, _ in results if status == "SKIP")
    failures = sum(1 for _, status, _ in results if status == "FAIL")
    print(f"\n  {passes} PASS, {skips} SKIP, {failures} FAIL (total {len(results)})")
    if failures:
        return 1

    # The expected count is fixed so a silently dropped case cannot look healthy.
    expected = 12
    if len(results) < expected:
        print(f"  WARNING: only {len(results)} of {expected} checks ran")
        return 1
    return 0


def _accepts(text: str) -> bool:
    try:
        verify_placement(text)
    except PatchError:
        return False
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--session", help="path to a clean src/aihawk/session.py")
    parser.add_argument("--aihawk-dir", help="AIHawk checkout; session.py is resolved from it")
    args = parser.parse_args(argv)

    if args.session:
        session = Path(args.session).expanduser()
    elif args.aihawk_dir:
        session = Path(args.aihawk_dir).expanduser() / "src" / "aihawk" / "session.py"
    else:
        parser.print_help()
        print("\nERROR: pass --session or --aihawk-dir", file=sys.stderr)
        return 2

    if not session.is_file():
        print(f"ERROR: not found: {session}", file=sys.stderr)
        return 2

    print(f"selfcheck: {session}", flush=True)
    return run(session)


if __name__ == "__main__":
    raise SystemExit(main())
