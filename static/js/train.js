(() => {
  const logEl = document.getElementById("log-view");
  const canvas = document.getElementById("loss-chart");
  const lossEmpty = document.getElementById("loss-empty");
  if (!logEl || !canvas || typeof Chart === "undefined") return;

  const points = Array.isArray(window.H3_INITIAL_LOSSES) ? [...window.H3_INITIAL_LOSSES] : [];

  const chart = new Chart(canvas.getContext("2d"), {
    type: "line",
    data: {
      labels: points.map((p) => p.step),
      datasets: [
        {
          label: "loss",
          data: points.map((p) => p.loss),
          borderColor: "#6ec8ff",
          backgroundColor: "rgba(110, 200, 255, 0.12)",
          tension: 0.15,
          pointRadius: 0,
          borderWidth: 1.5,
          fill: true,
        },
      ],
    },
    options: {
      responsive: true,
      animation: false,
      scales: {
        x: {
          title: { display: true, text: "step", color: "#9aa3b5" },
          ticks: { color: "#9aa3b5", maxTicksLimit: 8 },
          grid: { color: "rgba(46,52,66,0.6)" },
        },
        y: {
          title: { display: true, text: "loss", color: "#9aa3b5" },
          ticks: { color: "#9aa3b5" },
          grid: { color: "rgba(46,52,66,0.6)" },
        },
      },
      plugins: {
        legend: { display: false },
      },
    },
  });

  function pushLoss(batch) {
    if (!batch || !batch.length) return;
    for (const p of batch) {
      const prev = points[points.length - 1];
      if (prev && Number(prev.step) === Number(p.step)) {
        points[points.length - 1] = p;
      } else {
        points.push(p);
      }
    }
    chart.data.labels = points.map((p) => p.step);
    chart.data.datasets[0].data = points.map((p) => p.loss);
    chart.update("none");
    if (lossEmpty) lossEmpty.style.display = points.length ? "none" : "";
  }

  function setStatus(ev) {
    const map = {
      "st-status": ev.status,
      "st-run": ev.run_id || "—",
      "st-started": ev.started_at || "—",
      "st-exit": ev.exit_code == null ? "—" : String(ev.exit_code),
      "st-error": ev.last_error || "—",
      "st-output": ev.output_dir || "—",
    };
    for (const [id, val] of Object.entries(map)) {
      const el = document.getElementById(id);
      if (el) el.textContent = val;
    }
  }

  let offset = 0;
  const es = new EventSource(`/train/logs?offset=${offset}`);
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
    } else if (ev.type === "loss") {
      pushLoss(ev.points);
    } else if (ev.type === "status" || ev.type === "done") {
      setStatus(ev);
      if (ev.type === "done") es.close();
    } else if (ev.type === "error" && ev.message) {
      logEl.textContent += `\n# ${ev.message}\n`;
    }
  };
  es.onerror = () => {
    // Browser will retry; keep view intact
  };

  // Seed log from current run on load via a one-shot status poll is enough;
  // SSE starts from offset 0 and streams existing content once.
})();

