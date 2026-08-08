"""FastAPI entrypoint for the Musubi H3 Image LoRA WebUI."""

from __future__ import annotations

import json
import mimetypes
from pathlib import Path
from typing import Any
from urllib.parse import quote

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .browse import list_directories, mkdir_under
from .configs import (
    datasets_summary,
    default_train_config,
    delete_preset,
    form_to_config,
    list_presets,
    load_draft,
    load_preset,
    save_draft,
    save_preset,
    write_configs,
)
from .datasets import (
    gallery_stats,
    list_images,
    save_caption,
    save_uploads,
    validate_h3_name,
)
from .openrouter_caption import caption_one_dry_run, random_dataset_image, stream_caption_job
from .openrouter_presets import (
    delete_openrouter_preset,
    list_openrouter_presets,
    load_openrouter_preset,
    save_openrouter_preset,
)
from .installer import H3_MODEL_DOWNLOADS, H3_MODEL_PACK_PAGE, diagnose, installer
from .paths import RUNS_DIR, WEBUI_ROOT, ensure_data_dirs
from .projects import (
    ProjectError,
    active_project,
    close_project,
    create_project,
    list_projects,
    open_project,
    open_project_at_path,
    project_output_root,
    remove_project,
)
from .registry import (
    delete_registered,
    get_registered,
    list_registered,
    register_dataset,
)
from .settings import load_settings, machine_ready, machine_ready_detail, save_settings, validate_settings
from .trainer import (
    group_train_samples,
    list_runs,
    list_sample_images,
    load_run_losses,
    normalize_train_output_dir,
    trainer,
)
from .preview import latest_baseline_output, preview

ensure_data_dirs()

app = FastAPI(title="Musubi H3 WebUI", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=str(WEBUI_ROOT / "static")), name="static")
templates = Jinja2Templates(directory=str(WEBUI_ROOT / "templates"))

# In-memory draft cache; canonical copy lives at <project>/cfg/draft.json
_draft: dict[str, Any] | None = None
_draft_project: str | None = None


def _get_draft() -> dict[str, Any]:
    global _draft, _draft_project
    proj = active_project()
    proj_key = proj["name"] if proj else None
    if _draft is None or _draft_project != proj_key:
        _draft = load_draft() if proj else default_train_config()
        _draft_project = proj_key
    return _draft


def _set_draft(cfg: dict[str, Any]) -> dict[str, Any]:
    global _draft, _draft_project
    proj = active_project()
    _draft = cfg
    _draft_project = proj["name"] if proj else None
    if proj:
        save_draft(cfg)
    return _draft


def _flash(request: Request) -> str | None:
    return request.query_params.get("msg")


def _gate_redirect() -> RedirectResponse | None:
    """Return redirect if machine or project gates fail; else None."""
    if not machine_ready():
        return RedirectResponse("/setup", status_code=303)
    if not active_project():
        return RedirectResponse("/projects", status_code=303)
    return None


def _ctx(request: Request, **extra: Any) -> dict[str, Any]:
    proj = active_project()
    return {
        "nav": extra.pop("nav", ""),
        "msg": extra.pop("msg", _flash(request)),
        "err": extra.pop("err", request.query_params.get("err")),
        "trainer_state": trainer.state(),
        "active_project": proj,
        "machine_ready": machine_ready(),
        **extra,
    }


def render(request: Request, name: str, **extra: Any) -> HTMLResponse:
    return templates.TemplateResponse(request, name, _ctx(request, **extra))


@app.get("/", response_class=HTMLResponse)
async def home(request: Request) -> RedirectResponse:
    if not machine_ready():
        return RedirectResponse("/setup", status_code=303)
    if not active_project():
        return RedirectResponse("/projects", status_code=303)
    return RedirectResponse("/config", status_code=303)


# --- Setup ---


@app.get("/setup", response_class=HTMLResponse)
async def setup_page(request: Request) -> HTMLResponse:
    settings = load_settings()
    checks = validate_settings(settings)
    install_diag = diagnose()
    ready = machine_ready(settings)
    return render(
        request,
        "setup.html",
        nav="setup",
        settings=settings,
        checks=checks,
        install_diag=install_diag,
        install_state=installer.state(),
        machine_is_ready=ready,
        machine_blockers=machine_ready_detail(settings),
        model_downloads=H3_MODEL_DOWNLOADS,
        model_pack_page=H3_MODEL_PACK_PAGE,
    )


