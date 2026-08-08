"""OpenRouter vision captioning for dataset gallery images."""

from __future__ import annotations

import asyncio
import base64
import json
import random
from pathlib import Path
from typing import Any, AsyncIterator, Callable

import httpx

from .datasets import image_stem_caption_path, list_images
from .paths import IMAGE_EXTENSIONS
from .registry import get_registered
from .settings import load_settings

OPENROUTER_CHAT_URL = "https://openrouter.ai/api/v1/chat/completions"
_MAX_IMAGE_BYTES = 50 * 1024 * 1024
_RETRY_STATUSES = frozenset({429, 502, 503})
_MAX_ATTEMPTS = 8
_EXT_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".gif": "image/gif",
}
_USER_INSTRUCTION = (
    "Output a single concise training caption for this image only. "
    "No preamble, no quotes, no markdown—plain text only."
)


def _mime_for(path: Path) -> str:
    return _EXT_MIME.get(path.suffix.lower(), "image/png")


async def _call_openrouter(
    client: httpx.AsyncClient,
    api_key: str,
    model: str,
    system_prompt: str,
    image_bytes: bytes,
    mime: str,
) -> str:
    data_url = f"data:{mime};base64,{base64.b64encode(image_bytes).decode('ascii')}"
    messages: list[dict[str, Any]] = []
    sp = (system_prompt or "").strip()
    if sp:
        messages.append({"role": "system", "content": sp})
    messages.append(
        {
            "role": "user",
            "content": [
                {"type": "text", "text": _USER_INSTRUCTION},
                {"type": "image_url", "image_url": {"url": data_url}},
            ],
        }
    )
    payload = {"model": model, "messages": messages}
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/musubi-webui",
        "X-Title": "Musubi H3 WebUI",
    }

    last_text = ""
    for attempt in range(_MAX_ATTEMPTS):
        resp = await client.post(OPENROUTER_CHAT_URL, json=payload, headers=headers)
        last_text = resp.text
        if resp.status_code in _RETRY_STATUSES:
            if attempt >= _MAX_ATTEMPTS - 1:
                raise RuntimeError(
                    f"OpenRouter HTTP {resp.status_code} after {_MAX_ATTEMPTS} attempts: {last_text[:500]}"
                )
            retry_after = resp.headers.get("Retry-After")
            delay: float | None = None
            if retry_after:
                try:
                    delay = float(retry_after)
                except ValueError:
                    delay = None
            if delay is None:
                delay = min(60.0, (2.0**attempt) + random.uniform(0, 0.35))
            else:
                delay = min(120.0, max(0.5, delay))
            await asyncio.sleep(delay)
            continue
        if resp.status_code < 200 or resp.status_code >= 300:
            raise RuntimeError(f"OpenRouter HTTP {resp.status_code}: {last_text[:500]}")
        break
    else:
        raise RuntimeError("OpenRouter request failed.")

    try:
        body = json.loads(last_text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid JSON from OpenRouter: {exc}") from exc

    choices = body.get("choices")
    if not isinstance(choices, list) or not choices:
        raise RuntimeError("OpenRouter response missing choices.")
    msg = choices[0].get("message") if isinstance(choices[0], dict) else None
    if not isinstance(msg, dict):
        raise RuntimeError("OpenRouter response missing message.")
    content = msg.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                t = block.get("text")
                if isinstance(t, str):
                    parts.append(t)
        return "\n".join(parts).strip()
    raise RuntimeError("Could not parse caption from OpenRouter response.")


def select_targets(dataset_name: str, mode: str = "empty") -> list[dict[str, Any]]:
    """Return gallery items to caption for a registered dataset."""
    entry = get_registered(dataset_name)
    if not entry:
        raise ValueError(f"Dataset not registered: {dataset_name}")
    image_dir = entry.get("image_directory") or ""
    if not image_dir or not Path(image_dir).is_dir():
        raise ValueError(f"Image directory missing: {image_dir}")
    caption_ext = entry.get("caption_extension") or ".txt"
    items = list_images(image_dir, caption_ext)
    mode = (mode or "empty").strip().lower()
    if mode == "all":
        return items
    if mode == "empty":
        return [i for i in items if i["caption_status"] in {"empty", "missing"}]
    raise ValueError("mode must be 'all' or 'empty'")


async def caption_images(
    paths: list[str],
    *,
    model: str,
    system_prompt: str,
    api_key: str | None = None,
    concurrency: int = 8,
    caption_ext: str = ".txt",
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> list[dict[str, Any]]:
    settings = load_settings()
    key = (api_key or settings.get("openrouter_api_key") or "").strip()
    if not key:
        raise ValueError("OpenRouter API key is not set. Add it on the Setup page.")
    model = (model or "").strip()
    if not model:
        raise ValueError("Model id is required.")
    concurrency = max(1, min(int(concurrency or 8), 64))

    results: list[dict[str, Any]] = []
    sem = asyncio.Semaphore(concurrency)
    timeout = httpx.Timeout(600.0, connect=30.0)

    async with httpx.AsyncClient(timeout=timeout) as client:

        async def one(path_str: str, idx: int) -> dict[str, Any]:
            path = Path(path_str)
            name = path.name
            async with sem:
                try:
                    if not path.is_file() or path.suffix.lower() not in IMAGE_EXTENSIONS:
                        out = {"name": name, "path": path_str, "ok": False, "error": "invalid image"}
                    else:
                        raw = await asyncio.to_thread(path.read_bytes)
                        if len(raw) > _MAX_IMAGE_BYTES:
                            out = {"name": name, "path": path_str, "ok": False, "error": "file too large"}
                        else:
                            caption = await _call_openrouter(
                                client, key, model, system_prompt, raw, _mime_for(path)
                            )
                            cap_path = image_stem_caption_path(path, caption_ext)
                            await asyncio.to_thread(cap_path.write_text, caption, "utf-8")
                            out = {
                                "name": name,
                                "path": path_str,
                                "ok": True,
                                "caption": caption,
                                "caption_status": "ok" if caption.strip() else "empty",
                            }
                except Exception as exc:  # noqa: BLE001
                    out = {"name": name, "path": path_str, "ok": False, "error": str(exc)}
                if on_progress:
                    on_progress({"type": "result", "index": idx, "total": len(paths), **out})
                return out

        tasks = [asyncio.create_task(one(p, i)) for i, p in enumerate(paths)]
        results = await asyncio.gather(*tasks)
    return list(results)


async def caption_one_dry_run(
    image_path: str,
    *,
    model: str,
    system_prompt: str,
    api_key: str | None = None,
) -> dict[str, Any]:
    """Run a single OpenRouter caption without writing any sidecar file."""
    settings = load_settings()
    key = (api_key or settings.get("openrouter_api_key") or "").strip()
    if not key:
        raise ValueError("OpenRouter API key is not set. Add it on the Setup page.")
    model = (model or "").strip()
    if not model:
        raise ValueError("Model id is required.")
    path = Path(image_path)
    if not path.is_file() or path.suffix.lower() not in IMAGE_EXTENSIONS:
        raise ValueError(f"Invalid image: {image_path}")
    raw = await asyncio.to_thread(path.read_bytes)
    if len(raw) > _MAX_IMAGE_BYTES:
        raise ValueError("File too large (max 50MB)")
    timeout = httpx.Timeout(600.0, connect=30.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        caption = await _call_openrouter(client, key, model, system_prompt, raw, _mime_for(path))
    return {
        "ok": True,
        "name": path.name,
        "path": str(path),
        "caption": caption,
        "saved": False,
    }


def random_dataset_image(dataset_name: str) -> dict[str, Any]:
    entry = get_registered(dataset_name)
    if not entry:
        raise ValueError(f"Dataset not registered: {dataset_name}")
    image_dir = entry.get("image_directory") or ""
    items = list_images(image_dir, entry.get("caption_extension") or ".txt")
    if not items:
        raise ValueError("Dataset has no images.")
    return random.choice(items)


async def stream_caption_job(
    dataset_name: str,
    *,
    mode: str = "empty",
    model: str,
    system_prompt: str,
    concurrency: int = 8,
) -> AsyncIterator[dict[str, Any]]:
    entry = get_registered(dataset_name)
    if not entry:
        yield {"type": "error", "message": f"Dataset not registered: {dataset_name}"}
        return
    caption_ext = entry.get("caption_extension") or ".txt"
    try:
        targets = select_targets(dataset_name, mode)
    except ValueError as exc:
        yield {"type": "error", "message": str(exc)}
        return
    if not targets:
        yield {"type": "done", "ok": 0, "failed": 0, "total": 0, "message": "No images matched."}
        return

    paths = [t["path"] for t in targets]
    yield {"type": "start", "total": len(paths), "mode": mode, "concurrency": concurrency}

    queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()

    def on_progress(evt: dict[str, Any]) -> None:
        queue.put_nowait(evt)

    async def runner() -> None:
        try:
            results = await caption_images(
                paths,
                model=model,
                system_prompt=system_prompt,
                concurrency=concurrency,
                caption_ext=caption_ext,
                on_progress=on_progress,
            )
            ok = sum(1 for r in results if r.get("ok"))
            failed = len(results) - ok
            await queue.put({"type": "done", "ok": ok, "failed": failed, "total": len(results)})
        except Exception as exc:  # noqa: BLE001
            await queue.put({"type": "error", "message": str(exc)})
        finally:
            await queue.put(None)

    task = asyncio.create_task(runner())
    try:
        while True:
            evt = await queue.get()
            if evt is None:
                break
            yield evt
    finally:
        await task
