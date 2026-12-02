"""``aio config`` — atur dulu, pasang nanti.

This module only reads the machine and writes two files of its own:

* ``~/.config/applied-ai-orchestrator/config.json`` (owner-only, holds the API key)
* ``~/.aihawk/.env`` — updated **per key**, backed up first, never rewritten wholesale

It never touches the AIHawk source tree. Patching is ``aio install``'s job, and it
refuses to start until this module has produced a usable config.
"""

from __future__ import annotations

import getpass
import json
import os
import shutil
import sqlite3
import subprocess
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from . import settings as S

AIHAWK_REPO = "https://github.com/feder-cr/Jobs_Applier_AI_Agent_AIHawk"

ENV_KEYS = (
    "NINE_ROUTER_URL",
    "NINE_ROUTER_KEY",
    "ORCAROUTER_BASE_URL",
    "ORCAROUTER_API_KEY",
    "AIHAWK_EXPORT_DIR",
    "AIHAWK_FALLBACK_MODELS",
    "AIHAWK_MEDIAN_MODEL",
)


def header(title: str) -> None:
    print(f"\n== {title} ==")


def _ask(prompt: str, default: str = "", secret: bool = False) -> str:
    suffix = f" [{default}]" if default else ""
    try:
        if secret:
            answer = getpass.getpass(f"  {prompt}{suffix}: ")
        else:
            answer = input(f"  {prompt}{suffix}: ")
    except (EOFError, KeyboardInterrupt):
        print()
        return default
    answer = answer.strip()
    return answer or default


def _confirm(prompt: str, default: bool = False) -> bool:
    mark = "Y/n" if default else "y/N"
    try:
        answer = input(f"  {prompt} [{mark}]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return default
    if not answer:
        return default
    return answer in {"y", "ya", "yes"}


def test_router(url: str, key: str, timeout: float = 10.0) -> tuple[bool, str]:
    """One cheap call. A wrong key must be caught here, not mid-application."""
    base = url.rstrip("/")
    request = urllib.request.Request(f"{base}/models")
    if key:
        request.add_header("Authorization", f"Bearer {key}")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
        try:
            data = json.loads(raw)
        except ValueError:
            return False, f"HTTP {response.status}, balasan bukan JSON"
        models = data.get("data") if isinstance(data, dict) else None
        count = len(models) if isinstance(models, list) else 0
        return True, f"HTTP {response.status}, {count} model terlihat"
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code} — cek API key"
    except urllib.error.URLError as exc:
        return False, f"tidak bisa konek: {exc.reason}"
    except Exception as exc:  # noqa: BLE001 - report, never crash the wizard
        return False, f"{type(exc).__name__}: {exc}"


def read_db_identity(db: Path) -> dict[str, str]:
    """Existing ``source='person'`` answers — used to avoid asking twice."""
    if not db.is_file():
        return {}
    try:
        con = sqlite3.connect(db)
    except sqlite3.Error:
        return {}
    try:
        rows = con.execute(
            "SELECT name, value FROM answers WHERE source='person'"
        ).fetchall()
        return {str(name): str(value) for name, value in rows}
    except sqlite3.Error:
        return {}
    finally:
        con.close()


def seed_identity(db: Path, values: dict[str, str], force: bool) -> dict[str, int]:
    """Write identity answers. Same table and ``source='person'`` as install.py."""
    counts = {"seeded": 0, "updated": 0, "kept": 0}
    if not values:
        return counts
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    try:
        con.execute(
            "CREATE TABLE IF NOT EXISTS answers ("
            "name TEXT PRIMARY KEY, value TEXT NOT NULL, source TEXT NOT NULL, updated TEXT NOT NULL)"
        )
        existing = {row[0] for row in con.execute("SELECT name FROM answers")}
        now = datetime.now().isoformat(timespec="seconds")
        for key in sorted(values):
            if key in existing and not force:
                counts["kept"] += 1
                continue
            con.execute(
                "INSERT INTO answers(name, value, source, updated) VALUES(?, ?, 'person', ?) "
                "ON CONFLICT(name) DO UPDATE SET value=excluded.value, source='person', updated=excluded.updated",
                (key, values[key], now),
            )
            counts["updated" if key in existing else "seeded"] += 1
        con.commit()
    finally:
        con.close()
    return counts