@app.post("/setup")
async def setup_save(request: Request) -> RedirectResponse:
    form = await request.form()
    settings = save_settings({k: form.get(k, "") for k in load_settings()})
    if machine_ready(settings):
        msg = "Machine ready — continue to projects."
    else:
        msg = "Settings saved (some required paths still missing)."
    return RedirectResponse(f"/setup?msg={quote(msg)}", status_code=303)


@app.post("/setup/install")
async def setup_install(
    cuda_tag: str = Form("cu124"),
    force: str = Form(""),
) -> RedirectResponse:
    try:
        await installer.start(cuda_tag=cuda_tag, force=bool(force))
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(f"/setup?err={quote(str(exc))}#install-wizard", status_code=303)
    return RedirectResponse(
        f"/setup?msg={quote('Install started — watch the log below. Large CUDA wheels can take 10–30+ minutes.')}#install-wizard",
        status_code=303,
    )


@app.post("/setup/install/stop")
async def setup_install_stop() -> RedirectResponse:
    await installer.stop()
    return RedirectResponse(
        "/setup?msg=Install%20stop%20requested.#install-wizard",
        status_code=303,
    )


@app.get("/setup/install/status")
async def setup_install_status() -> JSONResponse:
    return JSONResponse({"installer": installer.state(), "diagnose": diagnose()})


@app.get("/setup/install/logs")
async def setup_install_logs(offset: int = 0) -> StreamingResponse:
    async def event_gen():
        async for event in installer.stream_log(from_offset=offset):
            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(event_gen(), media_type="text/event-stream")


# --- Projects ---


@app.get("/browse/dirs")
async def browse_dirs(path: str = "") -> JSONResponse:
    if not machine_ready():
        return JSONResponse({"error": "Machine setup incomplete"}, status_code=403)
    return JSONResponse(list_directories(path or None))


@app.post("/browse/mkdir")
async def browse_mkdir(parent: str = Form(...), name: str = Form(...)) -> JSONResponse:
    if not machine_ready():
        return JSONResponse({"error": "Machine setup incomplete"}, status_code=403)
    try:
        return JSONResponse(mkdir_under(parent, name))
    except (ValueError, OSError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)


@app.get("/projects", response_class=HTMLResponse)
async def projects_page(request: Request) -> HTMLResponse:
    if not machine_ready():
        return RedirectResponse(
            f"/setup?err={quote('Finish machine setup before opening projects.')}",
            status_code=303,
        )
    return render(
        request,
        "projects.html",
        nav="projects",
        projects=list_projects(),
        active=active_project(),
    )


@app.post("/projects/create")
async def projects_create(
    name: str = Form(...),
    path: str = Form(...),
) -> RedirectResponse:
    if not machine_ready():
        return RedirectResponse("/setup", status_code=303)
    try:
        create_project(name, path)
    except ProjectError as exc:
        return RedirectResponse(f"/projects?err={quote(str(exc))}", status_code=303)
    return RedirectResponse(
        f"/config?msg={quote('Project created and opened.')}",
        status_code=303,
    )


@app.post("/projects/open")
async def projects_open(name: str = Form(...)) -> RedirectResponse:
    if not machine_ready():
        return RedirectResponse("/setup", status_code=303)
    try:
        open_project(name)
    except ProjectError as exc:
        return RedirectResponse(f"/projects?err={quote(str(exc))}", status_code=303)
    return RedirectResponse(
        f"/config?msg={quote(f'Opened project {name}.')}",
        status_code=303,
    )


@app.post("/projects/open-path")
async def projects_open_path(
    name: str = Form(...),
    path: str = Form(...),
) -> RedirectResponse:
    if not machine_ready():
        return RedirectResponse("/setup", status_code=303)
    try:
        open_project_at_path(name, path)
    except ProjectError as exc:
        return RedirectResponse(f"/projects?err={quote(str(exc))}", status_code=303)
    return RedirectResponse(
        f"/config?msg={quote('Project folder opened.')}",
        status_code=303,
    )


