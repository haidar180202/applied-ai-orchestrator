# applied-ai-orchestrator

A lightweight CLI for orchestrating AIHawk auto-apply with a **Profile Oracle**. Every form field
must come from verified profile data, missing material data stops the flow for owner clarification,
and submitted applications are validated and exported to Markdown.

> This repository contains code and templates only. API keys, CVs, databases, application history,
> and personal data stay on the local machine and are never committed.

## What is included

| File | Purpose |
|---|---|
| `aio/` | One-command CLI for configuration, installation, checks, apply, and upgrades |
| `scripts/oracle.py` | Profile Oracle: profile bundle, preflight, validation, ATS matching, salary planning, and filled-form verification |
| `scripts/oracle.sh` | Oracle wrapper for the AIHawk environment and local router |
| `scripts/profile_check.py` | Deterministic profile, identity, salary, and field validation; `--selftest` runs 33 cases |
| `scripts/presubmit.py` | DOM pre-submit guard; blocks identity mismatches and suspected typos |
| `scripts/assist.py` / `.sh` | Token budget, JD/CV analysis, and model-assistance helpers |
| `scripts/apply_guarded.py` | Gate A (profile) → Gate B (ATS) → Gate C (filled form) → apply → validate → export |
| `scripts/proof_apply.py` | Harness for proving a real `submitted` result |
| `scripts/exporter.py` | One-file Markdown export for submitted applications |
| `scripts/install.py` | Legacy installer: patches AIHawk, seeds rules, installs the CV, and runs doctor checks |
| `scripts/patch_session.py` | Idempotent marker-based injector with hard failure on unexpected upstream changes |
| `scripts/selfcheck.py` | Patcher placement, idempotency, and negative-case checks |
| `config/` | Rule and router templates without secrets |
| `skill/SKILL.md` | Agent/operator reference for the full auto-apply workflow |
| `docs/PORTABILITY.md` | Device setup, gates, salary rules, and doctor invariants |

## Requirements

- Linux, macOS, or WSL.
- Python 3.10+.
- `uv` for the recommended installation path. The fallback bootstrap installs it if needed.
- A reachable local router when running `aio config`.

## Installation

### Recommended: install with one command

```bash
uv tool install git+https://github.com/haidar180202/applied-ai-orchestrator
aio config      # configure router, paths, and local profile
aio install    # patch AIHawk and seed rules
aio doctor     # verify the 10 invariants
```

For a machine without `uv`, use the bootstrap script:

```bash
curl -fsSL https://raw.githubusercontent.com/haidar180202/applied-ai-orchestrator/main/get.sh | bash
```

Pin the installer to a release or branch when needed:

```bash
AIO_REF=v1.1.0 curl -fsSL https://raw.githubusercontent.com/haidar180202/applied-ai-orchestrator/main/get.sh | bash
```

`get.sh` only installs the CLI. It does not read or write profile data, patch AIHawk, or request
secrets.

## Configuration

Run the wizard before installation:

```bash
aio config
```

The wizard:

- detects an existing AIHawk checkout;
- offers to clone AIHawk when it is missing, never cloning silently;
- tests the router endpoint before saving;
- stores configuration in `~/.config/applied-ai-orchestrator/config.json` with mode `600`;
- updates `~/.aihawk/.env` per key after creating a backup;
- masks API keys in terminal output;
- detects existing `answers` rows with `source=person` and avoids asking for them again;
- writes new profile answers to the local database with `source=person`.

Useful commands:

```bash
aio config show
aio config path
aio config set paths.export_dir "$HOME/Documents/my-auto-apply"
aio status
```

`aio install` refuses to patch AIHawk until the required configuration is available.

### Skill and runtime behavior

`skill/SKILL.md` is bundled as agent/operator documentation. `aio config` and `aio install` do
**not** copy it into `~/.config/opencode/skills/` or activate it as a global OpenCode skill.
Global skill activation is a separate, manual step after review.

Runtime protection comes from executable code, especially:

- `profile_check.py` — profile, identity, and salary validation;
- `presubmit.py` — pre-submit DOM mismatch and typo blocking;
- `apply_guarded.py` — Gate A/B/C orchestration;
- `oracle.py` — profile, ATS, salary, and filled-form analysis.

## Main commands

| Command | Purpose |
|---|---|
| `aio config` | Interactive configuration wizard |
| `aio install` | Patch AIHawk and seed rules |
| `aio install --dry-run` | Preview changes without writing |
| `aio doctor` | Check the 10 invariants |
| `aio setup-cv --cv FILE.pdf` | Install the uploadable CV |
| `aio apply` | Run the guarded Gate A/B/C flow |
| `aio oracle <subcommand>` | Forward a command to the Oracle |
| `aio status` | Show configuration, AIHawk, profile, and gate status |
| `aio upgrade` | Upgrade the CLI, then reapply the patch |

Legacy entry points remain supported:

```bash
python scripts/install.py ...
scripts/oracle.sh ...
scripts/assist.sh ...
```