(() => {
  const layout = document.getElementById("train-layout");
  const splitter = document.getElementById("train-splitter");
  const samples = document.getElementById("train-col-samples");
  if (!layout || !splitter || !samples) return;

  const STORAGE_KEY = "h3.train.samplesWidth";
  const MIN_W = 220;
  const MAX_W = 900;
  const MIN_MAIN = 420;

  function clamp(w) {
    const layoutW = layout.getBoundingClientRect().width || window.innerWidth;
    const maxForMain = Math.max(MIN_W, layoutW - MIN_MAIN - 20);
    return Math.round(Math.min(MAX_W, maxForMain, Math.max(MIN_W, w)));
  }

  function applyWidth(w, persist) {
    const next = clamp(w);
    layout.style.setProperty("--train-samples-w", `${next}px`);
    splitter.setAttribute("aria-valuenow", String(next));
    if (persist) {
      try {
        localStorage.setItem(STORAGE_KEY, String(next));
      } catch {
        /* ignore quota / private mode */
      }
    }
    return next;
  }

  splitter.setAttribute("aria-valuemin", String(MIN_W));
  splitter.setAttribute("aria-valuemax", String(MAX_W));

  let saved = 420;
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    if (raw) {
      const n = Number(raw);
      if (Number.isFinite(n)) saved = n;
    }
  } catch {
    /* ignore */
  }
  applyWidth(saved, false);

  let dragging = false;
  let startX = 0;
  let startW = 0;

  function onPointerDown(ev) {
    if (getComputedStyle(splitter).display === "none") return;
    dragging = true;
    startX = ev.clientX;
    startW = samples.getBoundingClientRect().width;
    layout.classList.add("is-resizing");
    splitter.setPointerCapture?.(ev.pointerId);
    ev.preventDefault();
  }

  function onPointerMove(ev) {
    if (!dragging) return;
    // Dragging the splitter left grows samples; right shrinks them.
    const next = startW + (startX - ev.clientX);
    applyWidth(next, false);
  }

  function onPointerUp(ev) {
    if (!dragging) return;
    dragging = false;
    layout.classList.remove("is-resizing");
    try {
      splitter.releasePointerCapture?.(ev.pointerId);
    } catch {
      /* ignore */
    }
    applyWidth(samples.getBoundingClientRect().width, true);
  }

  splitter.addEventListener("pointerdown", onPointerDown);
  window.addEventListener("pointermove", onPointerMove);
  window.addEventListener("pointerup", onPointerUp);
  window.addEventListener("pointercancel", onPointerUp);

  splitter.addEventListener("keydown", (ev) => {
    const step = ev.shiftKey ? 40 : 16;
    let cur = samples.getBoundingClientRect().width;
    if (ev.key === "ArrowLeft") {
      cur += step;
    } else if (ev.key === "ArrowRight") {
      cur -= step;
    } else if (ev.key === "Home") {
      cur = MIN_W;
    } else if (ev.key === "End") {
      cur = MAX_W;
    } else {
      return;
    }
    ev.preventDefault();
    applyWidth(cur, true);
  });

  window.addEventListener("resize", () => {
    applyWidth(samples.getBoundingClientRect().width || saved, false);
  });
})();

