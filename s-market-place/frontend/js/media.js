"use strict";
/* ============================================================================
   media.js — pictures:
     • the cropper (drag to move, pinch or slide to zoom)
     • the full-screen viewer (swipe, arrows, keyboard)
     • the swipeable gallery on an opened product
     • the photo pickers in the product / deal pop-ups (40px previews)
   ============================================================================ */

const MAX_EXTRA_PHOTOS = 4;
const MAX_PICTURE_BYTES = 5 * 1024 * 1024;
const PICTURE_TYPES = ["image/png", "image/jpeg", "image/webp"];

/** Shrink a picture to at most `maxSide` pixels and save it as WebP (about 30% smaller than JPEG), so pages load fast.
    Returns the original if shrinking fails or would not make it smaller. */
async function optimisePicture(blob, maxSide = 1000) {
  try {
    if (!blob || !/^image\/(jpeg|png)$/.test(blob.type) || typeof createImageBitmap !== "function") return blob;
    const bitmap = await createImageBitmap(blob);
    const scale = Math.min(1, maxSide / Math.max(bitmap.width, bitmap.height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(bitmap.width * scale));
    canvas.height = Math.max(1, Math.round(bitmap.height * scale));
    canvas.getContext("2d").drawImage(bitmap, 0, 0, canvas.width, canvas.height);
    if (bitmap.close) bitmap.close();
    const out = await new Promise(resolve => canvas.toBlob(resolve, "image/webp", 0.85));
    return out && out.type === "image/webp" && out.size < blob.size ? out : blob;
  } catch (_) { return blob; }
}

/** Upload one picture and return its https address. */
async function uploadPicture(blob, name = "photo.jpg", progress = null) {
  const body = new FormData();
  const smaller = await optimisePicture(blob);
  body.append("image", smaller, smaller === blob ? (blob.name || name) : name.replace(/\.\w+$/, "") + ".webp");
  return (await apiRequest("/api/upload-image", { method: "POST", body, ...(progress ? { onUploadProgress: progress.onProgress, signalHolder: progress.holder } : {}) })).url;
}

/* ----------------------------------------------------------------------------
   Cropper
   cropPicture(fileOrUrl, options) resolves with:
     a new JPEG Blob   – the cropped picture
     the original File – "Keep whole picture" (only offered for files)
     null              – cancelled
   ---------------------------------------------------------------------------- */
function cropPicture(source, { aspect = null, title = "Crop photo", allowWhole = true, ai = null } = {}) {
  return new Promise((resolve, reject) => {
    const fromFile = typeof source !== "string";
    const url = fromFile ? URL.createObjectURL(source) : source;
    const image = new Image();
    if (!fromFile) image.crossOrigin = "anonymous";       // needed to read a saved picture back from Cloudinary
    const release = () => { if (fromFile) URL.revokeObjectURL(url); };
    image.onerror = () => { release(); reject(new Error(fromFile ? "That file is not a picture we can open." : "This picture can't be cropped. Upload it from your device instead.")); };
    image.onload = () => showCropper(image, { aspect, title, allowWhole: allowWhole && fromFile, ai }, result => {
      release();
      resolve(result === "whole" ? source : result);
    });
    image.src = fromFile ? url : url + (url.includes("?") ? "&" : "?") + "crop=1";   // avoid a cached copy loaded without permission
  });
}

function showCropper(image, { aspect, title, allowWhole, ai }, done) {
  const MAX_SIDE = 3000;                                   // the working copy is kept below this so a huge photo cannot exhaust a phone's memory
  const original = image;
  const ratioList = aspect ? [] : [["Square", 1], ["4 : 3", 4 / 3], ["3 : 4", 3 / 4], ["16 : 9", 16 / 9], ["Original", 0]];
  let ratio = aspect || 1, ratioIndex = 0;
  const canAI = Boolean(ai && typeof StechAI !== "undefined" && typeof currentUser !== "undefined" && currentUser && currentUser.role === "trader");

  /* The working picture is a canvas, so rotate and flip are real changes to the pixels that are saved. */
  let work = document.createElement("canvas");
  function loadWork(source) {
    const shrink = Math.min(1, MAX_SIDE / Math.max(source.naturalWidth || source.width, source.naturalHeight || source.height));
    work = document.createElement("canvas");
    work.width = Math.max(1, Math.round((source.naturalWidth || source.width) * shrink));
    work.height = Math.max(1, Math.round((source.naturalHeight || source.height) * shrink));
    const context = work.getContext("2d"); context.imageSmoothingQuality = "high";
    context.drawImage(source, 0, 0, work.width, work.height);
  }
  loadWork(original);
  if (!aspect) ratioList[4][1] = work.width / work.height;
  const transform = draw => {                              // draw(context, w, h) onto a new canvas; `swap` for quarter turns
    const next = document.createElement("canvas");
    return { next, run(w, h) { next.width = w; next.height = h; const c = next.getContext("2d"); c.imageSmoothingQuality = "high"; draw(c, w, h); work = next; } };
  };

  const root = document.createElement("div");
  root.className = "crop-overlay";
  root.setAttribute("role", "dialog");
  root.setAttribute("aria-modal", "true");
  root.setAttribute("aria-label", title);
  const icon = d => `<svg viewBox="0 0 24 24" aria-hidden="true" class="crop-ico"><path d="${d}" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>`;
  root.innerHTML = `
    <div class="crop-card">
      <div class="crop-head">
        <div><h2>${escapeHTML(title)}</h2><p class="muted">Drag to move. Pinch, scroll or use the slider to zoom.</p></div>
        ${canAI ? `<button type="button" class="stech-ai-trigger" id="stechAiButton" data-crop-ai aria-label="Open Stech AI"><img src="icons/stech-ai-icon.png" alt="" width="44" height="44"><span>Stech AI</span></button>` : ""}
      </div>
      <div class="crop-stage" tabindex="0" aria-label="Picture position. Use the arrow keys to move it, plus and minus to zoom.">
        <div class="crop-grid" aria-hidden="true"></div>
      </div>
      ${ratioList.length ? `<div class="crop-ratios">${ratioList.map(([label], i) => `<button type="button" class="chip${i === 0 ? " is-active" : ""}" data-ratio="${i}">${label}</button>`).join("")}</div>` : ""}
      <div class="crop-tools">
        <button type="button" data-crop-op="left" aria-label="Rotate left" title="Rotate left">${icon("M3 12a9 9 0 109-9 9 9 0 00-6.5 3L3 9M3 4v5h5")}<span>Left</span></button>
        <button type="button" data-crop-op="right" aria-label="Rotate right" title="Rotate right">${icon("M21 12a9 9 0 11-9-9 9 9 0 016.500 3L21 9M21 4v5h-5")}<span>Right</span></button>
        <button type="button" data-crop-op="flip" aria-label="Flip" title="Flip">${icon("M12 3v18M8 7L3 12l5 5V7zm8 0l5 5-5 5V7z")}<span>Flip</span></button>
        <button type="button" data-crop-op="grid" aria-label="Show grid" title="Grid" aria-pressed="false">${icon("M3 3h18v18H3zM9 3v18M15 3v18M3 9h18M3 15h18")}<span>Grid</span></button>
        <button type="button" data-crop-op="reset" aria-label="Start over" title="Start over">${icon("M4 4v6h6M20 20v-6h-6M20 10A8 8 0 006 6.300L4 10m16 4l-2 3.700A8 8 0 014 14")}<span>Reset</span></button>
      </div>
      <div class="crop-zoom">
        <button type="button" class="crop-step" data-zoom-step="-0.25" aria-label="Zoom out">−</button>
        <input type="range" min="1" max="4" step="0.01" value="1" aria-label="Zoom">
        <button type="button" class="crop-step" data-zoom-step="0.25" aria-label="Zoom in">+</button>
        <span class="crop-zoom-value">100%</span>
      </div>
      <p class="crop-size muted" aria-live="polite"></p>
      <div class="crop-actions">
        <button type="button" class="primary-button" data-crop-use>Use cropped photo</button>
        ${allowWhole ? '<button type="button" class="outline-button" data-crop-whole>Keep whole photo</button>' : ""}
        <button type="button" class="text-button" data-crop-cancel>Cancel</button>
      </div>
    </div>`;
  document.body.appendChild(root);

  const stage = root.querySelector(".crop-stage");
  const slider = root.querySelector(".crop-zoom input");
  const zoomText = root.querySelector(".crop-zoom-value");
  const sizeText = root.querySelector(".crop-size");
  const gridButton = root.querySelector('[data-crop-op="grid"]');
  let width = 0, height = 0, base = 1, scale = 1, x = 0, y = 0, showGrid = false;
  const aiUrls = [];

  function show() {                                        // (re)attach the working canvas to the frame
    stage.querySelector("canvas")?.remove();
    work.className = "crop-work";
    stage.prepend(work);
  }
  function clamp() {
    x = Math.min(0, Math.max(width - work.width * scale, x));
    y = Math.min(0, Math.max(height - work.height * scale, y));
    work.style.width = `${work.width * scale}px`;
    work.style.height = `${work.height * scale}px`;
    work.style.transform = `translate(${x}px, ${y}px)`;
    zoomText.textContent = `${Math.round((scale / base) * 100)}%`;
    const out = outputSize();
    sizeText.textContent = `Photo size: ${out.w} × ${out.h} px`;
  }
  function outputSize() {
    const sw = width / scale, sh = height / scale;
    const shrink = Math.min(1, 1200 / Math.max(sw, sh));
    return { sw, sh, shrink, w: Math.max(1, Math.round(sw * shrink)), h: Math.max(1, Math.round(sh * shrink)) };
  }
  function layout() {
    const maxWidth = Math.min(root.querySelector(".crop-card").clientWidth - 32, 560);
    const maxHeight = Math.max(180, window.innerHeight * (window.innerWidth < 600 ? 0.38 : 0.5));
    width = Math.min(maxWidth, maxHeight * ratio);
    height = width / ratio;
    stage.style.width = `${width}px`;
    stage.style.height = `${height}px`;
    base = Math.max(width / work.width, height / work.height);   // the smallest size that still fills the frame
    scale = base;
    slider.value = "1";
    x = (width - work.width * scale) / 2;
    y = (height - work.height * scale) / 2;
    clamp();
  }
  function setRatioFromWork() { if (!aspect && ratioIndex === ratioList.length - 1) ratio = work.width / work.height; }
  function zoomTo(factor, cx = width / 2, cy = height / 2) {
    const next = base * Math.min(4, Math.max(1, factor));
    x = cx - (cx - x) * (next / scale);
    y = cy - (cy - y) * (next / scale);
    scale = next;
    slider.value = String(scale / base);
    clamp();
  }

  const pointers = new Map();
  let pinch = 0;
  const distance = () => { const [a, b] = [...pointers.values()]; return Math.hypot(a.x - b.x, a.y - b.y); };
  stage.addEventListener("pointerdown", event => {
    event.preventDefault();
    stage.setPointerCapture(event.pointerId);
    pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
    stage.classList.add("is-moving");
    if (pointers.size === 2) pinch = distance();
  });
  stage.addEventListener("pointermove", event => {
    const last = pointers.get(event.pointerId);
    if (!last) return;
    const now = { x: event.clientX, y: event.clientY };
    pointers.set(event.pointerId, now);
    if (pointers.size === 2) {
      const next = distance();
      if (pinch) zoomTo((scale / base) * (next / pinch));
      pinch = next;
    } else {
      x += now.x - last.x;
      y += now.y - last.y;
      clamp();
    }
  });
  ["pointerup", "pointercancel"].forEach(name => stage.addEventListener(name, event => { pointers.delete(event.pointerId); pinch = 0; if (!pointers.size) stage.classList.remove("is-moving"); }));
  stage.addEventListener("wheel", event => {
    event.preventDefault();
    const box = stage.getBoundingClientRect();
    zoomTo((scale / base) * (event.deltaY < 0 ? 1.08 : 0.92), event.clientX - box.left, event.clientY - box.top);   // zoom toward the pointer
  }, { passive: false });
  stage.addEventListener("dblclick", () => zoomTo(scale / base > 1.05 ? 1 : 2));
  stage.addEventListener("keydown", event => {
    if (event.key === "+" || event.key === "=") { event.preventDefault(); zoomTo(scale / base + 0.2); return; }
    if (event.key === "-") { event.preventDefault(); zoomTo(scale / base - 0.2); return; }
    const move = { ArrowLeft: [12, 0], ArrowRight: [-12, 0], ArrowUp: [0, 12], ArrowDown: [0, -12] }[event.key];
    if (!move) return;
    event.preventDefault();
    x += move[0]; y += move[1]; clamp();
  });
  slider.addEventListener("input", () => zoomTo(Number(slider.value)));

  const onKey = event => { if (event.key === "Escape" && !document.querySelector(".sai-modal")) { event.stopPropagation(); finish(null); } };
  document.addEventListener("keydown", onKey, true);
  window.addEventListener("resize", layout);
  function finish(result) {
    document.removeEventListener("keydown", onKey, true);
    window.removeEventListener("resize", layout);
    aiUrls.forEach(url => URL.revokeObjectURL(url));
    root.remove();
    done(result);
  }

  /** The framed part of the working picture, as it will be saved. */
  function renderCrop(type = "image/jpeg", quality = 0.9) {
    const out = outputSize();
    const canvas = document.createElement("canvas");
    canvas.width = out.w; canvas.height = out.h;
    const context = canvas.getContext("2d");
    context.imageSmoothingQuality = "high";
    context.fillStyle = "#fff";                            // JPEG has no transparency
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.drawImage(work, -x / scale, -y / scale, out.sw, out.sh, 0, 0, canvas.width, canvas.height);
    return new Promise(resolve => canvas.toBlob(resolve, type, quality));
  }

  function operate(op) {
    if (op === "left" || op === "right") {
      const t = transform((c, w, h) => { c.translate(w / 2, h / 2); c.rotate((op === "left" ? -1 : 1) * Math.PI / 2); c.drawImage(work, -work.width / 2, -work.height / 2); });
      t.run(work.height, work.width);
    } else if (op === "flip") {
      const t = transform((c, w) => { c.translate(w, 0); c.scale(-1, 1); c.drawImage(work, 0, 0); });
      t.run(work.width, work.height);
    } else if (op === "reset") {
      loadWork(original);
      ratioIndex = 0; ratio = aspect || 1;
      root.querySelectorAll("[data-ratio]").forEach((chip, i) => chip.classList.toggle("is-active", i === 0));
    } else if (op === "grid") {
      showGrid = !showGrid;
      stage.classList.toggle("show-grid", showGrid);
      gridButton.setAttribute("aria-pressed", String(showGrid));
      return;
    }
    setRatioFromWork(); show(); layout();
  }

  async function openAI() {
    const blob = await renderCrop("image/jpeg", 0.92);
    if (!blob) return;
    StechAI.open({
      blob,
      onUse: ({ url: resultUrl }) => {                     // the AI picture comes back INTO the cropper, so it can still be framed before it is used
        const next = new Image();
        next.crossOrigin = "anonymous";                    // Cloudinary pictures can be read back for cropping
        next.onload = () => { loadWork(next); setRatioFromWork(); show(); layout(); showToast("AI photo loaded. Adjust the crop, then tap Use cropped photo."); };
        next.onerror = () => showToast("That AI photo could not be opened. Your original is unchanged.");
        next.src = resultUrl;
      },
    });
  }

  root.addEventListener("click", event => {
    const choice = event.target.closest("[data-ratio]");
    if (choice) {
      ratioIndex = Number(choice.dataset.ratio);
      ratio = ratioList[ratioIndex][1];
      root.querySelectorAll("[data-ratio]").forEach(chip => chip.classList.toggle("is-active", chip === choice));
      event.stopPropagation();                         // these look like category chips: don't let the home page react
      layout();
      return;
    }
    const op = event.target.closest("[data-crop-op]");
    if (op) { operate(op.dataset.cropOp); return; }
    const stepButton = event.target.closest("[data-zoom-step]");
    if (stepButton) { zoomTo(scale / base + Number(stepButton.dataset.zoomStep)); return; }
    if (event.target.closest("[data-crop-ai]")) { openAI(); return; }
    if (event.target.closest("[data-crop-cancel]")) { finish(null); return; }
    if (event.target.closest("[data-crop-whole]")) { finish("whole"); return; }
    if (event.target.closest("[data-crop-use]")) renderCrop().then(blob => finish(blob));
  });

  show();
  layout();
  stage.focus({ preventScroll: true });
}

/** Check a chosen file, then offer to crop it. Returns a Blob / File, or null (cancelled or refused). */
async function prepareChosenFile(file, options) {
  if (!file) return null;
  if (!PICTURE_TYPES.includes(file.type)) { showToast("Only JPG, PNG or WebP pictures are allowed."); return null; }
  try {
    const result = await cropPicture(file, options);
    if (result && result.size > MAX_PICTURE_BYTES) { showToast("That photo is over 5MB. Crop it to make it smaller."); return null; }
    return result;
  } catch (error) {
    showToast(error.message);
    return null;
  }
}

/* ----------------------------------------------------------------------------
   Full-screen viewer
   ---------------------------------------------------------------------------- */
function openViewer(images, start = 0, label = "Photo") {
  if (!images.length) return;
  let index = Math.min(Math.max(0, start), images.length - 1);
  const previousFocus = document.activeElement;
  const root = document.createElement("div");
  root.className = "viewer-overlay";
  root.setAttribute("role", "dialog");
  root.setAttribute("aria-modal", "true");
  root.setAttribute("aria-label", label);
  root.innerHTML = `
    <button type="button" class="viewer-close" data-viewer-close aria-label="Close">×</button>
    <img alt="">
    ${images.length > 1 ? `
      <button type="button" class="viewer-arrow is-prev" data-viewer-step="-1" aria-label="Previous photo">‹</button>
      <button type="button" class="viewer-arrow is-next" data-viewer-step="1" aria-label="Next photo">›</button>
      <span class="viewer-count" aria-live="polite"></span>` : ""}`;
  document.body.appendChild(root);
  const picture = root.querySelector("img");
  function show() {
    picture.src = images[index];
    picture.alt = `${label} ${index + 1} of ${images.length}`;
    const count = root.querySelector(".viewer-count");
    if (count) count.textContent = `${index + 1} / ${images.length}`;
  }
  function step(by) { index = (index + by + images.length) % images.length; show(); }
  function close() {
    document.removeEventListener("keydown", onKey, true);
    root.remove();
    previousFocus?.focus?.({ preventScroll: true });
  }
  function onKey(event) {
    if (event.key === "Escape") { event.stopPropagation(); close(); }
    else if (event.key === "ArrowLeft" && images.length > 1) step(-1);
    else if (event.key === "ArrowRight" && images.length > 1) step(1);
  }
  let startX = null;
  root.addEventListener("touchstart", event => { startX = event.touches.length === 1 ? event.touches[0].clientX : null; }, { passive: true });
  root.addEventListener("touchend", event => {
    if (startX === null || images.length < 2) return;
    const moved = event.changedTouches[0].clientX - startX;
    if (Math.abs(moved) > 45) step(moved < 0 ? 1 : -1);
    startX = null;
  });
  root.addEventListener("click", event => {
    event.stopPropagation();
    const arrow = event.target.closest("[data-viewer-step]");
    if (arrow) step(Number(arrow.dataset.viewerStep));
    else if (event.target.closest("[data-viewer-close]") || event.target === root) close();
  });
  document.addEventListener("keydown", onKey, true);
  show();
  root.querySelector(".viewer-close").focus({ preventScroll: true });
}

/* ----------------------------------------------------------------------------
   The gallery on an opened product (swipe, or tap the arrows)
   ---------------------------------------------------------------------------- */
/** All pictures of a product as usable addresses, main picture first. */
function productImages(product) {
  return [product.image, ...(product.extra_images || [])].filter(Boolean).map(imageURL);
}

function galleryHTML(product) {
  const images = productImages(product);
  if (!images.length) return '<div class="image-placeholder">✦<small>No photo</small></div>';
  const slides = images.map((url, i) =>
    `<button type="button" class="gallery-slide" data-gallery-view="${i}" aria-label="Enlarge photo ${i + 1}">
       <img src="${escapeHTML(url)}" alt="${escapeHTML(product.name)}${images.length > 1 ? `, photo ${i + 1}` : ""}" ${i ? 'loading="lazy"' : ""}>
     </button>`).join("");
  return `
    <div class="gallery${images.length > 1 ? " has-many" : ""}" data-gallery>
      <div class="gallery-track">${slides}</div>
      ${images.length > 1 ? `
        <button type="button" class="gallery-arrow is-prev" data-gallery-step="-1" aria-label="Previous photo">‹</button>
        <button type="button" class="gallery-arrow is-next" data-gallery-step="1" aria-label="Next photo">›</button>
        <span class="gallery-count">1 / ${images.length}</span>` : ""}
    </div>`;
}

function galleryIndex(track) {
  return Math.round(track.scrollLeft / Math.max(1, track.clientWidth));
}

document.addEventListener("click", event => {
  const arrow = event.target.closest?.("[data-gallery-step]");
  if (arrow) {
    const track = arrow.closest("[data-gallery]").querySelector(".gallery-track");
    const total = track.children.length;
    const next = (galleryIndex(track) + Number(arrow.dataset.galleryStep) + total) % total;
    track.scrollTo({ left: next * track.clientWidth, behavior: "smooth" });
    return;
  }
  const slide = event.target.closest?.("[data-gallery-view]");
  if (slide) {
    const images = [...slide.parentElement.querySelectorAll("img")].map(img => img.src);
    openViewer(images, Number(slide.dataset.galleryView), "Product photo");
  }
});

// "2 / 5" follows the swipe. Scroll events don't bubble, so listen on the way down.
document.addEventListener("scroll", event => {
  const track = event.target;
  if (!track.classList?.contains("gallery-track")) return;
  const count = track.parentElement.querySelector(".gallery-count");
  if (count) count.textContent = `${galleryIndex(track) + 1} / ${track.children.length}`;
}, true);

/* ----------------------------------------------------------------------------
   Photo pickers in the pop-ups
   A "photo" is { url } (already saved) or { blob, preview } (chosen, not uploaded yet).
   ---------------------------------------------------------------------------- */
const savedPhoto = url => (url ? { url } : null);
const chosenPhoto = blob => ({ blob, preview: URL.createObjectURL(blob) });
const photoSrc = photo => photo.preview || imageURL(photo.url);

/** Upload a chosen photo (only once, even if saving has to be retried) and return its address. */
async function photoURL(photo) {
  if (!photo) return "";
  if (photo.blob) {
    photo.url = await uploadPicture(photo.blob);
    delete photo.blob;
  }
  return photo.url;
}

/** One 40px preview with its actions. `slot` says which picture it is. */
function photoThumbHTML(photo, slot, label) {
  return `
    <div class="photo-thumb">
      <button type="button" class="photo-preview" data-photo-view="${slot}" aria-label="Enlarge ${label}">
        <img src="${escapeHTML(photoSrc(photo))}" alt="${label}" width="40" height="40">
      </button>
      <div class="photo-tools">
        <button type="button" class="photo-replace" data-photo-change="${slot}" aria-label="Replace ${label}" title="Replace this picture">Replace</button>
        <button type="button" data-photo-crop="${slot}" aria-label="Crop ${label}" title="Crop">✂</button>
        <button type="button" data-photo-remove="${slot}" aria-label="Remove ${label}" title="Remove">×</button>
      </div>
    </div>`;
}

/**
 * A picker for one main photo plus (optionally) up to four more.
 * `ids` names the elements in the pop-up: url, file, preview and, for extras, extraFile, extraPreview, extraCount.
 */
function createPhotoPicker(ids) {
  const el = name => document.getElementById(ids[name]);
  const state = { main: null, extras: [] };
  let changing = null;                     // the slot waiting for a replacement file

  const replacer = document.createElement("input");
  replacer.type = "file";
  replacer.accept = PICTURE_TYPES.join(",");
  replacer.hidden = true;
  el("preview").after(replacer);

  const aiOption = () => (ids.aiRef ? { ref: ids.aiRef } : null);   // only the MAIN photo of a product offers Stech AI
  const get = slot => (slot === "main" ? state.main : state.extras[Number(slot)]);
  function set(slot, photo) {
    if (slot === "main") { state.main = photo; el("url").value = photo && !photo.blob ? photo.url : ""; }
    else if (photo) state.extras[Number(slot)] = photo;
    else state.extras.splice(Number(slot), 1);
    render();
  }

  function render() {
    el("preview").innerHTML = state.main ? photoThumbHTML(state.main, "main", "main photo") : "";
    if (!ids.extraPreview) return;
    el("extraPreview").innerHTML = state.extras.map((photo, i) => photoThumbHTML(photo, i, `extra photo ${i + 1}`)).join("");
    el("extraCount").textContent = `${state.extras.length} of ${MAX_EXTRA_PHOTOS} added`;
    el("extraFile").disabled = state.extras.length >= MAX_EXTRA_PHOTOS;
  }

  el("file").addEventListener("change", async () => {
    const file = el("file").files[0];
    el("file").value = "";
    const blob = await prepareChosenFile(file, { title: "Main photo", ai: aiOption() });
    if (blob) set("main", chosenPhoto(blob));
  });
  el("url").addEventListener("input", () => { state.main = savedPhoto(el("url").value.trim()); render(); });

  if (ids.extraFile) {
    el("extraFile").addEventListener("change", async () => {
      const files = [...el("extraFile").files];
      el("extraFile").value = "";
      const room = MAX_EXTRA_PHOTOS - state.extras.length;
      if (files.length > room) showToast(`Only ${MAX_EXTRA_PHOTOS} extra photos are allowed.`);
      for (const [i, file] of files.slice(0, room).entries()) {
        const blob = await prepareChosenFile(file, { title: `Extra photo ${i + 1}` });
        if (blob && state.extras.length < MAX_EXTRA_PHOTOS) { state.extras.push(chosenPhoto(blob)); render(); }
      }
    });
  }

  replacer.addEventListener("change", async () => {
    const file = replacer.files[0], slot = changing;
    replacer.value = "";
    const blob = await prepareChosenFile(file, { title: "Change photo", ai: slot === "main" ? aiOption() : null });
    if (blob && slot !== null) set(slot, chosenPhoto(blob));
  });

  async function onClick(event) {
    const button = event.target.closest("[data-photo-view], [data-photo-change], [data-photo-crop], [data-photo-remove]");
    if (!button) return;
    event.preventDefault();
    const data = button.dataset;
    if (data.photoView !== undefined) {
      const all = [state.main, ...state.extras].filter(Boolean);
      openViewer(all.map(photoSrc), all.indexOf(get(data.photoView)), "Photo");
    } else if (data.photoChange !== undefined) {
      changing = data.photoChange;
      replacer.click();
    } else if (data.photoRemove !== undefined) {
      set(data.photoRemove, null);
    } else {
      const slot = data.photoCrop, photo = get(slot);
      try {
        const blob = await cropPicture(photo.blob ? new File([photo.blob], "photo.jpg", { type: photo.blob.type }) : photoSrc(photo), { allowWhole: false, ai: slot === "main" ? aiOption() : null });
        if (blob) set(slot, chosenPhoto(blob));
      } catch (error) { showToast(error.message); }
    }
  }
  el("preview").addEventListener("click", onClick);
  if (ids.extraPreview) el("extraPreview").addEventListener("click", onClick);

  return {
    state,
    /** The main photo: { blob } for a new one, { url } for one already saved, or null. */
    mainSource() {
      const photo = state.main; if (!photo) return null;
      return photo.blob ? { blob: photo.blob } : { url: imageURL(photo.url) };
    },
    /** Fill the picker with what is already saved (or nothing, for a new item). */
    load(main = "", extras = []) {
      changing = null;
      state.main = savedPhoto(main);
      state.extras = extras.filter(Boolean).map(savedPhoto);
      el("url").value = main || "";
      render();
    },
    /** Upload whatever is new and return { image, extra_images }. */
    async save() {
      const image = await photoURL(state.main);
      const extra = [];
      for (const photo of state.extras) extra.push(await photoURL(photo));
      return { image, extra_images: extra };
    }
  };
}