## Usage

```bash
# Profile summary without printing secret values
./scripts/oracle.sh bundle

# Predict form fields from a job description
./scripts/oracle.sh preflight --jd path/to/jd.txt --out preflight.json

# Validate captured form values against the profile
./scripts/oracle.sh validate --filled path/to/filled.txt --out validation.json

# Gate A: profile readiness
./scripts/oracle.sh profile-check --out profile-check.json

# Gate B: JD/CV fit and ATS risk
./scripts/oracle.sh ats-match --jd path/to/jd.txt --location "Dubai, UAE" --out ats.json

# Salary planning
./scripts/oracle.sh median --role "Full Stack Developer" --country Thailand
./scripts/oracle.sh salary-plan --jd path/to/jd.txt --location "Bangkok, TH" --role "Full Stack Developer"

# Gate C: filled-form verification; identity typos are blocked
./scripts/oracle.sh verify-filled --filled path/to/filled.txt --out verify.json

# Run deterministic tests
python scripts/profile_check.py --selftest
```

For a guarded apply run:

```bash
AIHAWK_MAX_JOBS=1 AIHAWK_DRY_RUN=1 aio apply
```

Remove `AIHAWK_DRY_RUN=1` only after reviewing the preflight output and accepting a live run.
For long-running sessions, use the documented detached-process pattern and keep the log path local.

## Safety gates

`apply_guarded.py` executes this sequence:

```text
Gate A (profile) → Gate B (ATS fit) → Gate C (filled form) → preflight → apply → validate/export
```

- **Gate A:** inconsistent or missing profile data stops the job and creates an owner-questions artifact.
- **Gate B:** weak fit (`<55`) skips the job unless `AIHAWK_FORCE_FIT=1` is explicitly set.
- **Gate C:** a form value that does not match the canonical profile blocks submission.
- Identity typos, email mismatches, and phone mismatches are blocking failures, not warnings.
- Advisory prose fields, such as salary reason or work authorization paraphrases, do not block by themselves.
- Material unknowns such as salary, visa, date of birth, start date, or work arrangement require clarification.

## Salary rules

Salary is determined by explicit rules, not by the form model's guess:

1. A posting range → submit the maximum value.
2. Fully remote → submit at least the configured IDR take-home floor.
3. Onsite outside the home country → use a separate country/role market-median query.
4. If the converted median is below the floor, the floor wins.
5. Salary reasoning uses the destination country's standard and cost of living without inventing facts.
6. `3-5 years` is not a salary range; a range requires a currency symbol or scale word such as `million`, `k`, `jt`, or `juta`.

The current default floor is IDR 19,000,000 take-home per month. Keep local policy/configuration as
the source of truth; do not hardcode personal values in the repository.

## Proof of submission

Only `status == "submitted"` counts as a successful application. A TUI row marked `sent` is not
proof by itself.

| Status | Meaning |
|---|---|
| `submitted` | The page confirmed the application |
| `unconfirmed` | A click occurred, but confirmation evidence is missing |
| `blocked`, `failed`, `refused` | The application was not submitted |

Verification should use the local workspace database, applied CSV, final URL/page evidence,
screenshot evidence when available, and the Markdown export. Export runs only for `submitted`.

## CV upload rules

AIHawk uses two different CV representations:

- `$AIHAWK_WORKSPACE/cv.md` — text parsed and supplied to the form model;
- `$AIHAWK_WORKSPACE/data/cvs/original-cv.*` — the file uploaded to ATS forms.

Most ATS forms reject Markdown uploads. Install a real PDF and remove stale alternatives:

```bash
CVS="$AIHAWK_WORKSPACE/data/cvs"
cp "$CV_SOURCE_PDF" "$CVS/original-cv.pdf"
rm -f "$CVS/original-cv.md"
printf '%s' "CV.pdf" > "$CVS/cv-name.txt"
```

Do not replace `cv.md` when fixing the upload format. The parsed text and upload file serve different purposes.

## Model and privacy policy

Use the configured zero-retention model for profile, CV, application, client-code, and secret data.
Verify provider availability before routing. Do not use unavailable `ag/*` or `ocg/*` providers.
Do not send sensitive data to free models whose policy permits training/retention or says not to
submit personal or confidential data. See `skill/SKILL.md` for the current routing and privacy table.

## Principles

1. **Zero fabrication** — never invent experience, employers, dates, certificates, metrics, or skills.
2. **Owner clarification** — missing material data stops the flow; it is not guessed.
3. **Fast-adapter framing** — adjacent skills are framed honestly, not claimed as experience.
4. **Bidirectional validation** — verify before submit and after submit.
5. **Rules over intuition** — salary and location follow deterministic policy.
6. **Submitted only** — unconfirmed, blocked, and failed applications are not counted or exported.
7. **Secret hygiene** — never print or commit API keys, tokens, CVs, databases, or personal data.
8. **No orphan processes** — stop detached browser/apply processes before reporting completion.

## License

For personal use.
