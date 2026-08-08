"""Baseline preview generation (sample prompts → images, no training)."""

from __future__ import annotations

import asyncio
import json
import os
import re
import signal
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator

from .configs import config_to_env, write_prompt_toml
from .paths import RUNS_DIR, ensure_data_dirs
from .settings import load_settings
from .trainer import list_sample_images, trainer

SAMPLE_SAVED_RE = re.compile(r"WEBUI_SAMPLE_SAVED=(?P<path>\S+)")
PROGRESS_RE = re.compile(
    r"WEBUI_PROGRESS\s+phase=(?P<phase>\S+)\s+step=(?P<step>\d+)\s+total=(?P<total>\d+)\s+"
    r"pct=(?P<pct>\d+)(?:\s+detail=(?P<detail>\S+))?"
    r"(?:\s+denoise_step=(?P<denoise_step>\d+))?(?:\s+denoise_steps=(?P<denoise_steps>\d+))?"
)
MISSING_MODULE_RE = re.compile(r"ModuleNotFoundError:\s*No module named ['\"](?P<mod>[^'\"]+)['\"]")


PHASE_LABELS = {
    "te_cache": "Caching text embeddings…",
    "setup": "Loading models…",
    "denoise": "Denoising…",
    "decode": "Decoding image…",
    "done": "Complete",
}


