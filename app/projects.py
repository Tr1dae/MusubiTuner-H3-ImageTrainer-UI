"""Project folder registry and active-project helpers."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .paths import DATA_DIR, ensure_data_dirs

PROJECTS_PATH = DATA_DIR / "projects.json"
PROJECT_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")


class ProjectError(ValueError):
    pass


def _empty_store() -> dict[str, Any]:
    return {"active": None, "projects": {}}


def _load_store() -> dict[str, Any]:
    ensure_data_dirs()
    if not PROJECTS_PATH.exists():
        store = _empty_store()
        _save_store(store)
        return store
    try:
        data = json.loads(PROJECTS_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return _empty_store()
    if not isinstance(data, dict):
        return _empty_store()
    projects = data.get("projects") or {}
    if not isinstance(projects, dict):
        projects = {}
    return {"active": data.get("active"), "projects": projects}


def _save_store(store: dict[str, Any]) -> None:
    ensure_data_dirs()
    PROJECTS_PATH.write_text(json.dumps(store, indent=2) + "\n", encoding="utf-8")


def validate_project_name(name: str) -> str:
    name = (name or "").strip()
    if not PROJECT_NAME_RE.match(name):
        raise ProjectError(
            "Project name may only contain letters, numbers, dot, underscore, and dash."
        )
    return name


def project_layout(root: Path) -> dict[str, Path]:
    root = Path(root)
    return {
        "root": root,
        "meta": root / "project.json",
        "cfg": root / "cfg",
        "cache": root / "cache",
        "output": root / "output",
        "runs": root / "runs",
        "draft": root / "cfg" / "draft.json",
    }


def ensure_project_dirs(root: Path | str) -> dict[str, Path]:
    layout = project_layout(Path(root))
    for key in ("root", "cfg", "cache", "output", "runs"):
        layout[key].mkdir(parents=True, exist_ok=True)
    return layout


def _write_project_meta(name: str, root: Path) -> dict[str, Any]:
    layout = ensure_project_dirs(root)
    now = datetime.now(timezone.utc).isoformat()
    meta: dict[str, Any] = {
        "name": name,
        "path": str(root.resolve()),
        "created_at": now,
        "updated_at": now,
    }
    if layout["meta"].is_file():
        try:
            existing = json.loads(layout["meta"].read_text(encoding="utf-8"))
            if isinstance(existing, dict) and existing.get("created_at"):
                meta["created_at"] = existing["created_at"]
        except json.JSONDecodeError:
            pass
    layout["meta"].write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    return meta


def list_projects() -> list[dict[str, Any]]:
    store = _load_store()
    active = store.get("active")
    items: list[dict[str, Any]] = []
    for name, entry in sorted((store.get("projects") or {}).items()):
        if not isinstance(entry, dict):
            continue
        path = entry.get("path") or ""
        root = Path(path) if path else None
        exists = bool(root and root.is_dir())
        items.append(
            {
                "name": name,
                "path": path,
                "last_opened": entry.get("last_opened"),
                "created_at": entry.get("created_at"),
                "exists": exists,
                "active": name == active,
            }
        )
    items.sort(key=lambda x: x.get("last_opened") or x.get("created_at") or "", reverse=True)
    return items


def get_project(name: str) -> dict[str, Any] | None:
    name = validate_project_name(name)
    store = _load_store()
    entry = (store.get("projects") or {}).get(name)
    if not entry:
        return None
    out = dict(entry)
    out["name"] = name
    out["active"] = store.get("active") == name
    return out


def active_project() -> dict[str, Any] | None:
    store = _load_store()
    name = store.get("active")
    if not name:
        return None
    entry = (store.get("projects") or {}).get(name)
    if not entry:
        return None
    path = Path(entry.get("path") or "")
    if not path.is_dir():
        return None
    out = dict(entry)
    out["name"] = name
    out["path"] = str(path.resolve())
    out["active"] = True
    out["layout"] = {k: str(v) for k, v in project_layout(path).items()}
    return out


def require_active_project() -> dict[str, Any]:
    proj = active_project()
    if not proj:
        raise ProjectError("No active project. Open or create one on the Projects page.")
    return proj


def create_project(name: str, path: str) -> dict[str, Any]:
    name = validate_project_name(name)
    root = Path(path).expanduser()
    if not root.is_absolute():
        raise ProjectError("Project path must be absolute.")
    store = _load_store()
    if name in (store.get("projects") or {}):
        raise ProjectError(f"Project already exists in the list: {name}")
    # Allow creating under an existing empty/new folder
    root.mkdir(parents=True, exist_ok=True)
    # If folder already has project.json with different name, still adopt path under this name
    meta = _write_project_meta(name, root)
    now = datetime.now(timezone.utc).isoformat()
    store.setdefault("projects", {})[name] = {
        "path": str(root.resolve()),
        "created_at": meta.get("created_at") or now,
        "last_opened": now,
    }
    store["active"] = name
    _save_store(store)
    return get_project(name) or {"name": name, "path": str(root.resolve())}


def open_project(name: str) -> dict[str, Any]:
    name = validate_project_name(name)
    store = _load_store()
    entry = (store.get("projects") or {}).get(name)
    if not entry:
        raise ProjectError(f"Unknown project: {name}")
    root = Path(entry.get("path") or "")
    if not root.is_dir():
        raise ProjectError(f"Project folder missing: {root}")
    _write_project_meta(name, root)
    now = datetime.now(timezone.utc).isoformat()
    entry = dict(entry)
    entry["last_opened"] = now
    store["projects"][name] = entry
    store["active"] = name
    _save_store(store)
    return require_active_project()


def open_project_at_path(name: str, path: str) -> dict[str, Any]:
    """Register (or reuse) a folder as a project and make it active."""
    name = validate_project_name(name)
    root = Path(path).expanduser()
    if not root.is_absolute():
        raise ProjectError("Project path must be absolute.")
    if root.is_file():
        raise ProjectError("Project path must be a directory.")
    ensure_project_dirs(root)
    meta_path = root / "project.json"
    if meta_path.is_file():
        try:
            existing = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(existing, dict) and existing.get("name"):
                try:
                    name = validate_project_name(str(existing["name"]))
                except ProjectError:
                    pass
        except json.JSONDecodeError:
            pass
    meta = _write_project_meta(name, root)
    store = _load_store()
    now = datetime.now(timezone.utc).isoformat()
    store.setdefault("projects", {})[name] = {
        "path": str(root.resolve()),
        "created_at": meta.get("created_at") or now,
        "last_opened": now,
    }
    store["active"] = name
    _save_store(store)
    return require_active_project()


def close_project() -> None:
    store = _load_store()
    store["active"] = None
    _save_store(store)


def remove_project(name: str, *, delete_files: bool = False) -> None:
    name = validate_project_name(name)
    store = _load_store()
    entry = (store.get("projects") or {}).pop(name, None)
    if store.get("active") == name:
        store["active"] = None
    _save_store(store)
    if delete_files and entry and entry.get("path"):
        # Never recursively delete by default from UI — only unregister.
        pass


def project_cfg_dir(proj: dict[str, Any] | None = None) -> Path:
    proj = proj or require_active_project()
    layout = ensure_project_dirs(proj["path"])
    return layout["cfg"]


def project_cache_dir(dataset_name: str, proj: dict[str, Any] | None = None) -> Path:
    proj = proj or require_active_project()
    layout = ensure_project_dirs(proj["path"])
    path = layout["cache"] / dataset_name
    path.mkdir(parents=True, exist_ok=True)
    return path


def project_output_root(proj: dict[str, Any] | None = None) -> Path:
    proj = proj or require_active_project()
    layout = ensure_project_dirs(proj["path"])
    return layout["output"]


def project_dataset_toml(name: str, proj: dict[str, Any] | None = None) -> Path:
    return project_cfg_dir(proj) / f"{name}.toml"


def project_prompt_toml(name: str, proj: dict[str, Any] | None = None) -> Path:
    return project_cfg_dir(proj) / f"p_{name}.toml"


def project_draft_path(proj: dict[str, Any] | None = None) -> Path:
    proj = proj or require_active_project()
    return ensure_project_dirs(proj["path"])["draft"]
