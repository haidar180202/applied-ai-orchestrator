"""One config file, one resolver, no more guessing which env var name to use.

Precedence, highest first:

1. environment variable (so an existing shell setup keeps winning)
2. ``~/.config/applied-ai-orchestrator/config.json`` (written by ``aio config``)
3. built-in default

The scripts in ``scripts/`` disagree on names today: ``install.py`` reads
``NINE_ROUTER_URL`` while ``oracle.py`` only reads ``ORCAROUTER_BASE_URL``. Rather
than edit files that are already tested and in use, :meth:`Settings.child_env`
sets **every** historical name to the same value before dispatching. Both spellings
keep working, and they can no longer drift apart.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

APP_NAME = "applied-ai-orchestrator"
SCHEMA_VERSION = 1

DEFAULT_ROUTER_URL = "http://localhost:20128/v1"
DEFAULT_FALLBACK_MODELS = ("cx/gpt-6-luna", "cx/codex-auto-review")
DEFAULT_MEDIAN_MODEL = "cx/gpt-6-luna"
DEFAULT_MAX_JOBS = 1

# Every name any script in this repo has ever read, in the order we prefer it.
ROUTER_URL_ENV = (
    "NINE_ROUTER_URL",
    "NINE_ROUTER_BASE_URL",
    "ORCAROUTER_BASE_URL",
    "AIHAWK_ROUTER_URL",
)
ROUTER_KEY_ENV = (
    "NINE_ROUTER_KEY",
    "NINE_ROUTER_API_KEY",
    "ORCAROUTER_API_KEY",
    "OPENAI_API_KEY",
)
AIHAWK_DIR_ENV = ("AIHAWK_DIR",)
WORKSPACE_ENV = ("AIHAWK_WORKSPACE",)
EXPORT_DIR_ENV = ("AIHAWK_EXPORT_DIR",)

# Fields the identity gate expects in the local DB (source='person').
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
    "location",
    "citizenship",
    "date_of_birth",
    "notice_period",
    "experience_years",
    "min_salary",
)

REQUIRED_IDENTITY = ("full_name", "email", "phone")


class ConfigError(RuntimeError):
    """Raised when the config file exists but cannot be used."""


def _first_env(names: tuple[str, ...]) -> str:
    for name in names:
        value = os.environ.get(name)
        if value and value.strip():
            return value.strip()
    return ""


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base).expanduser() if base else Path.home() / ".config"
    return root / APP_NAME


def config_path() -> Path:
    return config_dir() / "config.json"


def default_aihawk_dir() -> Path:
    """First AIHawk checkout that actually looks like one, else the usual spot."""
    candidates = (
        Path.home() / "tools" / "Jobs_Applier_AI_Agent_AIHawk",
        Path.home() / "Jobs_Applier_AI_Agent_AIHawk",
        Path.home() / "jobs_applier_ai_agent_aihawk",
        Path.home() / "src" / "Jobs_Applier_AI_Agent_AIHawk",
    )
    for candidate in candidates:
        if (candidate / "src" / "aihawk" / "session.py").is_file():
            return candidate
    return candidates[0]


def default_workspace() -> Path:
    return Path.home() / ".aihawk"


def default_export_dir() -> Path:
    return Path.home() / "Documents" / "my-auto-apply"


def looks_like_aihawk(path: Path) -> bool:
    return (path / "src" / "aihawk" / "session.py").is_file()


def load_config(path: Path | None = None) -> dict[str, Any]:
    """Read config.json. A missing file is not an error; a corrupt one is."""
    target = path or config_path()
    if not target.is_file():
        return {}
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"config tidak bisa dibaca: {target}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"config harus objek JSON: {target}")
    return data


def save_config(data: dict[str, Any], path: Path | None = None) -> Path:
    """Write config.json atomically, owner-only readable (it holds the API key)."""
    target = path or config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        target.parent.chmod(0o700)
    except OSError:
        pass  # best effort; some filesystems refuse
    data.setdefault("version", SCHEMA_VERSION)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(target)
    return target


def get_in(data: dict[str, Any], *dotted: str, default: Any = None) -> Any:
    node: Any = data
    for key in dotted:
        if not isinstance(node, dict) or key not in node:
            return default
        node = node[key]
    return node


@dataclass(frozen=True)
class Settings:
    """Everything the child processes need, in one object."""

    router_url: str
    router_key: str
    aihawk_dir: Path
    workspace: Path
    export_dir: Path
    fallback_models: tuple[str, ...]
    median_model: str
    max_jobs: int
    config_file: Path
    config_exists: bool

    @property
    def db_path(self) -> Path:
        return self.workspace / "data" / "jobs.db"

    @property
    def env_file(self) -> Path:
        return self.workspace / ".env"

    @property
    def missing(self) -> list[str]:
        """What still has to be answered before anything may be installed."""
        gaps: list[str] = []
        if not self.router_url:
            gaps.append("router.base_url")
        if not self.router_key:
            gaps.append("router.api_key")
        if not looks_like_aihawk(self.aihawk_dir):
            gaps.append("paths.aihawk_dir (checkout AIHawk tidak ditemukan)")
        return gaps

    def child_env(self, base: dict[str, str] | None = None) -> dict[str, str]:
        """Environment for a child script: every historical name set to one value."""
        env = dict(base if base is not None else os.environ)
        if self.router_url:
            for name in ROUTER_URL_ENV:
                env[name] = self.router_url
        if self.router_key:
            for name in ROUTER_KEY_ENV:
                env[name] = self.router_key
        env["AIHAWK_DIR"] = str(self.aihawk_dir)
        env["AIHAWK_WORKSPACE"] = str(self.workspace)
        env["AIHAWK_EXPORT_DIR"] = str(self.export_dir)
        if self.fallback_models:
            env["AIHAWK_FALLBACK_MODELS"] = ",".join(self.fallback_models)
        if self.median_model:
            env["AIHAWK_MEDIAN_MODEL"] = self.median_model
        env["AIHAWK_MAX_JOBS"] = str(self.max_jobs)
        return env

    def env_file_values(self) -> dict[str, str]:
        """The subset AIHawk itself reads from ``~/.aihawk/.env``."""
        values: dict[str, str] = {}
        if self.router_url:
            values["NINE_ROUTER_URL"] = self.router_url
            values["ORCAROUTER_BASE_URL"] = self.router_url
        if self.router_key:
            values["NINE_ROUTER_KEY"] = self.router_key
            values["ORCAROUTER_API_KEY"] = self.router_key
        values["AIHAWK_EXPORT_DIR"] = str(self.export_dir)
        if self.fallback_models:
            values["AIHAWK_FALLBACK_MODELS"] = ",".join(self.fallback_models)
        if self.median_model:
            values["AIHAWK_MEDIAN_MODEL"] = self.median_model
        return values


def resolve(path: Path | None = None) -> Settings:
    """Merge env, config.json and defaults into one :class:`Settings`."""
    data = load_config(path)
    target = path or config_path()

    router_url = _first_env(ROUTER_URL_ENV) or str(get_in(data, "router", "base_url", default="") or "")
    router_key = _first_env(ROUTER_KEY_ENV) or str(get_in(data, "router", "api_key", default="") or "")

    aihawk_raw = _first_env(AIHAWK_DIR_ENV) or str(get_in(data, "paths", "aihawk_dir", default="") or "")
    aihawk_dir = Path(aihawk_raw).expanduser() if aihawk_raw else default_aihawk_dir()

    workspace_raw = _first_env(WORKSPACE_ENV) or str(get_in(data, "paths", "workspace", default="") or "")
    workspace = Path(workspace_raw).expanduser() if workspace_raw else default_workspace()

    export_raw = _first_env(EXPORT_DIR_ENV) or str(get_in(data, "paths", "export_dir", default="") or "")
    export_dir = Path(export_raw).expanduser() if export_raw else default_export_dir()

    fallback_raw = get_in(data, "apply", "fallback_models", default=None)
    if isinstance(fallback_raw, str):
        fallback = tuple(m.strip() for m in fallback_raw.split(",") if m.strip())
    elif isinstance(fallback_raw, list) and fallback_raw:
        fallback = tuple(str(m).strip() for m in fallback_raw if str(m).strip())
    else:
        env_fallback = os.environ.get("AIHAWK_FALLBACK_MODELS", "")
        fallback = (
            tuple(m.strip() for m in env_fallback.split(",") if m.strip())
            if env_fallback
            else DEFAULT_FALLBACK_MODELS
        )

    median_model = (
        str(get_in(data, "apply", "median_model", default="") or "")
        or os.environ.get("AIHAWK_MEDIAN_MODEL", "")
        or DEFAULT_MEDIAN_MODEL
    )

    max_jobs_raw = get_in(data, "apply", "max_jobs", default=None)
    try:
        max_jobs = int(max_jobs_raw) if max_jobs_raw is not None else int(os.environ.get("AIHAWK_MAX_JOBS", DEFAULT_MAX_JOBS))
    except (TypeError, ValueError):
        max_jobs = DEFAULT_MAX_JOBS

    return Settings(
        router_url=router_url or DEFAULT_ROUTER_URL,
        router_key=router_key,
        aihawk_dir=aihawk_dir,
        workspace=workspace,
        export_dir=export_dir,
        fallback_models=fallback,
        median_model=median_model,
        max_jobs=max_jobs,
        config_file=target,
        config_exists=target.is_file(),
    )


def mask(secret: str) -> str:
    """Never print a secret. Length is enough to tell "set" from "empty"."""
    if not secret:
        return "(kosong)"
    return f"*** ({len(secret)} karakter)"
