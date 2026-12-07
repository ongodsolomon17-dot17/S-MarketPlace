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
async function uploadPicture(blob, name = "photo.jpg") {
  const body = new FormData();
  const smaller = await optimisePicture(blob);
  body.append("image", smaller, smaller === blob ? (blob.name || name) : name.replace(/\.\w+$/, "") + ".webp");
  return (await apiRequest("/api/upload-image", { method: "POST", body })).url;
}

/* ----------------------------------------------------------------------------
   Cropper
   cropPicture(fileOrUrl, options) resolves with:
     a new JPEG Blob   – the cropped picture
     the original File – "Keep whole picture" (only offered for files)
     null              – cancelled
   ---------------------------------------------------------------------------- */
function cropPicture(source, { aspect = null, title = "Crop photo", allowWhole = true } = {}) {
  return new Promise((resolve, reject) => {
    const fromFile = typeof source !== "string";
    const url = fromFile ? URL.createObjectURL(source) : source;
    const image = new Image();
    if (!fromFile) image.crossOrigin = "anonymous";       // needed to read a saved picture back from Cloudinary
    const release = () => { if (fromFile) URL.revokeObjectURL(url); };
    image.onerror = () => { release(); reject(new Error(fromFile ? "That file is not a picture we can open." : "This picture can't be cropped. Upload it from your device instead.")); };
    image.onload = () => showCropper(image, { aspect, title, allowWhole: allowWhole && fromFile }, result => {
      release();
      resolve(result === "whole" ? source : result);
    });
    image.src = fromFile ? url : url + (url.includes("?") ? "&" : "?") + "crop=1";   // avoid a cached copy loaded without permission
  });
}

function showCropper(image, { aspect, title, allowWhole }, done) {
  const ratios = aspect ? [] : [["Square", 1], ["4 : 3", 4 / 3], ["3 : 4", 3 / 4], ["Original", image.naturalWidth / image.naturalHeight]];
  let ratio = aspect || 1;
  const root = document.createElement("div");
  root.className = "crop-overlay";
  root.setAttribute("role", "dialog");
  root.setAttribute("aria-modal", "true");
  root.setAttribute("aria-label", title);
  root.innerHTML = `
    <div class="crop-card">
      <h2>${escapeHTML(title)}</h2>
      <p class="muted">Drag to move. Pinch or use the slider to zoom.</p>
      <div class="crop-stage" tabindex="0" aria-label="Picture position. Use the arrow keys to move it."></div>
      ${ratios.length ? `<div class="crop-ratios">${ratios.map(([label], i) => `<button type="button" class="chip${i === 0 ? " is-active" : ""}" data-ratio="${i}">${label}</button>`).join("")}</div>` : ""}
      <label class="crop-zoom">Zoom <input type="range" min="1" max="4" step="0.01" value="1"></label>
      <div class="crop-actions">
        <button type="button" class="primary-button" data-crop-use>Use cropped photo</button>
        ${allowWhole ? '<button type="button" class="outline-button" data-crop-whole>Keep whole photo</button>' : ""}
        <button type="button" class="text-button" data-crop-cancel>Cancel</button>
      </div>
    </div>`;
  document.body.appendChild(root);

  const stage = root.querySelector(".crop-stage");
  const slider = root.querySelector("input[type=range]");
  stage.appendChild(image);
  image.draggable = false;
  image.alt = "";
  let width = 0, height = 0, base = 1, scale = 1, x = 0, y = 0;

  function clamp() {
    x = Math.min(0, Math.max(width - image.naturalWidth * scale, x));
    y = Math.min(0, Math.max(height - image.naturalHeight * scale, y));
    image.style.width = `${image.naturalWidth * scale}px`;
    image.style.height = `${image.naturalHeight * scale}px`;
    image.style.transform = `translate(${x}px, ${y}px)`;
  }
  function layout() {
    const maxWidth = Math.min(root.querySelector(".crop-card").clientWidth - 32, 460);
    const maxHeight = Math.max(160, window.innerHeight * 0.45);
    width = Math.min(maxWidth, maxHeight * ratio);
    height = width / ratio;
    stage.style.width = `${width}px`;
    stage.style.height = `${height}px`;
    base = Math.max(width / image.naturalWidth, height / image.naturalHeight);   // the smallest size that still fills the frame
    scale = base;
    slider.value = "1";
    x = (width - image.naturalWidth * scale) / 2;
    y = (height - image.naturalHeight * scale) / 2;
    clamp();
  }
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
  ["pointerup", "pointercancel"].forEach(name => stage.addEventListener(name, event => { pointers.delete(event.pointerId); pinch = 0; }));
  stage.addEventListener("wheel", event => { event.preventDefault(); zoomTo((scale / base) * (event.deltaY < 0 ? 1.08 : 0.92)); }, { passive: false });
  stage.addEventListener("keydown", event => {
    const move = { ArrowLeft: [12, 0], ArrowRight: [-12, 0], ArrowUp: [0, 12], ArrowDown: [0, -12] }[event.key];
    if (!move) return;
    event.preventDefault();
    x += move[0]; y += move[1]; clamp();
  });
  slider.addEventListener("input", () => zoomTo(Number(slider.value)));

  const onKey = event => { if (event.key === "Escape") { event.stopPropagation(); finish(null); } };
  document.addEventListener("keydown", onKey, true);
  window.addEventListener("resize", layout);
  function finish(result) {
    document.removeEventListener("keydown", onKey, true);
    window.removeEventListener("resize", layout);
    root.remove();
    done(result);
  }

  root.addEventListener("click", event => {
    const choice = event.target.closest("[data-ratio]");
    if (choice) {
      ratio = ratios[Number(choice.dataset.ratio)][1];
      root.querySelectorAll("[data-ratio]").forEach(chip => chip.classList.toggle("is-active", chip === choice));
      event.stopPropagation();                         // these look like category chips: don't let the home page react
      layout();
      return;
    }
    if (event.target.closest("[data-crop-cancel]")) { finish(null); return; }
    if (event.target.closest("[data-crop-whole]")) { finish("whole"); return; }
    if (event.target.closest("[data-crop-use]")) {
      const sourceWidth = width / scale, sourceHeight = height / scale;
      const shrink = Math.min(1, 1200 / Math.max(sourceWidth, sourceHeight));
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(sourceWidth * shrink));
      canvas.height = Math.max(1, Math.round(sourceHeight * shrink));
      const context = canvas.getContext("2d");
      context.fillStyle = "#fff";                      // JPEG has no transparency
      context.fillRect(0, 0, canvas.width, canvas.height);
      context.drawImage(image, -x / scale, -y / scale, sourceWidth, sourceHeight, 0, 0, canvas.width, canvas.height);
      canvas.toBlob(blob => finish(blob), "image/jpeg", 0.9);
    }
  });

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
        <button type="button" data-photo-change="${slot}" aria-label="Change ${label}" title="Change">⟳</button>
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
    const blob = await prepareChosenFile(file, { title: "Main photo" });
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
    const blob = await prepareChosenFile(file, { title: "Change photo" });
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
        const blob = await cropPicture(photo.blob ? new File([photo.blob], "photo.jpg", { type: photo.blob.type }) : photoSrc(photo), { allowWhole: false });
        if (blob) set(slot, chosenPhoto(blob));
      } catch (error) { showToast(error.message); }
    }
  }
  el("preview").addEventListener("click", onClick);
  if (ids.extraPreview) el("extraPreview").addEventListener("click", onClick);

  return {
    state,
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