def update_env_file(path: Path, values: dict[str, str]) -> Path | None:
    """Upsert ``KEY=value`` lines. Backup first; unrelated lines are preserved."""
    if not values:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    backup: Path | None = None
    lines: list[str] = []
    if path.is_file():
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = path.with_name(f"{path.name}.bak-{stamp}")
        shutil.copy2(path, backup)
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()

    remaining = dict(values)
    result: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in remaining:
                result.append(f"{key}={remaining.pop(key)}")
                continue
        result.append(line)
    for key, value in remaining.items():
        result.append(f"{key}={value}")

    path.write_text("\n".join(result) + "\n", encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return backup


def derive_name_parts(full_name: str) -> dict[str, str]:
    """Best-effort split. The wizard shows it and lets the owner correct it."""
    tokens = [t for t in full_name.split() if t]
    if not tokens:
        return {}
    if len(tokens) == 1:
        return {
            "first_name": tokens[0],
            "middle_name": "",
            "last_name": "",
            "first_name_no_middle": tokens[0],
            "last_name_no_middle": "",
        }
    first, rest = tokens[0], tokens[1:]
    if len(rest) == 1:
        middle, last = "", rest[0]
        first_no_middle = first
    else:
        middle = " ".join(rest[:-1])
        last = rest[-1]
        first_no_middle = f"{first} {middle}"
    return {
        "first_name": first,
        "middle_name": middle,
        "last_name": last,
        "first_name_no_middle": first_no_middle,
        "last_name_no_middle": last,
    }


def maybe_clone_aihawk(target: Path, non_interactive: bool) -> Path | None:
    """Offer to clone AIHawk. Never clone without an explicit yes."""
    print(f"  AIHawk tidak ditemukan di: {target}")
    if non_interactive:
        print("  mode non-interaktif: clone dilewati")
        return None
    if not _confirm(f"clone AIHawk ke {target}?", default=True):
        print("  dilewati. Pasang manual lalu jalankan `aio config` lagi.")
        return None
    if shutil.which("git") is None:
        print("  git tidak ada; tidak bisa clone")
        return None
    target.parent.mkdir(parents=True, exist_ok=True)
    print(f"  menjalankan: git clone --depth 1 {AIHAWK_REPO} {target}")
    code = subprocess.call(["git", "clone", "--depth", "1", AIHAWK_REPO, str(target)])
    if code != 0:
        print("  clone gagal")
        return None
    return target if S.looks_like_aihawk(target) else None


def run_wizard(non_interactive: bool = False, force_profile: bool = False) -> int:
    current = S.resolve()
    header("aio config")
    print(f"  config : {current.config_file}{'' if current.config_exists else ' (belum ada)'}")

    # 1. AIHawk checkout -------------------------------------------------------
    header("1. AIHawk")
    aihawk_dir = current.aihawk_dir
    if S.looks_like_aihawk(aihawk_dir):
        print(f"  ditemukan: {aihawk_dir}")
    else:
        cloned = maybe_clone_aihawk(aihawk_dir, non_interactive)
        if cloned:
            aihawk_dir = cloned
    if not non_interactive and S.looks_like_aihawk(aihawk_dir):
        aihawk_dir = Path(_ask("lokasi AIHawk", str(aihawk_dir))).expanduser()

    # 2. Router ----------------------------------------------------------------
    header("2. Router")
    url = current.router_url
    key = current.router_key
    if not non_interactive:
        url = _ask("base URL", url) or S.DEFAULT_ROUTER_URL
        if key:
            print(f"  API key tersimpan: {S.mask(key)}")
            if _confirm("ganti API key?", default=False):
                key = _ask("API key", secret=True)
        else:
            key = _ask("API key", secret=True)

    ok, detail = test_router(url, key)
    print(f"  [{  'OK' if ok else 'GAGAL'}] uji koneksi: {detail}")
    if not ok and not non_interactive:
        if not _confirm("simpan saja walau belum tersambung?", default=False):
            print("  dibatalkan; tidak ada yang ditulis")
            return 1

    # 3. Folder ----------------------------------------------------------------
    header("3. Folder")
    export_dir = current.export_dir
    if not non_interactive:
        export_dir = Path(_ask("folder arsip lamaran", str(export_dir))).expanduser()
    print(f"  export : {export_dir}")

    # 4. Profil ----------------------------------------------------------------
    header("4. Profil")
    identity = read_db_identity(current.db_path)
    pending: dict[str, str] = {}
    if identity and not force_profile:
        print(f"  sudah ada {len(identity)} jawaban source=person di {current.db_path}")
        print("  dilewati — jalankan `aio config --force-profile` untuk menimpa")
        for key_name in S.REQUIRED_IDENTITY:
            if key_name not in identity:
                print(f"  peringatan: '{key_name}' belum ada")
    elif non_interactive:
        print("  mode non-interaktif: profil dilewati")
    else:
        full_name = _ask("nama lengkap", identity.get("full_name", ""))
        if full_name:
            parts = derive_name_parts(full_name)
            pending["full_name"] = full_name
            pending["first_name"] = _ask("nama depan", parts.get("first_name", ""))
            pending["middle_name"] = _ask("nama tengah (kosongkan bila tidak ada)", parts.get("middle_name", ""))
            pending["last_name"] = _ask("nama belakang", parts.get("last_name", ""))
            pending["first_name_no_middle"] = _ask(
                "nama depan tanpa tengah", parts.get("first_name_no_middle", "")
            )
            pending["last_name_no_middle"] = _ask(
                "nama belakang tanpa tengah", parts.get("last_name_no_middle", "")
            )
        email = _ask("email", identity.get("email", ""))
        if email:
            pending["email"] = email
        phone = _ask("telepon (format +62...)", identity.get("phone", ""))
        if phone:
            pending["phone"] = phone
        location = _ask("lokasi (kota, negara)", identity.get("location", ""))
        if location:
            pending["location"] = location
        linkedin = _ask("LinkedIn (opsional)", identity.get("linkedin", ""))
        if linkedin:
            pending["linkedin"] = linkedin

    # 5. Simpan ----------------------------------------------------------------
    data: dict[str, Any] = {
        "version": S.SCHEMA_VERSION,
        "router": {"base_url": url, "api_key": key},
        "paths": {
            "aihawk_dir": str(aihawk_dir),
            "workspace": str(current.workspace),
            "export_dir": str(export_dir),
        },
        "apply": {
            "fallback_models": list(current.fallback_models),
            "median_model": current.median_model,
            "max_jobs": current.max_jobs,
        },
        "profile": {"seeded": bool(identity or pending)},
    }
    written = S.save_config(data)

    final = S.resolve()
    backup = update_env_file(final.env_file, final.env_file_values())

    if pending:
        counts = seed_identity(final.db_path, pending, force=force_profile)
        print(
            f"  profil: {counts['seeded']} baru, {counts['updated']} diperbarui, "
            f"{counts['kept']} dibiarkan"
        )

    extra_bytes = b""
    try:
        extra_bytes = written.read_bytes()
    except OSError:
        pass

    header("ringkasan")
    print(f"  config   : {written} (0600)")
    print(f"  ukuran   : {len(extra_bytes)} byte")
    print(f"  router   : {final.router_url}")
    print(f"  api key  : {S.mask(final.router_key)}")
    print(f"  AIHawk   : {final.aihawk_dir}{'' if S.looks_like_aihawk(final.aihawk_dir) else '  (BELUM ADA)'}")
    print(f"  export   : {final.export_dir}")
    print(f"  env file : {final.env_file}{f' (backup: {backup.name})' if backup else ''}")

    gaps = final.missing
    if gaps:
        print("\n  belum lengkap:")
        for gap in gaps:
            print(f"    - {gap}")
        print("\n  lengkapi dulu, lalu: aio install")
        return 1
    print("\n  siap. langkah berikut: aio install")
    return 0


def run_show() -> int:
    cfg = S.resolve()
    data = S.load_config(cfg.config_file)
    header("aio config show")
    print(f"  file    : {cfg.config_file}{'' if cfg.config_exists else ' (belum ada — jalankan: aio config)'}")
    print(f"  router  : {cfg.router_url}")
    print(f"  api key : {S.mask(cfg.router_key)}")
    print(f"  AIHawk  : {cfg.aihawk_dir}{'' if S.looks_like_aihawk(cfg.aihawk_dir) else '  (tidak ditemukan)'}")
    print(f"  workspace: {cfg.workspace}")
    print(f"  export  : {cfg.export_dir}")
    print(f"  fallback: {', '.join(cfg.fallback_models) or '-'}")
    print(f"  median  : {cfg.median_model}")
    print(f"  max job : {cfg.max_jobs}")
    identity = read_db_identity(cfg.db_path)
    if identity:
        present = [k for k in S.REQUIRED_IDENTITY if k in identity]
        print(f"  profil  : {len(identity)} jawaban, wajib terisi: {len(present)}/{len(S.REQUIRED_IDENTITY)}")
    else:
        print("  profil  : belum ada jawaban source=person")
    if not data:
        return 1
    return 0


def run_set(dotted: str, value: str) -> int:
    """``aio config set router.base_url http://...``"""
    known = {
        "router.base_url": ("router", "base_url"),
        "router.api_key": ("router", "api_key"),
        "paths.aihawk_dir": ("paths", "aihawk_dir"),
        "paths.workspace": ("paths", "workspace"),
        "paths.export_dir": ("paths", "export_dir"),
        "apply.median_model": ("apply", "median_model"),
        "apply.max_jobs": ("apply", "max_jobs"),
        "apply.fallback_models": ("apply", "fallback_models"),
    }
    if dotted not in known:
        print(f"kunci tidak dikenal: {dotted}")
        print("pilihan: " + ", ".join(sorted(known)))
        return 2
    data = S.load_config()
    section, field = known[dotted]
    node = data.setdefault(section, {})
    if not isinstance(node, dict):
        node = {}
        data[section] = node
    if dotted == "apply.max_jobs":
        try:
            node[field] = int(value)
        except ValueError:
            print("max_jobs harus angka")
            return 2
    elif dotted == "apply.fallback_models":
        node[field] = [v.strip() for v in value.split(",") if v.strip()]
    else:
        node[field] = value
    path = S.save_config(data)
    shown = S.mask(value) if field == "api_key" else value
    print(f"  {dotted} = {shown}")
    print(f"  ditulis: {path}")
    return 0


def run_path() -> int:
    print(S.config_path())
    return 0
