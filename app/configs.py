"""Dataset TOML, prompt TOML, and training preset helpers."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

import tomli_w

from .datasets import cfg_dir, musubi_root, validate_h3_name
from .paths import BUILTIN_PRESETS_DIR, PRESETS_DIR, ensure_data_dirs
from .settings import load_settings

DEFAULT_TRAIN_CONFIG: dict[str, Any] = {
    "h3_name": "my_lora",
    "datasets": [],  # [{name, num_repeats}, ...] selected from registry
    "resolution": 768,
    "caption_extension": ".txt",
    "batch_size": 1,
    "enable_bucket": True,
    "bucket_no_upscale": True,
    "max_steps": 1000,
    "save_every": 100,
    "sample_every": 50,
    "network_dim": 32,
    "network_alpha": 32,
    "grad_accum": 1,
    "lora_preset": "no_packed_attn",
    "timestep_preset": "image",
    "optimizer": "prodigy",
    "learning_rate": "",
    "blocks_to_swap": 12,
    "sample_blocks_to_swap": "16",
    "cache_dataset": True,
    "cache_latents_batch_size": 8,
    "cache_text_batch_size": 1,
    "image_frame_count": 1,
    "image_audio_mode": "none",
    "sample_latent_frames": 2,
    "sample_audio_mode": "auto",
    "sample_solver": "ab2",
    "sample_frame_select": "dup_last",
    "output_dir": "",
    # Preview prompts
    "preview_width": 768,
    "preview_height": 768,
    "preview_frame_count": 1,
    "preview_sample_steps": 20,
    "preview_prompt": "a photo of subject",
    "preview_seed": 42,
    "preview_prompt_wrapped": False,
}


def default_train_config() -> dict[str, Any]:
    cfg = DEFAULT_TRAIN_CONFIG.copy()
    cfg["datasets"] = []
    return cfg


def dataset_toml_path(name: str) -> Path:
    """Canonical job dataset TOML path (project cfg when active)."""
    from .projects import active_project, project_dataset_toml

    proj = active_project()
    if proj:
        return project_dataset_toml(name, proj)
    return cfg_dir() / f"{name}.toml"


def prompt_toml_path(name: str) -> Path:
    from .projects import active_project, project_prompt_toml

    proj = active_project()
    if proj:
        return project_prompt_toml(name, proj)
    return cfg_dir() / f"p_{name}.toml"


def musubi_dataset_toml_path(name: str) -> Path:
    return cfg_dir() / f"{name}.toml"


def musubi_prompt_toml_path(name: str) -> Path:
    return cfg_dir() / f"p_{name}.toml"


def write_dataset_toml(cfg: dict[str, Any]) -> Path:
    from .registry import resolve_job_datasets

    name = validate_h3_name(str(cfg["h3_name"]))
    path = dataset_toml_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    res = int(cfg.get("resolution") or 768)
    selected = cfg.get("datasets") or []
    rows = resolve_job_datasets(selected)
    for row in rows:
        Path(row["cache_directory"]).mkdir(parents=True, exist_ok=True)
    data = {
        "general": {
            "resolution": [res, res],
            "caption_extension": cfg.get("caption_extension") or ".txt",
            "batch_size": int(cfg.get("batch_size") or 1),
            "enable_bucket": bool(cfg.get("enable_bucket", True)),
            "bucket_no_upscale": bool(cfg.get("bucket_no_upscale", True)),
        },
        "datasets": [
            {
                "image_directory": row["image_directory"],
                "cache_directory": row["cache_directory"],
                "num_repeats": int(row["num_repeats"]),
            }
            for row in rows
        ],
    }
    with path.open("wb") as fh:
        tomli_w.dump(data, fh)
    return path


def _wrapped_still_prompt(inner: str) -> str:
    return (
        "Image task: produce one finished, high-definition still composition. "
        "Internally, keep that completed image visually unchanged across the generated "
        "frame packet: locked camera, fixed composition, no cuts, no camera movement, "
        "no subject motion, no temporal progression, and no audio instructions. "
        "Preserve crisp fine texture, clean edges, coherent anatomy, and intentional "
        f"focus where the description calls for them.\n\nTarget image description: {inner}"
    )


def parse_preview_prompts(text: str) -> list[str]:
    """One sample prompt per non-empty line."""
    return [ln.strip() for ln in str(text or "").splitlines() if ln.strip()]


def write_prompt_toml(cfg: dict[str, Any]) -> Path:
    name = validate_h3_name(str(cfg["h3_name"]))
    path = prompt_toml_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    prompts = parse_preview_prompts(cfg.get("preview_prompt") or "")
    if not prompts:
        prompts = ["a photo of subject"]
    seed = int(cfg.get("preview_seed") or 42)
    wrap = bool(cfg.get("preview_prompt_wrapped", False))
    subsets: list[dict[str, Any]] = []
    for i, trigger in enumerate(prompts):
        subsets.append({"prompt": trigger, "seed": seed + i})
        if wrap:
            subsets.append(
                {
                    "prompt": _wrapped_still_prompt(trigger),
                    "seed": seed + 1000 + i,
                }
            )
            subsets.append(
                {
                    "prompt": trigger,
                    "seed": seed + i,
                    "sample_latent_frames": 1,
                }
            )
    lines = [
        "[prompt]",
        f"width = {int(cfg.get('preview_width') or 1024)}",
        f"height = {int(cfg.get('preview_height') or 1024)}",
        f"frame_count = {int(cfg.get('preview_frame_count') or 1)}",
        f"sample_steps = {int(cfg.get('preview_sample_steps') or 20)}",
        "",
    ]
    for subset in subsets:
        lines.append("[[prompt.subset]]")
        prompt = subset["prompt"]
        if "\n" in prompt:
            escaped = prompt.replace('"""', '\\"""')
            lines.append(f'prompt = """{escaped}"""')
        else:
            lines.append(f'prompt = "{prompt.replace(chr(34), chr(92)+chr(34))}"')
        lines.append(f"seed = {subset['seed']}")
        if "sample_latent_frames" in subset:
            lines.append(f"sample_latent_frames = {subset['sample_latent_frames']}")
        lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def sync_tomls_to_musubi(cfg: dict[str, Any]) -> dict[str, str]:
    """Copy project job TOMLs into musubi .pyro/h3/cfg so train.sh finds them."""
    name = validate_h3_name(str(cfg["h3_name"]))
    # train.sh looks for ${H3_NAME}-5f.toml when IMAGE_FRAME_COUNT=5
    frame_suffix = "-5f" if int(cfg.get("image_frame_count") or 1) == 5 else ""
    musubi_name = f"{name}{frame_suffix}"
    ds_src = dataset_toml_path(name)
    pr_src = prompt_toml_path(name)
    ds_dst = musubi_dataset_toml_path(musubi_name)
    pr_dst = musubi_prompt_toml_path(name)  # prompts stay p_${H3_NAME}.toml
    ds_dst.parent.mkdir(parents=True, exist_ok=True)
    if ds_src.is_file():
        shutil.copy2(ds_src, ds_dst)
        # Also keep unsuffixed copy for browsing / default frame count
        if frame_suffix:
            shutil.copy2(ds_src, musubi_dataset_toml_path(name))
    if pr_src.is_file():
        shutil.copy2(pr_src, pr_dst)
    return {"dataset": str(ds_dst), "prompt": str(pr_dst)}


def write_configs(cfg: dict[str, Any]) -> dict[str, str]:
    ds = write_dataset_toml(cfg)
    pr = write_prompt_toml(cfg)
    synced = sync_tomls_to_musubi(cfg)
    return {"dataset": str(ds), "prompt": str(pr), "musubi_dataset": synced["dataset"], "musubi_prompt": synced["prompt"]}


def _form_getlist(form: Any, key: str) -> list[Any]:
    if hasattr(form, "getlist"):
        return list(form.getlist(key))
    raw = form.get(key) if hasattr(form, "get") else None
    if raw is None:
        return []
    if isinstance(raw, list):
        return raw
    return [raw]


def _form_get(form: Any, key: str, default: Any = None) -> Any:
    vals = _form_getlist(form, key)
    if not vals:
        return default
    return vals[-1]


def parse_selected_datasets(form: Any) -> list[dict[str, Any]]:
    """Parse dataset_name / dataset_repeats multi-fields, or selected checkboxes."""
    names = [str(n).strip() for n in _form_getlist(form, "dataset_name") if str(n).strip()]
    repeats_raw = _form_getlist(form, "dataset_repeats")
    # Checkbox-style: dataset_selected + dataset_repeats_<name>
    selected_flags = [str(n).strip() for n in _form_getlist(form, "dataset_selected") if str(n).strip()]
    if selected_flags:
        names = selected_flags
        out: list[dict[str, Any]] = []
        for name in names:
            rep = _form_get(form, f"dataset_repeats_{name}", "1")
            try:
                repeats = int(rep)
            except (TypeError, ValueError):
                repeats = 1
            out.append({"name": name, "num_repeats": max(1, repeats)})
        return out

    out = []
    for idx, name in enumerate(names):
        rep = repeats_raw[idx] if idx < len(repeats_raw) else 1
        try:
            repeats = int(rep)
        except (TypeError, ValueError):
            repeats = 1
        out.append({"name": name, "num_repeats": max(1, repeats)})
    return out


def datasets_summary(cfg: dict[str, Any]) -> str:
    selected = cfg.get("datasets") or []
    if not selected:
        return "no datasets selected"
    parts = []
    for item in selected:
        parts.append(f"{item.get('name')}×{item.get('num_repeats', 1)}")
    return ", ".join(parts)


def form_to_config(form: Any, base: dict[str, Any] | None = None) -> dict[str, Any]:
    """Convert multipart / form fields into a train config dict.

    When ``base`` is provided (usual case), only keys present in the form are
    overwritten so Config and Samples pages can update the same draft safely.
    """
    cfg = (base or default_train_config()).copy()
    if "datasets" in cfg and not isinstance(cfg["datasets"], list):
        cfg["datasets"] = []

    train_bools = {"enable_bucket", "bucket_no_upscale", "cache_dataset"}
    sample_bools = {"preview_prompt_wrapped"}
    bool_keys = train_bools | sample_bools
    int_keys = {
        "resolution",
        "batch_size",
        "max_steps",
        "save_every",
        "sample_every",
        "network_dim",
        "network_alpha",
        "grad_accum",
        "blocks_to_swap",
        "cache_latents_batch_size",
        "cache_text_batch_size",
        "image_frame_count",
        "sample_latent_frames",
        "preview_width",
        "preview_height",
        "preview_frame_count",
        "preview_sample_steps",
        "preview_seed",
    }
    skip_keys = {"datasets", "dataset_name", "dataset_repeats", "dataset_selected"}
    for key in DEFAULT_TRAIN_CONFIG:
        if key in skip_keys or key.startswith("dataset_"):
            continue
        raw = _form_get(form, key)
        if raw is None:
            continue
        if key in bool_keys:
            cfg[key] = str(raw).lower() in {"1", "true", "on", "yes"}
        elif key in int_keys:
            try:
                cfg[key] = int(raw)
            except (TypeError, ValueError):
                pass
        else:
            cfg[key] = "" if raw is None else str(raw)

    form_kind = str(_form_get(form, "_form") or "")
    if form_kind == "train":
        for key in train_bools:
            cfg[key] = bool(_form_getlist(form, key))
        cfg["datasets"] = parse_selected_datasets(form)
    elif form_kind == "samples":
        for key in sample_bools:
            cfg[key] = bool(_form_getlist(form, key))

    if not cfg.get("network_alpha"):
        cfg["network_alpha"] = cfg.get("network_dim") or 32
    return cfg


def build_run_name(cfg: dict[str, Any]) -> str:
    """Mirror .pyro/h3/train.sh RUN_NAME construction."""
    name = str(cfg.get("h3_name") or "run")
    frame_suffix = "-5f" if int(cfg.get("image_frame_count") or 1) == 5 else ""
    audio_mode = str(cfg.get("image_audio_mode") or "none")
    audio_suffix = "-silentaudio" if audio_mode == "silent" else ""
    timestep = str(cfg.get("timestep_preset") or "image")
    timestep_suffix = "-h3shift12" if timestep == "h3_video" else ""
    lora = str(cfg.get("lora_preset") or "no_packed_attn")
    lora_tag = "all" if lora == "full" else lora
    dim = int(cfg.get("network_dim") or 32)
    optimizer = str(cfg.get("optimizer") or "prodigy")
    return (
        f"{name}{frame_suffix}{audio_suffix}{timestep_suffix}"
        f"-{lora_tag}-r{dim}-{timestep}-{audio_mode}-{optimizer}"
    )


def config_to_env(cfg: dict[str, Any], settings: dict[str, Any] | None = None) -> dict[str, str]:
    settings = settings or load_settings()
    from .projects import active_project, project_output_root, project_prompt_toml

    env: dict[str, str] = {
        "MUSUBI_VENV": settings["musubi_venv"],
        "COMFYUI_DIR": settings["comfyui_dir"],
        "COMFY_VENV": "",  # filled below when resolvable
        "DIT": settings["dit"],
        "TEXT_ENCODER": settings["text_encoder"],
        "VAE": settings["vae"],
        "H3_NAME": str(cfg["h3_name"]),
        "CACHE_DATASET": "1" if cfg.get("cache_dataset") else "0",
        "MAX_STEPS": str(cfg.get("max_steps", 1000)),
        "SAVE_EVERY": str(cfg.get("save_every", 100)),
        "SAMPLE_EVERY": str(cfg.get("sample_every", 50)),
        "GRAD_ACCUM": str(cfg.get("grad_accum", 1)),
        "NETWORK_DIM": str(cfg.get("network_dim", 32)),
        "NETWORK_ALPHA": str(cfg.get("network_alpha", cfg.get("network_dim", 32))),
        "LORA_PRESET": str(cfg.get("lora_preset", "no_packed_attn")),
        "OPTIMIZER": str(cfg.get("optimizer", "prodigy")),
        "BLOCKS_TO_SWAP": str(cfg.get("blocks_to_swap", 6)),
        "SAMPLE_BLOCKS_TO_SWAP": str(cfg.get("sample_blocks_to_swap", "0")),
        "CACHE_LATENTS_BATCH_SIZE": str(cfg.get("cache_latents_batch_size", 8)),
        "CACHE_TEXT_BATCH_SIZE": str(cfg.get("cache_text_batch_size", 1)),
        "IMAGE_FRAME_COUNT": str(cfg.get("image_frame_count", 1)),
        "IMAGE_AUDIO_MODE": str(cfg.get("image_audio_mode", "none")),
        "TIMESTEP_PRESET": str(cfg.get("timestep_preset", "image")),
        "SAMPLE_LATENT_FRAMES": str(cfg.get("sample_latent_frames", 2)),
        "SAMPLE_AUDIO_MODE": str(cfg.get("sample_audio_mode", "auto")),
        "SAMPLE_SOLVER": str(cfg.get("sample_solver", "ab2")),
        "SAMPLE_FRAME_SELECT": str(cfg.get("sample_frame_select", "dup_last")),
    }
    lr = str(cfg.get("learning_rate") or "").strip()
    if lr:
        env["LEARNING_RATE"] = lr
    from .settings import resolve_comfy_venv

    comfy_venv = resolve_comfy_venv(settings)
    if comfy_venv:
        env["COMFY_VENV"] = str(comfy_venv)
    output_dir = str(cfg.get("output_dir") or "").strip()
    if not output_dir:
        proj = active_project()
        if proj:
            output_dir = str(project_output_root(proj) / build_run_name(cfg))
        else:
            output_dir = str(Path.home() / "models" / "_out" / "h3" / build_run_name(cfg))
    env["OUTPUT_DIR"] = output_dir
    # Point previews at the project (or synced) prompt file
    name = validate_h3_name(str(cfg["h3_name"]))
    proj = active_project()
    if proj:
        env["SAMPLE_PROMPTS"] = str(project_prompt_toml(name, proj))
    else:
        env["SAMPLE_PROMPTS"] = str(musubi_prompt_toml_path(name))
    return env


def default_h3_name_for_project(proj: dict[str, Any]) -> str:
    """Suggest {project}_vN using the next free version in project cfg/."""
    from .projects import project_cfg_dir

    base = validate_h3_name(str(proj.get("name") or "lora"))
    cfg_path = project_cfg_dir(proj)
    used: set[int] = set()
    if cfg_path.is_dir():
        prefix = f"{base}_v"
        for path in cfg_path.glob(f"{base}_v*.toml"):
            stem = path.stem
            if stem.startswith("p_"):
                continue
            suffix = stem[len(prefix) :]
            if suffix.isdigit():
                used.add(int(suffix))
    version = 1
    while version in used:
        version += 1
    return f"{base}_v{version}"


def load_draft() -> dict[str, Any]:
    from .projects import active_project, project_draft_path

    cfg = default_train_config()
    proj = active_project()
    if not proj:
        return cfg
    path = project_draft_path(proj)
    if not path.is_file():
        cfg["h3_name"] = default_h3_name_for_project(proj)
        save_draft(cfg)
        return cfg
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        cfg["h3_name"] = default_h3_name_for_project(proj)
        return cfg
    for key in cfg:
        if key in data:
            cfg[key] = data[key]
    if "datasets" in data and isinstance(data["datasets"], list):
        cfg["datasets"] = [
            {"name": str(d.get("name")), "num_repeats": int(d.get("num_repeats") or 1)}
            for d in data["datasets"]
            if d.get("name")
        ]
    # Fresh drafts that still have the global default get project+version
    if str(cfg.get("h3_name") or "") in {"", "my_lora"}:
        cfg["h3_name"] = default_h3_name_for_project(proj)
        save_draft(cfg)
    return cfg


def save_draft(cfg: dict[str, Any]) -> Path | None:
    from .projects import active_project, project_draft_path

    proj = active_project()
    if not proj:
        return None
    path = project_draft_path(proj)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {k: cfg.get(k) for k in DEFAULT_TRAIN_CONFIG}
    payload["datasets"] = list(cfg.get("datasets") or [])
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def _safe_preset_name(name: str) -> str:
    name = (name or "").strip()
    if not re.match(r"^[A-Za-z0-9._-]+$", name):
        raise ValueError("Preset name may only contain letters, numbers, dot, underscore, and dash.")
    return name


def list_presets() -> list[dict[str, Any]]:
    ensure_data_dirs()
    _seed_builtin_presets()
    items: list[dict[str, Any]] = []
    for path in sorted(PRESETS_DIR.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            data = {}
        items.append(
            {
                "name": path.stem,
                "path": str(path),
                "builtin": bool(data.get("_builtin")),
                "description": data.get("_description", ""),
            }
        )
    return items


def load_preset(name: str) -> dict[str, Any]:
    ensure_data_dirs()
    _seed_builtin_presets()
    path = PRESETS_DIR / f"{_safe_preset_name(name)}.json"
    if not path.is_file():
        raise FileNotFoundError(f"Preset not found: {name}")
    data = json.loads(path.read_text(encoding="utf-8"))
    cfg = default_train_config()
    for key in cfg:
        if key == "datasets":
            continue
        if key in data:
            cfg[key] = data[key]
    # Preserve current job's dataset selection unless preset includes datasets
    if "datasets" in data and isinstance(data["datasets"], list):
        cfg["datasets"] = [
            {"name": str(d.get("name")), "num_repeats": int(d.get("num_repeats") or 1)}
            for d in data["datasets"]
            if d.get("name")
        ]
    return cfg


def save_preset(name: str, cfg: dict[str, Any], description: str = "") -> Path:
    ensure_data_dirs()
    path = PRESETS_DIR / f"{_safe_preset_name(name)}.json"
    payload = {k: cfg.get(k) for k in DEFAULT_TRAIN_CONFIG}
    payload["datasets"] = list(cfg.get("datasets") or [])
    payload["_description"] = description
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def delete_preset(name: str) -> None:
    path = PRESETS_DIR / f"{_safe_preset_name(name)}.json"
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("_builtin"):
            raise ValueError("Cannot delete built-in presets")
        path.unlink()


def _seed_builtin_presets() -> None:
    ensure_data_dirs()
    if not BUILTIN_PRESETS_DIR.is_dir():
        return
    for src in BUILTIN_PRESETS_DIR.glob("*.json"):
        dest = PRESETS_DIR / src.name
        if not dest.exists():
            shutil.copy2(src, dest)


def train_sh_path(settings: dict[str, Any] | None = None) -> Path:
    settings = settings or load_settings()
    return Path(settings["musubi_root"]) / ".pyro" / "h3" / "train.sh"


def load_existing_job_into_config(name: str, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Best-effort parse of an existing job dataset.toml / prompt.toml into the form config."""
    import tomllib

    from .registry import get_registered, list_registered, register_dataset

    cfg = (cfg or default_train_config()).copy()
    cfg["h3_name"] = validate_h3_name(name)
    ds_path = dataset_toml_path(name)
    if ds_path.is_file():
        data = tomllib.loads(ds_path.read_text(encoding="utf-8"))
        general = data.get("general", {})
        res = general.get("resolution", [768, 768])
        if isinstance(res, list) and res:
            cfg["resolution"] = int(res[0])
        cfg["caption_extension"] = general.get("caption_extension", ".txt")
        cfg["batch_size"] = int(general.get("batch_size", 1))
        cfg["enable_bucket"] = bool(general.get("enable_bucket", True))
        cfg["bucket_no_upscale"] = bool(general.get("bucket_no_upscale", True))
        selected: list[dict[str, Any]] = []
        registered_by_path = {
            str(Path(e["image_directory"]).resolve()): e["name"]
            for e in list_registered()
            if e.get("image_directory")
        }
        for ds in data.get("datasets") or []:
            image_dir = str(ds.get("image_directory") or "").strip()
            if not image_dir:
                continue
            repeats = int(ds.get("num_repeats") or 1)
            resolved = str(Path(image_dir).resolve())
            ds_name = registered_by_path.get(resolved)
            if not ds_name:
                # Auto-register so Config can keep linking
                folder = Path(image_dir).name or name
                try:
                    candidate = validate_h3_name(folder)
                except ValueError:
                    candidate = name
                base = candidate
                n = 2
                while get_registered(candidate):
                    candidate = f"{base}_{n}"
                    n += 1
                register_dataset(
                    candidate,
                    image_dir,
                    str(ds.get("cache_directory") or ""),
                    create_dirs=False,
                )
                ds_name = candidate
                registered_by_path[resolved] = ds_name
            selected.append({"name": ds_name, "num_repeats": repeats})
        cfg["datasets"] = selected
    pr_path = prompt_toml_path(name)
    if pr_path.is_file():
        try:
            pdata = tomllib.loads(pr_path.read_text(encoding="utf-8"))
            prompt = pdata.get("prompt", {})
            cfg["preview_width"] = int(prompt.get("width", 1024))
            cfg["preview_height"] = int(prompt.get("height", 1024))
            cfg["preview_frame_count"] = int(prompt.get("frame_count", 1))
            cfg["preview_sample_steps"] = int(prompt.get("sample_steps", 20))
            subsets = prompt.get("subset", []) or []
            if subsets:
                # Rebuild textarea as one line per base prompt (skip wrapped
                # variants and single-latent A/B extras so round-trip stays clean).
                lines: list[str] = []
                seen: set[str] = set()
                for sub in subsets:
                    if "sample_latent_frames" in sub:
                        continue
                    text = str(sub.get("prompt") or "").strip()
                    if not text or text.startswith("Image task: produce one finished"):
                        continue
                    if text in seen:
                        continue
                    seen.add(text)
                    lines.append(text)
                if lines:
                    cfg["preview_prompt"] = "\n".join(lines)
                    cfg["preview_seed"] = int(subsets[0].get("seed", 42))
                    # Do not re-enable wrap from old TOML extras — that locked users
                    # into 3 images per line. Wrap stays whatever draft/UI says.
                    cfg.setdefault("preview_prompt_wrapped", False)
        except Exception:
            pass
    return cfg


# Back-compat alias
load_existing_dataset_into_config = load_existing_job_into_config
