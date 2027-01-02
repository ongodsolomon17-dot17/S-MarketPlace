/* Posting a new product happens in the background: the form closes, the product shows at the top of My products with a
   progress ring, and it only goes live once every picture is uploaded and the product is saved. Kept in memory only, so
   closing the tab mid-upload loses it (we warn before that happens). */
(() => {
  const jobs = [];
  let nextId = 1;
  const esc = v => (typeof escapeHTML === "function" ? escapeHTML(v) : String(v));

  const busy = () => jobs.some(j => j.status === "uploading");
  window.addEventListener("beforeunload", event => { if (busy()) { event.preventDefault(); event.returnValue = ""; } });

  function cardHTML(job) {
    const failed = job.status === "failed";
    const pct = Math.max(0, Math.min(100, Math.round(job.pct)));
    const thumb = job.thumb ? `<img src="${esc(job.thumb)}" alt="">` : '<span aria-hidden="true">▧</span>';
    return `<article class="posting-card${failed ? " is-failed" : ""}" data-posting="${job.id}">
      <div class="posting-thumb">${thumb}</div>
      <div class="posting-info"><strong>${esc(job.data.name)}</strong>
        <span class="posting-state" role="status">${failed ? esc(job.error || "Could not post.") + " Your details are kept." : `Posting… ${pct}%`}</span>
        <div class="posting-bar" aria-hidden="true"><i style="width:${failed ? 100 : pct}%"></i></div>
        <div class="posting-actions">${failed ? '<button type="button" class="primary-button" data-posting-retry>Retry</button><button type="button" class="outline-button" data-posting-remove>Remove</button>' : '<button type="button" class="outline-button" data-posting-cancel>Cancel</button>'}</div>
      </div>
      <div class="posting-ring" style="--p:${failed ? 0 : pct}" aria-hidden="true"><b>${failed ? "!" : pct + "%"}</b></div>
    </article>`;
  }

  /* Draw the pending cards above the real product lists (called at the end of renderOwnedProducts). */
  window.decoratePostingCards = function () {
    ["trader-own-products", "trader-management-products"].forEach(id => {
      const target = document.getElementById(id); if (!target) return;
      target.querySelectorAll(".posting-card").forEach(n => n.remove());
      if (!jobs.length) return;
      if (!target.querySelector(".owned-product-card, .listed-product")) [...target.children].forEach(n => n.remove());   // hide the "no products yet" text while one is posting
      target.insertAdjacentHTML("afterbegin", jobs.map(cardHTML).join(""));
    });
  };

  function paint(job) {            // update only this job's card so the list does not flicker
    document.querySelectorAll(`[data-posting="${job.id}"]`).forEach(card => card.outerHTML = cardHTML(job));
  }
  function refreshLists() { if (typeof renderOwnedProducts === "function") renderOwnedProducts(); }

  async function run(job) {
    job.status = "uploading"; job.error = ""; job.pct = Math.max(job.pct, 1); paint(job);
    const pending = job.photos.filter(p => p.blob);
    const total = pending.reduce((n, p) => n + p.blob.size, 0) || 1;
    let done = 0;
    try {
      for (const photo of pending) {
        const size = photo.blob.size;
        photo.url = await uploadPicture(photo.blob, "photo.jpg", {
          holder: job.holder = {},
          onProgress: (loaded, all) => { job.pct = (done + size * (loaded / (all || 1))) / total * 92; paint(job); }
        });
        delete photo.blob; done += size; job.pct = done / total * 92; paint(job);
      }
      job.pct = 96; paint(job);
      const urls = job.photos.map(p => p.url).filter(Boolean);
      const body = { ...job.data, image: urls[0] || "", extra_images: urls.slice(1) };
      const result = await apiRequest("/api/trader/products", { method: "POST", body: JSON.stringify(body) });
      job.pct = 100; paint(job);
      jobs.splice(jobs.indexOf(job), 1);
      showToast(result.message || "Product posted.");
      if (typeof loadOwnedProducts === "function") loadOwnedProducts();
      if (typeof loadCategoryChips === "function") loadCategoryChips();
      if (typeof loadHome === "function") loadHome();
      if (typeof loadTraders === "function") loadTraders();
    } catch (error) {
      if (error.cancelled) return;
      job.status = "failed"; job.error = error.message || "Could not post."; paint(job);
    }
  }

  window.startProductPosting = function (data, photos) {
    const first = photos.find(p => p.blob || p.url);
    const job = { id: nextId++, data, photos, pct: 0, status: "uploading", error: "", holder: null,
      thumb: first ? (first.blob ? URL.createObjectURL(first.blob) : (typeof imageURL === "function" ? imageURL(first.url) : first.url)) : "" };
    jobs.unshift(job);
    if (typeof showPage === "function") showPage("trader-products");      // take the trader to the list where the card shows
    refreshLists();
    showToast("Posting your product… you can keep using the app.");
    run(job);
  };

  document.addEventListener("click", event => {
    const card = event.target.closest?.("[data-posting]"); if (!card) return;
    const job = jobs.find(j => j.id === Number(card.dataset.posting)); if (!job) return;
    if (event.target.closest("[data-posting-retry]")) run(job);
    else if (event.target.closest("[data-posting-cancel]")) { job.holder?.abort?.(); job.status = "failed"; jobs.splice(jobs.indexOf(job), 1); refreshLists(); showToast("Posting cancelled."); }
    else if (event.target.closest("[data-posting-remove]")) { jobs.splice(jobs.indexOf(job), 1); refreshLists(); }
  });
})();
