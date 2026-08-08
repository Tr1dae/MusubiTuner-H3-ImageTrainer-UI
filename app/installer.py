"""Musubi trainer install wizard (clone repo + venv + torch + editable install)."""

from __future__ import annotations

import asyncio
import json
import os
import signal
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, AsyncIterator

from .paths import DEFAULT_MUSUBI_ROOT, RUNS_DIR, ensure_data_dirs
from .settings import load_settings, save_settings

TORCH_INDEX = {
    "cu124": "https://download.pytorch.org/whl/cu124",
    "cu128": "https://download.pytorch.org/whl/cu128",
    "cu130": "https://download.pytorch.org/whl/cu130",
}

MUSUBI_REPO_URL = "https://github.com/pyros-projects/musubi-tuner.git"
MUSUBI_REPO_BRANCH = "h3-image-lora"

# Hugging Face resolve links for the INT8 ConvRot pack used by train.sh.
# Shown on Setup for manual download — never pulled by the install wizard.
H3_MODEL_DOWNLOADS: dict[str, dict[str, str]] = {
    "dit": {
        "label": "DiT",
        "filename": "minimax_h3_fl2va_pruned_int8_convrot.safetensors",
        "size_hint": "~21 GB",
        "url": (
            "https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/"
            "diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors?download=true"
        ),
        "page": (
            "https://huggingface.co/Comfy-Org/MiniMax-H3/blob/main/"
            "diffusion_models/minimax_h3_fl2va_pruned_int8_convrot.safetensors"
        ),
        "comfy_hint": "ComfyUI/models/diffusion_models/ (or models/unet/)",
    },
    "text_encoder": {
        "label": "Text encoder",
        "filename": "qwen3vl_32b_minimax_h3_int8_convrot.safetensors",
        "size_hint": "~27 GB",
        "url": (
            "https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/"
            "text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors?download=true"
        ),
        "page": (
            "https://huggingface.co/Comfy-Org/MiniMax-H3/blob/main/"
            "text_encoders/qwen3vl_32b_minimax_h3_int8_convrot.safetensors"
        ),
        "comfy_hint": "ComfyUI/models/text_encoders/",
    },
    "vae": {
        "label": "VAE",
        "filename": "minimax_h3_video_vae_fp16.safetensors",
        "size_hint": "~5 GB",
        "url": (
            "https://huggingface.co/Comfy-Org/MiniMax-H3/resolve/main/"
            "vae/minimax_h3_video_vae_fp16.safetensors?download=true"
        ),
        "page": (
            "https://huggingface.co/Comfy-Org/MiniMax-H3/blob/main/"
            "vae/minimax_h3_video_vae_fp16.safetensors"
        ),
        "comfy_hint": "ComfyUI/models/vae/",
    },
}
H3_MODEL_PACK_PAGE = "https://huggingface.co/Comfy-Org/MiniMax-H3"

INSTALL_DIR = RUNS_DIR / "install"
STATE_PATH = INSTALL_DIR / "current.json"

ACCELERATE_CONFIG = """compute_environment: LOCAL_MACHINE
debug: false
distributed_type: "NO"
downcast_bf16: "no"
enable_cpu_affinity: false
machine_rank: 0
main_training_function: main
mixed_precision: bf16
num_machines: 1
num_processes: 1
rdzv_backend: static
same_network: true
tpu_env: []
tpu_use_cluster: false
tpu_use_sudo: false
use_cpu: false
"""


def _run_capture(cmd: list[str], cwd: str | None = None) -> tuple[int, str]:
    import subprocess

    try:
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except Exception as exc:  # noqa: BLE001
        return 1, str(exc)


def _host_python() -> str:
    """Prefer a system python3 in 3.10–3.12 for creating the musubi venv."""
    candidates = []
    which = shutil.which("python3")
    if which:
        candidates.append(which)
    candidates.extend(
        [
            "/usr/bin/python3.12",
            "/usr/bin/python3.11",
            "/usr/bin/python3.10",
            "/usr/bin/python3",
            sys.executable,
        ]
    )
    seen: set[str] = set()
    for cand in candidates:
        if not cand or cand in seen:
            continue
        seen.add(cand)
        if not Path(cand).is_file():
            continue
        code, _out = _run_capture(
            [
                cand,
                "-c",
                "import sys; v=sys.version_info; raise SystemExit(0 if (3,10)<=v<(3,13) else 1)",
            ]
        )
        if code == 0:
            return cand
    return sys.executable


