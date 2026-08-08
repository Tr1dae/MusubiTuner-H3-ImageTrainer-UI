(() => {
  const formId = document.currentScript?.dataset?.formId || "train-config-form";
  const form = document.getElementById(formId);
  if (!form) return;

  const pills = () => Array.from(document.querySelectorAll(".unsaved-pill"));
  let baseline = "";
  let dirty = false;
  let submitting = false;

  function serialize() {
    const data = new FormData(form);
    const parts = [];
    for (const [key, value] of data.entries()) {
      parts.push(`${key}=${String(value)}`);
    }
    parts.sort();
    return parts.join("\n");
  }

  function setDirty(next) {
    dirty = next;
    for (const pill of pills()) {
      pill.hidden = !dirty;
    }
    form.classList.toggle("is-dirty", dirty);
  }

  function refreshDirty() {
    if (submitting) return;
    setDirty(serialize() !== baseline);
  }

  function captureBaseline() {
    baseline = serialize();
    setDirty(false);
  }

  // Dataset picker mutates hidden fields without always firing change on the form
  const hidden = document.getElementById("ds-hidden-fields");
  if (hidden) {
    const observer = new MutationObserver(() => refreshDirty());
    observer.observe(hidden, { childList: true, subtree: true, attributes: true });
  }

  form.addEventListener("input", refreshDirty);
  form.addEventListener("change", refreshDirty);

  form.addEventListener("submit", () => {
    submitting = true;
    setDirty(false);
  });

  window.addEventListener("beforeunload", (ev) => {
    if (!dirty || submitting) return;
    ev.preventDefault();
    ev.returnValue = "";
  });

  function confirmLeave() {
    if (!dirty || submitting) return true;
    return window.confirm(
      "You have unsaved config changes. Leave without saving config + TOML?"
    );
  }

  document.addEventListener(
    "click",
    (ev) => {
      const link = ev.target.closest("a[href]");
      if (!link) return;
      const href = link.getAttribute("href") || "";
      if (!href || href.startsWith("#") || href.startsWith("javascript:")) return;
      if (link.target === "_blank") return;
      if (!dirty || submitting) return;
      if (!confirmLeave()) {
        ev.preventDefault();
        ev.stopPropagation();
      } else {
        setDirty(false);
      }
    },
    true
  );

  document.querySelectorAll("form.preset-load, form.preset-save-inline, form[action='/config/preset/delete']").forEach((f) => {
    f.addEventListener("submit", (ev) => {
      if (!dirty || submitting) return;
      if (!confirmLeave()) {
        ev.preventDefault();
        return;
      }
      setDirty(false);
    });
  });

  // Baseline after dataset-picker finishes initial render
  requestAnimationFrame(() => {
    requestAnimationFrame(captureBaseline);
  });
})();
