(() => {
  const logEl = document.getElementById("install-log");
  const stepsEl = document.getElementById("wiz-steps");
  const badge = document.getElementById("wiz-ready-badge");
  const btn = document.getElementById("install-btn");
  if (!logEl) return;

  function renderDiagnose(diag) {
    if (!diag || !stepsEl) return;
    if (badge) {
      badge.textContent = diag.ready ? "ready" : "needs setup";
      badge.className = "badge " + (diag.ready ? "ok" : "warn");
    }
    for (const step of diag.steps || []) {
      const li = stepsEl.querySelector(`[data-key="${step.key}"]`);
      if (!li) continue;
      li.className = "st-" + step.status;
      const b = li.querySelector(".badge");
      if (b) {
        b.className = "badge " + step.status;
        b.textContent = step.status;
      }
      const muted = li.querySelector(".muted");
      if (muted) muted.textContent = step.detail;
    }
  }

  function setRunning(running) {
    if (btn) btn.disabled = !!running;
    if (running && badge) {
      badge.textContent = "installing";
      badge.className = "badge running";
    }
  }

  const params = new URLSearchParams(window.location.search);
  const shouldStream = params.has("msg") || window.location.hash === "#install-wizard";
  let watching = false;

  function watchLogs() {
    if (watching) return;
    watching = true;
    const es = new EventSource("/setup/install/logs");
    es.onmessage = (msg) => {
      let ev;
      try {
        ev = JSON.parse(msg.data);
      } catch {
        return;
      }
      if (ev.type === "log" && ev.text) {
        if (logEl.textContent.includes("Click “Install")) logEl.textContent = "";
        logEl.textContent += ev.text;
        logEl.scrollTop = logEl.scrollHeight;
      }
      if (ev.type === "status" || ev.type === "done") {
        setRunning(ev.status === "running");
        if (ev.diagnose) renderDiagnose(ev.diagnose);
        if (ev.type === "done") {
          es.close();
          watching = false;
          if (ev.status === "completed") {
            // Refresh path checks quietly
            setTimeout(() => {
              window.location.href = "/setup?msg=" + encodeURIComponent("Install finished.") + "#install-wizard";
            }, 600);
          }
        }
      }
      if (ev.type === "error" && ev.message) {
        logEl.textContent += "\n# " + ev.message + "\n";
      }
    };
    es.onerror = () => {
      /* browser retries while installing */
    };
  }

  // Auto-subscribe when install just started or hash targets wizard
  // Keep watching while an orphaned install (survived reload) is still running
  fetch("/setup/install/status")
    .then((r) => r.json())
    .then((data) => {
      if (data.diagnose) renderDiagnose(data.diagnose);
      const running =
        (data.installer && data.installer.status === "running") ||
        (data.diagnose && data.diagnose.orphan_install);
      if (running) {
        setRunning(true);
        watchLogs();
      } else if (shouldStream && params.get("msg") && /[Ii]nstall started/.test(params.get("msg") || "")) {
        watchLogs();
      }
    })
    .catch(() => {});

  const form = document.getElementById("install-form");
  if (form) {
    form.addEventListener("submit", () => {
      setRunning(true);
      logEl.textContent = "Starting install…\n";
      // SSE connects after redirect; also try shortly if we stay here
      setTimeout(watchLogs, 800);
    });
  }
})();
