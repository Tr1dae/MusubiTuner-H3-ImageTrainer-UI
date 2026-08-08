(() => {
  const ta = document.getElementById("preview-prompt");
  const editor = document.getElementById("preview-prompt-editor");
  const countEl = document.getElementById("prompt-line-count");
  if (!ta || !editor) return;

  function countPrompts(text) {
    return String(text || "")
      .split("\n")
      .map((l) => l.trim())
      .filter(Boolean).length;
  }

  function escapeHtml(s) {
    return String(s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function lineClass(i) {
    return i % 2 === 0 ? "prompt-line prompt-line-a" : "prompt-line prompt-line-b";
  }

  function readLines() {
    const nodes = [...editor.querySelectorAll(":scope > .prompt-line")];
    if (!nodes.length) {
      // Browser may have flattened content while typing.
      const raw = (editor.innerText || "").replace(/\u00a0/g, " ");
      return raw.replace(/\n$/, "").split("\n");
    }
    return nodes.map((el) => (el.innerText || "").replace(/\u00a0/g, " ").replace(/\n/g, ""));
  }

  function writeLines(lines) {
    const list = lines.length ? lines : [""];
    editor.innerHTML = list
      .map((line, i) => {
        const body = line.length ? escapeHtml(line) : "<br>";
        return `<div class="${lineClass(i)}" data-prompt-line="1">${body}</div>`;
      })
      .join("");
  }

  function recolor() {
    const nodes = [...editor.querySelectorAll(":scope > .prompt-line")];
    nodes.forEach((el, i) => {
      el.className = lineClass(i);
      el.setAttribute("data-prompt-line", "1");
    });
  }

  function syncToTextarea() {
    const lines = readLines();
    ta.value = lines.join("\n");
    if (countEl) {
      const n = countPrompts(ta.value);
      countEl.textContent = n === 1 ? "1 prompt" : `${n} prompts`;
    }
    editor.classList.toggle("is-empty", !ta.value.trim());
  }

  function normalizeStructure() {
    // Ensure every top-level block is a .prompt-line (Enter/paste can create <div>/<p>).
    const kids = [...editor.childNodes];
    if (!kids.length) {
      writeLines([""]);
      return;
    }
    let changed = false;
    for (const node of kids) {
      if (node.nodeType === Node.TEXT_NODE) {
        changed = true;
        break;
      }
      if (node.nodeType === Node.ELEMENT_NODE && !node.classList.contains("prompt-line")) {
        changed = true;
        break;
      }
    }
    if (changed) {
      const lines = readLines();
      writeLines(lines);
    } else {
      recolor();
    }
  }

  editor.addEventListener("input", () => {
    normalizeStructure();
    syncToTextarea();
  });

  editor.addEventListener("paste", (e) => {
    e.preventDefault();
    const text = (e.clipboardData || window.clipboardData).getData("text") || "";
    const parts = text.replace(/\r\n/g, "\n").replace(/\r/g, "\n").split("\n");
    const sel = window.getSelection();
    if (!sel || !sel.rangeCount) {
      const cur = readLines();
      writeLines(cur.concat(parts));
      syncToTextarea();
      return;
    }
    // Simple paste: replace whole selection by rebuilding from current + pasted lines.
    document.execCommand("insertText", false, parts.join("\n"));
    // After insertText, structure may be messy — normalize from innerText.
    requestAnimationFrame(() => {
      const raw = (editor.innerText || "").replace(/\u00a0/g, " ");
      writeLines(raw.replace(/\n$/, "").split("\n"));
      syncToTextarea();
    });
  });

  editor.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.shiftKey) return;
    // Let the browser create a new block, then recolor on next input tick.
    requestAnimationFrame(() => {
      normalizeStructure();
      syncToTextarea();
    });
  });

  // Seed from hidden textarea (form value).
  writeLines(String(ta.value || "").split("\n"));
  syncToTextarea();
})();