@app.post("/projects/switch")
async def projects_switch() -> RedirectResponse:
    if not machine_ready():
        return RedirectResponse("/setup", status_code=303)
    close_project()
    return RedirectResponse("/projects", status_code=303)


@app.post("/projects/close")
async def projects_close() -> RedirectResponse:
    close_project()
    return RedirectResponse("/projects?msg=Project%20closed.", status_code=303)


@app.post("/projects/remove")
async def projects_remove(name: str = Form(...)) -> RedirectResponse:
    if not machine_ready():
        return RedirectResponse("/setup", status_code=303)
    try:
        remove_project(name)
    except ProjectError as exc:
        return RedirectResponse(f"/projects?err={quote(str(exc))}", status_code=303)
    return RedirectResponse(
        f"/projects?msg={quote(f'Removed {name} from the list (folder kept).')}",
        status_code=303,
    )


# --- Dataset ---


@app.get("/dataset", response_class=HTMLResponse)
async def dataset_page(
    request: Request,
    name: str | None = None,
    filter: str = "all",
) -> HTMLResponse:
    gate = _gate_redirect()
    if gate:
        return gate
    registered = list_registered(with_stats=True)
    selected = name or (registered[0]["name"] if registered else "")
    entry = get_registered(selected) if selected else None
    items: list[dict[str, Any]] = []
    stats = {"total": 0, "ok": 0, "empty": 0, "missing": 0}
    image_dir = ""
    if entry:
        image_dir = entry.get("image_directory") or ""
        if image_dir:
            items = list_images(image_dir, entry.get("caption_extension", ".txt"))
            stats = gallery_stats(items)
            if filter == "missing":
                items = [i for i in items if i["caption_status"] == "missing"]
            elif filter == "empty":
                items = [i for i in items if i["caption_status"] == "empty"]
            elif filter == "ok":
                items = [i for i in items if i["caption_status"] == "ok"]
    return render(
        request,
        "dataset.html",
        nav="dataset",
        registered=registered,
        selected=selected,
        entry=entry,
        items=items,
        stats=stats,
        filter=filter,
        image_dir=image_dir,
        settings=load_settings(),
        openrouter_presets=list_openrouter_presets(),
        has_openrouter_key=bool(load_settings().get("openrouter_api_key")),
    )


@app.post("/dataset/register")
async def dataset_register(
    name: str = Form(...),
    image_directory: str = Form(...),
    cache_directory: str = Form(""),
    notes: str = Form(""),
) -> RedirectResponse:
    gate = _gate_redirect()
    if gate:
        return gate
    try:
        entry = register_dataset(
            name,
            image_directory,
            cache_directory=cache_directory,
            notes=notes,
        )
    except ValueError as exc:
        return RedirectResponse(f"/dataset?err={quote(str(exc))}", status_code=303)
    return RedirectResponse(
        f"/dataset?name={quote(entry['name'])}&msg={quote('Dataset registered.')}",
        status_code=303,
    )


@app.post("/dataset/delete")
async def dataset_delete(name: str = Form(...)) -> RedirectResponse:
    gate = _gate_redirect()
    if gate:
        return gate
    try:
        delete_registered(name)
    except ValueError as exc:
        return RedirectResponse(f"/dataset?err={quote(str(exc))}", status_code=303)
    return RedirectResponse(f"/dataset?msg={quote('Removed from registry.')}", status_code=303)


@app.post("/dataset/caption")
async def dataset_caption(
    request: Request,
    image_path: str = Form(...),
    caption: str = Form(""),
    caption_extension: str = Form(".txt"),
) -> HTMLResponse:
    gate = _gate_redirect()
    if gate:
        return HTMLResponse("Redirect required", status_code=303, headers={"Location": gate.headers["location"]})
    try:
        item = save_caption(image_path, caption, caption_extension)
    except ValueError as exc:
        return HTMLResponse(f'<div class="flash err">{exc}</div>', status_code=400)
    return templates.TemplateResponse(request, "partials/caption_item.html", {"item": item})


