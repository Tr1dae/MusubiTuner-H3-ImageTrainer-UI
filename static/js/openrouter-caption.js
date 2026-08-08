(() => {
  const modal = document.getElementById("openrouter-modal");
  const openBtn = document.getElementById("btn-openrouter");
  if (!modal || !openBtn) return;

  const datasetName = window.__DATASET_NAME__ || "";
  const hasKey = !!window.__HAS_OPENROUTER_KEY__;
  const modelIn = document.getElementById("or-model");
  const concIn = document.getElementById("or-concurrency");
  const sysIn = document.getElementById("or-system");
  const presetSelect = document.getElementById("or-preset-select");
  const presetName = document.getElementById("or-preset-name");
  const logEl = document.getElementById("or-log");
  const progressWrap = document.getElementById("or-progress-wrap");
  const progressBar = document.getElementById("or-progress-bar");
  const progressText = document.getElementById("or-progress-text");
  const runBtn = document.getElementById("or-run");
  const testImg = document.getElementById("or-test-image");
  const testPlaceholder = document.getElementById("or-test-placeholder");
  const testMeta = document.getElementById("or-test-meta");
  const testOutput = document.getElementById("or-test-output");
  const testStatus = document.getElementById("or-test-status");
  const testBtn = document.getElementById("or-test-caption");
  const loadRandomBtn = document.getElementById("or-load-random");

  let running = false;
  let testing = false;
  /** @type {string | null} */
  let testPath = null;

  function mode() {
    const el = modal.querySelector('input[name="or-mode"]:checked');
    return el ? el.value : "empty";
  }

  function logLine(msg) {
    if (!logEl) return;
    logEl.textContent += `${msg}\n`;
    logEl.scrollTop = logEl.scrollHeight;
  }

  function setProgress(done, total) {
    if (!progressWrap || !progressBar || !progressText) return;
    progressWrap.hidden = false;
    const pct = total ? Math.round((done / total) * 100) : 0;
    progressBar.style.width = `${pct}%`;
    progressText.textContent = total ? `${done} / ${total} (${pct}%)` : "";
  }

  function openModal() {
    if (!datasetName) {
      window.alert("Select a dataset first.");
      return;
    }
    if (!hasKey) {
      if (window.confirm("OpenRouter API key is not set. Open Setup?")) {
        window.location.href = "/setup";
      }
      return;
    }
    if (logEl) logEl.textContent = "";
    if (progressWrap) progressWrap.hidden = true;
    modal.showModal();
  }

  function closeModal() {
    if (running) {
      if (!window.confirm("Captioning is still running. Close the dialog anyway? (job continues until finished)")) {
        return;
      }
    }
    modal.close();
  }

  openBtn.addEventListener("click", openModal);
  document.getElementById("or-close")?.addEventListener("click", closeModal);
  document.getElementById("or-cancel")?.addEventListener("click", closeModal);
  modal.addEventListener("click", (ev) => {
    if (ev.target === modal) closeModal();
  });

  presetSelect?.addEventListener("change", async () => {
    const name = presetSelect.value;
    if (!name) return;
    try {
      const res = await fetch(`/dataset/openrouter/presets/${encodeURIComponent(name)}`);
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Load failed");
      if (modelIn) modelIn.value = data.model || "";
      if (sysIn) sysIn.value = data.system_prompt || "";
      if (concIn) concIn.value = String(data.concurrency || 8);
      const modeEl = modal.querySelector(`input[name="or-mode"][value="${data.mode || "empty"}"]`);
      if (modeEl) modeEl.checked = true;
      if (presetName) presetName.value = name;
      logLine(`Loaded preset “${name}”.`);
    } catch (err) {
      window.alert(err.message || String(err));
    }
  });

  document.getElementById("or-preset-save")?.addEventListener("click", async () => {
    const name = (presetName?.value || "").trim();
    if (!name) {
      window.alert("Enter a preset name.");
      return;
    }
    try {
      const res = await fetch("/dataset/openrouter/presets", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name,
          model: modelIn?.value || "",
          system_prompt: sysIn?.value || "",
          concurrency: parseInt(concIn?.value || "8", 10),
          mode: mode(),
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Save failed");
      if (presetSelect && ![...presetSelect.options].some((o) => o.value === name)) {
        const opt = document.createElement("option");
        opt.value = name;
        opt.textContent = name;
        presetSelect.appendChild(opt);
      }
      if (presetSelect) presetSelect.value = name;
      logLine(`Saved preset “${name}”.`);
    } catch (err) {
      window.alert(err.message || String(err));
    }
  });

  document.getElementById("or-preset-del")?.addEventListener("click", async () => {
    const name = (presetSelect?.value || presetName?.value || "").trim();
    if (!name) return;
    if (!window.confirm(`Delete preset “${name}”?`)) return;
    try {
      const res = await fetch(`/dataset/openrouter/presets/${encodeURIComponent(name)}`, {
        method: "DELETE",
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Delete failed");
      const opt = presetSelect?.querySelector(`option[value="${CSS.escape(name)}"]`);
      opt?.remove();
      if (presetSelect) presetSelect.value = "";
      logLine(`Deleted preset “${name}”.`);
    } catch (err) {
      window.alert(err.message || String(err));
    }
  });

  loadRandomBtn?.addEventListener("click", async () => {
    if (!datasetName) return;
    if (testStatus) testStatus.textContent = "Loading…";
    try {
      const res = await fetch(
        `/dataset/openrouter/random-image?dataset=${encodeURIComponent(datasetName)}`
      );
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Could not load image");
      testPath = data.path;
      if (testImg) {
        testImg.src = `/media?path=${encodeURIComponent(data.path)}`;
        testImg.hidden = false;
      }
      if (testPlaceholder) testPlaceholder.hidden = true;
      if (testMeta) {
        testMeta.textContent = `${data.name} · caption ${data.caption_status || "—"}`;
      }
      if (testOutput) testOutput.value = "";
      if (testStatus) testStatus.textContent = "Ready to test.";
    } catch (err) {
      if (testStatus) testStatus.textContent = err.message || String(err);
    }
  });

  testBtn?.addEventListener("click", async () => {
    if (testing || running) return;
    const model = (modelIn?.value || "").trim();
    if (!model) {
      window.alert("Enter a model id.");
      return;
    }
    if (!testPath) {
      window.alert("Load a random image first.");
      return;
    }
    testing = true;
    if (testBtn) testBtn.disabled = true;
    if (testStatus) testStatus.textContent = "Calling OpenRouter…";
    if (testOutput) testOutput.value = "";
    try {
      const res = await fetch("/dataset/openrouter/caption-test", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          dataset: datasetName,
          path: testPath,
          model,
          system_prompt: sysIn?.value || "",
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
      if (testOutput) testOutput.value = data.caption || "";
      if (testStatus) {
        testStatus.textContent = `Preview only — not saved (${(data.caption || "").length} chars).`;
      }
    } catch (err) {
      if (testStatus) testStatus.textContent = err.message || String(err);
    } finally {
      testing = false;
      if (testBtn) testBtn.disabled = !hasKey;
    }
  });

  async function readSse(response, onEvent) {
    if (!response.body) throw new Error("No response body");
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buf = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const parts = buf.split("\n\n");
      buf = parts.pop() || "";
      for (const chunk of parts) {
        const line = chunk
          .split("\n")
          .map((l) => l.trim())
          .find((l) => l.startsWith("data:"));
        if (!line) continue;
        const raw = line.slice(5).trim();
        if (!raw) continue;
        try {
          onEvent(JSON.parse(raw));
        } catch {
          /* ignore partial */
        }
      }
    }
  }

  runBtn?.addEventListener("click", async () => {
    if (running || testing) return;
    if (!datasetName) {
      window.alert("No dataset selected.");
      return;
    }
    const model = (modelIn?.value || "").trim();
    if (!model) {
      window.alert("Enter a model id.");
      return;
    }
    let concurrency = parseInt(String(concIn?.value || "8"), 10);
    if (!Number.isFinite(concurrency) || concurrency < 1) concurrency = 8;
    if (concurrency > 64) concurrency = 64;

    running = true;
    if (runBtn) runBtn.disabled = true;
    if (logEl) logEl.textContent = "";
    setProgress(0, 0);
    logLine(`Starting ${mode()} captioning for “${datasetName}”…`);

    let ok = 0;
    let fail = 0;
    let total = 0;
    let done = 0;

    try {
      const res = await fetch("/dataset/openrouter/caption", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
        body: JSON.stringify({
          dataset: datasetName,
          mode: mode(),
          model,
          system_prompt: sysIn?.value || "",
          concurrency,
        }),
      });
      if (!res.ok) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.error || `HTTP ${res.status}`);
      }
      await readSse(res, (evt) => {
        if (evt.type === "start") {
          total = evt.total || 0;
          setProgress(0, total);
          logLine(`Captioning ${total} image(s), concurrency=${evt.concurrency || concurrency}`);
        } else if (evt.type === "result") {
          done += 1;
          setProgress(done, evt.total || total);
          if (evt.ok) {
            ok += 1;
            logLine(`[${done}/${evt.total || total}] ${evt.name}: ok (${(evt.caption || "").length} chars)`);
          } else {
            fail += 1;
            logLine(`[${done}/${evt.total || total}] ${evt.name}: ${evt.error || "failed"}`);
          }
        } else if (evt.type === "error") {
          logLine(`Error: ${evt.message || "unknown"}`);
        } else if (evt.type === "done") {
          ok = evt.ok ?? ok;
          fail = evt.failed ?? fail;
          logLine(`Done. ${ok} ok, ${fail} failed.`);
          setProgress(evt.total || done, evt.total || total);
        }
      });
      window.location.reload();
    } catch (err) {
      logLine(`Error: ${err.message || err}`);
      window.alert(err.message || String(err));
    } finally {
      running = false;
      if (runBtn) runBtn.disabled = !hasKey;
    }
  });
})();
