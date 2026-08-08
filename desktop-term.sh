#!/usr/bin/env bash
# Always open a visible Cosmic/xterm window for the given script.
# Cosmic ignores Desktop Entry Terminal=true, so shortcuts must use this.
set -euo pipefail
SCRIPT="${1:?usage: desktop-term.sh /path/to/script.sh}"
DIR="$(cd "$(dirname "$SCRIPT")" && pwd)"
TERM_BIN="$(command -v cosmic-term || command -v x-terminal-emulator || true)"

if [[ -z "$TERM_BIN" ]]; then
  echo "No GUI terminal found (cosmic-term / x-terminal-emulator)." >&2
  exit 1
fi

# Hold the tab open after the process exits so logs stay readable.
# DESKTOP_HOLD=1 stops scripts from also prompting for Enter.
exec "$TERM_BIN" -w "$DIR" -- bash -lc \
  "export DESKTOP_HOLD=1; \"$SCRIPT\"; ec=\$?; echo; echo \"[exit \$ec]\"; read -r -p 'Press Enter to close… '; exit \$ec"
