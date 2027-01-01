/* ============================================================================
   file-preview.js: a preview card (picture, name, size, Replace, Remove) for a plain <input type="file">,
   so nothing is used before the person has seen it. Used by the dispute photos; the card keeps the input's own
   files in step, so the code that reads input.files[0] keeps working unchanged.
   ============================================================================ */
(function () {
  const TYPES = ["image/png", "image/jpeg", "image/webp"], MAX = 5 * 1024 * 1024;
  const kb = n => (n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);

  function attach(input, holder) {
    if (!input || !holder || input.dataset.previewReady) return;
    input.dataset.previewReady = "1";
    let url = "";
    const swap = document.createElement("input"); swap.type = "file"; swap.accept = input.accept; swap.hidden = true; holder.after(swap);

    function setFile(file) {
      if (!file) return false;
      if (!TYPES.includes(file.type)) { showToast("Only JPG, PNG or WebP pictures are allowed."); return false; }
      if (file.size > MAX) { showToast("That picture is over 5MB. Choose a smaller one."); return false; }
      const dt = new DataTransfer(); dt.items.add(file); input.files = dt.files; return true;
    }
    function render() {
      if (url) { URL.revokeObjectURL(url); url = ""; }
      const file = input.files[0];
      if (!file) { holder.innerHTML = ""; input.hidden = false; return; }
      url = URL.createObjectURL(file); input.hidden = true;
      holder.innerHTML = `<div class="fp-card"><button type="button" class="fp-thumb" data-fp-view aria-label="Enlarge picture"><img src="${url}" alt="Chosen picture"></button>
        <div class="fp-info"><strong>${escapeHTML(file.name.length > 26 ? file.name.slice(0, 23) + "…" : file.name)}</strong><small>${kb(file.size)}</small>
        <div class="fp-btns"><button type="button" class="fp-replace" data-fp-replace>Replace</button><button type="button" class="fp-remove" data-fp-remove>Remove</button></div></div></div>`;
    }
    input.addEventListener("change", () => { const f = input.files[0]; if (f && !setFile(f)) input.value = ""; render(); });
    swap.addEventListener("change", () => { const f = swap.files[0]; swap.value = ""; if (f && setFile(f)) render(); });
    holder.addEventListener("click", e => {
      if (e.target.closest("[data-fp-replace]")) swap.click();
      else if (e.target.closest("[data-fp-remove]")) { input.value = ""; render(); }
      else if (e.target.closest("[data-fp-view]") && url) openViewer([url], 0, "Picture");
    });
    input.form?.addEventListener("reset", () => setTimeout(render, 0));
    render();
  }
  window.attachFilePreview = attach;
  document.addEventListener("DOMContentLoaded", () => {
    attach(document.getElementById("dispute-photo1"), document.getElementById("dispute-preview1"));
    attach(document.getElementById("dispute-photo2"), document.getElementById("dispute-preview2"));
  });
})();
