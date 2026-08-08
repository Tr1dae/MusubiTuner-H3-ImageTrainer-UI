"""Dataset scanning, caption editing, and image uploads."""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

from fastapi import UploadFile

from .paths import IMAGE_EXTENSIONS
from .settings import load_settings

H3_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def validate_h3_name(name: str) -> str:
    name = (name or "").strip()
    if not H3_NAME_RE.match(name):
        raise ValueError(
            "Dataset name may only contain letters, numbers, dot, underscore, and dash."
        )
    return name


def musubi_root() -> Path:
    return Path(load_settings()["musubi_root"])


def cfg_dir() -> Path:
    return musubi_root() / ".pyro" / "h3" / "cfg"


def list_dataset_configs() -> list[dict[str, Any]]:
    directory = cfg_dir()
    if not directory.is_dir():
        return []
    datasets: list[dict[str, Any]] = []
    for path in sorted(directory.glob("*.toml")):
        name = path.stem
        if name.startswith("p_"):
            continue
        # Skip frame-count variants like name-5f for the picker; still editable via raw
        if name.endswith("-5f"):
            continue
        datasets.append(
            {
                "name": name,
                "config_path": str(path),
                "prompt_path": str(directory / f"p_{name}.toml"),
                "has_prompt": (directory / f"p_{name}.toml").is_file(),
            }
        )
    return datasets


def image_stem_caption_path(image_path: Path, caption_ext: str = ".txt") -> Path:
    return image_path.with_suffix(caption_ext)


def list_images(image_directory: str, caption_ext: str = ".txt") -> list[dict[str, Any]]:
    root = Path(image_directory)
    if not root.is_dir():
        return []
    items: list[dict[str, Any]] = []
    for path in sorted(root.iterdir()):
        if not path.is_file() or path.suffix.lower() not in IMAGE_EXTENSIONS:
            continue
        cap = image_stem_caption_path(path, caption_ext)
        caption = ""
        caption_status = "missing"
        if cap.is_file():
            caption = cap.read_text(encoding="utf-8")
            caption_status = "empty" if not caption.strip() else "ok"
        items.append(
            {
                "name": path.name,
                "path": str(path),
                "caption_path": str(cap),
                "caption": caption,
                "caption_status": caption_status,
            }
        )
    return items


def save_caption(image_path: str, caption: str, caption_ext: str = ".txt") -> dict[str, Any]:
    path = Path(image_path)
    if not path.is_file() or path.suffix.lower() not in IMAGE_EXTENSIONS:
        raise ValueError("Invalid image path")
    cap = image_stem_caption_path(path, caption_ext)
    cap.write_text(caption, encoding="utf-8")
    status = "empty" if not caption.strip() else "ok"
    return {
        "name": path.name,
        "path": str(path),
        "caption_path": str(cap),
        "caption": caption,
        "caption_status": status,
    }


async def save_uploads(image_directory: str, files: list[UploadFile]) -> list[str]:
    root = Path(image_directory)
    root.mkdir(parents=True, exist_ok=True)
    saved: list[str] = []
    for upload in files:
        if not upload.filename:
            continue
        suffix = Path(upload.filename).suffix.lower()
        if suffix not in IMAGE_EXTENSIONS:
            continue
        # Sanitize filename (flatten folder uploads)
        raw_name = Path(upload.filename).name
        safe_name = re.sub(r"[^\w.\-]+", "_", raw_name)
        dest = root / safe_name
        counter = 1
        while dest.exists():
            dest = root / f"{Path(safe_name).stem}_{counter}{suffix}"
            counter += 1
        with dest.open("wb") as out:
            shutil.copyfileobj(upload.file, out)
        saved.append(str(dest))
    return saved


def gallery_stats(items: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "total": len(items),
        "ok": sum(1 for i in items if i["caption_status"] == "ok"),
        "empty": sum(1 for i in items if i["caption_status"] == "empty"),
        "missing": sum(1 for i in items if i["caption_status"] == "missing"),
    }
