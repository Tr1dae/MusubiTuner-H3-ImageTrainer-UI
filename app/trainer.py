"""Subprocess wrapper for .pyro/h3/train.sh with log and loss tracking."""

from __future__ import annotations

import asyncio
import json
import os
import re
import signal
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator

from .configs import config_to_env, train_sh_path, write_configs
from .paths import RUNS_DIR, ensure_data_dirs
from .settings import load_settings

LOSS_PATTERNS = [
    # musubi tqdm postfix uses avr_loss=…
    re.compile(r"avr[_\s]?loss[:=\s]+(?P<loss>[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)", re.I),
    re.compile(r"ave[_\s]?loss[:=\s]+(?P<loss>[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)", re.I),
    re.compile(r"train[_/]?loss[:=\s]+(?P<loss>[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)", re.I),
    re.compile(r"(?<![\w/])loss[:=\s]+(?P<loss>[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)", re.I),
]
# Prefer tqdm "| 34/1000 [" over "steps: 3%" (percent).
STEP_PATTERNS = [
    re.compile(r"\|\s*(?P<step>\d+)/(?P<total>\d+)\s*\["),
    re.compile(r"\[(?P<step>\d+)/(?P<total>\d+)\]"),
    re.compile(r"step[=:\s]+(?P<step>\d+)", re.I),
]

_LINE_BREAK_RE = re.compile(rb"[\r\n]")


