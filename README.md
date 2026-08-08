# Musubi H3 Image LoRA WebUI

Local FastAPI + HTMX UI for the [musubi-tuner `h3-image-lora`](https://github.com/pyros-projects/musubi-tuner/tree/h3-image-lora) workflow.

## Layout

| Path | Role |
|------|------|
| `~/musubi-tuner` | Trainer clone (`h3-image-lora` branch) — created by the Setup install wizard |
| `~/musubi-webui` | This WebUI |

## 1. Install & run the WebUI

```bash
git clone <this-repo> ~/musubi-webui   # or copy the folder
cd ~/musubi-webui
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
./run.sh
```

Open [http://127.0.0.1:7865](http://127.0.0.1:7865) → **Setup**.

## 2. Install the trainer (in the UI)

On **Setup → Install trainer**:

1. Optionally set **Musubi root** (default `~/musubi-tuner`) and Save.
2. Pick a CUDA torch tag (`cu130` matches current Comfy Linux wheels).
3. Click **Install trainer**.

The wizard will:

- `git clone` / checkout `h3-image-lora` from [pyros-projects/musubi-tuner](https://github.com/pyros-projects/musubi-tuner) if missing (or ff-only pull when already present)
- create `{musubi_root}/.venv`
- install PyTorch, `pip install -e .`, optional tools, and a bf16 Accelerate config

It does **not** download the large H3 weight files.

## 3. ComfyUI + model weights

You still need a ComfyUI install that can load MiniMax H3 INT8 ConvRot models (for TE caching / `comfy_kitchen`).

On Setup, use the **Download** links next to DiT / text encoder / VAE (from [Comfy-Org/MiniMax-H3](https://huggingface.co/Comfy-Org/MiniMax-H3)), place the files under your Comfy `models/` tree, then paste the paths and Save.

## Workflow

1. **Setup** — install trainer, set Comfy + model paths.
2. **Dataset** — create an `H3_NAME`, point at an image folder, edit `.txt` captions in the gallery, optionally upload images.
3. **Config** — tune training knobs (defaults match `no_packed_attn` + `image` timesteps + Prodigy). Save/load presets.
4. **Train** — start/stop, live logs (SSE), loss chart, sample preview gallery.

Close ComfyUI before training; `train.sh` refuses to run while Comfy’s `main.py` is active.

## Notes

- Binds to `127.0.0.1` only (local tool, no auth).
- Run logs and loss series live under `data/runs/`.
- Settings live in `data/settings.json`.
- User presets live in `data/presets/` (builtins are seeded from `app/builtin_presets/`).