def latest_baseline_output(proj: dict[str, Any] | None = None) -> str | None:
    from .projects import active_project, project_output_root

    proj = proj or active_project()
    if not proj:
        return None
    root = project_output_root(proj)
    if not root.is_dir():
        return None
    dirs = sorted(
        [p for p in root.iterdir() if p.is_dir() and p.name.startswith("baseline-")],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    return str(dirs[0]) if dirs else None


def comfy_python_path(settings: dict[str, Any] | None = None) -> Path:
    from .settings import resolve_comfy_python

    py = resolve_comfy_python(settings)
    if py:
        return py
    # Fallback path shown in error messages when nothing resolves.
    settings = settings or load_settings()
    return Path(str(settings.get("comfyui_dir") or "")) / ".venv" / "bin" / "python"


def missing_module_fix(module: str, comfy_py: Path) -> str:
    # Top-level package name for pip (e.g. yaml → still suggest the failed import name).
    pip_name = {"yaml": "pyyaml", "cv2": "opencv-python", "PIL": "pillow"}.get(module, module)
    return (
        f"ComfyUI’s Python is missing “{module}” (needed when caching sample prompts). "
        f"Install it with: {comfy_py} -m pip install {pip_name}"
    )


async def preflight_comfy_te_cache(settings: dict[str, Any] | None = None) -> None:
    """Fail fast if Comfy’s venv can’t import musubi deps used by TE sample-prompt caching."""
    settings = settings or load_settings()
    comfy_py = comfy_python_path(settings)
    if not comfy_py.is_file():
        raise ValueError(
            f"ComfyUI venv Python not found at {comfy_py}. "
            "Set COMFYUI_DIR on Setup, or create ComfyUI/.venv."
        )
    musubi_root = Path(settings.get("musubi_root") or Path.home() / "musubi-tuner")
    musubi_src = musubi_root / "src"
    env = os.environ.copy()
    env["PYTHONPATH"] = f"{musubi_src}{os.pathsep}{env['PYTHONPATH']}" if env.get("PYTHONPATH") else str(musubi_src)
    proc = await asyncio.create_subprocess_exec(
        str(comfy_py),
        "-c",
        "import voluptuous; import musubi_tuner.dataset.config_utils",
        env=env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    out_b, _ = await proc.communicate()
    if proc.returncode == 0:
        return
    text = out_b.decode("utf-8", errors="replace")
    m = MISSING_MODULE_RE.search(text)
    if m:
        raise ValueError(missing_module_fix(m.group("mod"), comfy_py))
    raise ValueError(
        "ComfyUI Python failed musubi import preflight for sample-prompt caching. "
        f"{text.strip()[:500]}"
    )


def hint_from_log_text(text: str, settings: dict[str, Any] | None = None) -> str | None:
    m = MISSING_MODULE_RE.search(text or "")
    if not m:
        return None
    return missing_module_fix(m.group("mod"), comfy_python_path(settings))


class PreviewManager:
    def __init__(self) -> None:
        self._proc: asyncio.subprocess.Process | None = None
        self._run_id: str | None = None
        self._run_dir: Path | None = None
        self._log_path: Path | None = None
        self._meta_path: Path | None = None
        self._reader_task: asyncio.Task | None = None
        self._status: str = "idle"
        self._started_at: str | None = None
        self._exit_code: int | None = None
        self._last_error: str | None = None
        self._output_dir: str | None = None
        self._samples: list[dict[str, str]] = []
        self._progress: dict[str, Any] = {
            "phase": "idle",
            "step": 0,
            "total": 0,
            "pct": 0,
            "detail": "",
            "label": "",
        }
        self._lock = asyncio.Lock()

    @property
    def is_running(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    def state(self) -> dict[str, Any]:
        return {
            "status": "running" if self.is_running else self._status,
            "run_id": self._run_id,
            "started_at": self._started_at,
            "exit_code": self._exit_code,
            "last_error": self._last_error,
            "log_path": str(self._log_path) if self._log_path else None,
            "output_dir": self._output_dir,
            "sample_count": len(self._samples),
            "progress": dict(self._progress),
        }

    def samples(self) -> list[dict[str, str]]:
        return list(self._samples)

    def _baseline_paths(self, cfg: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Path]]:
        from .projects import (
            project_cache_dir,
            project_cfg_dir,
            project_output_root,
            project_prompt_toml,
            require_active_project,
        )

        proj = require_active_project()
        name = str(cfg["h3_name"])
        cache_dir = project_cache_dir("_baseline", proj)
        cfg_dir = project_cfg_dir(proj)
        dataset_toml = cfg_dir / "_baseline_dataset.toml"
        # Minimal stub — only cache_directory is read for sample-prompt TE cache.
        dataset_toml.write_text(
            "\n".join(
                [
                    "[general]",
                    "resolution = [1024, 1024]",
                    'caption_extension = ".txt"',
                    "batch_size = 1",
                    "enable_bucket = true",
                    "",
                    "[[datasets]]",
                    f'image_directory = "{cache_dir}"',
                    f'cache_directory = "{cache_dir}"',
                    "",
                ]
            ),
            encoding="utf-8",
        )
        run_stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        output_dir = project_output_root(proj) / f"baseline-{run_stamp}"
        output_dir.mkdir(parents=True, exist_ok=True)
        (output_dir / "sample").mkdir(parents=True, exist_ok=True)
        prompt_toml = project_prompt_toml(name, proj)
        return proj, {
            "dataset_toml": dataset_toml,
            "prompt_toml": prompt_toml,
            "output_dir": output_dir,
            "cache_dir": cache_dir,
        }

    async def start(self, cfg: dict[str, Any]) -> dict[str, Any]:
        async with self._lock:
            if self.is_running:
                raise RuntimeError("A baseline preview run is already in progress.")
            if trainer.is_running:
                raise RuntimeError("Training is running — stop it before generating baseline previews.")
            ensure_data_dirs()
            settings = load_settings()
            musubi_root = Path(settings.get("musubi_root") or Path.home() / "musubi-tuner")
            script = musubi_root / ".pyro" / "h3" / "generate_baseline.sh"
            if not script.is_file():
                raise FileNotFoundError(f"generate_baseline.sh not found: {script}")
            for key, label in (
                ("musubi_venv", "MUSUBI_VENV"),
                ("comfyui_dir", "COMFYUI_DIR"),
                ("dit", "DiT"),
                ("text_encoder", "Text encoder"),
                ("vae", "VAE"),
            ):
                if not settings.get(key):
                    raise ValueError(f"{label} is not configured. Fill paths on the Setup page.")

            await preflight_comfy_te_cache(settings)

            # Baseline = one image per prompt line unless the experimental wrap box is on.
            # (Older drafts/TOMLs used to re-check wrap and triple every run.)
            write_prompt_toml(cfg)
            proj, paths = self._baseline_paths(cfg)

            run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + f"-baseline-{cfg['h3_name']}"
            run_dir = RUNS_DIR / run_id
            run_dir.mkdir(parents=True, exist_ok=True)
            log_path = run_dir / "preview.log"
            meta_path = run_dir / "meta.json"

            env = os.environ.copy()
            train_env = config_to_env(cfg, settings)
            env.update(train_env)
            env["OUTPUT_DIR"] = str(paths["output_dir"])
            env["DATASET_TOML"] = str(paths["dataset_toml"])
            env["SAMPLE_PROMPTS"] = str(paths["prompt_toml"])
            env["OUTPUT_NAME"] = "baseline"
            # Prefer classic block swap so the full DiT fits; reuse Config value.
            env["BLOCKS_TO_SWAP"] = str(cfg.get("blocks_to_swap", 6))

            meta = {
                "run_id": run_id,
                "kind": "baseline_preview",
                "h3_name": cfg["h3_name"],
                "started_at": datetime.now(timezone.utc).isoformat(),
                "config": cfg,
                "env": {
                    k: env[k]
                    for k in (
                        "OUTPUT_DIR",
                        "DATASET_TOML",
                        "SAMPLE_PROMPTS",
                        "BLOCKS_TO_SWAP",
                        "SAMPLE_LATENT_FRAMES",
                        "SAMPLE_SOLVER",
                    )
                    if k in env
                },
                "script": str(script),
                "output_dir": str(paths["output_dir"]),
                "project_id": proj.get("name"),
                "project_path": proj.get("path"),
            }
            meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

            self._run_id = run_id
            self._run_dir = run_dir
            self._log_path = log_path
            self._meta_path = meta_path
            self._status = "running"
            self._started_at = meta["started_at"]
            self._exit_code = None
            self._last_error = None
            self._output_dir = str(paths["output_dir"])
            self._samples = []
            self._progress = {
                "phase": "starting",
                "step": 0,
                "total": 0,
                "pct": 0,
                "detail": "starting",
                "label": "Starting…",
            }

            log_fh = log_path.open("w", encoding="utf-8")
            log_fh.write(f"# Starting H3 baseline preview {run_id}\n")
            log_fh.write(f"# Command: bash {script}\n")
            log_fh.flush()

            self._proc = await asyncio.create_subprocess_exec(
                "bash",
                str(script),
                cwd=str(musubi_root),
                env=env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                start_new_session=True,
            )
            self._reader_task = asyncio.create_task(self._pump_output(log_fh))
            return self.state()

    async def stop(self) -> dict[str, Any]:
        async with self._lock:
            if not self.is_running or self._proc is None:
                self._status = "idle" if self._status == "running" else self._status
                return self.state()
            try:
                os.killpg(self._proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(self._proc.wait(), timeout=15)
            except asyncio.TimeoutError:
                try:
                    os.killpg(self._proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                await self._proc.wait()
            self._status = "stopped"
            self._exit_code = self._proc.returncode
            self._last_error = "Stopped by user"
            return self.state()

    async def _pump_output(self, log_fh: Any) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        log_buf: list[str] = []
        try:
            while True:
                line_b = await self._proc.stdout.readline()
                if not line_b:
                    break
                line = line_b.decode("utf-8", errors="replace")
                log_fh.write(line)
                log_fh.flush()
                log_buf.append(line)
                m = SAMPLE_SAVED_RE.search(line)
                if m:
                    path = m.group("path")
                    self._samples.append({"name": Path(path).name, "path": path})
                pm = PROGRESS_RE.search(line)
                if pm:
                    phase = pm.group("phase")
                    step = int(pm.group("step"))
                    total = int(pm.group("total"))
                    pct = int(pm.group("pct"))
                    detail = pm.group("detail") or ""
                    denoise_step = int(pm.group("denoise_step") or 0)
                    denoise_steps = int(pm.group("denoise_steps") or 0)
                    label = PHASE_LABELS.get(phase, phase)
                    if phase == "denoise" and total:
                        if denoise_steps:
                            label = f"Prompt {step}/{total} · denoise {denoise_step}/{denoise_steps}"
                        else:
                            label = f"Denoising prompt {step}/{total}…"
                    elif phase == "decode" and total:
                        label = f"Prompt {step}/{total} · decoding"
                    self._progress = {
                        "phase": phase,
                        "step": step,
                        "total": total,
                        "pct": max(0, min(100, pct)),
                        "detail": detail,
                        "label": label,
                        "denoise_step": denoise_step,
                        "denoise_steps": denoise_steps,
                    }
            await self._proc.wait()
            self._exit_code = self._proc.returncode
            if self._status == "running":
                self._status = "completed" if self._exit_code == 0 else "failed"
                if self._exit_code != 0:
                    hint = hint_from_log_text("".join(log_buf))
                    self._last_error = hint or f"Baseline preview exited with code {self._exit_code}"
                else:
                    self._progress = {
                        "phase": "done",
                        "step": self._progress.get("total", 0),
                        "total": self._progress.get("total", 0),
                        "pct": 100,
                        "detail": "complete",
                        "label": "Complete",
                    }
            # Final disk scan in case markers were missed
            for item in list_sample_images(self._output_dir, limit=200):
                if not any(s["path"] == item["path"] for s in self._samples):
                    self._samples.append(item)
        except Exception as exc:  # noqa: BLE001
            self._status = "failed"
            self._last_error = str(exc)
            log_fh.write(f"\n# WebUI reader error: {exc}\n")
        finally:
            log_fh.close()
            if self._meta_path and self._meta_path.is_file():
                try:
                    meta = json.loads(self._meta_path.read_text(encoding="utf-8"))
                    meta["finished_at"] = datetime.now(timezone.utc).isoformat()
                    meta["exit_code"] = self._exit_code
                    meta["status"] = self._status
                    meta["output_dir"] = self._output_dir
                    meta["samples"] = self._samples
                    meta["last_error"] = self._last_error
                    meta["progress"] = self._progress
                    self._meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
                except Exception:
                    pass

    async def stream_log(self, from_offset: int = 0) -> AsyncIterator[dict[str, Any]]:
        path = self._log_path
        if path is None:
            recent = sorted(RUNS_DIR.glob("*/preview.log"), key=lambda p: p.stat().st_mtime, reverse=True)
            path = recent[0] if recent else None
        if path is None:
            yield {"type": "error", "message": "No preview log yet"}
            return

        offset = from_offset
        last_sample_count = 0
        last_progress_sig = None
        idle_ticks = 0
        while True:
            if path.is_file():
                data = path.read_bytes()
                if len(data) > offset:
                    chunk = data[offset:].decode("utf-8", errors="replace")
                    offset = len(data)
                    yield {"type": "log", "text": chunk, "offset": offset}
                    idle_ticks = 0
                else:
                    idle_ticks += 1
            samples = self.samples()
            if len(samples) > last_sample_count:
                for item in samples[last_sample_count:]:
                    yield {"type": "sample", **item}
                last_sample_count = len(samples)
            state = self.state()
            prog = state.get("progress") or {}
            sig = (prog.get("phase"), prog.get("step"), prog.get("pct"), prog.get("detail"))
            if sig != last_progress_sig:
                yield {"type": "progress", **prog}
                last_progress_sig = sig
            yield {"type": "status", **state}
            if not self.is_running and idle_ticks > 4:
                yield {"type": "done", **state}
                break
            await asyncio.sleep(0.4)


preview = PreviewManager()
