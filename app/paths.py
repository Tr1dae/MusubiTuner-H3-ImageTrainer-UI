"""Shared filesystem roots for the WebUI."""

from __future__ import annotations

from pathlib import Path

WEBUI_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = WEBUI_ROOT / "data"
SETTINGS_PATH = DATA_DIR / "settings.json"
PRESETS_DIR = DATA_DIR / "presets"
OPENROUTER_PRESETS_DIR = PRESETS_DIR / "openrouter"
RUNS_DIR = DATA_DIR / "runs"
BUILTIN_PRESETS_DIR = WEBUI_ROOT / "app" / "builtin_presets"
BUILTIN_OPENROUTER_PRESETS_DIR = WEBUI_ROOT / "app" / "builtin_openrouter_presets"

DEFAULT_MUSUBI_ROOT = Path.home() / "musubi-tuner"
H3_CFG_DIR = DEFAULT_MUSUBI_ROOT / ".pyro" / "h3" / "cfg"
TRAIN_SH = DEFAULT_MUSUBI_ROOT / ".pyro" / "h3" / "train.sh"

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}


def ensure_data_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PRESETS_DIR.mkdir(parents=True, exist_ok=True)
    OPENROUTER_PRESETS_DIR.mkdir(parents=True, exist_ok=True)
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