@app.post("/dataset/upload")
async def dataset_upload(
    name: str = Form(...),
    image_directory: str = Form(...),
    files: list[UploadFile] = File(...),
) -> RedirectResponse:
    gate = _gate_redirect()
    if gate:
        return gate
    saved = await save_uploads(image_directory, files)
    msg = f"Uploaded {len(saved)} image(s)."
    return RedirectResponse(f"/dataset?name={quote(name)}&msg={quote(msg)}", status_code=303)


@app.get("/dataset/openrouter/presets")
async def openrouter_presets_list() -> JSONResponse:
    gate = _gate_redirect()
    if gate:
        return JSONResponse({"error": "gated"}, status_code=403)
    return JSONResponse(list_openrouter_presets())


@app.get("/dataset/openrouter/presets/{name}")
async def openrouter_presets_get(name: str) -> JSONResponse:
    gate = _gate_redirect()
    if gate:
        return JSONResponse({"error": "gated"}, status_code=403)
    try:
        return JSONResponse(load_openrouter_preset(name))
    except FileNotFoundError as exc:
        return JSONResponse({"error": str(exc)}, status_code=404)


@app.post("/dataset/openrouter/presets")
async def openrouter_presets_save(request: Request) -> JSONResponse:
    gate = _gate_redirect()
    if gate:
        return JSONResponse({"error": "gated"}, status_code=403)
    body = await request.json()
    try:
        path = save_openrouter_preset(
            str(body.get("name") or ""),
            body,
            description=str(body.get("description") or ""),
        )
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return JSONResponse({"ok": True, "path": str(path)})


@app.delete("/dataset/openrouter/presets/{name}")
async def openrouter_presets_delete(name: str) -> JSONResponse:
    gate = _gate_redirect()
    if gate:
        return JSONResponse({"error": "gated"}, status_code=403)
    try:
        delete_openrouter_preset(name)
    except (FileNotFoundError, ValueError) as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return JSONResponse({"ok": True})


@app.get("/dataset/openrouter/random-image")
async def openrouter_random_image(dataset: str) -> JSONResponse:
    gate = _gate_redirect()
    if gate:
        return JSONResponse({"error": "gated"}, status_code=403)
    try:
        item = random_dataset_image(dataset)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    return JSONResponse(
        {
            "name": item["name"],
            "path": item["path"],
            "caption_status": item.get("caption_status"),
            "existing_caption": item.get("caption") or "",
        }
    )


@app.post("/dataset/openrouter/caption-test")
async def openrouter_caption_test(request: Request) -> JSONResponse:
    """Single-image caption preview; does not write sidecar files."""
    gate = _gate_redirect()
    if gate:
        return JSONResponse({"error": "gated"}, status_code=403)
    body = await request.json()
    dataset_name = str(body.get("dataset") or "").strip()
    path = str(body.get("path") or "").strip()
    model = str(body.get("model") or "").strip()
    system_prompt = str(body.get("system_prompt") or "")
    try:
        if not path:
            if not dataset_name:
                raise ValueError("dataset or path is required")
            path = random_dataset_image(dataset_name)["path"]
        # Ensure path belongs to the named dataset when provided
        if dataset_name:
            entry = get_registered(dataset_name)
            if not entry:
                raise ValueError(f"Dataset not registered: {dataset_name}")
            root = Path(entry.get("image_directory") or "").resolve()
            resolved = Path(path).resolve()
            if root not in resolved.parents and resolved != root:
                raise ValueError("Image is not inside the selected dataset folder.")
        result = await caption_one_dry_run(path, model=model, system_prompt=system_prompt)
    except ValueError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except Exception as exc:  # noqa: BLE001
        return JSONResponse({"error": str(exc)}, status_code=500)
    return JSONResponse(result)


@app.post("/dataset/openrouter/caption", response_model=None)
async def openrouter_caption_run(request: Request):
    gate = _gate_redirect()
    if gate:
        return JSONResponse({"error": "gated"}, status_code=403)
    body = await request.json()
    dataset_name = str(body.get("dataset") or body.get("name") or "").strip()
    mode = str(body.get("mode") or "empty").strip().lower()
    model = str(body.get("model") or "").strip()
    system_prompt = str(body.get("system_prompt") or "")
    concurrency = int(body.get("concurrency") or 8)

    async def event_gen():
        async for evt in stream_caption_job(
            dataset_name,
            mode=mode,
            model=model,
            system_prompt=system_prompt,
            concurrency=concurrency,
        ):
            yield f"data: {json.dumps(evt)}\n\n"

    return StreamingResponse(event_gen(), media_type="text/event-stream")


