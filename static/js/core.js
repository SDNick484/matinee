// Matinee — constants, shared state and helpers (api, esc, toast, cert and chip helpers).

  // ================================================================= Constants
  const FORMATS = {
    physical: ["4K UHD", "Blu-ray", "3D Blu-ray", "DVD", "VHS"],
    digital: ["Digital 4K", "Digital HD", "Digital SD"],
  };

  const SERVICES = [
    "Movies Anywhere",
    "Apple TV",
    "Fandango at Home",
    "Amazon",
    "Google Play",
    "Plex/Jellyfin",
    "Other",
  ];

  const TMDB_IMG_THUMB = "https://image.tmdb.org/t/p/w154";

  // Check if current URL path is within the admin section
  const isAdmin = location.pathname.startsWith("/admin");

  // ================================================================= State
  const state = {
    route: { path: "/", params: {}, query: new URLSearchParams() },
    // Bumped by handleRoute on every navigation. An async view render keeps the value it started with and stops
    // after an await once it has changed, so a late response never overwrites the view the user moved on to.
    routeSeq: 0,
    grid: {
      q: "",
      medium: [],
      quality: [],
      genre: [],
      rating: "",
      score: "",
      watched: "",
      kind: "",
      format: "",
      service: "",
      both: "",
      sort: "title",
      scrollY: 0,
      backFrom: null,   // the id of the title the list was reached from, until its row has taken focus
      lastHash: "#/",
      query: new URLSearchParams(),   // the list's own filters: they outlive the route while a title is open beside it
      titles: null,
      facets: null,
      loaded: false,
    },
    add: {
      q: "",
      results: [],
      error: null,
      loading: false,
      selectedMovie: null,
      ownedInfo: null,
    },
    // GET /admin/api/me, fetched once on admin load; null = unknown/failed (no Ask entry points).
    me: null,
    // GET /admin/api/people (editors only); [] for anonymous visitors or on any load error.
    people: [],
    // Promise from the one loadPeople() router.js starts for editors; detail awaits it (free once settled).
    peopleReady: null,
    // AI search thread, JS memory only (a reload clears it). thread alternates {q}/{a};
    // results[k] holds the hydrated rows for the k-th answer.
    ask: { thread: [], results: [], draft: "", busy: false, error: null, turnsLeft: null },
  };

  // ================================================================= Helpers
  function esc(s) {
    if (s == null) return "";
    return String(s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  // ================================================================= Menus
  // A .filter-popover holds a button and its .popover-menu. The menu goes in the browser's top layer (popover="manual"),
  // so no pane or scroller clips it: beside its button on a wide screen, a sheet at the foot of a phone (the CSS).
  const sheetQuery = window.matchMedia("(max-width: 767.98px)");

  function placeMenu(popover) {
    const menu = popover.querySelector(".popover-menu");
    if (!menu) return;
    ["left", "top", "maxHeight"].forEach((k) => { menu.style[k] = ""; });
    if (sheetQuery.matches) return;
    const at = popover.getBoundingClientRect();
    const gap = 6;
    const edge = 8;
    const below = window.innerHeight - at.bottom - gap - edge;
    const above = at.top - gap - edge;
    const up = menu.offsetHeight > below && above > below;
    menu.style.maxHeight = `${Math.max(120, Math.min(480, up ? above : below))}px`;
    menu.style.left = `${Math.max(edge, Math.min(at.left, document.documentElement.clientWidth - menu.offsetWidth - edge))}px`;
    menu.style.top = `${up ? at.top - gap - menu.offsetHeight : at.bottom + gap}px`;
  }

  // `again`: the same menu after a choice in it rebuilt the toolbar, so it is there at once instead of sliding in.
  function openPopover(popover, { again = false } = {}) {
    popover.classList.toggle("is-again", again);
    popover.classList.add("open");
    popover.querySelector("[aria-expanded]")?.setAttribute("aria-expanded", "true");
    const menu = popover.querySelector(".popover-menu");
    if (menu && menu.showPopover && !menu.matches(":popover-open")) menu.showPopover();
    placeMenu(popover);
  }

  // Closes every open filter popover (and forgets which one was open, so a rebuilt toolbar does not reopen it). Focus
  // that was in the menu goes back to its button.
  function closeFilterPopovers() {
    state.openPopoverId = null;
    document.querySelectorAll(".filter-popover.open").forEach((p) => {
      const btn = p.querySelector("[aria-expanded]");
      const menu = p.querySelector(".popover-menu");
      const hadFocus = menu && menu.contains(document.activeElement);
      p.classList.remove("open");
      btn?.setAttribute("aria-expanded", "false");
      if (menu && menu.hidePopover && menu.matches(":popover-open")) menu.hidePopover();
      if (hadFocus) btn?.focus({ preventScroll: true });
    });
  }

  const replaceOpenMenu = () => document.querySelectorAll(".filter-popover.open").forEach(placeMenu);
  window.addEventListener("resize", replaceOpenMenu);
  document.addEventListener("scroll", (e) => {
    if (!(e.target instanceof Element && e.target.closest(".popover-menu"))) replaceOpenMenu();
  }, true);
  // Over a phone's sheet, a tap outside only closes the sheet: it never reaches the row under the dimmed page.
  document.addEventListener("click", (e) => {
    const open = sheetQuery.matches && document.querySelector(".filter-popover.open");
    if (!open || !(e.target instanceof Element)) return;
    if (open.contains(e.target) && !e.target.closest("[data-close-menu]")) return;
    e.preventDefault();
    e.stopPropagation();
    closeFilterPopovers();
  }, true);

  // Inline handlers are not used (they would evaluate title text as script). Markup carries data attributes instead,
  // and one capture-phase listener on the document handles them (an <img> error does not bubble).
  //   data-poster-fallback="<title>" [data-poster-year="<year>"]: a failed poster becomes a .poster-ph placeholder.
  //   data-hide-on-error: a failed image is hidden. data-remove-on-error: a failed image is removed.
  //   data-reload: a click reloads the page.
  document.addEventListener("error", (ev) => {
    const img = ev.target;
    if (!(img instanceof HTMLImageElement)) return;
    if (img.hasAttribute("data-poster-fallback")) {
      const ph = document.createElement("div");
      ph.className = "poster-ph";
      ph.append(img.getAttribute("data-poster-fallback"));
      const year = img.getAttribute("data-poster-year");
      if (year) ph.append(document.createElement("br"), year);
      img.replaceWith(ph);
    } else if (img.hasAttribute("data-hide-on-error")) {
      img.style.display = "none";
    } else if (img.hasAttribute("data-remove-on-error")) {
      img.remove();
    }
  }, true);
  document.addEventListener("click", (ev) => {
    if (ev.target instanceof Element && ev.target.closest("[data-reload]")) location.reload();
  });

  let toastTimer = null;
  // `action` is {label, run}: a button in the message (Undo). It stays up longer, and a tap runs it once.
  function toast(msg, duration = 4000, action = null) {
    const el = document.getElementById("toast");
    if (!el) return;
    el.textContent = msg;
    if (action) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "toast-action";
      btn.textContent = action.label;
      btn.addEventListener("click", () => {
        el.classList.remove("show");
        btn.remove();
        action.run();
      });
      el.append(" ", btn);
    }
    el.classList.add("show");
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      el.classList.remove("show");
      el.querySelector(".toast-action")?.remove();   // nothing left to tab to
    }, duration);
  }

  const CERT_CHOICES = ["G", "PG", "PG-13", "R", "NC-17", "NR"];

  function certBadgeHtml(title) {
    if (!title.certification) return "";
    const edited = title.certification_override
      ? ` <span class="cert-edited" title="Overrides TMDB (${esc(title.certification_tmdb || "none")})">edited</span>`
      : "";
    return `<span class="cert-badge">${esc(title.certification)}</span>${edited}`;
  }

  function certSlotHtml(title) {
    if (!isAdmin) return certBadgeHtml(title);
    const opts = [`<option value="">TMDB (${esc(title.certification_tmdb || "none")})</option>`]
      .concat(CERT_CHOICES.map(c => `<option value="${c}"${title.certification_override === c ? " selected" : ""}>${c}</option>`));
    // The select lies over the badge: a tap on the certification opens the choices.
    const badge = certBadgeHtml(title) || `<span class="cert-badge">Not rated</span>`;
    return `<span class="cert-pick">${badge}<select class="cert-override" id="cert-override" aria-label="Certification">${opts.join("")}</select></span>`;
  }

  async function api(path, opts = {}) {
    const headers = { Accept: "application/json", ...(opts.headers || {}) };
    if (opts.body && typeof opts.body === "object" && !(opts.body instanceof FormData)) {
      headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    const res = await fetch(path, { ...opts, headers });

    if (res.status === 401) {
      if (isAdmin) {
        toast("Your sign-in expired. Reload the page to sign in again.");
      } else {
        toast("Sign in to edit");
      }
      const err = new Error("Sign in to edit");
      err.status = 401;
      throw err;
    }

    if (!res.ok) {
      let data = {};
      try {
        data = await res.json();
      } catch {
        // non-json response
      }
      const err = new Error(data.error || res.statusText || "Request failed");
      err.status = res.status;
      err.reason = data.reason;
      throw err;
    }

    const answer = await res.json();
    if (opts.method && opts.method !== "GET" && /\/api\/(titles|copies|locations|lists)\b/.test(path)) announceChange();
    return answer;
  }

  // Something in the collection was changed, from whatever page: the list (grid.js) and the places in the rail
  // (shell.js) bring themselves up to date. Two writes in a row are announced once.
  let changeTimer = null;
  function announceChange() {
    clearTimeout(changeTimer);
    changeTimer = setTimeout(() => window.dispatchEvent(new Event("matinee:changed")), 30);
  }

  // Money is stored as whole cents and typed as dollars. "24.99", "$24.99" and "1,499" give 2499 and 149900; blank
  // gives null (no price); anything else gives undefined (the form says so instead of guessing). Parsed from the
  // text, not through a float, and clamped one cent past the server's $100,000.00 cap so an absurd amount still
  // reaches the server and gets its own message.
  const PRICE_CLAMP_CENTS = 10_000_001;
  function dollarsToCents(text) {
    const t = String(text ?? "").trim();
    if (!t) return null;
    const m = /^\$?\s*(\d{1,3}(?:,\d{3})+|\d*)(?:\.(\d{1,2}))?$/.exec(t);
    if (!m) return undefined;
    const whole = m[1].replace(/,/g, "");
    const frac = m[2] || "";
    if (!whole && !frac) return undefined; // "$" or "."
    return Math.min(Number(whole || "0") * 100 + Number((frac + "0").slice(0, 2)), PRICE_CLAMP_CENTS);
  }

  // 2499 -> "$24.99", 149900 -> "$1,499.00"; null or a non-number -> "".
  function centsToDollars(cents) {
    if (typeof cents !== "number" || !Number.isFinite(cents)) return "";
    return `$${Math.floor(cents / 100).toLocaleString("en-US")}.${String(cents % 100).padStart(2, "0")}`;
  }

  function formatRuntime(minutes) {
    if (!minutes || minutes <= 0) return "";
    const h = Math.floor(minutes / 60);
    const m = minutes % 60;
    if (h > 0 && m > 0) return `${h}h ${m}m`;
    if (h > 0) return `${h}h`;
    return `${m}m`;
  }

  function getChipClass(format) {
    if (format === "4K UHD") return "k-4k-uhd";
    if (format === "Digital 4K") return "k-digital-4k";
    if (format === "3D Blu-ray") return "k-3d-bluray";
    if (format === "Blu-ray") return "k-bluray";
    if (format === "DVD") return "k-dvd";
    if (format === "VHS") return "k-vhs";
    if (format === "Digital HD") return "k-digital-hd";
    if (format === "Digital SD") return "k-digital-sd";
    return "k-dvd";
  }

  // The CSV export as a link: `filters` is {kind, format, service, location} (any may be empty) and `shape` is "copy"
  // (a row per copy) or "title" (a row per title). Spec 2026-11-18-grid-export-design.
  function exportHref(filters, shape) {
    const q = new URLSearchParams();
    ["kind", "format", "service", "location"].forEach((k) => {
      if (filters && filters[k]) q.set(k, filters[k]);
    });
    q.set("shape", shape);
    const admin = "/admin/api";
    return `${admin}/export.csv?${q.toString()}`;
  }

  // ================================================================= Writes that redraw, buttons that wait
  // `seq` is state.routeSeq when the view was drawn or the action began. A write that ends by drawing its page again
  // calls this instead of the draw itself: once the user has moved on, the late answer must not replace what they see.
  function redrawIfCurrent(seq, redraw) {
    if (seq === state.routeSeq) return redraw();
  }

  // Run `write`, then `redraw(result)` only when the route is still the one it started on.
  async function writeThenRedraw(write, redraw) {
    const seq = state.routeSeq;
    const result = await write();
    await redrawIfCurrent(seq, () => redraw(result));
    return result;
  }

  // Disable `buttons` for the life of `fn()` (put the redraw inside it) so a second tap sends nothing: a second tap
  // on a button that is already busy is ignored. `done` runs when the request ends, to restore any other state.
  async function whileBusy(buttons, fn, done) {
    const list = [].concat(buttons).filter(Boolean);
    if (list.some((b) => b.dataset.busy)) return undefined;
    const focused = list.find((b) => b === document.activeElement);   // a disabled button loses focus
    if (focused) focused.dataset.hadFocus = "1";
    list.forEach((b) => {
      b.dataset.busy = "1";
      b.disabled = true;
      b.setAttribute("aria-busy", "true");
    });
    try {
      return await fn();
    } finally {
      list.forEach((b) => {
        delete b.dataset.busy;
        b.removeAttribute("aria-busy");
        b.disabled = false;
      });
      if (focused) {
        delete focused.dataset.hadFocus;
        if (focused.isConnected && document.activeElement === document.body) focused.focus({ preventScroll: true });
      }
      if (done) done();
    }
  }

export {
  api, centsToDollars, certSlotHtml, closeFilterPopovers, dollarsToCents, esc, exportHref, formatRuntime, FORMATS, getChipClass, isAdmin, SERVICES, state,
  openPopover, redrawIfCurrent, TMDB_IMG_THUMB, toast, whileBusy, writeThenRedraw
};
