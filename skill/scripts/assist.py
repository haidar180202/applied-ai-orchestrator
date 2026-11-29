#!/usr/bin/env python3
"""Assistant tools for ai-hawk-cv-tailor-and-router-orchestrator.

Subcommands
-----------
budget   Hitung kata/token suatu file sebelum dikirim ke model (misal limit 100 kata).
think    Reasoning pass ke NINE Router: JD vs CV -> matched/gaps/reframing/risks/pertanyaan.
ask      Tanya ke model dengan konteks JD + CV + role experience Bos (zero fabrication).

Semua kredensial dibaca dari environment / ~/.aihawk/.env — TIDAK pernah dicetak.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from pathlib import Path

FALLBACK = "cx/gpt-6-luna,cx/codex-auto-review"
DEFAULT_MODEL = "cx/codex-auto-review"


def _load_env() -> None:
    env = Path.home() / ".aihawk" / ".env"
    if env.is_file():
        for line in env.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _client():
    from openai import OpenAI

    _load_env()
    # AIHawk / NINE Router memakai nama ORCAROUTER_* (see config.py KEY_ENV).
    base = (
        os.environ.get("ORCAROUTER_BASE_URL")
        or os.environ.get("NINE_ROUTER_BASE_URL")
        or os.environ.get("OPENAI_BASE_URL")
        or "http://localhost:20128/v1"
    )
    key = (
        os.environ.get("ORCAROUTER_API_KEY")
        or os.environ.get("NINE_ROUTER_API_KEY")
        or os.environ.get("OPENAI_API_KEY")
        or ""
    )
    return OpenAI(base_url=base, api_key=key, timeout=90.0, max_retries=2), base


def _chat(system: str, user: str, model: str, json_mode: bool = False) -> str:
    client, base = _client()
    local = "localhost" in base or "127.0.0.1" in base
    kwargs: dict = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "timeout": 90.0,
    }
    if json_mode and local:
        kwargs["response_format"] = {"type": "json_object"}
    models = [model]
    if local:
        models += [m.strip() for m in os.environ.get("AIHAWK_FALLBACK_MODELS", FALLBACK).split(",") if m.strip()]
    last: Exception | None = None
    for m in models:
        try:
            kwargs["model"] = m
            r = client.chat.completions.create(**kwargs)
            return (r.choices[0].message.content or "").strip()
        except Exception as e:  # noqa: BLE001 - coba model berikutnya
            last = e
            continue
    raise RuntimeError(f"semua model gagal: {type(last).__name__}: {str(last)[:200]}")


def cmd_budget(args: argparse.Namespace) -> int:
    text = Path(args.file).read_text(encoding="utf-8", errors="replace") if args.file else sys.stdin.read()
    words = len(text.split())
    tokens = math.ceil(len(text) / 4)
    limit = args.limit
    print(f"file        : {args.file or '(stdin)'}")
    print(f"karakter    : {len(text):,}")
    print(f"kata        : {words:,}")
    print(f"token (est) : {tokens:,}")
    if limit:
        print(f"batas       : {limit} kata")
        print(f"status      : {'AMAN ✅' if words <= limit else f'LEBIH {words - limit} kata ❌'}")
        if words > limit:
            kept, n = [], 0
            for para in text.splitlines():
                s = para.strip()
                if not s or s.startswith("#"):
                    continue
                sw = len(s.split())
                if n + sw > limit:
                    break
                kept.append(s)
                n += sw
            print("\n--- ringkasan otomatis (fakta keras dipertahankan) ---")
            print("\n".join(kept))
            print(f"\n({n} kata — MINT KONFIRMASI BOS sebelum pakai jika informasi material terbuang)")
    return 0


THINK_SYSTEM = """You are a careful technical reviewer, not an executor.
Analyze ONE job description against the candidate's real CV. Never invent experience, skills,
dates, companies, degrees, metrics, or tools. Return a single JSON object with exactly these
keys: matched, gaps, reframing, risks, questions_for_owner, summary.
- matched: array of requirement strings directly supported by the CV.
- gaps: array of requirements NOT in the CV. Say 'fast adapter' framing only in reframing, never claim experience.
- reframing: array of {from, to} objects using only real CV facts.
- risks: array of up to 3 concrete risks.
- questions_for_owner: array of questions whose answers are missing from CV + person answers.
- summary: one short paragraph (<=100 words)."""


def cmd_think(args: argparse.Namespace) -> int:
    jd = Path(args.jd).read_text(encoding="utf-8", errors="replace")
    cv = Path(args.cv).read_text(encoding="utf-8", errors="replace")
    if args.max_words:
        n = len(cv.split())
        if n > args.max_words:
            print(f"⚠ CV {n} kata > batas {args.max_words}. Pakai `budget` dulu / minta konfirmasi Bos.", file=sys.stderr)
            if not args.force:
                return 2
    user = f"JOB DESCRIPTION:\n{jd}\n\nCANDIDATE CV (real facts only):\n{cv}\n\nAnalisis sekarang."
    out = _chat(THINK_SYSTEM, user, args.model, json_mode=True)
    dest = Path(args.out) if args.out else None
    if dest:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(out, encoding="utf-8")
        print(f"ditulis: {dest}")
    else:
        print(out)
    return 0


ASK_SYSTEM = """You answer ONLY from the provided context (JD + CV + person answers).
If a fact is absent, say 'not stated in CV/answers' — do not guess or fabricate.
Be concise. State what is missing and what should be reframed using real facts only."""


def cmd_ask(args: argparse.Namespace) -> int:
    jd = Path(args.jd).read_text(encoding="utf-8", errors="replace")
    cv = Path(args.cv).read_text(encoding="utf-8", errors="replace")
    extra = Path(args.answers).read_text(encoding="utf-8", errors="replace") if args.answers else ""
    user = (
        f"JOB DESCRIPTION:\n{jd}\n\nCANDIDATE ROLE EXPERIENCE (from CV):\n{cv}\n\n"
        f"PERSON ANSWERS (source=person):\n{extra}\n\nPERTANYAAN: {args.question}\n\n"
        "Jawab singkat, sebutkan yang tidak ada di CV/answers."
    )
    print(_chat(ASK_SYSTEM, user, args.model))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("budget", help="hitung kata/token file (misal limit 100 kata)")
    b.add_argument("--file", help="path file; default stdin")
    b.add_argument("--limit", type=int, default=0, help="batas kata")
    b.set_defaults(func=cmd_budget)

    t = sub.add_parser("think", help="reasoning JD vs CV -> matched/gaps/reframing/risks/pertanyaan")
    t.add_argument("--jd", required=True)
    t.add_argument("--cv", default=str(Path.home() / ".aihawk" / "cv.md"))
    t.add_argument("--model", default=DEFAULT_MODEL)
    t.add_argument("--max-words", type=int, default=0)
    t.add_argument("--force", action="store_true")
    t.add_argument("--out", help="simpan JSON ke file ini")
    t.set_defaults(func=cmd_think)

    a = sub.add_parser("ask", help="tanya model dengan konteks JD + CV + jawaban person")
    a.add_argument("--jd", required=True)
    a.add_argument("--cv", default=str(Path.home() / ".aihawk" / "cv.md"))
    a.add_argument("--answers", default=str(Path.home() / ".aihawk" / "data" / "person-answers.txt"))
    a.add_argument("--question", required=True)
    a.add_argument("--model", default=DEFAULT_MODEL)
    a.set_defaults(func=cmd_ask)
    return p


if __name__ == "__main__":
    args = build_parser().parse_args()
    raise SystemExit(args.func(args))