# --- Config / Presets ---


@app.get("/config", response_class=HTMLResponse)
async def config_page(request: Request, preset: str | None = None) -> HTMLResponse:
    gate = _gate_redirect()
    if gate:
        return gate
    draft = _get_draft()
    if preset:
        try:
            prev_datasets = list(draft.get("datasets") or [])
            prev_h3 = str(draft.get("h3_name") or "")
            draft = load_preset(preset)
            if not draft.get("datasets"):
                draft["datasets"] = prev_datasets
            # Keep project job name; presets are training settings, not rename
            if prev_h3 and prev_h3 not in {"", "my_lora"}:
                draft["h3_name"] = prev_h3
            _set_draft(draft)
        except FileNotFoundError as exc:
            return render(
                request,
                "config.html",
                nav="config",
                draft=draft,
                presets=list_presets(),
                registered=list_registered(with_stats=True),
                selected_names={d["name"] for d in (draft.get("datasets") or [])},
                repeats_by_name={
                    d["name"]: d.get("num_repeats", 1) for d in (draft.get("datasets") or [])
                },
                err=str(exc),
            )
    selected_names = {d["name"] for d in (draft.get("datasets") or [])}
    repeats_by_name = {
        d["name"]: int(d.get("num_repeats") or 1) for d in (draft.get("datasets") or [])
    }
    proj = active_project()
    return render(
        request,
        "config.html",
        nav="config",
        draft=draft,
        presets=list_presets(),
        registered=list_registered(with_stats=True),
        selected_names=selected_names,
        repeats_by_name=repeats_by_name,
        project=proj,
    )


@app.post("/config")
async def config_save(request: Request) -> RedirectResponse:
    gate = _gate_redirect()
    if gate:
        return gate
    form = await request.form()
    cfg = form_to_config(form, base=_get_draft())
    try:
        validate_h3_name(str(cfg["h3_name"]))
        write_configs(cfg)
    except (ValueError, OSError, KeyError) as exc:
        return RedirectResponse(f"/config?err={quote(str(exc))}", status_code=303)
    _set_draft(cfg)
    return RedirectResponse(
        f"/config?msg={quote('Config saved to project cfg/ (synced to musubi).')}",
        status_code=303,
    )


@app.post("/config/preset/save")
async def preset_save(
    request: Request,
    preset_name: str = Form(...),
    description: str = Form(""),
) -> RedirectResponse:
    gate = _gate_redirect()
    if gate:
        return gate
    form = await request.form()
    cfg = form_to_config(form, base=_get_draft())
    try:
        save_preset(preset_name, cfg, description)
        _set_draft(cfg)
    except ValueError as exc:
        return RedirectResponse(f"/config?err={quote(str(exc))}", status_code=303)
    return RedirectResponse(
        f"/config?preset={quote(preset_name)}&msg={quote('Preset saved.')}",
        status_code=303,
    )


@app.post("/config/preset/delete")
async def preset_delete(preset_name: str = Form(...)) -> RedirectResponse:
    gate = _gate_redirect()
    if gate:
        return gate
    try:
        delete_preset(preset_name)
    except ValueError as exc:
        return RedirectResponse(f"/config?err={quote(str(exc))}", status_code=303)
    return RedirectResponse(f"/config?msg={quote('Preset deleted.')}", status_code=303)


# --- Samples / preview ---


@app.get("/samples", response_class=HTMLResponse)
async def samples_page(request: Request) -> HTMLResponse:
    gate = _gate_redirect()
    if gate:
        return gate
    draft = _get_draft()
    proj = active_project()
    state = preview.state()
    output = state.get("output_dir") or latest_baseline_output(proj) or ""
    samples = preview.samples() if preview.samples() else list_sample_images(output or None, limit=48)
    return render(
        request,
        "samples.html",
        nav="samples",
        draft=draft,
        project=proj,
        state=state,
        samples=samples,
    )


