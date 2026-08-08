(() => {
  const root = document.getElementById("toast-root");
  if (!root) return;

  const DEFAULT_MS = 4000;
  const MAX_VISIBLE = 4;

  function stripFlashParams() {
    try {
      const url = new URL(window.location.href);
      if (!url.searchParams.has("msg") && !url.searchParams.has("err")) return;
      url.searchParams.delete("msg");
      url.searchParams.delete("err");
      const qs = url.searchParams.toString();
      window.history.replaceState({}, "", url.pathname + (qs ? `?${qs}` : "") + url.hash);
    } catch {
      /* ignore */
    }
  }

  function showToast(message, kind = "ok", opts = {}) {
    const text = String(message || "").trim();
    if (!text) return null;

    const ttl = typeof opts.ttl === "number" ? opts.ttl : DEFAULT_MS;
    const el = document.createElement("div");
    el.className = `toast toast-${kind === "err" || kind === "error" ? "err" : kind === "warn" ? "warn" : "ok"}`;
    el.setAttribute("role", kind === "err" || kind === "error" ? "alert" : "status");

    const body = document.createElement("div");
    body.className = "toast-body";
    body.textContent = text;

    const close = document.createElement("button");
    close.type = "button";
    close.className = "toast-close";
    close.setAttribute("aria-label", "Dismiss");
    close.textContent = "×";

    el.appendChild(body);
    el.appendChild(close);
    root.appendChild(el);

    while (root.children.length > MAX_VISIBLE) {
      root.firstElementChild?.remove();
    }

    requestAnimationFrame(() => el.classList.add("toast-in"));

    let timer = null;
    const dismiss = () => {
      if (timer) clearTimeout(timer);
      el.classList.remove("toast-in");
      el.classList.add("toast-out");
      window.setTimeout(() => el.remove(), 220);
    };

    close.addEventListener("click", dismiss);
    el.addEventListener("mouseenter", () => {
      if (timer) clearTimeout(timer);
    });
    el.addEventListener("mouseleave", () => {
      if (ttl > 0) timer = window.setTimeout(dismiss, ttl);
    });

    if (ttl > 0) timer = window.setTimeout(dismiss, ttl);
    return { dismiss, el };
  }

  window.showToast = showToast;

  try {
    const boot = document.getElementById("toast-boot");
    if (boot) {
      const data = JSON.parse(boot.textContent || "{}");
      if (data.msg) showToast(data.msg, "ok");
      if (data.err) showToast(data.err, "err");
      if (data.msg || data.err) stripFlashParams();
    }
  } catch {
    /* ignore bad boot payload */
  }
})();
