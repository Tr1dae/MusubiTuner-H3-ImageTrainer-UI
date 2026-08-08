(() => {
  // ----- Import dataset modal (register folder) -----
  const idm = document.getElementById("import-dataset-modal");
  const idmForm = document.getElementById("import-dataset-form");
  if (idm && idmForm) {
    const nameInput = document.getElementById("idm-name");
    const pathHidden = document.getElementById("idm-path");
    const finalEl = document.getElementById("idm-final");
    const browseLabel = document.getElementById("idm-browse-label");
    const pathEl = document.getElementById("idm-current");
    const listEl = document.getElementById("idm-list");
    const rootsEl = document.getElementById("idm-roots");
    const errEl = document.getElementById("idm-error");
    const upBtn = document.getElementById("idm-up");
    const mkdirName = document.getElementById("idm-mkdir-name");
    const mkdirBtn = document.getElementById("idm-mkdir");
    const submitBtn = document.getElementById("idm-submit");

    let currentPath = "";
    let nameTouched = false;

    function mode() {
      const checked = idmForm.querySelector('input[name="mode"]:checked');
      return checked ? checked.value : "existing";
    }

    function escapeHtml(s) {
      return String(s)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
    }

    function joinPath(parent, name) {
      const base = (parent || "").replace(/\/+$/, "");
      const leaf = (name || "").replace(/^\/+|\/+$/g, "");
      if (!base) return leaf ? `/${leaf}` : "";
      if (!leaf) return base;
      return `${base}/${leaf}`;
    }

    function safeNameFromPath(path) {
      const base = (path || "").split("/").filter(Boolean).pop() || "";
      return base.replace(/[^A-Za-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "");
    }

    function setError(msg) {
      if (!errEl) return;
      if (msg) {
        errEl.textContent = msg;
        errEl.hidden = false;
      } else {
        errEl.textContent = "";
        errEl.hidden = true;
      }
    }

    function updatePreview() {
      const name = (nameInput?.value || "").trim();
      const m = mode();
      let finalPath = "";
      if (m === "empty") {
        finalPath = name && currentPath ? joinPath(currentPath, name) : "";
        if (browseLabel) browseLabel.textContent = "Parent folder";
      } else {
        finalPath = currentPath || "";
        if (browseLabel) browseLabel.textContent = "Folder";
      }
      if (pathHidden) pathHidden.value = finalPath;
      if (finalEl) {
        finalEl.textContent = finalPath || "—";
        finalEl.classList.toggle("empty", !finalPath);
      }
      if (submitBtn) {
        const nameOk = /^[A-Za-z0-9._-]+$/.test(name);
        submitBtn.disabled = !(nameOk && finalPath);
      }
    }

    async function load(path) {
      setError("");
      const url = "/browse/dirs" + (path ? `?path=${encodeURIComponent(path)}` : "");
      let data;
      try {
        const res = await fetch(url);
        data = await res.json();
        if (!res.ok) throw new Error(data.error || "Browse failed");
      } catch (err) {
        setError(err.message || String(err));
        return;
      }
      currentPath = data.path || "";
      if (pathEl) pathEl.textContent = currentPath;
      if (upBtn) {
        upBtn.disabled = !data.parent;
        upBtn.dataset.parent = data.parent || "";
      }
      if (rootsEl) {
        rootsEl.innerHTML = "";
        for (const root of data.roots || []) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.className = "btn compact";
          btn.textContent = root.label;
          btn.addEventListener("click", () => load(root.path));
          rootsEl.appendChild(btn);
        }
      }
      if (listEl) {
        listEl.innerHTML = "";
        if (!(data.entries || []).length) {
          listEl.innerHTML = `<p class="muted small">No subfolders here.</p>`;
        } else {
          for (const entry of data.entries) {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = "fb-item";
            btn.innerHTML = `
              <span class="fb-icon" aria-hidden="true"></span>
              <span class="fb-meta"><strong>${escapeHtml(entry.name)}</strong></span>
            `;
            btn.addEventListener("click", () => {
              if (mode() === "existing" && !nameTouched) {
                const safe = safeNameFromPath(entry.path);
                if (safe && nameInput) nameInput.value = safe;
              }
              load(entry.path);
            });
            listEl.appendChild(btn);
          }
        }
      }
      if (mode() === "existing" && !nameTouched && currentPath && nameInput && !nameInput.value.trim()) {
        const safe = safeNameFromPath(currentPath);
        if (safe) nameInput.value = safe;
      }
      if (data.error) setError(data.error);
      updatePreview();
    }

    function openImportDataset() {
      nameTouched = false;
      if (nameInput) nameInput.value = "";
      if (mkdirName) mkdirName.value = "";
      const existing = idmForm.querySelector('input[name="mode"][value="existing"]');
      if (existing) existing.checked = true;
      setError("");
      idm.showModal();
      updatePreview();
      load(null);
      nameInput?.focus();
    }

    document.getElementById("btn-import-dataset")?.addEventListener("click", openImportDataset);
    document.getElementById("idm-close")?.addEventListener("click", () => idm.close());
    document.getElementById("idm-cancel")?.addEventListener("click", () => idm.close());
    idm.addEventListener("click", (ev) => {
      if (ev.target === idm) idm.close();
    });

    nameInput?.addEventListener("input", () => {
      nameTouched = true;
      updatePreview();
    });
    idmForm.querySelectorAll('input[name="mode"]').forEach((el) => {
      el.addEventListener("change", updatePreview);
    });

    upBtn?.addEventListener("click", () => {
      const parent = upBtn.dataset.parent;
      if (parent) load(parent);
    });

    mkdirBtn?.addEventListener("click", async () => {
      const name = (mkdirName?.value || "").trim();
      if (!name || !currentPath) return;
      setError("");
      try {
        const res = await fetch("/browse/mkdir", {
          method: "POST",
          headers: { "Content-Type": "application/x-www-form-urlencoded" },
          body: new URLSearchParams({ parent: currentPath, name }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Could not create folder");
        if (mkdirName) mkdirName.value = "";
        await load(data.path || currentPath);
      } catch (err) {
        setError(err.message || String(err));
      }
    });

    idmForm.addEventListener("submit", (ev) => {
      updatePreview();
      const name = (nameInput?.value || "").trim();
      const path = (pathHidden?.value || "").trim();
      if (!/^[A-Za-z0-9._-]+$/.test(name) || !path) {
        ev.preventDefault();
        setError("Choose a folder and enter a valid dataset name.");
      }
    });
  }

  // ----- Import images modal + drag/drop -----
  const iim = document.getElementById("import-images-modal");
  const iimForm = document.getElementById("import-images-form");
  const dropzone = document.getElementById("gallery-dropzone");
  const overlay = document.getElementById("drop-overlay");
  const folderInput = document.getElementById("iim-folder");
  const filesInput = document.getElementById("iim-files");
  const statusEl = document.getElementById("iim-status");

  const IMAGE_RE = /\.(png|jpe?g|webp|bmp|gif)$/i;

  function openImportImages() {
    if (!iim) return;
    if (statusEl) statusEl.textContent = "";
    if (filesInput) filesInput.value = "";
    if (folderInput) folderInput.value = "";
    iim.showModal();
  }

  document.getElementById("btn-import-images")?.addEventListener("click", openImportImages);
  document.getElementById("iim-close")?.addEventListener("click", () => iim?.close());
  document.getElementById("iim-cancel")?.addEventListener("click", () => iim?.close());
  iim?.addEventListener("click", (ev) => {
    if (ev.target === iim) iim.close();
  });

  // When folder picker used, copy FileList into the files input name via FormData on submit
  folderInput?.addEventListener("change", () => {
    if (!folderInput.files?.length || !statusEl) return;
    const imgs = Array.from(folderInput.files).filter((f) => IMAGE_RE.test(f.name));
    statusEl.textContent = `Folder selected: ${imgs.length} image(s) will upload.`;
  });

  filesInput?.addEventListener("change", () => {
    if (!filesInput.files?.length || !statusEl) return;
    statusEl.textContent = `${filesInput.files.length} file(s) selected.`;
  });

  iimForm?.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const fd = new FormData();
    const name =
      dropzone?.dataset.name || iimForm.querySelector('input[name="name"]')?.value || "";
    const directory =
      dropzone?.dataset.directory ||
      iimForm.querySelector('input[name="image_directory"]')?.value ||
      "";
    fd.append("name", name);
    fd.append("image_directory", directory);
    const seen = new Set();
    const addFile = (f) => {
      if (!IMAGE_RE.test(f.name)) return;
      const base = (f.webkitRelativePath || f.name).split("/").pop() || f.name;
      const key = base.toLowerCase();
      if (seen.has(key)) return;
      seen.add(key);
      fd.append("files", f, base);
    };
    for (const f of filesInput?.files || []) addFile(f);
    for (const f of folderInput?.files || []) addFile(f);
    if (!seen.size) {
      if (statusEl) statusEl.textContent = "Pick at least one image file or folder.";
      return;
    }
    uploadFiles(fd)
      .then(() => {
        iim.close();
        window.location.reload();
      })
      .catch((err) => {
        if (statusEl) statusEl.textContent = err.message || String(err);
      });
  });

  async function uploadFiles(formData) {
    if (statusEl) statusEl.textContent = "Uploading…";
    const res = await fetch("/dataset/upload", { method: "POST", body: formData, redirect: "follow" });
    if (!res.ok && res.status >= 400) {
      throw new Error(`Upload failed (${res.status})`);
    }
  }

  async function uploadFileList(fileList) {
    if (!dropzone) return;
    const files = Array.from(fileList || []).filter((f) => IMAGE_RE.test(f.name));
    if (!files.length) return;
    const fd = new FormData();
    fd.append("name", dropzone.dataset.name || "");
    fd.append("image_directory", dropzone.dataset.directory || "");
    for (const f of files) {
      const base = (f.webkitRelativePath || f.name).split("/").pop() || f.name;
      fd.append("files", f, base);
    }
    await uploadFiles(fd);
    window.location.reload();
  }

  async function collectEntryFiles(entry, out) {
    if (entry.isFile) {
      const file = await new Promise((resolve, reject) => entry.file(resolve, reject));
      if (IMAGE_RE.test(file.name)) out.push(file);
      return;
    }
    if (entry.isDirectory) {
      const reader = entry.createReader();
      const readBatch = () =>
        new Promise((resolve, reject) => reader.readEntries(resolve, reject));
      let batch = await readBatch();
      while (batch.length) {
        for (const child of batch) await collectEntryFiles(child, out);
        batch = await readBatch();
      }
    }
  }

  if (dropzone) {
    let dragDepth = 0;

    const showOverlay = (on) => {
      if (overlay) overlay.hidden = !on;
      dropzone.classList.toggle("dragover", on);
    };

    dropzone.addEventListener("dragenter", (ev) => {
      ev.preventDefault();
      dragDepth += 1;
      showOverlay(true);
    });
    dropzone.addEventListener("dragleave", (ev) => {
      ev.preventDefault();
      dragDepth = Math.max(0, dragDepth - 1);
      if (dragDepth === 0) showOverlay(false);
    });
    dropzone.addEventListener("dragover", (ev) => {
      ev.preventDefault();
      if (ev.dataTransfer) ev.dataTransfer.dropEffect = "copy";
    });
    dropzone.addEventListener("drop", async (ev) => {
      ev.preventDefault();
      dragDepth = 0;
      showOverlay(false);
      const items = ev.dataTransfer?.items;
      const files = [];
      if (items && items.length) {
        const entries = [];
        for (const item of items) {
          const entry = item.webkitGetAsEntry?.();
          if (entry) entries.push(entry);
          else if (item.kind === "file") {
            const f = item.getAsFile();
            if (f) files.push(f);
          }
        }
        for (const entry of entries) await collectEntryFiles(entry, files);
      } else if (ev.dataTransfer?.files?.length) {
        files.push(...Array.from(ev.dataTransfer.files));
      }
      try {
        await uploadFileList(files);
      } catch (err) {
        alert(err.message || String(err));
      }
    });
  }

  // ----- Gallery viewer -----
  const viewer = document.getElementById("viewer-modal");
  const galleryDataEl = document.getElementById("gallery-items-data");
  if (viewer && galleryDataEl) {
    /** @type {{name: string, path: string, caption: string, caption_status: string}[]} */
    let items = [];
    try {
      items = JSON.parse(galleryDataEl.textContent || "[]");
    } catch {
      items = [];
    }
    let index = 0;
    let dirty = false;

    const imgEl = document.getElementById("viewer-image");
    const nameEl = document.getElementById("viewer-name");
    const counterEl = document.getElementById("viewer-counter");
    const statusEl = document.getElementById("viewer-status");
    const pathEl = document.getElementById("viewer-path");
    const captionEl = document.getElementById("viewer-caption");
    const saveStatus = document.getElementById("viewer-save-status");
    const form = document.getElementById("viewer-caption-form");
    const prevBtn = document.getElementById("viewer-prev");
    const nextBtn = document.getElementById("viewer-next");

    function mediaUrl(path) {
      return `/media?path=${encodeURIComponent(path)}`;
    }

    function thumbId(name) {
      return `cap-${String(name).replace(/\./g, "_")}`;
    }

    function render() {
      if (!items.length) return;
      const item = items[index];
      if (!item) return;
      if (imgEl) {
        imgEl.src = mediaUrl(item.path);
        imgEl.alt = item.name;
      }
      if (nameEl) nameEl.textContent = item.name;
      if (counterEl) counterEl.textContent = `${index + 1} / ${items.length}`;
      if (statusEl) {
        statusEl.textContent = item.caption_status || "missing";
        statusEl.className = `badge ${item.caption_status || "missing"}`;
      }
      if (pathEl) pathEl.value = item.path;
      if (captionEl) captionEl.value = item.caption || "";
      if (saveStatus) saveStatus.textContent = "";
      dirty = false;
      if (prevBtn) prevBtn.disabled = items.length < 2;
      if (nextBtn) nextBtn.disabled = items.length < 2;
    }

    function syncThumb(item) {
      const el = document.getElementById(thumbId(item.name));
      if (!el) return;
      el.dataset.status = item.caption_status;
      const badge = el.querySelector(".badge");
      if (badge) {
        badge.className = `badge ${item.caption_status}`;
        badge.textContent = item.caption_status;
      }
      const preview = el.querySelector(".caption-preview");
      if (preview) {
        const text = (item.caption || "").trim();
        preview.textContent = text || "No caption";
        preview.classList.toggle("muted", !text);
      }
    }

    async function saveCaption() {
      const item = items[index];
      if (!item) return false;
      const fd = new FormData();
      fd.append("image_path", item.path);
      fd.append("caption", captionEl?.value || "");
      fd.append("caption_extension", ".txt");
      if (saveStatus) saveStatus.textContent = "Saving…";
      try {
        const res = await fetch("/dataset/caption", { method: "POST", body: fd });
        if (!res.ok) throw new Error(`Save failed (${res.status})`);
        const caption = captionEl?.value || "";
        const status = caption.trim() ? "ok" : "empty";
        item.caption = caption;
        item.caption_status = status;
        dirty = false;
        syncThumb(item);
        if (statusEl) {
          statusEl.textContent = status;
          statusEl.className = `badge ${status}`;
        }
        if (saveStatus) saveStatus.textContent = "Saved";
        return true;
      } catch (err) {
        if (saveStatus) saveStatus.textContent = err.message || String(err);
        return false;
      }
    }

    async function maybeSaveThen(fn) {
      if (dirty) {
        const shouldSave = window.confirm(
          "Caption was edited. Save before continuing?\n\nOK = save, Cancel = stay here."
        );
        if (!shouldSave) return;
        const saved = await saveCaption();
        if (!saved) return;
      }
      fn();
    }

    function openAt(i) {
      if (!items.length) return;
      index = ((i % items.length) + items.length) % items.length;
      render();
      if (!viewer.open) viewer.showModal();
      captionEl?.focus();
    }

    function step(delta) {
      void maybeSaveThen(() => {
        index = (index + delta + items.length) % items.length;
        render();
      });
    }

    document.getElementById("gallery-grid")?.addEventListener("click", (ev) => {
      if (ev.target.closest("a, button:not(.thumb-open)")) return;
      const thumb = ev.target.closest(".thumb");
      if (!thumb) return;
      const i = parseInt(thumb.dataset.index || "0", 10);
      void maybeSaveThen(() => openAt(i));
    });

    document.getElementById("viewer-close")?.addEventListener("click", () => {
      void maybeSaveThen(() => viewer.close());
    });
    viewer.addEventListener("click", (ev) => {
      if (ev.target === viewer) void maybeSaveThen(() => viewer.close());
    });
    viewer.addEventListener("cancel", (ev) => {
      if (!dirty) return;
      ev.preventDefault();
      void maybeSaveThen(() => viewer.close());
    });
    prevBtn?.addEventListener("click", () => step(-1));
    nextBtn?.addEventListener("click", () => step(1));

    captionEl?.addEventListener("input", () => {
      dirty = true;
      if (saveStatus) saveStatus.textContent = "Unsaved";
    });

    form?.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      await saveCaption();
    });

    window.addEventListener("beforeunload", (ev) => {
      if (!dirty) return;
      ev.preventDefault();
      ev.returnValue = "";
    });

    document.addEventListener(
      "click",
      (ev) => {
        if (!dirty) return;
        const link = ev.target.closest("a[href]");
        if (!link) return;
        const href = link.getAttribute("href") || "";
        if (!href || href.startsWith("#") || href.startsWith("javascript:")) return;
        if (link.target === "_blank") return;
        ev.preventDefault();
        ev.stopPropagation();
        void maybeSaveThen(() => {
          window.location.href = link.href;
        });
      },
      true
    );

    document.addEventListener("keydown", (ev) => {
      if (!viewer.open) return;
      if (ev.target === captionEl && (ev.key === "ArrowLeft" || ev.key === "ArrowRight")) {
        if (!ev.altKey) return;
      }
      if (ev.key === "ArrowLeft") {
        ev.preventDefault();
        step(-1);
      } else if (ev.key === "ArrowRight") {
        ev.preventDefault();
        step(1);
      }
    });
  }
})();
