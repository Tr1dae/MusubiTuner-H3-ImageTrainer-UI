(() => {
  const modal = document.getElementById("project-modal");
  const form = document.getElementById("project-form");
  if (!modal || !form) return;

  const titleEl = document.getElementById("pm-title");
  const hintEl = document.getElementById("pm-hint");
  const browseLabel = document.getElementById("pm-browse-label");
  const nameInput = document.getElementById("pm-name");
  const pathHidden = document.getElementById("pm-path");
  const finalEl = document.getElementById("pm-final-path");
  const submitBtn = document.getElementById("pm-submit");
  const mkdirRow = document.getElementById("fb-mkdir-row");

  const pathEl = document.getElementById("fb-path");
  const listEl = document.getElementById("fb-list");
  const rootsEl = document.getElementById("fb-roots");
  const errEl = document.getElementById("fb-error");
  const upBtn = document.getElementById("fb-up");
  const mkdirName = document.getElementById("fb-mkdir-name");
  const mkdirBtn = document.getElementById("fb-mkdir");

  /** @type {"create" | "import"} */
  let mode = "create";
  let currentPath = "";
  let nameTouched = false;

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
    let finalPath = "";
    if (mode === "create") {
      finalPath = name && currentPath ? joinPath(currentPath, name) : "";
    } else {
      finalPath = currentPath || "";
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
            <span class="fb-meta">
              <strong>${escapeHtml(entry.name)}</strong>
              ${entry.has_project ? '<span class="badge ok">project</span>' : ""}
            </span>
          `;
          btn.addEventListener("click", () => {
            if (mode === "import" && !nameTouched) {
              const safe = safeNameFromPath(entry.path);
              if (safe && nameInput) nameInput.value = safe;
            }
            load(entry.path);
          });
          listEl.appendChild(btn);
        }
      }
    }
    if (mode === "import" && !nameTouched && currentPath && nameInput && !nameInput.value.trim()) {
      const safe = safeNameFromPath(currentPath);
      if (safe) nameInput.value = safe;
    }
    if (data.error) setError(data.error);
    updatePreview();
  }

  function openModal(nextMode) {
    mode = nextMode;
    nameTouched = false;
    if (nameInput) nameInput.value = "";
    if (mkdirName) mkdirName.value = "";
    setError("");

    if (mode === "create") {
      if (titleEl) titleEl.textContent = "Create Project";
      if (hintEl) {
        hintEl.textContent =
          "Pick a parent folder, then set the project name. The project folder is created at the path shown below.";
      }
      if (browseLabel) browseLabel.textContent = "Parent folder";
      if (submitBtn) submitBtn.textContent = "Create & open";
      form.action = "/projects/create";
      if (mkdirRow) mkdirRow.hidden = false;
    } else {
      if (titleEl) titleEl.textContent = "Import Existing Project";
      if (hintEl) {
        hintEl.textContent =
          "Browse to an existing project folder (or any folder to adopt). Name can be changed before opening.";
      }
      if (browseLabel) browseLabel.textContent = "Project folder";
      if (submitBtn) submitBtn.textContent = "Import & open";
      form.action = "/projects/open-path";
      if (mkdirRow) mkdirRow.hidden = true;
    }

    modal.showModal();
    updatePreview();
    load(null);
    nameInput?.focus();
  }

  function closeModal() {
    if (modal.open) modal.close();
  }

  document.getElementById("btn-create-project")?.addEventListener("click", () => openModal("create"));
  document.getElementById("btn-import-project")?.addEventListener("click", () => openModal("import"));
  document.getElementById("pm-close")?.addEventListener("click", closeModal);
  document.getElementById("pm-cancel")?.addEventListener("click", closeModal);
  modal.addEventListener("click", (ev) => {
    if (ev.target === modal) closeModal();
  });

  nameInput?.addEventListener("input", () => {
    nameTouched = true;
    updatePreview();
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

  form.addEventListener("submit", (ev) => {
    updatePreview();
    const name = (nameInput?.value || "").trim();
    const path = (pathHidden?.value || "").trim();
    if (!/^[A-Za-z0-9._-]+$/.test(name) || !path) {
      ev.preventDefault();
      setError("Choose a folder and enter a valid project name.");
    }
  });
})();