@app.post("/samples")
async def samples_save(request: Request) -> RedirectResponse:
    gate = _gate_redirect()
    if gate:
        return gate
    form = await request.form()
    cfg = form_to_config(form, base=_get_draft())
    try:
        validate_h3_name(str(cfg["h3_name"]))
        write_configs(cfg)
    except (ValueError, OSError, KeyError) as exc:
        return RedirectResponse(f"/samples?err={quote(str(exc))}", status_code=303)
    _set_draft(cfg)
    return RedirectResponse(
        f"/samples?msg={quote('Sample settings saved (prompt TOML synced).')}",
        status_code=303,
    )


@app.post("/samples/preview/start")
async def samples_preview_start(request: Request) -> RedirectResponse:
    gate = _gate_redirect()
    if gate:
        return gate
    form = await request.form()
    cfg = form_to_config(form, base=_get_draft()) if form.get("preview_prompt") is not None else _get_draft()
    try:
        validate_h3_name(str(cfg["h3_name"]))
        write_configs(cfg)
        _set_draft(cfg)
        await preview.start(cfg)
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(f"/samples?err={quote(str(exc))}", status_code=303)
    return RedirectResponse(
        f"/samples?msg={quote('Baseline preview started (base model, no LoRA).')}",
        status_code=303,
    )


@app.post("/samples/preview/stop")
async def samples_preview_stop() -> RedirectResponse:
    gate = _gate_redirect()
    if gate:
        return gate
    await preview.stop()
    return RedirectResponse("/samples?msg=Baseline%20preview%20stop%20requested.", status_code=303)


@app.get("/samples/preview/status")
async def samples_preview_status() -> JSONResponse:
    return JSONResponse(preview.state())


@app.get("/samples/gallery")
async def samples_gallery(request: Request) -> HTMLResponse:
    gate = _gate_redirect()
    if gate:
        return HTMLResponse("Redirect required", status_code=303, headers={"Location": gate.headers["location"]})
    state = preview.state()
    output = state.get("output_dir") or latest_baseline_output() or ""
    samples = preview.samples() if preview.samples() else list_sample_images(output or None, limit=48)
    return templates.TemplateResponse(request, "partials/samples.html", {"samples": samples})


@app.get("/samples/preview/logs")
async def samples_preview_logs(offset: int = 0) -> StreamingResponse:
    async def event_gen():
        async for event in preview.stream_log(from_offset=offset):
            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(event_gen(), media_type="text/event-stream")


# --- Train / Monitor ---