def _pid_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _read_state() -> dict[str, Any]:
    ensure_data_dirs()
    INSTALL_DIR.mkdir(parents=True, exist_ok=True)
    if not STATE_PATH.is_file():
        return {}
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def _write_state(data: dict[str, Any]) -> None:
    ensure_data_dirs()
    INSTALL_DIR.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _clear_state() -> None:
    if STATE_PATH.is_file():
        STATE_PATH.unlink()


def find_orphan_install() -> dict[str, Any] | None:
    """Return persisted install state if the process is still alive after a reload."""
    state = _read_state()
    pid = state.get("pid")
    if state.get("status") == "running" and _pid_alive(pid):
        return state
    return None


def diagnose(musubi_root: str | None = None, musubi_venv: str | None = None) -> dict[str, Any]:
    settings = load_settings()
    root = Path(musubi_root or settings.get("musubi_root") or "")
    venv = Path(musubi_venv or settings.get("musubi_venv") or (root / ".venv"))
    host_py = _host_python()

    steps: list[dict[str, Any]] = []

    def add(key: str, label: str, status: str, detail: str) -> None:
        steps.append({"key": key, "label": label, "status": status, "detail": detail})

    # 1. Git
    git_bin = shutil.which("git")
    if git_bin:
        add("git", "Git", "ok", git_bin)
    else:
        add("git", "Git", "missing", "Needed to clone/pull musubi-tuner")

    # 2. Repo (wizard can clone/pull when missing)
    if not root.is_dir():
        add(
            "repo",
            "Musubi repo",
            "missing",
            f"Will clone {MUSUBI_REPO_BRANCH} → {root or DEFAULT_MUSUBI_ROOT}",
        )
    elif not (root / "pyproject.toml").is_file():
        # Non-empty wrong dir vs empty clone target
        try:
            nonempty = any(root.iterdir())
        except OSError:
            nonempty = True
        if nonempty:
            add(
                "repo",
                "Musubi repo",
                "warn",
                f"Path exists but is not musubi-tuner (no pyproject.toml): {root}",
            )
        else:
            add(
                "repo",
                "Musubi repo",
                "missing",
                f"Empty dir — will clone {MUSUBI_REPO_BRANCH} into {root}",
            )
    elif not (root / ".pyro" / "h3" / "train.sh").is_file():
        add("repo", "Musubi repo", "warn", "Repo found but .pyro/h3/train.sh missing (wrong branch?)")
    else:
        add("repo", "Musubi repo", "ok", f"{root} ({MUSUBI_REPO_BRANCH})")

    # 3. Venv
    python = venv / "bin" / "python"
    pip = venv / "bin" / "pip"
    if python.is_file() and pip.is_file():
        add("venv", "Python venv", "ok", str(venv))
    elif venv.exists():
        add("venv", "Python venv", "warn", f"Exists but incomplete: {venv}")
    else:
        add("venv", "Python venv", "missing", f"Will create {venv}")

    # 4. Torch
    torch_ok = False
    if python.is_file():
        code, out = _run_capture(
            [str(python), "-c", "import torch; print(torch.__version__); print(torch.cuda.is_available())"]
        )
        if code == 0:
            lines = out.strip().splitlines()
            ver = lines[0] if lines else "?"
            cuda = lines[1] if len(lines) > 1 else "?"
            torch_ok = True
            add("torch", "PyTorch", "ok", f"{ver} (cuda available={cuda})")
        else:
            add("torch", "PyTorch", "missing", "Not importable in venv")
    else:
        add("torch", "PyTorch", "missing", "Needs venv first")

    # 5. Package + accelerate
    if python.is_file():
        code, out = _run_capture(
            [
                str(python),
                "-c",
                "import importlib.util as u; "
                "print('pkg', bool(u.find_spec('musubi_tuner'))); "
                "print('acc', bool(u.find_spec('accelerate')))",
            ]
        )
        pkg = "pkg True" in out
        acc = "acc True" in out
        accelerate_bin = (venv / "bin" / "accelerate").is_file()
        if pkg and acc and accelerate_bin:
            add("package", "musubi-tuner + accelerate", "ok", "Editable install detected")
        elif pkg or acc:
            add("package", "musubi-tuner + accelerate", "warn", "Partial install — re-run install")
        else:
            add("package", "musubi-tuner + accelerate", "missing", "Need pip install -e .")
    else:
        add("package", "musubi-tuner + accelerate", "missing", "Needs venv first")

    # 6. Accelerate config
    acc_cfg = Path.home() / ".cache" / "huggingface" / "accelerate" / "default_config.yaml"
    if acc_cfg.is_file():
        add("accelerate_config", "Accelerate config", "ok", str(acc_cfg))
    else:
        add("accelerate_config", "Accelerate config", "missing", "Will write bf16 single-GPU defaults")

    needed = [s for s in steps if s["status"] in {"missing", "warn"}]
    ready = all(s["status"] == "ok" for s in steps)
    orphan = find_orphan_install()
    return {
        "ready": ready,
        "steps": steps,
        "needs_action": len(needed) > 0,
        "musubi_root": str(root),
        "musubi_venv": str(venv),
        "torch_ok": torch_ok,
        "system_python": host_py,
        "python_version": sys.version.split()[0],
        "orphan_install": orphan,
        "repo_url": MUSUBI_REPO_URL,
        "repo_branch": MUSUBI_REPO_BRANCH,
    }


