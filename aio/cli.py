"""``aio`` — one command in, the right script out.

Nothing under ``scripts/`` is imported or modified. Each command is a subprocess
call with :meth:`aio.settings.Settings.child_env` as its environment, so the old
entry points behave identically and cannot drift from the new ones.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import __version__
from . import config as C
from . import settings as S

PASSTHROUGH = {"oracle": "oracle.py", "assist": "assist.py"}
NEEDS_AIHAWK_ENV = {"oracle.py", "assist.py", "apply_guarded.py"}


# --------------------------------------------------------------------------- #
# locations
# --------------------------------------------------------------------------- #
def repo_root() -> Path:
    """Where the scripts live: bundled wheel first, repo checkout second."""
    override = os.environ.get("AIO_HOME")
    if override:
        root = Path(override).expanduser()
        if (root / "scripts").is_dir():
            return root
        raise SystemExit(f"AIO_HOME tidak berisi scripts/: {root}")
    here = Path(__file__).resolve().parent
    bundled = here / "_repo"
    if (bundled / "scripts").is_dir():
        return bundled
    checkout = here.parent
    if (checkout / "scripts").is_dir():
        return checkout
    raise SystemExit(
        "scripts/ tidak ditemukan. Pasang ulang dengan "
        "`uv tool install --force git+https://github.com/haidar180202/applied-ai-orchestrator`"
    )


def script(name: str) -> Path:
    path = repo_root() / "scripts" / name
    if not path.is_file():
        raise SystemExit(f"script tidak ditemukan: {path}")
    return path


# --------------------------------------------------------------------------- #
# execution
# --------------------------------------------------------------------------- #
def _python_prefix(needs_aihawk: bool) -> list[str]:
    if needs_aihawk and shutil.which("uv") and shutil.which("aihawk"):
        return ["uv", "tool", "run", "--from", "aihawk", "python", "-u"]
    return [sys.executable, "-u"]


def run_script(name: str, args: list[str], cfg: S.Settings) -> int:
    needs_aihawk = name in NEEDS_AIHAWK_ENV
    command = _python_prefix(needs_aihawk) + [str(script(name))] + args
    cwd = str(cfg.aihawk_dir) if needs_aihawk and S.looks_like_aihawk(cfg.aihawk_dir) else None
    try:
        return subprocess.call(command, env=cfg.child_env(), cwd=cwd)
    except FileNotFoundError as exc:
        print(f"gagal menjalankan {name}: {exc}", file=sys.stderr)
        return 2


def _common_args(cfg: S.Settings) -> list[str]:
    return [
        "--aihawk-dir", str(cfg.aihawk_dir),
        "--workspace", str(cfg.workspace),
        "--db", str(cfg.db_path),
    ]


def _gate(cfg: S.Settings, need_aihawk: bool = True) -> bool:
    """Refuse to mutate anything until ``aio config`` has done its job."""
    gaps = cfg.missing if need_aihawk else []
    if not cfg.router_key:
        gaps.append("router.api_key")
    if not gaps:
        return True
    print("belum siap — lengkapi dulu:", file=sys.stderr)
    for gap in dict.fromkeys(gaps):
        print(f"  - {gap}", file=sys.stderr)
    print("\njalankan: aio config", file=sys.stderr)
    return False


# --------------------------------------------------------------------------- #
# commands
# --------------------------------------------------------------------------- #
def cmd_config(args: argparse.Namespace) -> int:
    if args.action == "show":
        return C.run_show()
    if args.action == "path":
        return C.run_path()
    if args.action == "set":
        return C.run_set(args.key, args.value)
    return C.run_wizard(non_interactive=args.non_interactive, force_profile=args.force_profile)


def cmd_install(args: argparse.Namespace) -> int:
    cfg = S.resolve()
    if not _gate(cfg):
        return 2
    extra = ["--aihawk-dir", str(cfg.aihawk_dir), "--workspace", str(cfg.workspace), "--db", str(cfg.db_path)]
    if args.profile:
        extra += ["--profile", args.profile]
    if args.dry_run:
        extra.append("--dry-run")
    if args.force:
        extra.append("--force")
    return run_script("install.py", ["install"] + extra, cfg)


def cmd_doctor(args: argparse.Namespace) -> int:
    cfg = S.resolve()
    extra = _common_args(cfg)
    if args.dry_run:
        extra.append("--dry-run")
    if args.mark_invalid:
        extra.append("--mark-invalid")
    return run_script("install.py", ["doctor"] + extra, cfg)


def cmd_verify(args: argparse.Namespace) -> int:
    cfg = S.resolve()
    return run_script("install.py", ["verify"] + _common_args(cfg), cfg)


def cmd_reapply(args: argparse.Namespace) -> int:
    cfg = S.resolve()
    if not _gate(cfg):
        return 2
    extra = _common_args(cfg)
    if args.dry_run:
        extra.append("--dry-run")
    return run_script("install.py", ["reapply"] + extra, cfg)


def cmd_setup_cv(args: argparse.Namespace) -> int:
    cfg = S.resolve()
    extra = ["--cv", args.cv, "--workspace", str(cfg.workspace)]
    if args.allow_non_pdf:
        extra.append("--allow-non-pdf")
    return run_script("install.py", ["setup-cv"] + extra, cfg)


def cmd_apply(args: argparse.Namespace) -> int:
    cfg = S.resolve()
    if not _gate(cfg):
        return 2
    return run_script("apply_guarded.py", list(args.rest), cfg)


def cmd_passthrough(name: str, rest: list[str]) -> int:
    cfg = S.resolve()
    return run_script(PASSTHROUGH[name], rest, cfg)


def cmd_status(_: argparse.Namespace) -> int:
    cfg = S.resolve()
    C.header("aio status")
    print(f"  versi    : {__version__}")
    print(f"  lokasi   : {repo_root()}")
    print(f"  config   : {cfg.config_file}{'' if cfg.config_exists else '  (belum ada)'}")
    print(f"  router   : {cfg.router_url}")
    print(f"  api key  : {S.mask(cfg.router_key)}")
    print(f"  AIHawk   : {cfg.aihawk_dir}{'' if S.looks_like_aihawk(cfg.aihawk_dir) else '  (tidak ditemukan)'}")
    print(f"  workspace: {cfg.workspace}")
    print(f"  database : {cfg.db_path}{'' if cfg.db_path.is_file() else '  (belum ada)'}")

    identity = C.read_db_identity(cfg.db_path)
    if identity:
        have = [k for k in S.REQUIRED_IDENTITY if k in identity]
        print(f"  profil   : {len(identity)} jawaban source=person, wajib {len(have)}/{len(S.REQUIRED_IDENTITY)}")
    else:
        print("  profil   : belum ada jawaban source=person")

    patched = (cfg.aihawk_dir / "src" / "aihawk" / "presubmit.py").is_file()
    print(f"  gate C   : {'terpasang' if patched else 'belum terpasang'}")

    gaps = cfg.missing
    if gaps:
        print("\n  belum lengkap:")
        for gap in gaps:
            print(f"    - {gap}")
        print("  jalankan: aio config")
        return 1
    print("\n  siap. berikutnya: aio install  →  aio doctor")
    return 0


def cmd_upgrade(args: argparse.Namespace) -> int:
    C.header("aio upgrade")
    uv = shutil.which("uv")
    if uv is None:
        print("  uv tidak ada di PATH; upgrade manual lewat git pull")
        return 2
    print("  menjalankan: uv tool upgrade applied-ai-orchestrator")
    code = subprocess.call([uv, "tool", "upgrade", "applied-ai-orchestrator"])
    if code != 0:
        print("  upgrade gagal — versi lama tetap terpasang")
        return code
    if args.no_reapply:
        return 0
    print("\n  menambal ulang AIHawk dengan versi baru...")
    cfg = S.resolve()
    if not _gate(cfg):
        return 2
    return run_script("install.py", ["reapply"] + _common_args(cfg), cfg)


# --------------------------------------------------------------------------- #
# parser
# --------------------------------------------------------------------------- #
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aio",
        description="Auto-apply AIHawk dengan Profile Oracle. Jalankan `aio config` dulu.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "contoh:\n"
            "  aio config                 atur router, folder, profil\n"
            "  aio install                tambal AIHawk + seed rules\n"
            "  aio doctor                 cek 10 invariant\n"
            "  aio setup-cv ~/CV.pdf      pasang CV\n"
            "  aio apply                  apply berjaga (Gate A/B/C)\n"
            "  aio oracle salary-plan --jd jd.txt --location \"Bangkok, TH\"\n"
        ),
    )
    parser.add_argument("--version", action="version", version=f"aio {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    cfg = sub.add_parser("config", help="atur konfigurasi (tidak menyentuh AIHawk)")
    cfg_sub = cfg.add_subparsers(dest="action")
    cfg.add_argument("--non-interactive", action="store_true", help="pakai nilai yang ada, tanpa tanya")
    cfg.add_argument("--force-profile", action="store_true", help="timpa jawaban profil yang sudah ada")
    cfg_show = cfg_sub.add_parser("show", help="tampilkan config, secret disamarkan")
    cfg_show.set_defaults(action="show")
    cfg_path = cfg_sub.add_parser("path", help="lokasi file config")
    cfg_path.set_defaults(action="path")
    cfg_set = cfg_sub.add_parser("set", help="ubah satu nilai")
    cfg_set.add_argument("key")
    cfg_set.add_argument("value")
    cfg_set.set_defaults(action="set")
    cfg.set_defaults(func=cmd_config, action="wizard")

    install = sub.add_parser("install", help="tambal AIHawk + seed rules (butuh config)")
    install.add_argument("--profile", help="path profile.local.json")
    install.add_argument("--dry-run", action="store_true")
    install.add_argument("--force", action="store_true")
    install.set_defaults(func=cmd_install)

    doctor = sub.add_parser("doctor", help="cek 10 invariant")
    doctor.add_argument("--dry-run", action="store_true")
    doctor.add_argument("--mark-invalid", action="store_true")
    doctor.set_defaults(func=cmd_doctor)

    verify = sub.add_parser("verify", help="doctor tanpa mengubah apa pun")
    verify.set_defaults(func=cmd_verify)

    reapply = sub.add_parser("reapply", help="tambal ulang setelah AIHawk upgrade")
    reapply.add_argument("--dry-run", action="store_true")
    reapply.set_defaults(func=cmd_reapply)

    cv = sub.add_parser("setup-cv", help="pasang CV PDF ke tempat AIHawk upload")
    cv.add_argument("--cv", required=True)
    cv.add_argument("--allow-non-pdf", action="store_true")
    cv.set_defaults(func=cmd_setup_cv)

    apply_cmd = sub.add_parser("apply", help="jalankan apply berjaga (Gate A/B/C)")
    apply_cmd.add_argument("rest", nargs=argparse.REMAINDER)
    apply_cmd.set_defaults(func=cmd_apply)

    status = sub.add_parser("status", help="ringkas: config, AIHawk, profil, gate C")
    status.set_defaults(func=cmd_status)

    upgrade = sub.add_parser("upgrade", help="tarik versi baru lalu reapply")
    upgrade.add_argument("--no-reapply", action="store_true")
    upgrade.set_defaults(func=cmd_upgrade)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)

    if not args:
        build_parser().print_help()
        return 0
    if args and args[0] in PASSTHROUGH:
        return cmd_passthrough(args[0], args[1:])
    if args and args[0] == "apply":
        return cmd_apply(argparse.Namespace(rest=args[1:]))

    parsed = build_parser().parse_args(args)
    return int(parsed.func(parsed))


if __name__ == "__main__":
    raise SystemExit(main())