(() => {
  const root = document.getElementById("samples");
  const lb = document.getElementById("train-lightbox");
  const img = document.getElementById("tlb-image");
  const caption = document.getElementById("tlb-caption");
  if (!root || !lb || !img || !caption) return;

  /** @type {{ src: string, rowLabel: string, prompt: number, rowIndex: number }[]} */
  let items = [];
  /** @type {number[]} */
  let rowOrder = [];
  /** @type {number[]} */
  let promptOrder = [];
  /** @type {Map<string, { src: string, rowLabel: string, prompt: number, rowIndex: number }>} */
  let byKey = new Map();
  let rowPos = 0;
  let promptPos = 0;
  let open = false;

  function key(rowIndex, prompt) {
    return `${rowIndex}:${prompt}`;
  }

  function rebuildIndex() {
    items = [];
    byKey = new Map();
    const rowSet = new Set();
    const promptSet = new Set();
    root.querySelectorAll("[data-lb]").forEach((el) => {
      const src = el.getAttribute("data-src") || el.getAttribute("href") || "";
      if (!src) return;
      const rowIndex = Number(el.getAttribute("data-row-index"));
      const prompt = Number(el.getAttribute("data-prompt"));
      const rowLabel = el.getAttribute("data-row-label") || "";
      if (!Number.isFinite(rowIndex) || !Number.isFinite(prompt)) return;
      const item = { src, rowLabel, prompt, rowIndex };
      items.push(item);
      byKey.set(key(rowIndex, prompt), item);
      rowSet.add(rowIndex);
      promptSet.add(prompt);
    });
    rowOrder = [...rowSet].sort((a, b) => a - b);
    promptOrder = [...promptSet].sort((a, b) => a - b);
  }

  function findPos(rowIndex, prompt) {
    let r = rowOrder.indexOf(rowIndex);
    let p = promptOrder.indexOf(prompt);
    if (r < 0) r = 0;
    if (p < 0) p = 0;
    return { r, p };
  }

  function currentItem() {
    if (!rowOrder.length || !promptOrder.length) return null;
    const rowIndex = rowOrder[rowPos];
    const prompt = promptOrder[promptPos];
    return byKey.get(key(rowIndex, prompt)) || null;
  }

  function stepAxis(axis, delta) {
    const prev = currentItem();
    rebuildIndex();
    if (!rowOrder.length || !promptOrder.length) return;
    if (prev) {
      const pos = findPos(prev.rowIndex, prev.prompt);
      rowPos = pos.r;
      promptPos = pos.p;
    }
    const maxTries = Math.max(rowOrder.length * promptOrder.length, 1);
    for (let i = 0; i < maxTries; i++) {
      if (axis === "prompt") {
        promptPos = (promptPos + delta + promptOrder.length) % promptOrder.length;
      } else {
        rowPos = (rowPos + delta + rowOrder.length) % rowOrder.length;
      }
      if (currentItem()) return;
    }
  }

  function render() {
    const item = currentItem();
    if (!item) return;
    if (img.getAttribute("src") !== item.src) {
      img.src = item.src;
    }
    img.alt = `${item.rowLabel} prompt ${item.prompt}`;
    caption.textContent = `${item.rowLabel} · prompt ${item.prompt}`;
  }

  function show(rowIndex, prompt) {
    rebuildIndex();
    if (!items.length) return;
    const pos = findPos(rowIndex, prompt);
    rowPos = pos.r;
    promptPos = pos.p;
    if (!currentItem()) {
      // Land on first available cell.
      outer: for (let r = 0; r < rowOrder.length; r++) {
        for (let p = 0; p < promptOrder.length; p++) {
          if (byKey.has(key(rowOrder[r], promptOrder[p]))) {
            rowPos = r;
            promptPos = p;
            break outer;
          }
        }
      }
    }
    open = true;
    lb.hidden = false;
    document.body.classList.add("tlb-open");
    render();
    lb.querySelector(".tlb-close")?.focus?.();
  }

  function hide() {
    if (!open) return;
    open = false;
    lb.hidden = true;
    document.body.classList.remove("tlb-open");
    img.removeAttribute("src");
  }

  root.addEventListener("click", (ev) => {
    const a = ev.target.closest?.("[data-lb]");
    if (!a || !root.contains(a)) return;
    ev.preventDefault();
    show(Number(a.getAttribute("data-row-index")), Number(a.getAttribute("data-prompt")));
  });

  lb.addEventListener("click", (ev) => {
    const t = ev.target;
    if (!(t instanceof Element)) return;
    if (t.closest("[data-tlb-close]")) {
      hide();
      return;
    }
    const dirBtn = t.closest("[data-tlb-dir]");
    if (dirBtn) {
      const dir = dirBtn.getAttribute("data-tlb-dir");
      if (dir === "left") stepAxis("prompt", -1);
      else if (dir === "right") stepAxis("prompt", 1);
      else if (dir === "up") stepAxis("row", -1);
      else if (dir === "down") stepAxis("row", 1);
      render();
    }
  });

  document.addEventListener("keydown", (ev) => {
    if (!open) return;
    if (ev.key === "Escape") {
      ev.preventDefault();
      hide();
      return;
    }
    if (ev.key === "ArrowLeft") {
      ev.preventDefault();
      stepAxis("prompt", -1);
      render();
    } else if (ev.key === "ArrowRight") {
      ev.preventDefault();
      stepAxis("prompt", 1);
      render();
    } else if (ev.key === "ArrowUp") {
      ev.preventDefault();
      stepAxis("row", -1);
      render();
    } else if (ev.key === "ArrowDown") {
      ev.preventDefault();
      stepAxis("row", 1);
      render();
    }
  });
})();
