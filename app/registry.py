"""Named dataset folder registry (independent of job TOML)."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path
from typing import Any

from .datasets import cfg_dir, gallery_stats, list_images, validate_h3_name
from .paths import DATA_DIR, ensure_data_dirs

DATASETS_PATH = DATA_DIR / "datasets.json"


def _default_cache_for(name: str) -> str:
    """Registry placeholder only — training uses the active project's cache/."""
    return str(Path.home() / "models" / "_out" / "h3" / "cache" / name)


def _load_raw() -> dict[str, Any]:
    ensure_data_dirs()
    if not DATASETS_PATH.exists():
        return {}
    try:
        data = json.loads(DATASETS_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _save_raw(data: dict[str, Any]) -> None:
    ensure_data_dirs()
    DATASETS_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def list_registered(*, with_stats: bool = False) -> list[dict[str, Any]]:
    migrate_from_toml_if_empty()
    data = _load_raw()
    items: list[dict[str, Any]] = []
    for name in sorted(data.keys()):
        entry = dict(data[name])
        entry["name"] = name
        if with_stats:
            image_dir = entry.get("image_directory") or ""
            cap_ext = entry.get("caption_extension") or ".txt"
            images = list_images(image_dir, cap_ext) if image_dir else []
            entry["stats"] = gallery_stats(images)
            entry["exists"] = Path(image_dir).is_dir() if image_dir else False
        items.append(entry)
    return items


def get_registered(name: str) -> dict[str, Any] | None:
    migrate_from_toml_if_empty()
    name = validate_h3_name(name)
    data = _load_raw()
    entry = data.get(name)
    if not entry:
        return None
    out = dict(entry)
    out["name"] = name
    return out


def register_dataset(
    name: str,
    image_directory: str,
    cache_directory: str = "",
    caption_extension: str = ".txt",
    notes: str = "",
    *,
    create_dirs: bool = True,
) -> dict[str, Any]:
    name = validate_h3_name(name)
    image_directory = (image_directory or "").strip()
    if not image_directory:
        raise ValueError("Image directory is required")
    cache_directory = (cache_directory or "").strip() or _default_cache_for(name)
    if create_dirs:
        Path(image_directory).mkdir(parents=True, exist_ok=True)
        Path(cache_directory).mkdir(parents=True, exist_ok=True)
    entry = {
        "name": name,
        "image_directory": image_directory,
        "cache_directory": cache_directory,
        "caption_extension": caption_extension or ".txt",
        "notes": notes or "",
    }
    data = _load_raw()
    data[name] = entry
    _save_raw(data)
    return entry


def update_dataset(name: str, **fields: Any) -> dict[str, Any]:
    name = validate_h3_name(name)
    data = _load_raw()
    if name not in data:
        raise KeyError(f"Dataset not registered: {name}")
    entry = dict(data[name])
    for key in ("image_directory", "cache_directory", "caption_extension", "notes"):
        if key in fields and fields[key] is not None:
            entry[key] = str(fields[key]).strip()
    entry["name"] = name
    if not entry.get("cache_directory"):
        entry["cache_directory"] = _default_cache_for(name)
    data[name] = entry
    _save_raw(data)
    return entry


def delete_registered(name: str) -> None:
    name = validate_h3_name(name)
    data = _load_raw()
    if name in data:
        del data[name]
        _save_raw(data)


def resolve_job_datasets(selected: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Expand [{name, num_repeats}] into musubi [[datasets]] rows.

    Cache directories are always project-scoped when an active project exists.
    """
    if not selected:
        raise ValueError("Select at least one registered dataset for this job.")
    try:
        from .projects import active_project, project_cache_dir

        proj = active_project()
    except Exception:
        proj = None

    rows: list[dict[str, Any]] = []
    for item in selected:
        name = validate_h3_name(str(item.get("name") or ""))
        entry = get_registered(name)
        if not entry:
            raise ValueError(f"Dataset not registered: {name}")
        image_dir = Path(entry["image_directory"])
        if not image_dir.is_dir():
            raise ValueError(f"Image directory missing for {name}: {image_dir}")
        repeats = int(item.get("num_repeats") or 1)
        if repeats < 1:
            repeats = 1
        if proj:
            cache_directory = str(project_cache_dir(name, proj))
        else:
            cache_directory = str(entry.get("cache_directory") or _default_cache_for(name))
        rows.append(
            {
                "name": name,
                "image_directory": str(entry["image_directory"]),
                "cache_directory": cache_directory,
                "num_repeats": repeats,
                "caption_extension": entry.get("caption_extension") or ".txt",
            }
        )
    return rows


def migrate_from_toml_if_empty() -> None:
    """Seed registry once from existing job TOMLs and ~/datasets folders."""
    ensure_data_dirs()
    if DATASETS_PATH.exists():
        return
    seeded: dict[str, Any] = {}

    # From musubi cfg TOMLs
    directory = cfg_dir()
    if directory.is_dir():
        for path in sorted(directory.glob("*.toml")):
            stem = path.stem
            if stem.startswith("p_") or stem.endswith("-5f"):
                continue
            try:
                data = tomllib.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            datasets = data.get("datasets") or []
            if not datasets:
                continue
            # Multi-dataset job TOML: register each unique folder under stem or folder name
            for idx, ds in enumerate(datasets):
                image_dir = str(ds.get("image_directory") or "").strip()
                if not image_dir:
                    continue
                cache_dir = str(ds.get("cache_directory") or "").strip()
                if len(datasets) == 1:
                    name = stem
                else:
                    folder_name = Path(image_dir).name or f"{stem}_{idx}"
                    try:
                        name = validate_h3_name(folder_name)
                    except ValueError:
                        name = f"{stem}_{idx}"
                if name in seeded:
                    continue
                seeded[name] = {
                    "name": name,
                    "image_directory": image_dir,
                    "cache_directory": cache_dir or _default_cache_for(name),
                    "caption_extension": (data.get("general") or {}).get(
                        "caption_extension", ".txt"
                    ),
                    "notes": f"Imported from {path.name}",
                }

    # From ~/datasets/*
    home_datasets = Path.home() / "datasets"
    if home_datasets.is_dir():
        for child in sorted(home_datasets.iterdir()):
            if not child.is_dir():
                continue
            try:
                name = validate_h3_name(child.name)
            except ValueError:
                continue
            if name in seeded:
                continue
            seeded[name] = {
                "name": name,
                "image_directory": str(child),
                "cache_directory": _default_cache_for(name),
                "caption_extension": ".txt",
                "notes": "Imported from ~/datasets",
            }

    _save_raw(seeded)
