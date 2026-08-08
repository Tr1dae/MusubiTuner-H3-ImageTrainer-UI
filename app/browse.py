"""Local filesystem folder browser for path pickers (localhost WebUI)."""

from __future__ import annotations

from pathlib import Path
from typing import Any


def browse_roots() -> list[dict[str, str]]:
    home = Path.home()
    roots = [
        {"label": "Home", "path": str(home)},
        {"label": "media", "path": "/media"},
        {"label": "mnt", "path": "/mnt"},
        {"label": "Root /", "path": "/"},
    ]
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in roots:
        path = Path(item["path"])
        key = str(path)
        if key in seen:
            continue
        if path.is_dir():
            seen.add(key)
            out.append(item)
    return out


def list_directories(path: str | None = None) -> dict[str, Any]:
    """List subdirectories at path. Falls back to home when empty/invalid."""
    home = Path.home()
    raw = (path or "").strip() or str(home)
    current = Path(raw).expanduser()
    try:
        current = current.resolve()
    except OSError:
        current = home

    if not current.is_dir():
        current = current.parent if current.parent.is_dir() else home

    parent = current.parent if current != current.parent else None
    entries: list[dict[str, Any]] = []
    error: str | None = None
    try:
        children = sorted(current.iterdir(), key=lambda p: p.name.lower())
    except PermissionError:
        children = []
        error = "Permission denied"
    except OSError as exc:
        children = []
        error = str(exc)

    for child in children:
        try:
            if not child.is_dir():
                continue
            # Skip hidden entries only when listing the home directory
            if child.name.startswith(".") and current == home:
                continue
            entries.append(
                {
                    "name": child.name,
                    "path": str(child),
                    "has_project": (child / "project.json").is_file(),
                }
            )
        except OSError:
            continue

    return {
        "path": str(current),
        "parent": str(parent) if parent else None,
        "entries": entries,
        "roots": browse_roots(),
        "error": error,
    }


def mkdir_under(parent: str, name: str) -> dict[str, Any]:
    parent_path = Path(parent).expanduser().resolve()
    if not parent_path.is_dir():
        raise ValueError(f"Parent is not a directory: {parent_path}")
    name = (name or "").strip().strip("/").replace("\\", "")
    if not name or "/" in name or name in {".", ".."}:
        raise ValueError("Enter a single folder name (no slashes).")
    target = parent_path / name
    target.mkdir(parents=False, exist_ok=True)
    listing = list_directories(str(target))
    listing["created"] = True
    return listing
