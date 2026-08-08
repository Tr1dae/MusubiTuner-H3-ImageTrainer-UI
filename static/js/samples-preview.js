(() => {
  const logEl = document.getElementById("pv-log");
  const statusEl = document.getElementById("pv-status");
  const countEl = document.getElementById("pv-count");
  const gallery = document.getElementById("baseline-samples");
  const waitEl = document.getElementById("pv-wait");
  const labelEl = document.getElementById("pv-label");
  const barEl = document.getElementById("pv-bar");
  const pctEl = document.getElementById("pv-pct");
  const progressHost = waitEl && waitEl.querySelector(".pv-progress");
  if (!logEl) return;

  const seen = new Set();

  function mediaUrl(path) {
    return `/media?path=${encodeURIComponent(path)}`;
  }

  function ensureGrid() {
    let grid = gallery && gallery.querySelector(".sample-grid");
    if (!grid && gallery) {
      gallery.innerHTML = "";
      grid = document.createElement("div");
      grid.className = "sample-grid";
      gallery.appendChild(grid);
    }
    return grid;
  }

  function prependSample(ev) {
    if (!ev.path || seen.has(ev.path)) return;
    seen.add(ev.path);
    const grid = ensureGrid();
    if (!grid) return;
    const empty = gallery.querySelector("p.muted");
    if (empty) empty.remove();
    const a = document.createElement("a");
    a.className = "sample sample-new";
    a.href = mediaUrl(ev.path);
    a.target = "_blank";
    a.rel = "noopener";
    const img = document.createElement("img");
    img.src = mediaUrl(ev.path);
    img.alt = ev.name || "sample";
    img.loading = "lazy";
    const span = document.createElement("span");
    span.textContent = ev.name || "";
    a.appendChild(img);
    a.appendChild(span);
    grid.insertBefore(a, grid.firstChild);
    if (countEl) countEl.textContent = String(seen.size);
  }

  function setProgress(ev) {
    const pct = Math.max(0, Math.min(100, Number(ev.pct) || 0));
    if (labelEl && ev.label) labelEl.textContent = ev.label;
    if (barEl) barEl.style.width = `${pct}%`;
    if (pctEl) pctEl.textContent = `${pct}%`;
    if (progressHost) progressHost.setAttribute("aria-valuenow", String(pct));
  }

  function setBusy(on) {
    if (!waitEl) return;
    waitEl.hidden = !on;
  }

  function setStatus(ev) {
    if (statusEl && ev.status) statusEl.textContent = ev.status;
    if (countEl && typeof ev.sample_count === "number") {
      countEl.textContent = String(ev.sample_count);
    }
    const errEl = document.getElementById("pv-error");
    if (errEl) {
      if (ev.last_error) {
        errEl.textContent = ev.last_error;
        errEl.hidden = false;
      } else if (ev.status === "running") {
        errEl.hidden = true;
        errEl.textContent = "";
      }
    }
    if (ev.status === "running") {
      setBusy(true);
      if (ev.progress) setProgress(ev.progress);
    } else if (ev.status === "completed") {
      setProgress({ pct: 100, label: "Complete" });
      setTimeout(() => setBusy(false), 800);
    } else if (ev.status === "failed" || ev.status === "stopped") {
      setBusy(false);
    } else if (ev.status === "idle") {
      setBusy(false);
    }
  }

  let offset = 0;
  const es = new EventSource(`/samples/preview/logs?offset=${offset}`);
  es.onmessage = (msg) => {
    let ev;
    try {
      ev = JSON.parse(msg.data);
    } catch {
      return;
    }
    if (ev.type === "log" && ev.text) {
      logEl.textContent += ev.text;
      logEl.scrollTop = logEl.scrollHeight;
      if (typeof ev.offset === "number") offset = ev.offset;
    }
    if (ev.type === "sample") prependSample(ev);
    if (ev.type === "progress") {
      setBusy(true);
      setProgress(ev);
    }
    if (ev.type === "status" || ev.type === "done") setStatus(ev);
    if (ev.type === "done") {
      es.close();
      if (window.htmx) {
        htmx.ajax("GET", "/samples/gallery", { target: "#baseline-samples", swap: "innerHTML" });
      }
    }
  };
  es.onerror = () => {
    // Browser reconnects; keep terminal quiet.
  };
})();
