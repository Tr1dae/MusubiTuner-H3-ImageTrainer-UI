"""Machine path settings persistence."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .paths import DEFAULT_MUSUBI_ROOT, SETTINGS_PATH, ensure_data_dirs

DEFAULT_SETTINGS: dict[str, Any] = {
    "musubi_root": str(DEFAULT_MUSUBI_ROOT),
    "musubi_venv": str(DEFAULT_MUSUBI_ROOT / ".venv"),
    "comfyui_dir": "",
    "comfyui_venv": "",  # optional; empty → autodetect under comfyui_dir
    "dit": "",
    "text_encoder": "",
    "vae": "",
    "openrouter_api_key": "",
}

# Keys required for the machine gate (projects unlocked only when these are OK)
MACHINE_REQUIRED_KEYS = (
    "musubi_root",
    "musubi_venv",
    "comfyui_dir",
    "dit",
    "text_encoder",
    "vae",
)


def load_settings() -> dict[str, Any]:
    ensure_data_dirs()
    if not SETTINGS_PATH.exists():
        save_settings(DEFAULT_SETTINGS.copy())
        return DEFAULT_SETTINGS.copy()
    with SETTINGS_PATH.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    merged = DEFAULT_SETTINGS.copy()
    # Keep only known keys; ignore legacy output_dir_root / cache_dir_root
    for key in DEFAULT_SETTINGS:
        if key in data:
            merged[key] = str(data[key] or "").strip()
    return merged


def save_settings(settings: dict[str, Any]) -> dict[str, Any]:
    ensure_data_dirs()
    cleaned = DEFAULT_SETTINGS.copy()
    for key in DEFAULT_SETTINGS:
        if key in settings:
            cleaned[key] = str(settings[key] or "").strip()
    with SETTINGS_PATH.open("w", encoding="utf-8") as fh:
        json.dump(cleaned, fh, indent=2)
        fh.write("\n")
    return cleaned


def detect_comfy_venv(comfyui_dir: str | Path) -> Path | None:
    """Find a usable ComfyUI venv near the install directory."""
    root = Path(comfyui_dir).expanduser()
    if not root.is_dir():
        return None
    candidates = [
        root / ".venv",
        root / "venv",
        root / ".venv-linux",
        root.parent / ".venv-linux",
        root.parent / ".venv",
        root.parent / "venv",
    ]
    seen: set[Path] = set()
    for cand in candidates:
        try:
            resolved = cand.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        if (resolved / "bin" / "python").is_file():
            return resolved
    return None


def resolve_comfy_venv(settings: dict[str, Any] | None = None) -> Path | None:
    """Explicit comfyui_venv if set, else autodetect from comfyui_dir."""
    s = settings or load_settings()
    explicit = str(s.get("comfyui_venv") or "").strip()
    if explicit:
        path = Path(explicit).expanduser()
        return path if (path / "bin" / "python").is_file() or path.is_dir() else path
    comfy_dir = str(s.get("comfyui_dir") or "").strip()
    if not comfy_dir:
        return None
    return detect_comfy_venv(comfy_dir)


def resolve_comfy_python(settings: dict[str, Any] | None = None) -> Path | None:
    venv = resolve_comfy_venv(settings)
    if not venv:
        return None
    py = venv / "bin" / "python"
    return py if py.is_file() else None


def validate_settings(settings: dict[str, Any] | None = None) -> list[dict[str, str]]:
    """Return a list of path validation results for the Setup page."""
    s = settings or load_settings()
    checks: list[tuple[str, str, str]] = [
        ("musubi_root", s.get("musubi_root", ""), "dir"),
        ("musubi_venv", s.get("musubi_venv", ""), "venv"),
        ("comfyui_dir", s.get("comfyui_dir", ""), "comfy_dir"),
        ("comfyui_venv", s.get("comfyui_venv", ""), "comfy_venv_optional"),
        ("dit", s.get("dit", ""), "file_optional"),
        ("text_encoder", s.get("text_encoder", ""), "file_optional"),
        ("vae", s.get("vae", ""), "file_optional"),
    ]
    results: list[dict[str, str]] = []
    for key, value, kind in checks:
        path = Path(value) if value else None
        status = "empty"
        detail = "Not set"
        if kind == "comfy_dir":
            if path and path.is_dir():
                detected = detect_comfy_venv(path)
                if detected:
                    status, detail = "ok", f"ComfyUI found; venv autodetected → {detected}"
                else:
                    status, detail = "warn", "Directory exists but no venv autodetection (set ComfyUI venv below)"
            elif value:
                status, detail = "missing", "Directory not found"
            else:
                status, detail = "empty", "Not set"
        elif kind == "comfy_venv_optional":
            if path and str(path):
                python = path / "bin" / "python"
                if python.is_file():
                    status, detail = "ok", "ComfyUI venv python found"
                elif path.is_dir():
                    status, detail = "warn", "Directory exists but bin/python missing"
                else:
                    status, detail = "missing", "Venv not found"
            else:
                detected = resolve_comfy_venv(s)
                if detected and (detected / "bin" / "python").is_file():
                    status, detail = "ok", f"Autodetected → {detected}"
                elif s.get("comfyui_dir"):
                    status, detail = "warn", "Leave blank to autodetect; none found yet"
                else:
                    status, detail = "empty", "Optional — autodetects from ComfyUI directory"
        elif path and str(path):
            if kind == "dir":
                if path.is_dir():
                    status, detail = "ok", "Directory exists"
                else:
                    status, detail = "missing", "Directory not found"
            elif kind == "venv":
                python = path / "bin" / "python"
                accelerate = path / "bin" / "accelerate"
                if python.is_file() and accelerate.is_file():
                    status, detail = "ok", "Python + accelerate found"
                elif path.is_dir():
                    status, detail = "warn", "Venv exists but missing python/accelerate"
                else:
                    status, detail = "missing", "Venv not found"
            elif kind == "file_optional":
                if path.is_file():
                    status, detail = "ok", "File exists"
                else:
                    status, detail = "missing", "File not found"
        results.append({"key": key, "path": value or "", "status": status, "detail": detail})
    return results


def machine_ready(settings: dict[str, Any] | None = None) -> bool:
    """True when all machine paths required for training are present and valid."""
    checks = {c["key"]: c for c in validate_settings(settings)}
    for key in MACHINE_REQUIRED_KEYS:
        c = checks.get(key)
        if not c or c["status"] != "ok":
            return False
    return True


def machine_ready_detail(settings: dict[str, Any] | None = None) -> list[dict[str, str]]:
    checks = validate_settings(settings)
    return [c for c in checks if c["key"] in MACHINE_REQUIRED_KEYS and c["status"] != "ok"]
