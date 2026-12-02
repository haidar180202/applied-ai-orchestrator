#!/usr/bin/env bash
# Bootstrap `aio` on a machine that does not have uv yet.
#
#   curl -fsSL https://raw.githubusercontent.com/haidar180202/applied-ai-orchestrator/main/get.sh | bash
#
# Pin a version:
#   AIO_REF=v1.1.0 curl -fsSL .../get.sh | bash
#
# This only installs the command. It does not touch AIHawk and does not ask for
# any personal data — that is `aio config`'s job, and it runs when you choose.
set -euo pipefail

REPO="${AIO_REPO:-https://github.com/haidar180202/applied-ai-orchestrator}"
REF="${AIO_REF:-main}"
PKG="applied-ai-orchestrator"

say() { printf '%s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

say "aio installer"
say "  repo : $REPO"
say "  ref  : $REF"
say ""

# 1. Python ---------------------------------------------------------------- #
PY="${AIO_PYTHON:-}"
if [ -z "$PY" ]; then
  for candidate in python3.13 python3.12 python3.11 python3.10 python3 python; do
    if command -v "$candidate" >/dev/null 2>&1; then PY="$candidate"; break; fi
  done
fi
[ -n "$PY" ] || die "python3 tidak ditemukan (butuh 3.10+)"

"$PY" - <<'PYCHECK' || die "python terlalu lama (butuh 3.10+)"
import sys
raise SystemExit(0 if sys.version_info >= (3, 10) else 1)
PYCHECK
say "  python : $($PY --version 2>&1)"

# 2. git ------------------------------------------------------------------- #
command -v git >/dev/null 2>&1 || die "git tidak ditemukan"
say "  git    : $(git --version)"

# 3. uv -------------------------------------------------------------------- #
if ! command -v uv >/dev/null 2>&1; then
  say ""
  say "  uv belum ada — memasang uv (https://astral.sh/uv)..."
  curl -LsSf https://astral.sh/uv/install.sh | sh
  # uv installs into ~/.local/bin or ~/.cargo/bin; make it visible for this run.
  for dir in "$HOME/.local/bin" "$HOME/.cargo/bin"; do
    [ -d "$dir" ] && PATH="$dir:$PATH"
  done
  export PATH
  command -v uv >/dev/null 2>&1 || die "uv gagal dipasang; pasang manual lalu ulangi"
fi
say "  uv     : $(uv --version)"

# 4. install --------------------------------------------------------------- #
say ""
if uv tool list 2>/dev/null | grep -q "^${PKG}"; then
  say "  sudah terpasang — memperbarui..."
  uv tool install --force "git+${REPO}@${REF}"
else
  say "  memasang ${PKG}..."
  uv tool install "git+${REPO}@${REF}"
fi

say ""
say "selesai. perintah yang tersedia:"
say ""
say "  aio config      # atur router, folder, profil (jalankan dulu)"
say "  aio install     # baru sekarang AIHawk ditambal"
say "  aio doctor      # cek 10 invariant"
say ""
if ! command -v aio >/dev/null 2>&1; then
  say "catatan: 'aio' belum ada di PATH sesi ini."
  say "         tambahkan ~/.local/bin ke PATH, atau buka shell baru:"
  say "         export PATH=\"\$HOME/.local/bin:\$PATH\""
fi
