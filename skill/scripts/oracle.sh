#!/usr/bin/env bash
# Wrapper Oracle: jalankan oracle.py di environment AIHawk (modul openai + NINE Router).
set -a
[ -f "$HOME/.aihawk/.env" ] && source "$HOME/.aihawk/.env"
set +a
# Model sehat untuk gateway lokal; hindari CLOSE-WAIT beruntun di ag/* / ocg/*.
export AIHAWK_FALLBACK_MODELS="${AIHAWK_FALLBACK_MODELS:-cx/gpt-6-luna,cx/codex-auto-review}"
HERE="$(cd "$(dirname "$0")" && pwd)"

# Cari checkout AIHawk: env eksplisit > lokasi umum.
AIHAWK_DIR="${AIHAWK_DIR:-}"
if [ -z "$AIHAWK_DIR" ]; then
  for d in "$HOME/tools/Jobs_Applier_AI_Agent_AIHawk" "$HOME/Jobs_Applier_AI_Agent_AIHawk"; do
    [ -d "$d" ] && AIHAWK_DIR="$d" && break
  done
fi
if [ -n "$AIHAWK_DIR" ]; then cd "$AIHAWK_DIR" || exit 1; fi

if command -v aihawk >/dev/null 2>&1 && uv --version >/dev/null 2>&1; then
  exec uv tool run --from aihawk python -u "$HERE/oracle.py" "$@"
fi
exec python3 -u "$HERE/oracle.py" "$@"
