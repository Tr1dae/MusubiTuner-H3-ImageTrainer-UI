#!/usr/bin/env bash
# Environment diagnostics for Musubi WebUI + trainer (repo, venv, torch, accelerate)
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

if [[ -t 1 && -z "${DESKTOP_HOLD:-}" ]]; then
  trap 'echo; read -r -p "Press Enter to close… "' EXIT
fi

echo ""
printf '\033[36mMusubi Doctor\033[0m\n'
echo ""

if [[ -x "$ROOT/.venv/bin/python" ]]; then
  PY="$ROOT/.venv/bin/python"
else
  PY=python3
fi

export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"

"$PY" - <<'PY'
from app.installer import diagnose

d = diagnose()
status_map = {"ok": "OK  ", "warn": "WARN", "missing": "MISS"}
for step in d["steps"]:
    tag = status_map.get(step["status"], step["status"].upper()[:4])
    print(f"  [{tag}] {step['label']:<28} {step['detail']}")

print()
print(f"  musubi_root : {d['musubi_root']}")
print(f"  musubi_venv : {d['musubi_venv']}")
print(f"  system_py   : {d['system_python']} ({d['python_version']})")
print(f"  ready       : {d['ready']}")
if d.get("orphan_install"):
    print(f"  orphan_install: {d['orphan_install']}")
print()
if d["ready"]:
    print("All checks passed. Launch with ./run.sh or the desktop icon.")
else:
    print("Something needs attention — open Setup in the WebUI or finish trainer install.")
PY
