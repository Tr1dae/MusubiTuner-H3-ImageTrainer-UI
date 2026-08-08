"""OpenRouter captioner preset library (global)."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from .paths import (
    BUILTIN_OPENROUTER_PRESETS_DIR,
    OPENROUTER_PRESETS_DIR,
    ensure_data_dirs,
)

PRESET_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _safe_name(name: str) -> str:
    name = (name or "").strip()
    if not PRESET_NAME_RE.match(name):
        raise ValueError("Preset name may only contain letters, numbers, dot, underscore, and dash.")
    return name


def _seed_builtins() -> None:
    ensure_data_dirs()
    if not BUILTIN_OPENROUTER_PRESETS_DIR.is_dir():
        return
    for src in BUILTIN_OPENROUTER_PRESETS_DIR.glob("*.json"):
        dst = OPENROUTER_PRESETS_DIR / src.name
        if dst.exists():
            continue
        shutil.copy2(src, dst)


def list_openrouter_presets() -> list[dict[str, Any]]:
    _seed_builtins()
    items: list[dict[str, Any]] = []
    for path in sorted(OPENROUTER_PRESETS_DIR.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            data = {}
        items.append(
            {
                "name": path.stem,
                "builtin": bool(data.get("_builtin")),
                "model": data.get("model") or "",
                "description": data.get("_description") or "",
            }
        )
    return items


def load_openrouter_preset(name: str) -> dict[str, Any]:
    _seed_builtins()
    path = OPENROUTER_PRESETS_DIR / f"{_safe_name(name)}.json"
    if not path.is_file():
        raise FileNotFoundError(f"Preset not found: {name}")
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        "name": name,
        "model": str(data.get("model") or ""),
        "system_prompt": str(data.get("system_prompt") or ""),
        "concurrency": int(data.get("concurrency") or 8),
        "mode": str(data.get("mode") or "empty"),
        "_builtin": bool(data.get("_builtin")),
        "_description": str(data.get("_description") or ""),
    }


def save_openrouter_preset(name: str, config: dict[str, Any], description: str = "") -> Path:
    ensure_data_dirs()
    path = OPENROUTER_PRESETS_DIR / f"{_safe_name(name)}.json"
    payload = {
        "model": str(config.get("model") or "").strip(),
        "system_prompt": str(config.get("system_prompt") or ""),
        "concurrency": int(config.get("concurrency") or 8),
        "mode": str(config.get("mode") or "empty"),
        "_description": description or "",
        "_builtin": False,
    }
    # Never persist API keys into presets from the WebUI by default
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def delete_openrouter_preset(name: str) -> None:
    path = OPENROUTER_PRESETS_DIR / f"{_safe_name(name)}.json"
    if not path.is_file():
        raise FileNotFoundError(f"Preset not found: {name}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("_builtin"):
            raise ValueError("Cannot delete a builtin OpenRouter preset.")
    except json.JSONDecodeError:
        pass
    path.unlink()