def _train_output_dir(state: dict | None = None, draft: dict | None = None) -> str | None:
    state = state or trainer.state()
    draft = draft if draft is not None else _get_draft()
    candidates: list[str] = []

    def _add(raw: object) -> None:
        norm = normalize_train_output_dir(str(raw) if raw else None)
        if norm and norm not in candidates:
            candidates.append(norm)

    _add(state.get("output_dir"))
    _add(draft.get("output_dir"))

    run_id = state.get("run_id")
    if run_id:
        meta_path = RUNS_DIR / str(run_id) / "meta.json"
        if meta_path.is_file():
            try:
                _add(json.loads(meta_path.read_text(encoding="utf-8")).get("output_dir"))
            except (OSError, json.JSONDecodeError):
                pass
    else:
        # After a web UI reload, trainer state is empty but the run continues.
        for meta_path in sorted(
            RUNS_DIR.glob("*/meta.json"), key=lambda p: p.stat().st_mtime, reverse=True
        )[:5]:
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            rid = str(meta.get("run_id") or meta_path.parent.name)
            if "baseline" in rid:
                continue
            _add(meta.get("output_dir"))
            if candidates:
                break

    for cand in candidates:
        p = Path(cand)
        if p.is_dir() and ((p / "sample").is_dir() or any(p.glob("*.safetensors"))):
            return cand
    if candidates:
        return candidates[0]

    proj = active_project()
    if not proj:
        return None
    root = project_output_root(proj)
    if not root.is_dir():
        return None
    dirs = sorted(
        [p for p in root.iterdir() if p.is_dir() and not p.name.startswith("baseline-")],
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    if not dirs:
        dirs = sorted(
            [p for p in root.iterdir() if p.is_dir()],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
    return str(dirs[0]) if dirs else None


@app.get("/train", response_class=HTMLResponse)
async def train_page(request: Request) -> HTMLResponse:
    gate = _gate_redirect()
    if gate:
        return gate
    draft = _get_draft()
    state = trainer.state()
    sample_rows = group_train_samples(_train_output_dir(state, draft))
    losses = trainer.losses() if trainer.losses() else (
        load_run_losses(state["run_id"]) if state.get("run_id") else []
    )
    proj = active_project()
    return render(
        request,
        "train.html",
        nav="train",
        draft=draft,
        state=state,
        runs=list_runs()[:20],
        sample_rows=sample_rows,
        losses_json=json.dumps(losses),
        settings=load_settings(),
        datasets_label=datasets_summary(draft),
        can_train=bool(draft.get("datasets")),
        project=proj,
    )


@app.post("/train/start")
async def train_start(request: Request) -> RedirectResponse:
    gate = _gate_redirect()
    if gate:
        return gate
    form = await request.form()
    if form.get("h3_name"):
        cfg = form_to_config(form, base=_get_draft())
        _set_draft(cfg)
    else:
        cfg = _get_draft()
    try:
        await trainer.start(cfg)
    except Exception as exc:  # noqa: BLE001
        return RedirectResponse(f"/train?err={quote(str(exc))}", status_code=303)
    return RedirectResponse(f"/train?msg={quote('Training started.')}", status_code=303)


@app.post("/train/stop")
async def train_stop() -> RedirectResponse:
    gate = _gate_redirect()
    if gate:
        return gate
    await trainer.stop()
    return RedirectResponse("/train?msg=Training%20stop%20requested.", status_code=303)


@app.get("/train/status")
async def train_status() -> JSONResponse:
    return JSONResponse(trainer.state())


@app.get("/train/losses")
async def train_losses(run_id: str | None = None) -> JSONResponse:
    if run_id:
        return JSONResponse(load_run_losses(run_id))
    if trainer.losses():
        return JSONResponse(trainer.losses())
    state = trainer.state()
    if state.get("run_id"):
        return JSONResponse(load_run_losses(state["run_id"]))
    return JSONResponse([])


@app.get("/train/samples")
async def train_samples(request: Request) -> HTMLResponse:
    gate = _gate_redirect()
    if gate:
        return HTMLResponse("Redirect required", status_code=303, headers={"Location": gate.headers["location"]})
    sample_rows = group_train_samples(_train_output_dir())
    return templates.TemplateResponse(
        request, "partials/train_samples.html", {"sample_rows": sample_rows}
    )

@app.get("/train/logs")
async def train_logs(offset: int = 0) -> StreamingResponse:
    async def event_gen():
        async for event in trainer.stream_log(from_offset=offset):
            yield f"data: {json.dumps(event)}\n\n"

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


def _media_allowed(file_path: Path) -> bool:
    settings = load_settings()
    roots = [
        Path.home(),
        Path("/tmp"),
        Path(settings.get("musubi_root") or ""),
        Path("/media"),
    ]
    proj = active_project()
    if proj and proj.get("path"):
        roots.append(Path(proj["path"]))
    draft = _get_draft()
    for item in draft.get("datasets") or []:
        entry = get_registered(str(item.get("name") or ""))
        if entry and entry.get("image_directory"):
            roots.append(Path(str(entry["image_directory"])))
    for entry in list_registered():
        if entry.get("image_directory"):
            roots.append(Path(str(entry["image_directory"])))
    resolved = file_path.resolve()
    for root in roots:
        if not root or str(root) in {".", ""}:
            continue
        try:
            root_r = root.resolve()
        except OSError:
            continue
        if resolved == root_r or root_r in resolved.parents:
            return True
    return False


@app.get("/media")
async def media(path: str):
    """Serve local image files for gallery/previews (localhost tool)."""
    file_path = Path(path).resolve()
    if not file_path.is_file():
        return JSONResponse({"error": "not found"}, status_code=404)
    if not _media_allowed(file_path):
        return JSONResponse({"error": "forbidden"}, status_code=403)
    mime, _ = mimetypes.guess_type(str(file_path))
    return FileResponse(file_path, media_type=mime or "application/octet-stream")


def create_app() -> FastAPI:
    return app
