(() => {
  const registryEl = document.getElementById("ds-registry-data");
  const initialEl = document.getElementById("ds-initial-selection");
  const listEl = document.getElementById("ds-selected-list");
  const hiddenEl = document.getElementById("ds-hidden-fields");
  const countLabel = document.getElementById("ds-count-label");
  const openBtn = document.getElementById("ds-open-modal");
  const modal = document.getElementById("ds-modal");
  if (!registryEl || !listEl || !hiddenEl || !openBtn || !modal) return;

  const catalog = JSON.parse(registryEl.textContent || "[]");
  const byName = Object.fromEntries(catalog.map((d) => [d.name, d]));

  /** @type {{name: string, num_repeats: number}[]} */
  let selected = [];
  try {
    const initial = JSON.parse(initialEl?.textContent || "[]");
    selected = (initial || [])
      .filter((d) => d && d.name && byName[d.name])
      .map((d) => ({
        name: d.name,
        num_repeats: Math.max(1, parseInt(d.num_repeats, 10) || 1),
      }));
  } catch {
    selected = [];
  }

  /** Modal working set (names) */
  let pending = new Set(selected.map((d) => d.name));

  const filterInput = document.getElementById("ds-filter");
  const modalList = document.getElementById("ds-modal-list");
  const modalCount = document.getElementById("ds-modal-count");
  const closeBtn = document.getElementById("ds-close-modal");
  const clearBtn = document.getElementById("ds-modal-clear");
  const doneBtn = document.getElementById("ds-modal-done");

  function repeatsFor(name) {
    const hit = selected.find((d) => d.name === name);
    return hit ? hit.num_repeats : 1;
  }

  function syncHidden() {
    hiddenEl.innerHTML = "";
    for (const item of selected) {
      const sel = document.createElement("input");
      sel.type = "hidden";
      sel.name = "dataset_selected";
      sel.value = item.name;
      hiddenEl.appendChild(sel);

      const rep = document.createElement("input");
      rep.type = "hidden";
      rep.name = `dataset_repeats_${item.name}`;
      rep.value = String(item.num_repeats);
      hiddenEl.appendChild(rep);
    }
    if (countLabel) {
      countLabel.textContent = selected.length
        ? `${selected.length} dataset${selected.length === 1 ? "" : "s"} selected`
        : "None selected";
    }
  }

  function renderSelected() {
    listEl.innerHTML = "";
    if (!selected.length) {
      listEl.innerHTML = `<p class="muted small ds-empty">No datasets added yet. Click “Add datasets…” to choose folders.</p>`;
      syncHidden();
      return;
    }
    for (const item of selected) {
      const meta = byName[item.name] || {};
      const row = document.createElement("div");
      row.className = "ds-chip";
      row.dataset.name = item.name;
      const imgs = meta.stats?.total ?? "?";
      row.innerHTML = `
        <div class="ds-chip-main">
          <strong>${escapeHtml(item.name)}</strong>
          <a class="muted small" href="/dataset?name=${encodeURIComponent(item.name)}">gallery</a>
          <span class="muted small">${imgs} images</span>
          <span class="muted small path">${escapeHtml(meta.image_directory || "")}</span>
        </div>
        <label class="repeats">Repeats
          <input type="number" min="1" value="${item.num_repeats}" data-repeats="${escapeHtml(item.name)}" />
        </label>
        <button type="button" class="btn small danger" data-remove="${escapeHtml(item.name)}">Remove</button>
      `;
      listEl.appendChild(row);
    }
    syncHidden();
  }

  function escapeHtml(s) {
    return String(s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function renderModalList() {
    const q = (filterInput?.value || "").trim().toLowerCase();
    modalList.innerHTML = "";
    const rows = catalog.filter((d) => {
      if (!q) return true;
      const hay = `${d.name} ${d.image_directory || ""} ${d.notes || ""}`.toLowerCase();
      return hay.includes(q);
    });
    if (!rows.length) {
      modalList.innerHTML = `<p class="muted small">No matches.</p>`;
    }
    for (const d of rows) {
      const on = pending.has(d.name);
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "ds-modal-item" + (on ? " on" : "");
      btn.setAttribute("role", "option");
      btn.setAttribute("aria-selected", on ? "true" : "false");
      btn.dataset.name = d.name;
      const imgs = d.stats?.total ?? "?";
      btn.innerHTML = `
        <span class="ds-check" aria-hidden="true">${on ? "✓" : ""}</span>
        <span class="ds-modal-meta">
          <strong>${escapeHtml(d.name)}</strong>
          <span class="muted small">${imgs} images${d.exists === false ? " · path missing" : ""}</span>
          <span class="muted small path">${escapeHtml(d.image_directory || "")}</span>
        </span>
      `;
      modalList.appendChild(btn);
    }
    if (modalCount) {
      modalCount.textContent = `${pending.size} selected`;
    }
  }

  listEl.addEventListener("input", (e) => {
    const t = e.target;
    if (!(t instanceof HTMLInputElement) || !t.dataset.repeats) return;
    const name = t.dataset.repeats;
    const val = Math.max(1, parseInt(t.value, 10) || 1);
    const hit = selected.find((d) => d.name === name);
    if (hit) {
      hit.num_repeats = val;
      syncHidden();
    }
  });

  listEl.addEventListener("click", (e) => {
    const t = e.target;
    if (!(t instanceof HTMLElement)) return;
    const name = t.getAttribute("data-remove");
    if (!name) return;
    selected = selected.filter((d) => d.name !== name);
    pending.delete(name);
    renderSelected();
  });

  openBtn.addEventListener("click", () => {
    pending = new Set(selected.map((d) => d.name));
    if (filterInput) filterInput.value = "";
    renderModalList();
    modal.showModal();
    filterInput?.focus();
  });

  function closeModal() {
    if (modal.open) modal.close();
  }

  closeBtn?.addEventListener("click", closeModal);

  clearBtn?.addEventListener("click", () => {
    pending.clear();
    renderModalList();
  });

  doneBtn?.addEventListener("click", () => {
    const next = [];
    for (const name of pending) {
      if (!byName[name]) continue;
      next.push({ name, num_repeats: repeatsFor(name) });
    }
    // Stable order: catalog order
    next.sort(
      (a, b) =>
        catalog.findIndex((d) => d.name === a.name) -
        catalog.findIndex((d) => d.name === b.name)
    );
    selected = next;
    renderSelected();
    closeModal();
  });

  modalList?.addEventListener("click", (e) => {
    const btn = e.target.closest?.(".ds-modal-item");
    if (!btn) return;
    const name = btn.dataset.name;
    if (!name) return;
    if (pending.has(name)) pending.delete(name);
    else pending.add(name);
    renderModalList();
  });

  filterInput?.addEventListener("input", () => renderModalList());

  modal.addEventListener("click", (e) => {
    // click backdrop to close without applying (native dialog behavior on cancel)
    if (e.target === modal) closeModal();
  });

  modal.addEventListener("cancel", (e) => {
    // Esc — discard pending
    e.preventDefault();
    closeModal();
  });

  renderSelected();
})();