class TrainerManager:
    def __init__(self) -> None:
        self._proc: asyncio.subprocess.Process | None = None
        self._run_id: str | None = None
        self._run_dir: Path | None = None
        self._log_path: Path | None = None
        self._loss_path: Path | None = None
        self._meta_path: Path | None = None
        self._reader_task: asyncio.Task | None = None
        self._losses: list[dict[str, float | int]] = []
        self._status: str = "idle"
        self._started_at: str | None = None
        self._exit_code: int | None = None
        self._last_error: str | None = None
        self._output_dir: str | None = None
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
            "loss_points": len(self._losses),
        }

    def losses(self) -> list[dict[str, float | int]]:
        return list(self._losses)

    async def start(self, cfg: dict[str, Any]) -> dict[str, Any]:
        async with self._lock:
            if self.is_running:
                raise RuntimeError("A training run is already in progress.")
            from .preview import preview as preview_mgr

            if preview_mgr.is_running:
                raise RuntimeError("Baseline preview is running — stop it before starting training.")
            ensure_data_dirs()
            settings = load_settings()
            train_sh = train_sh_path(settings)
            if not train_sh.is_file():
                raise FileNotFoundError(f"train.sh not found: {train_sh}")
            if not settings.get("musubi_venv"):
                raise ValueError("MUSUBI_VENV is not configured. Fill paths on the Setup page.")
            if not settings.get("comfyui_dir"):
                raise ValueError("COMFYUI_DIR is not configured. Fill paths on the Setup page.")
            if not settings.get("dit"):
                raise ValueError("DiT model path is not configured.")
            if not settings.get("text_encoder"):
                raise ValueError("Text encoder path is not configured.")
            if not settings.get("vae"):
                raise ValueError("VAE path is not configured.")

            from .registry import resolve_job_datasets

            try:
                rows = resolve_job_datasets(cfg.get("datasets") or [])
            except ValueError as exc:
                raise ValueError(str(exc)) from exc

            write_configs(cfg)
            for row in rows:
                Path(row["cache_directory"]).mkdir(parents=True, exist_ok=True)

            run_id = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + f"-{cfg['h3_name']}"
            run_dir = RUNS_DIR / run_id
            run_dir.mkdir(parents=True, exist_ok=True)
            log_path = run_dir / "train.log"
            loss_path = run_dir / "loss.json"
            meta_path = run_dir / "meta.json"

            env = os.environ.copy()
            train_env = config_to_env(cfg, settings)
            env.update(train_env)
            # tqdm rewrites with \r; keep python child stdout flowing without block buffering.
            env["PYTHONUNBUFFERED"] = "1"
            env.setdefault("PYTHONIOENCODING", "utf-8")
            output_hint = train_env.get("OUTPUT_DIR") or ""
            Path(output_hint).mkdir(parents=True, exist_ok=True)

            from .projects import active_project

            proj = active_project()
            meta = {
                "run_id": run_id,
                "h3_name": cfg["h3_name"],
                "started_at": datetime.now(timezone.utc).isoformat(),
                "config": cfg,
                "env": train_env,
                "train_sh": str(train_sh),
                "output_dir": output_hint,
                "project_id": proj.get("name") if proj else None,
                "project_path": proj.get("path") if proj else None,
            }
            meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
            (run_dir / "config.json").write_text(
                json.dumps(cfg, indent=2) + "\n", encoding="utf-8"
            )

            self._run_id = run_id
            self._run_dir = run_dir
            self._log_path = log_path
            self._loss_path = loss_path
            self._meta_path = meta_path
            self._losses = []
            self._status = "running"
            self._started_at = meta["started_at"]
            self._exit_code = None
            self._last_error = None
            self._output_dir = output_hint or None

            log_fh = log_path.open("w", encoding="utf-8")
            log_fh.write(f"# Starting H3 training run {run_id}\n")
            log_fh.write(f"# Command: bash {train_sh}\n")
            log_fh.flush()

            self._proc = await asyncio.create_subprocess_exec(
                "bash",
                str(train_sh),
                cwd=str(Path(settings["musubi_root"])),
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
        buf = b""
        try:
            while True:
                chunk = await self._proc.stdout.read(4096)
                if not chunk:
                    break
                buf += chunk
                while True:
                    m = _LINE_BREAK_RE.search(buf)
                    if not m:
                        break
                    line_b, buf = buf[: m.start()], buf[m.end() :]
                    if not line_b.strip():
                        continue
                    line = line_b.decode("utf-8", errors="replace") + "\n"
                    log_fh.write(line)
                    log_fh.flush()
                    self._maybe_parse_loss(line)
                    self._maybe_detect_output_dir(line)
            if buf.strip():
                line = buf.decode("utf-8", errors="replace") + "\n"
                log_fh.write(line)
                log_fh.flush()
                self._maybe_parse_loss(line)
                self._maybe_detect_output_dir(line)
            await self._proc.wait()
            self._exit_code = self._proc.returncode
            if self._status == "running":
                self._status = "completed" if self._exit_code == 0 else "failed"
                if self._exit_code != 0:
                    self._last_error = f"Training exited with code {self._exit_code}"
        except Exception as exc:  # noqa: BLE001
            self._status = "failed"
            self._last_error = str(exc)
            log_fh.write(f"\n# WebUI reader error: {exc}\n")
        finally:
            log_fh.close()
            self._persist_losses()
            if self._meta_path and self._meta_path.is_file():
                try:
                    meta = json.loads(self._meta_path.read_text(encoding="utf-8"))
                    meta["finished_at"] = datetime.now(timezone.utc).isoformat()
                    meta["exit_code"] = self._exit_code
                    meta["status"] = self._status
                    meta["output_dir"] = self._output_dir
                    self._meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
                except Exception:
                    pass

    def _maybe_parse_loss(self, line: str) -> None:
        point = parse_loss_line(line)
        if point is None:
            return
        point["t"] = time.time()
        step = int(point["step"])
        if self._losses and int(self._losses[-1]["step"]) == step:
            self._losses[-1] = point
        else:
            self._losses.append(point)
        # Persist often so a mid-run refresh still sees the graph.
        if len(self._losses) % 2 == 0 or step % 5 == 0:
            self._persist_losses()

    def _maybe_detect_output_dir(self, line: str) -> None:
        """Best-effort path discovery from log lines — never clobber a known run root.

        Accelerate logs ``Saving current state to …/…-stepN-state``, which used to
        overwrite ``output_dir`` and break the Samples gallery (no PNGs in state dirs).
        """
        if self._output_dir:
            return

        m = re.search(r"output[_ ]dir[:\s]+(?P<p>/\S+)", line, re.I)
        if m:
            self._output_dir = normalize_train_output_dir(m.group("p"))
            return

        m = re.search(r"Saving.*?to\s+(?P<p>/\S+)", line, re.I)
        if m:
            self._output_dir = normalize_train_output_dir(m.group("p"))

    def _persist_losses(self) -> None:
        if self._loss_path:
            self._loss_path.write_text(
                json.dumps(self._losses, indent=2) + "\n", encoding="utf-8"
            )

    async def stream_log(self, from_offset: int = 0) -> AsyncIterator[dict[str, Any]]:
        """Yield SSE-friendly dicts with new log text and optional loss updates."""
        path = self._log_path
        if path is None:
            recent = sorted(RUNS_DIR.glob("*/train.log"), key=lambda p: p.stat().st_mtime, reverse=True)
            path = recent[0] if recent else None
        if path is None:
            yield {"type": "error", "message": "No log file yet"}
            return

        # If the in-memory parser missed older CR-batched tqdm output, backfill once.
        if not self._losses and path.is_file():
            try:
                parsed = extract_losses_from_log(path.read_text(encoding="utf-8", errors="replace"))
                if parsed:
                    self._losses = parsed
                    self._persist_losses()
            except OSError:
                pass

        offset = from_offset
        last_loss_count = 0
        last_fp: tuple[Any, ...] | None = None
        idle_ticks = 0
        while True:
            if path.is_file():
                data = path.read_bytes()
                if len(data) > offset:
                    chunk = data[offset:].decode("utf-8", errors="replace")
                    offset = len(data)
                    # Legacy runs may still embed \r tqdm rewrites as one blob.
                    text = chunk.replace("\r\n", "\n").replace("\r", "\n")
                    yield {"type": "log", "text": text, "offset": offset}
                    idle_ticks = 0
                else:
                    idle_ticks += 1
            losses = self.losses()
            fp = (
                len(losses),
                losses[-1]["step"] if losses else None,
                losses[-1]["loss"] if losses else None,
            )
            if fp != last_fp:
                if len(losses) > last_loss_count:
                    yield {"type": "loss", "points": losses[last_loss_count:]}
                elif losses:
                    yield {"type": "loss", "points": [losses[-1]]}
                last_loss_count = len(losses)
                last_fp = fp
            state = self.state()
            yield {"type": "status", **state}
            if not self.is_running and idle_ticks > 4:
                yield {"type": "done", **state}
                break
            await asyncio.sleep(0.5)


trainer = TrainerManager()


def normalize_train_output_dir(path: str | None) -> str | None:
    """Map a run / sample / *-state path to the training run root (has sample/)."""
    if not path:
        return None
    p = Path(str(path).strip().rstrip("/"))
    if not p.parts:
        return None
    # File → parent dir
    if p.suffix:
        p = p.parent
    # …/run/sample → …/run
    if p.name == "sample":
        p = p.parent
    # …/run/<name>-step000300-state → …/run
    if p.name.endswith("-state"):
        p = p.parent
    return str(p)


def parse_loss_line(line: str) -> dict[str, float | int] | None:
    """Extract step/loss from a single train log line, or None."""
    loss_val: float | None = None
    for pattern in LOSS_PATTERNS:
        m = pattern.search(line)
        if m:
            try:
                loss_val = float(m.group("loss"))
                break
            except ValueError:
                continue
    if loss_val is None:
        return None
    step: int | None = None
    for pattern in STEP_PATTERNS:
        m = pattern.search(line)
        if m:
            try:
                step = int(m.group("step"))
                break
            except ValueError:
                continue
    if step is None:
        return None
    return {"step": step, "loss": loss_val}


def extract_losses_from_log(text: str) -> list[dict[str, float | int]]:
    """Parse avr_loss points from a train.log (handles \\r tqdm rewrites)."""
    by_step: dict[int, float] = {}
    for raw in re.split(r"[\r\n]+", text):
        point = parse_loss_line(raw)
        if point is None:
            continue
        by_step[int(point["step"])] = float(point["loss"])
    return [{"step": step, "loss": by_step[step], "t": 0} for step in sorted(by_step)]


def list_runs() -> list[dict[str, Any]]:
    ensure_data_dirs()
    runs: list[dict[str, Any]] = []
    for meta_path in sorted(RUNS_DIR.glob("*/meta.json"), reverse=True):
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            continue
        run_dir = meta_path.parent
        loss_path = run_dir / "loss.json"
        losses = []
        if loss_path.is_file():
            try:
                losses = json.loads(loss_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                losses = []
        runs.append(
            {
                "run_id": meta.get("run_id", run_dir.name),
                "h3_name": meta.get("h3_name"),
                "started_at": meta.get("started_at"),
                "finished_at": meta.get("finished_at"),
                "status": meta.get("status", "unknown"),
                "exit_code": meta.get("exit_code"),
                "loss_points": len(losses),
                "output_dir": meta.get("output_dir"),
            }
        )
    return runs


def load_run_losses(run_id: str) -> list[dict[str, float | int]]:
    run_dir = RUNS_DIR / run_id
    path = run_dir / "loss.json"
    if path.is_file():
        try:
            losses = json.loads(path.read_text(encoding="utf-8"))
            if losses:
                return losses
        except json.JSONDecodeError:
            pass
    log_path = run_dir / "train.log"
    if log_path.is_file():
        try:
            return extract_losses_from_log(log_path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            return []
    return []


def list_sample_images(output_dir: str | None, limit: int = 24) -> list[dict[str, str]]:
    if not output_dir:
        return []
    sample_dir = Path(output_dir) / "sample"
    if not sample_dir.is_dir():
        # Sometimes samples land directly or under nested dirs
        candidates = [Path(output_dir)]
    else:
        candidates = [sample_dir]
    images: list[Path] = []
    for root in candidates:
        if not root.is_dir():
            continue
        for path in root.rglob("*"):
            if path.is_file() and path.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
                images.append(path)
    images.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return [{"name": p.name, "path": str(p)} for p in images[:limit]]


# musubi H3: {run}_e000000_{idx}_{ts}_{seed}_000.png  or  {run}_000050_{idx}_…
_SAMPLE_ROW_RE = re.compile(
    r"_(?P<mark>e?\d{6})_(?P<idx>\d{2})_\d{14}_",
    re.IGNORECASE,
)


def _sample_row_meta(name: str) -> tuple[str, str, int] | None:
    """Return (group_key, label, prompt_idx) from a sample filename, if parseable."""
    m = _SAMPLE_ROW_RE.search(name)
    if not m:
        return None
    mark = m.group("mark")
    idx = int(m.group("idx"))
    if mark.lower().startswith("e"):
        n = int(mark[1:])
        label = f"epoch {n}"
        key = f"e{n:06d}"
    else:
        n = int(mark)
        label = f"step {n}"
        key = f"s{n:06d}"
    return key, label, idx


def group_train_samples(
    output_dir: str | None, limit: int = 120
) -> list[dict[str, Any]]:
    """Group mid-train samples into rows by epoch/step; columns are prompt indices."""
    flat = list_sample_images(output_dir, limit=limit)
    rows: dict[str, dict[str, Any]] = {}
    leftovers: list[dict[str, str]] = []
    for item in flat:
        meta = _sample_row_meta(item["name"])
        if meta is None:
            leftovers.append(item)
            continue
        key, label, idx = meta
        row = rows.get(key)
        if row is None:
            row = {
                "key": key,
                "label": label,
                "sort_n": int(key[1:]),
                "kind": "epoch" if key.startswith("e") else "step",
                "mtime": 0.0,
                "images": [],
            }
            rows[key] = row
        try:
            mtime = Path(item["path"]).stat().st_mtime
        except OSError:
            mtime = 0.0
        row["mtime"] = max(float(row["mtime"]), mtime)
        row["images"].append({"name": item["name"], "path": item["path"], "idx": idx})

    ordered = sorted(
        rows.values(),
        key=lambda r: (r["mtime"], r["sort_n"]),
        reverse=True,
    )
    for row in ordered:
        row["images"].sort(key=lambda im: int(im["idx"]))
    if leftovers:
        ordered.append(
            {
                "key": "other",
                "label": "other",
                "sort_n": -1,
                "kind": "other",
                "mtime": 0.0,
                "images": [
                    {"name": s["name"], "path": s["path"], "idx": i}
                    for i, s in enumerate(leftovers)
                ],
            }
        )
    return ordered
