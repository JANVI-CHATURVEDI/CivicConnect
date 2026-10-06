/* Per-report quick-view overlay. Versioned (?v=) so fixes reach browsers. */
(function () {
  var backdrop = document.getElementById("ccOverlay");
  var card = document.getElementById("ccOverlayCard");
  if (!backdrop || !card || backdrop.dataset.wired) return;
  backdrop.dataset.wired = "1";

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function lockScroll(on) {
    document.body.style.overflow = on ? "hidden" : "";
    document.documentElement.style.overflow = on ? "hidden" : "";
  }

  /* Belt and suspenders: enforce geometry inline so no stale stylesheet can drift it. */
  function enforceGeometry() {
    backdrop.style.position = "fixed";
    backdrop.style.inset = "0";
    backdrop.style.zIndex = "400";
    card.style.position = "fixed";
    card.style.top = "50%";
    card.style.left = "50%";
    card.style.transform = "translate(-50%, -50%)";
    card.style.margin = "0";
    card.style.width = "min(540px, calc(100vw - 40px))";
    card.style.maxHeight = "calc(100vh - 40px)";
  }

  function close() {
    backdrop.classList.remove("open");
    lockScroll(false);
  }

  function render(d) {
    var img = d.image_url ? '<img class="cc-overlay-img" src="' + esc(d.image_url) + '" alt="">' : "";
    var chips = [d.category_display, d.priority_display, d.department, d.state_display]
      .filter(Boolean).map(function (c) { return "<span>" + esc(c) + "</span>"; }).join("");
    var meta = [d.created_at ? "Filed " + esc(d.created_at) : "",
      (d.upvotes != null ? d.upvotes + (d.upvotes === 1 ? " upvote" : " upvotes") : ""),
      (d.rating ? "Rated " + esc(d.rating) + "/5" : "")].filter(Boolean).join(" · ");
    card.innerHTML =
      '<div class="cc-overlay-band"><span class="cc-id">Report #' + esc(d.id) + '</span>' +
      '<span class="cc-overlay-pill ' + esc(d.status) + '">' + esc(d.status_display) + '</span>' +
      '<button class="cc-overlay-close" data-overlay-close aria-label="Close">✕</button></div>' +
      '<div class="cc-overlay-scroll">' +
      img +
      '<div class="cc-overlay-body"><h3>' + esc(d.title) + '</h3>' +
      (chips ? '<div class="cc-overlay-chips">' + chips + "</div>" : "") +
      (d.address ? '<p class="cc-overlay-addr">' + esc(d.address) + "</p>" : "") +
      (d.description ? '<p class="cc-overlay-desc">' + esc(d.description) + "</p>" : "") +
      (meta ? '<p class="cc-overlay-meta">' + meta + "</p>" : "") +
      '<div class="cc-overlay-actions"><a class="cc-overlay-open" href="' + esc(d.detail_url) + '">Open full page →</a><button type="button" class="cc-overlay-close-btn" data-overlay-close>Close</button></div></div></div>';
  }

  function fail(message, login) {
    card.innerHTML = '<div class="cc-overlay-band"><span class="cc-id">Report</span>' +
      '<button class="cc-overlay-close" data-overlay-close aria-label="Close">✕</button></div>' +
      '<div class="cc-overlay-error"><p>' + esc(message) + "</p>" +
      (login ? '<p><a href="/login/">Log in to view →</a></p>' : "") +
      '<p><button type="button" class="cc-overlay-close-btn" data-overlay-close>Close</button></p></div>';
  }

  async function open(id) {
    card.innerHTML = '<div class="cc-overlay-error"><p>Loading…</p></div>';
    backdrop.classList.add("open");
    enforceGeometry();
    lockScroll(true);
    try {
      var resp = await fetch("/reports/" + encodeURIComponent(id) + "/summary/", {
        headers: { "X-Requested-With": "XMLHttpRequest" },
      });
      if (resp.status === 403) { fail("You don't have access to that report.", false); return; }
      if (!resp.ok) { fail("That report could not be found.", false); return; }
      var ct = resp.headers.get("content-type") || "";
      if (ct.indexOf("application/json") === -1) { fail("Log in to view this report.", true); return; }
      render(await resp.json());
    } catch (e) {
      fail("Could not load that report. Check your connection.", false);
    }
    var btn = card.querySelector("[data-overlay-close]");
    if (btn) btn.focus();
  }

  document.addEventListener("click", function (e) {
    if (e.target.closest("[data-overlay-close]") || e.target === backdrop) { close(); return; }
    var t = e.target.closest("[data-report-overlay]");
    if (!t) return;
    if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    open(t.getAttribute("data-report-overlay"));
  });
  document.addEventListener("keydown", function (e) {
    if (e.key === "Escape" && backdrop.classList.contains("open")) close();
  });
})();