class InstallManager:
    def __init__(self) -> None:
        self._proc: asyncio.subprocess.Process | None = None
        self._status: str = "idle"
        self._log_path: Path | None = None
        self._reader_task: asyncio.Task | None = None
        self._last_error: str | None = None
        self._started_at: str | None = None
        self._exit_code: int | None = None
        self._lock = asyncio.Lock()
        self._restore_from_disk()

    def _restore_from_disk(self) -> None:
        orphan = find_orphan_install()
        if not orphan:
            return
        self._status = "running"
        self._started_at = orphan.get("started_at")
        log = orphan.get("log_path")
        self._log_path = Path(log) if log else None
        self._last_error = None
        self._exit_code = None

    @property
    def is_running(self) -> bool:
        if self._proc is not None and self._proc.returncode is None:
            return True
        orphan = find_orphan_install()
        if orphan:
            self._status = "running"
            if orphan.get("log_path"):
                self._log_path = Path(orphan["log_path"])
            return True
        if self._status == "running":
            # Stale in-memory flag with dead process
            self._status = "failed"
            self._last_error = "Install process ended unexpectedly (server reload or kill)."
            _clear_state()
        return False

    def state(self) -> dict[str, Any]:
        orphan = find_orphan_install()
        return {
            "status": "running" if self.is_running else self._status,
            "log_path": str(self._log_path) if self._log_path else None,
            "started_at": self._started_at,
            "exit_code": self._exit_code,
            "last_error": self._last_error,
            "pid": orphan.get("pid") if orphan else (self._proc.pid if self._proc else None),
        }

    async def start(self, cuda_tag: str = "cu124", force: bool = False) -> dict[str, Any]:
        async with self._lock:
            if self.is_running:
                st = self.state()
                raise RuntimeError(
                    f"Install is already running (pid {st.get('pid')}). "
                    "Stop it first or wait — a server reload can hide progress but pip keeps going."
                )
            if trainer_busy():
                raise RuntimeError("Cannot install while training is running.")

            settings = load_settings()
            root = Path(settings.get("musubi_root") or DEFAULT_MUSUBI_ROOT).expanduser()
            venv = Path(settings.get("musubi_venv") or (root / ".venv")).expanduser()
            if cuda_tag not in TORCH_INDEX:
                raise ValueError(f"Unsupported CUDA tag: {cuda_tag}")
            if not shutil.which("git"):
                raise RuntimeError("git is required to clone/pull musubi-tuner. Install git and retry.")

            # Occupied non-repo path would fail mid-script — fail fast here.
            if root.is_dir() and not (root / "pyproject.toml").is_file():
                try:
                    occupied = any(root.iterdir())
                except OSError as exc:
                    raise RuntimeError(f"Cannot read musubi_root {root}: {exc}") from exc
                if occupied:
                    raise RuntimeError(
                        f"Musubi root {root} exists but is not a musubi-tuner checkout "
                        "(no pyproject.toml). Pick an empty folder or existing clone."
                    )

            diag = diagnose(str(root), str(venv))
            if diag["ready"] and not force:
                raise RuntimeError("Musubi already looks installed. Use Force reinstall to run again.")

            ensure_data_dirs()
            INSTALL_DIR.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            log_path = INSTALL_DIR / f"install-{stamp}.log"
            script_path = INSTALL_DIR / f"install-{stamp}.sh"

            script = _build_install_script(
                root=root,
                venv=venv,
                cuda_tag=cuda_tag,
                torch_index=TORCH_INDEX[cuda_tag],
                system_python=_host_python(),
                repo_url=MUSUBI_REPO_URL,
                repo_branch=MUSUBI_REPO_BRANCH,
            )
            script_path.write_text(script, encoding="utf-8")
            script_path.chmod(0o755)

            self._status = "running"
            self._started_at = datetime.now(timezone.utc).isoformat()
            self._exit_code = None
            self._last_error = None
            self._log_path = log_path

            log_fh = log_path.open("w", encoding="utf-8")
            log_fh.write(f"# Musubi install {stamp}\n")
            log_fh.write(f"# root={root} venv={venv} cuda={cuda_tag}\n")
            log_fh.write(
                "# Note: clones musubi-tuner if missing; cu130 pulls large NVIDIA wheels "
                "(cudnn ~366MB + CUDA libs). Progress may look sparse for 10–30+ minutes.\n"
                "# Model weights are NOT downloaded — use Setup page Hugging Face links.\n\n"
            )
            log_fh.flush()

            self._proc = await asyncio.create_subprocess_exec(
                "bash",
                str(script_path),
                cwd=str(INSTALL_DIR),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                start_new_session=True,
                env={
                    **os.environ,
                    "PYTHONUNBUFFERED": "1",
                    "PIP_DISABLE_PIP_VERSION_CHECK": "1",
                    "PIP_DEFAULT_TIMEOUT": "120",
                    "PIP_PROGRESS_BAR": "off",
                },
            )
            _write_state(
                {
                    "status": "running",
                    "pid": self._proc.pid,
                    "pgid": self._proc.pid,
                    "log_path": str(log_path),
                    "script_path": str(script_path),
                    "started_at": self._started_at,
                    "cuda_tag": cuda_tag,
                    "musubi_root": str(root),
                    "musubi_venv": str(venv),
                }
            )
            self._reader_task = asyncio.create_task(
                self._pump(log_fh, root=root, venv=venv)
            )
            return self.state()

    async def stop(self) -> dict[str, Any]:
        async with self._lock:
            orphan = find_orphan_install()
            pid = None
            if self._proc is not None and self._proc.returncode is None:
                pid = self._proc.pid
            elif orphan:
                pid = orphan.get("pid")
            if not pid:
                self._status = "idle"
                _clear_state()
                return self.state()
            try:
                os.killpg(pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            await asyncio.sleep(1.5)
            if _pid_alive(pid):
                try:
                    os.killpg(pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    try:
                        os.kill(pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
            if self._proc is not None:
                try:
                    await asyncio.wait_for(self._proc.wait(), timeout=5)
                except (asyncio.TimeoutError, ProcessLookupError):
                    pass
            self._status = "stopped"
            self._last_error = "Stopped by user"
            self._exit_code = -15
            _write_state(
                {
                    **_read_state(),
                    "status": "stopped",
                    "finished_at": datetime.now(timezone.utc).isoformat(),
                    "last_error": self._last_error,
                }
            )
            return self.state()

    async def _pump(self, log_fh: Any, root: Path, venv: Path) -> None:
        assert self._proc is not None and self._proc.stdout is not None
        try:
            while True:
                line = await self._proc.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").replace("\r", "\n")
                log_fh.write(text)
                log_fh.flush()
            await self._proc.wait()
            self._exit_code = self._proc.returncode
            if self._exit_code == 0:
                self._status = "completed"
                settings = load_settings()
                settings["musubi_root"] = str(root)
                settings["musubi_venv"] = str(venv)
                save_settings(settings)
                _ensure_accelerate_config(log_fh)
                _write_state(
                    {
                        "status": "completed",
                        "log_path": str(self._log_path) if self._log_path else None,
                        "finished_at": datetime.now(timezone.utc).isoformat(),
                        "exit_code": 0,
                        "musubi_venv": str(venv),
                    }
                )
            else:
                self._status = "failed"
                self._last_error = f"Install exited with code {self._exit_code}"
                _write_state(
                    {
                        "status": "failed",
                        "log_path": str(self._log_path) if self._log_path else None,
                        "finished_at": datetime.now(timezone.utc).isoformat(),
                        "exit_code": self._exit_code,
                        "last_error": self._last_error,
                    }
                )
        except Exception as exc:  # noqa: BLE001
            self._status = "failed"
            self._last_error = str(exc)
            log_fh.write(f"\n# Install error: {exc}\n")
            _write_state(
                {
                    "status": "failed",
                    "log_path": str(self._log_path) if self._log_path else None,
                    "last_error": self._last_error,
                }
            )
        finally:
            log_fh.close()

    async def stream_log(self, from_offset: int = 0) -> AsyncIterator[dict[str, Any]]:
        # Keep attaching to the live log even after uvicorn reload.
        orphan = find_orphan_install()
        if orphan and orphan.get("log_path"):
            self._log_path = Path(orphan["log_path"])
            self._status = "running"

        path = self._log_path
        if path is None:
            recent = (
                sorted(
                    INSTALL_DIR.glob("install-*.log"),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )
                if INSTALL_DIR.is_dir()
                else []
            )
            path = recent[0] if recent else None
        if path is None:
            yield {"type": "error", "message": "No install log yet"}
            return

        offset = from_offset
        idle = 0
        while True:
            if path.is_file():
                data = path.read_bytes()
                if len(data) > offset:
                    chunk = data[offset:].decode("utf-8", errors="replace")
                    offset = len(data)
                    yield {"type": "log", "text": chunk, "offset": offset}
                    idle = 0
                else:
                    idle += 1
            # Re-check orphan in case we only have a disk-backed install
            running = self.is_running
            state = self.state()
            yield {"type": "status", **state, "diagnose": diagnose()}
            if not running and idle > 6:
                # If process died outside our pump (reload), finalize
                if state.get("status") == "running" and not find_orphan_install():
                    self._status = "failed"
                    self._last_error = "Install process is gone."
                    state = self.state()
                yield {"type": "done", **state, "diagnose": diagnose()}
                break
            await asyncio.sleep(0.5)


def trainer_busy() -> bool:
    try:
        from .trainer import trainer

        return trainer.is_running
    except Exception:
        return False


def _ensure_accelerate_config(log_fh: Any) -> None:
    cfg = Path.home() / ".cache" / "huggingface" / "accelerate" / "default_config.yaml"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    if not cfg.is_file():
        cfg.write_text(ACCELERATE_CONFIG, encoding="utf-8")
        log_fh.write(f"\n# Wrote accelerate config: {cfg}\n")
    else:
        log_fh.write(f"\n# Accelerate config already present: {cfg}\n")


def _build_install_script(
    *,
    root: Path,
    venv: Path,
    cuda_tag: str,
    torch_index: str,
    system_python: str,
    repo_url: str,
    repo_branch: str,
) -> str:
    def q(p: Path | str) -> str:
        return "'" + str(p).replace("'", "'\\''") + "'"

    return f"""#!/usr/bin/env bash
set -euo pipefail
export PYTHONUNBUFFERED=1
export PIP_DISABLE_PIP_VERSION_CHECK=1
export PIP_DEFAULT_TIMEOUT=120
export PIP_PROGRESS_BAR=off

ROOT={q(root)}
VENV={q(venv)}
PY={q(system_python)}
TORCH_INDEX={q(torch_index)}
CUDA_TAG={q(cuda_tag)}
REPO_URL={q(repo_url)}
REPO_BRANCH={q(repo_branch)}

echo "==> Musubi root: $ROOT"
echo "==> Venv: $VENV"
echo "==> Repo: $REPO_URL ($REPO_BRANCH)"
echo "==> CUDA wheel tag: $CUDA_TAG"
echo "==> System Python: $($PY --version)"
echo "==> Note: PyTorch CUDA wheels can exceed 1–2GB total (cudnn alone ~366MB for cu130)."
echo "==> H3 model weights are NOT downloaded here — use the Setup page download links."
echo "==> Logs flush line-by-line; large downloads can sit without output for several minutes."

$PY - <<'PY'
import sys
v = sys.version_info
print(f"Python {{v.major}}.{{v.minor}}.{{v.micro}}")
if v < (3, 10) or v >= (3, 13):
    raise SystemExit("Musubi requires Python >=3.10,<3.13")
PY

if ! command -v git >/dev/null 2>&1; then
  echo "==> git not found on PATH" >&2
  exit 1
fi

mkdir -p "$(dirname "$ROOT")"
if [[ ! -f "$ROOT/pyproject.toml" ]]; then
  if [[ -d "$ROOT" ]] && [[ -n "$(ls -A "$ROOT" 2>/dev/null || true)" ]]; then
    echo "==> Refusing to clone into non-empty non-repo directory: $ROOT" >&2
    exit 1
  fi
  if [[ -d "$ROOT" ]]; then
    echo "==> Cloning $REPO_BRANCH into empty $ROOT"
    git clone --branch "$REPO_BRANCH" --single-branch "$REPO_URL" "$ROOT"
  else
    echo "==> Cloning $REPO_BRANCH → $ROOT"
    git clone --branch "$REPO_BRANCH" --single-branch "$REPO_URL" "$ROOT"
  fi
else
  echo "==> Trainer repo already present"
  if [[ -d "$ROOT/.git" ]]; then
    echo "==> Fetching / checking out $REPO_BRANCH (ff-only pull when possible)"
    git -C "$ROOT" fetch --prune origin "$REPO_BRANCH" || true
    git -C "$ROOT" checkout "$REPO_BRANCH"
    if git -C "$ROOT" rev-parse --abbrev-ref --symbolic-full-name '@{{u}}' >/dev/null 2>&1; then
      git -C "$ROOT" pull --ff-only || echo "==> Skipping pull (local commits or diverged; continuing with checkout)"
    else
      git -C "$ROOT" pull --ff-only origin "$REPO_BRANCH" || echo "==> Skipping pull (no ff-only update)"
    fi
  else
    echo "==> Warning: $ROOT has pyproject.toml but is not a git checkout — leaving as-is"
  fi
fi

if [[ ! -f "$ROOT/.pyro/h3/train.sh" ]]; then
  echo "==> Missing .pyro/h3/train.sh after clone/checkout — wrong branch or incomplete tree" >&2
  exit 1
fi

cd "$ROOT"
echo "==> HEAD: $(git -C "$ROOT" rev-parse --short HEAD 2>/dev/null || echo unknown)"

if [[ ! -x "$VENV/bin/python" ]]; then
  echo "==> Creating venv"
  $PY -m venv "$VENV"
else
  echo "==> Reusing existing venv"
fi

PIP="$VENV/bin/pip"
PYTHON="$VENV/bin/python"

echo "==> Upgrading pip"
"$PIP" install -U pip setuptools wheel

echo "==> Installing PyTorch ($CUDA_TAG) from $TORCH_INDEX"
# Pipe through sed so carriage-return progress / spinner noise becomes newlines in the WebUI log.
set +e
"$PIP" install --retries 10 torch torchvision --index-url "$TORCH_INDEX" 2>&1 \\
  | stdbuf -oL -eL sed -u 's/\\r/\\n/g'
PIP_RC=${{PIPESTATUS[0]}}
set -e
if [[ "$PIP_RC" -ne 0 ]]; then
  echo "==> PyTorch install failed (exit $PIP_RC)"
  exit "$PIP_RC"
fi

echo "==> Installing musubi-tuner (editable)"
"$PIP" install -e . 2>&1 | stdbuf -oL -eL sed -u 's/\\r/\\n/g'

echo "==> Installing optional logging/tools packages"
"$PIP" install ascii-magic matplotlib tensorboard prompt-toolkit 2>&1 | stdbuf -oL -eL sed -u 's/\\r/\\n/g'

echo "==> Verifying imports"
"$PYTHON" - <<'PY'
import torch
import accelerate
import musubi_tuner
print("torch", torch.__version__, "cuda", torch.cuda.is_available())
print("accelerate", accelerate.__version__)
print("musubi_tuner OK")
PY

echo "==> Done"
"""


installer = InstallManager()
