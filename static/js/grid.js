// Matinee — the collection: rows or posters, search and filters (7.2; spec 2026-12-23-tactile-redesign-design).
import {
  api, closeFilterPopovers, esc, exportHref, formatRuntime, getChipClass, isAdmin, openPopover, state, toast
} from "./core.js";
import { activePeople } from "./people.js";
import { formatReadableDate, formatRelativeDate, getChipIcon, icon } from "./icons.js";
import { playButtonHtml, wirePlay } from "./play.js";
import { drawPlaces, isSplit, placeQuery } from "./shell.js";

  // The editor-only filters: the people filters (spec 2026-11-11-per-person §6.4) and `code` (unredeemed digital codes,
  // spec 2026-11-11-copy-details §4). /api answers 400 for any of them.
  const EDITOR_FILTERS = ["unseen_by", "attendance", "code"];

  function hasEditorFilter(query) {
    return EDITOR_FILTERS.some((k) => query.has(k));
  }

  // A location hash ("#/?unseen_by=kids&code=unredeemed&sort=year") without the editor filters ("#/?sort=year").
  function hashWithoutEditorFilters(hash) {
    const raw = String(hash || "").replace(/^#/, "");
    const [path, query] = raw.split("?");
    const q = new URLSearchParams(query || "");
    EDITOR_FILTERS.forEach((k) => q.delete(k));
    const qStr = q.toString();
    return `#${path || "/"}${qStr ? `?${qStr}` : ""}`;
  }

  function hashFor(query) {
    const qStr = query.toString();
    return qStr ? `#/?${qStr}` : "#/";
  }

  // Drop the editor filters from the list and, when the list is the page, from the address bar, without a new history
  // entry or a hashchange (the caller renders straight away).
  function dropEditorFilters() {
    EDITOR_FILTERS.forEach((k) => state.grid.query.delete(k));
    const hash = hashFor(state.grid.query);
    if (state.route.path === "/") history.replaceState(history.state, "", hash);
    state.grid.lastHash = hash;
  }

  // Give the list new filters. On its own page that is a navigation, so Back undoes it. Beside an open title the title
  // and its address stay, and only the list changes (and where "Collection" goes back to).
  function setListQuery(q) {
    if (!isSplit()) {
      location.hash = hashFor(q);
      return;
    }
    state.grid.query = q;
    state.grid.lastHash = hashFor(q);
    renderGrid(document.getElementById("browse"));
  }

  // ================================================================= 7.2 Poster Grid
  // The toolbar (search box, filter bar, sort menu) is built once per visit to the grid. A filter, sort or search
  // change then re-renders only the filter bar's labels and the results, so the search box keeps its focus and a
  // phone's keyboard stays open. The facets do not depend on the filters and are fetched once per visit.
  let gridReq = 0;      // the newest results request: an older, slower answer never renders over it
  let searchTimer = 0;  // the search debounce
  let drawnBarKey = null;   // the filters the filter bar was last drawn for

  // The list's query (the address bar's, while the list is the page), parsed into state.grid.
  function syncGridState() {
    const get = (k) => state.grid.query.get(k) || "";
    const mediumStr = get("medium");
    const qualityStr = get("quality");
    const genreStr = get("genre");
    const both = get("both");
    const kind = get("kind");
    const format = get("format");
    const locationId = (get("location_id") || get("location")).trim();

    const medium = mediumStr ? mediumStr.split(",").map((s) => s.trim().toLowerCase()).filter(Boolean) : [];
    if (!medium.length) {
      if (both === "1" || kind === "both") medium.push("both");
      else if (kind === "physical") medium.push("disc");
      else if (kind === "digital") medium.push("streaming");
    }

    const quality = qualityStr ? qualityStr.split(",").map((s) => s.trim().toLowerCase()).filter(Boolean) : [];
    if (!quality.length && format) {
      if (format === "4K UHD" || format === "Digital 4K") quality.push("4k");
      else if (format === "Blu-ray" || format === "3D Blu-ray" || format === "Digital HD") quality.push("hd");
      else if (format === "DVD" || format === "VHS" || format === "Digital SD") quality.push("sd");
    }

    const genre = genreStr ? genreStr.split(",").map((s) => s.trim()).filter(Boolean) : [];

    state.grid.q = get("q");
    state.grid.medium = medium;
    state.grid.quality = quality;
    state.grid.genre = genre;
    state.grid.rating = get("rating");
    state.grid.score = get("score");
    state.grid.watched = get("watched");
    state.grid.unseen_by = get("unseen_by");
    state.grid.attendance = get("attendance");
    state.grid.code = get("code");
    state.grid.location_id = locationId;
    state.grid.kind = kind;
    state.grid.both = both;
    state.grid.format = format;
    state.grid.service = get("service");
    state.grid.sort = get("sort") || "title";
  }

  // Rows or Posters, remembered on this device. Both are one markup: the class on the list picks the look.
  const LOOK_KEY = "matinee.look";
  let gridLook = "rows";
  try { gridLook = localStorage.getItem(LOOK_KEY) === "posters" ? "posters" : "rows"; } catch { /* storage is off: rows */ }

  // The rendered width of a poster in each look, for the browser to pick the w185 or w342 file (static/style.css:
  // .rows .movie-card and .wall). Rows are a table from 760 px. The wall is as many 146 px columns as fit, 16 px
  // apart, inside 16 px of padding (24 from 760), and from 1100 px it sits beside a 264 px rail.
  const POSTER_SIZES = {
    rows: "(min-width: 760px) 40px, 56px",
    posters: [
      "(max-width: 339.98px) calc(100vw - 32px)",
      "(max-width: 501.98px) calc((100vw - 48px) / 2)",
      "(max-width: 663.98px) calc((100vw - 64px) / 3)",
      "(max-width: 759.98px) calc((100vw - 80px) / 4)",
      "(max-width: 841.98px) calc((100vw - 96px) / 4)",
      "(max-width: 1003.98px) calc((100vw - 112px) / 5)",
      "(max-width: 1099.98px) calc((100vw - 128px) / 6)",
      "(max-width: 1105.98px) calc((100vw - 360px) / 4)",
      "(max-width: 1267.98px) calc((100vw - 376px) / 5)",
      "(max-width: 1429.98px) calc((100vw - 392px) / 6)",
      "(max-width: 1591.98px) calc((100vw - 408px) / 7)",
      "160px",
    ].join(", "),
  };

  function setLook(next) {
    gridLook = next;
    try { localStorage.setItem(LOOK_KEY, next); } catch { /* storage is off: this visit only */ }
    document.querySelectorAll("#grid-look [data-look]").forEach((b) => {
      const on = b.dataset.look === next;
      b.setAttribute("aria-checked", on ? "true" : "false");
      b.tabIndex = on ? 0 : -1;
    });
    const list = document.getElementById("title-list");
    if (list) {
      list.classList.toggle("rows", next === "rows");
      list.classList.toggle("wall", next === "posters");
      list.querySelectorAll("img[srcset]").forEach((img) => { img.sizes = POSTER_SIZES[next]; });
    }
  }

  // The toolbar and the empty results slot, drawn once per visit.
  function buildToolbar(container) {
    clearTimeout(searchTimer);   // a pause from an earlier visit must not search this one
    drawnBarKey = null;
    const lookBtn = (v, label) => `<button type="button" role="radio" data-look="${v}" aria-checked="${gridLook === v}" tabindex="${gridLook === v ? 0 : -1}" aria-label="${label}" title="${label}">${icon(v)}</button>`;
    container.innerHTML = `
      <div class="toolbar">
        <div class="search-wrap">
          <span class="search-icon">${icon("search")}</span>
          <input type="text" id="grid-search" class="search-input" placeholder="Search collection…" aria-label="Search collection" enterkeyhint="search" value="" autocomplete="off" autocorrect="off">
          <button type="button" id="grid-clear-search" class="clear-btn" aria-label="Clear search" style="display:none">${icon("close")}</button>
        </div>
        <div class="filter-bar" id="filter-bar" role="group" aria-label="Filters">
          <!-- Populated from facets -->
        </div>
      </div>

      <div class="list-head">
        <h1 class="list-count" id="grid-count" aria-live="polite"></h1>
        ${isAdmin ? `<div id="grid-export-slot" class="export-bar"></div>` : ""}
        <select id="grid-sort" class="sort-select" aria-label="Sort by">
          <option value="title">Title (A–Z)</option>
          <option value="added">Recently Added</option>
          <option value="year">Release Year</option>
          <option value="rating">Highest Rated</option>
          <option value="unrated">Unrated</option>
          <option value="last_watched">Last Watched</option>
          <option value="least_watched">Least Recently / Never Watched</option>
        </select>
        <div class="seg" id="grid-look" role="radiogroup" aria-label="View">${lookBtn("rows", "Rows")}${lookBtn("posters", "Posters")}</div>
      </div>

      <div id="grid-container">
        <div class="page-loading">Loading movies…</div>
      </div>
    `;

    const lookGroup = document.getElementById("grid-look");
    lookGroup.addEventListener("click", (e) => {
      const b = e.target.closest("[data-look]");
      if (b) setLook(b.dataset.look);
    });
    lookGroup.addEventListener("keydown", (e) => {
      if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)) return;
      e.preventDefault();
      e.stopPropagation();   // beside a title the arrows would also turn its page
      setLook(gridLook === "rows" ? "posters" : "rows");
      lookGroup.querySelector('[aria-checked="true"]').focus();
    });

    const searchInput = document.getElementById("grid-search");
    searchInput.addEventListener("input", (e) => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => searchGrid(e.target.value), 350);
      document.getElementById("grid-clear-search").style.display = e.target.value ? "" : "none";
    });
    searchInput.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      clearTimeout(searchTimer);   // Enter searches now, without waiting out the pause
      searchGrid(e.target.value);
    });
    document.getElementById("grid-clear-search").addEventListener("click", (e) => {
      clearTimeout(searchTimer);
      searchInput.value = "";
      searchGrid("");
      // The button hides itself, and its focus would fall to <body>: hand it to the box. Not after a tap, which
      // would bring up a phone's keyboard over the list.
      if (e.pointerType !== "touch") searchInput.focus();
    });
    document.getElementById("grid-sort").addEventListener("change", (e) => {
      applyGridParam("sort", e.target.value);
    });
  }

  // Bring the toolbar in line with the address bar (a filter, a sort, or a hash typed or pasted by hand). The search
  // box is left alone while it already says the same thing, so a word being typed is never overwritten.
  function syncToolbar() {
    const input = document.getElementById("grid-search");
    const q = state.grid.q;
    if (input && input.value.trim() !== q) input.value = q;
    const clearBtn = document.getElementById("grid-clear-search");
    if (clearBtn) clearBtn.style.display = q || (input && input.value) ? "" : "none";
    const sortSelect = document.getElementById("grid-sort");
    if (sortSelect) sortSelect.value = state.grid.sort;
  }

  // A search typed in the box: on the list's own page, put it in the address bar with replaceState (no hashchange and
  // no history entry per pause). Then refresh just the results.
  function searchGrid(value) {
    if (!document.getElementById("grid-search")) return;   // the user has left the grid
    const q = new URLSearchParams(state.grid.query);
    const text = String(value || "").trim();
    if (text) q.set("q", text);
    else q.delete("q");
    if (q.toString() === state.grid.query.toString()) return;
    const hash = hashFor(q);
    state.grid.query = q;
    state.grid.lastHash = hash;
    if (state.route.path === "/") {
      history.replaceState(history.state, "", hash);
      state.route.query = q;
      window.dispatchEvent(new Event("matinee:hashreplaced"));   // the router refreshes the header's sign-in link
    }
    syncGridState();
    syncToolbar();
    const container = document.getElementById("browse");
    if (container) loadGrid(container, { fresh: false });
  }

  // `arriving`: the user came to the list from another page, so it goes back to where they were in it.
  // `beside`: the list stands beside a title the user just opened. One already drawn only moves its mark.
  async function renderGrid(container, { retried = false, arriving = false, beside = false } = {}) {
    // The toolbar survives a filter, sort or search change; any other page replaced it, so a visit starts afresh.
    const fresh = !container.querySelector("#grid-search");
    const failed = container.querySelector("#grid-container [data-reload]");
    if (beside && !fresh && state.grid.titles && !failed) {
      markOpenTitle({ reveal: true });
      drawPlaces();
      return;
    }
    if (beside && fresh && !state.grid.query.toString()) state.grid.query = queryOf(state.grid.lastHash);
    // A visitor cannot use the editor filters (an editor's shared link, or Public View from a filtered grid):
    // drop them rather than let /api answer 400 with no way back.
    if (!isAdmin && hasEditorFilter(state.grid.query)) dropEditorFilters();
    syncGridState();

    if (fresh) buildToolbar(container);
    syncToolbar();
    await loadGrid(container, { fresh, retried, arriving: arriving || fresh });
  }

  function queryOf(hash) {
    return new URLSearchParams(String(hash || "").split("?")[1] || "");
  }

  // The row of the title open beside the list.
  function markOpenTitle({ reveal = false } = {}) {
    const id = isSplit() ? String(state.route.params.id) : "";
    let row = null;
    document.querySelectorAll("#title-list .movie-card").forEach((a) => {
      const on = a.dataset.id === id;
      if (on) {
        a.setAttribute("aria-current", "true");
        row = a;
      } else {
        a.removeAttribute("aria-current");
      }
    });
    const pane = document.getElementById("browse");
    if (!row || !reveal || !pane) return;
    const at = row.getBoundingClientRect();
    const box = pane.getBoundingClientRect();
    if (at.top < box.top + 130 || at.bottom > box.bottom) {   // 130: the search box and filters over the list
      pane.scrollTop += at.top - box.top - (box.height - at.height) / 2;
    }
  }

  // Fetch and draw the results (and, on a fresh visit, the facets). `quiet`: the same list again after a write, so it
  // keeps its place and says nothing if it fails.
  let loadsOut = 0;
  let changedMeanwhile = false;
  async function loadGrid(container, opts) {
    loadsOut++;
    try {
      await fetchAndDraw(container, opts);
    } finally {
      loadsOut--;
      if (!loadsOut && changedMeanwhile) refreshList();
    }
  }

  async function fetchAndDraw(container, { fresh, retried = false, arriving = false, quiet = false }) {
    const mine = ++gridReq;
    // Not state.routeSeq: beside a title the list outlives the route, and a pane that is left is emptied.
    const gone = () => mine !== gridReq || !document.getElementById("grid-container");
    const needFacets = fresh || arriving || quiet || !state.grid.facets;
    const apiPrefix = isAdmin ? "/admin/api" : "/api";
    try {
      const [facetsData, titlesData] = await Promise.all([
        needFacets ? api(`${apiPrefix}/facets`) : state.grid.facets,
        api(`${apiPrefix}/titles?${state.grid.query.toString()}`),
      ]);

      if (isAdmin && state.peopleReady) await state.peopleReady;   // the Watched popover names people
      if (gone()) return;   // the user left the grid, or a newer search is on its way
      state.grid.facets = facetsData;
      state.grid.titles = titlesData.titles;

      // The filter bar only depends on the filters, never on the search text.
      const barKey = [...state.grid.query].filter(([k]) => k !== "q" && k !== "sort").map((kv) => kv.join("=")).join("&");
      if (barKey !== drawnBarKey || quiet) {
        drawnBarKey = barKey;
        renderFilterBar();
      }
      renderExportBar();
      const at = quiet ? focusInList() : null;
      renderGridContent();
      if (at) document.querySelector(at)?.focus({ preventScroll: true });
      // The ▶ on a playable poster (editors only): one listener on the grid, which is drawn afresh on every visit.
      // The same title may be open beside the list: hand it the answer (detail.js).
      if (isAdmin) {
        wirePlay(document.getElementById("grid-container"), (id) => (state.grid.titles || []).find((t) => t.id === id), undefined,
          (res, t) => window.dispatchEvent(new CustomEvent("matinee:played", { detail: { id: t.id, title: res.detail } })));
      }

      drawPlaces();
      if (isSplit()) {
        markOpenTitle({ reveal: arriving });
        if (!arriving && !quiet) container.scrollTop = 0;
      } else if (arriving) {
        // Back from a title (or another page): restore the scroll position, once.
        const sameList = state.grid.scrollFor === state.grid.lastHash;
        window.scrollTo({ top: sameList ? state.grid.scrollY : 0, behavior: "instant" });
        state.grid.scrollY = 0;
        // And give focus back to the row of the title that was left (router.js), so Tab goes on from there and not
        // from the top of the page. A link that led here and still has focus keeps it.
        const row = sameList && state.grid.backFrom ? container.querySelector(`.movie-card[data-id="${Number(state.grid.backFrom)}"]`) : null;
        if (row && (!document.activeElement || document.activeElement === document.body)) row.focus({ preventScroll: true });
        state.grid.backFrom = null;
      } else if (!quiet && window.scrollY > 0) {
        window.scrollTo({ top: 0, behavior: "instant" });   // a new filter, sort or search starts at the top
      }
      window.dispatchEvent(new Event("matinee:listloaded"));   // a title beside it fills in Prev and Next
    } catch (err) {
      if (gone() || quiet) return;
      // An editor's filter the server rejects (a deleted person, nobody set up, or a code value it doesn't know):
      // retry once without it.
      if (isAdmin && !retried && err.status === 400 && hasEditorFilter(state.grid.query)) {
        dropEditorFilters();
        toast(err.message || "That filter no longer applies.");
        await renderGrid(container, { retried: true, arriving });
        return;
      }
      const count = document.getElementById("grid-count");
      if (count) count.textContent = "";
      const gridContainer = document.getElementById("grid-container");
      if (gridContainer) {
        gridContainer.innerHTML = `
          <div class="empty-state">
            <h2>Unable to load collection</h2>
            <p>${esc(err.message || "Failed to connect to Matinee server")}</p>
            <button class="btn" data-reload>Retry</button>
          </div>
        `;
      }
    }
  }

  // The row or ▶ with focus, so that a quiet redraw can give it back.
  function focusInList() {
    const row = document.activeElement?.closest?.("#title-list .movie-card");
    if (!row) return null;
    return `#title-list .movie-card[data-id="${Number(row.dataset.id)}"]${document.activeElement === row ? "" : " .play-btn"}`;
  }

  // Something in the collection was changed (core.js): bring the rows, the counts and the places up to date. A load
  // that is already out goes first, so that it keeps its own scroll position and message.
  function refreshList() {
    const browse = document.getElementById("browse");
    changedMeanwhile = loadsOut > 0;
    if (!loadsOut && browse && document.getElementById("grid-container")) loadGrid(browse, { fresh: false, quiet: true });
  }
  window.addEventListener("matinee:changed", refreshList);
  // Back online, a list that could not load tries again.
  window.addEventListener("online", () => {
    if (document.querySelector("#grid-container [data-reload]")) loadGrid(document.getElementById("browse"), { fresh: false });
  });

  // A place in the rail is a link to the list. Beside an open title it filters the list there instead.
  document.addEventListener("click", (e) => {
    const link = e.target instanceof Element && e.target.closest("a[data-place]");
    if (!link || !isSplit() || e.ctrlKey || e.metaKey || e.shiftKey || e.button) return;
    e.preventDefault();
    setListQuery(placeQuery(link.dataset.place));
  });

  // ================================================================= Export these (spec 2026-11-18-grid-export)
  // The copy filters the CSV export understands, read from the route query (state.grid.medium and .quality are
  // derived from format and kind, so they cannot tell a Quality menu choice from a format), and the other active
  // filters it ignores. `filters` is empty when no copy filter is active.
  function exportParams(query) {
    const get = (k) => (query.get(k) || "").trim();
    const mediums = get("medium").split(",").map((m) => m.trim().toLowerCase()).filter(Boolean);
    let kind = get("kind");
    if (kind !== "physical" && kind !== "digital") kind = "";
    if (!kind && mediums.length === 1) kind = mediums[0] === "disc" ? "physical" : mediums[0] === "streaming" ? "digital" : "";
    const filters = { kind, format: get("format"), service: get("service"), location: get("location_id") || get("location") };
    const active = Object.keys(filters).some((k) => filters[k]);
    const bothMedia = mediums.includes("both") || get("both") === "1" || get("kind") === "both";
    const ignored = [];
    if (get("quality")) ignored.push("quality");
    if (bothMedia) ignored.push("medium");
    if (get("code")) ignored.push("code");
    const other = ["q", "genre", "watched", "unseen_by", "attendance", "rating", "score"].some((k) => get(k));
    return { filters: active ? filters : null, ignored, noteNeeded: other || ignored.length > 0 };
  }

  // "Export these": two download links to the CSV for the active copy filters. Editors only, and only while a
  // filter the export honors is active.
  function renderExportBar() {
    const slot = document.getElementById("grid-export-slot");
    if (!slot) return;
    const { filters, ignored, noteNeeded } = exportParams(state.grid.query);
    if (!isAdmin || !filters) {
      slot.innerHTML = "";
      return;
    }
    const names = ["search", "genre", ...ignored];
    slot.innerHTML = `
      <div class="filter-popover" id="popover-export">
        <button type="button" class="filter-btn export-btn" id="btn-grid-export" aria-expanded="false" aria-haspopup="true">
          ${icon("download")}<span>Export these</span>
        </button>
        <div class="popover-menu" popover="manual" id="grid-export" role="menu" aria-label="Export these">
          <a class="export-choice" id="export-copy" role="menuitem" href="${esc(exportHref(filters, "copy"))}" download>One row per copy</a>
          <a class="export-choice" id="export-title" role="menuitem" href="${esc(exportHref(filters, "title"))}" download>One row per title</a>
        </div>
      </div>
      ${noteNeeded ? `<p class="export-note" id="grid-export-note">Export ignores ${names.join(", ")} and watch filters.</p>` : ""}
    `;
    const popover = document.getElementById("popover-export");
    const btn = document.getElementById("btn-grid-export");
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const wasOpen = popover.classList.contains("open");
      closeFilterPopovers();
      if (!wasOpen) openPopover(popover);
    });
    popover.querySelectorAll(".export-choice").forEach((a) => {
      a.addEventListener("click", closeFilterPopovers);   // the browser downloads the file; close the menu behind it
    });
  }

  function applyGridParam(key, value) {
    const q = new URLSearchParams(state.grid.query);
    if (!value) {
      q.delete(key);
    } else {
      q.set(key, value);
    }
    setListQuery(q);
  }

  function getMediumLabel(medium) {
    if (!medium || medium.length === 0) return "Medium";
    if (medium.includes("both")) return "Medium: Disc + Stream";
    const parts = [];
    if (medium.includes("disc")) parts.push("Disc");
    if (medium.includes("streaming")) parts.push("Streaming");
    return parts.length ? `Medium: ${parts.join(", ")}` : "Medium";
  }

  function getQualityLabel(quality) {
    if (!quality || quality.length === 0) return "Quality";
    const map = { "4k": "4K", hd: "HD", sd: "SD" };
    const parts = quality.map((q) => map[q] || q.toUpperCase());
    return `Quality: ${parts.join(", ")}`;
  }

  function getGenreLabel(genre) {
    if (!genre || genre.length === 0) return "Genre";
    if (genre.length === 1) return `Genre: ${genre[0]}`;
    const joined = genre.join(", ");
    if (joined.length <= 16) return `Genre: ${joined}`;
    return `Genre (${genre.length})`;
  }

  function unseenByLabel(val) {
    if (val === "everyone" || val === "adults" || val === "kids") return val.charAt(0).toUpperCase() + val.slice(1);
    const names = String(val).split(",").map((t) => {
      const p = (state.people || []).find((x) => String(x.id) === t.trim());
      return p ? p.name : t.trim();
    });
    return names.join(", ");
  }

  function getWatchedLabel(watched, unseenBy = "", attendance = "") {
    const parts = [];
    if (watched === "watched") parts.push("Seen");
    else if (watched === "unwatched") parts.push("Unseen");
    else if (watched) parts.push(watched);
    if (unseenBy) parts.push(`Unseen by ${unseenByLabel(unseenBy)}`);
    if (attendance === "unknown") parts.push("Who watched: unknown");
    return parts.length ? `Watched: ${parts.join(" · ")}`.replace(/^Watched: (Unseen by|Who watched)/, "$1") : "Watched";
  }

  function getRatingLabel(rating, score) {
    if (score) return `Rating: ★ ${Number(score).toFixed(1)}`;
    if (!rating) return "Rating";
    if (rating === "8+" || rating === "8") return "Rating: 8.0+ ★";
    if (rating === "unrated") return "Rating: Unrated";
    return `Rating: ${rating}`;
  }

  function renderFilterBar() {
    const bar = document.getElementById("filter-bar");
    if (!bar) return;

    const f = state.grid.facets || {};
    const medium = state.grid.medium || [];
    const quality = state.grid.quality || [];
    const genre = state.grid.genre || [];
    const rating = state.grid.rating || "";
    const score = state.grid.score || "";   // one exact score, from the Stats breakdown
    const watched = state.grid.watched || "";
    const unseenBy = state.grid.unseen_by || "";
    const attendance = state.grid.attendance || "";
    const showWho = isAdmin && activePeople().length > 0;   // editor-only: both filters need people
    const whoActive = Boolean(unseenBy) || Boolean(attendance);
    const codeActive = isAdmin && state.grid.code === "unredeemed";   // editor-only, like the people filters
    const locationId = state.grid.location_id || "";

    const hasFilters =
      whoActive ||
      codeActive ||
      medium.length > 0 ||
      quality.length > 0 ||
      genre.length > 0 ||
      Boolean(rating) ||
      Boolean(score) ||
      Boolean(watched) ||
      Boolean(locationId) ||
      state.grid.kind ||
      state.grid.both ||
      state.grid.format ||
      state.grid.service;

    const mediumLabel = getMediumLabel(medium);
    const qualityLabel = getQualityLabel(quality);
    const genreLabel = getGenreLabel(genre);
    const watchedLabel = getWatchedLabel(watched, unseenBy, attendance);
    const ratingLabel = getRatingLabel(rating, score);

    let locationLabel = "Where";
    if (locationId && f.locations) {
      const matchLoc = f.locations.find((l) => String(l.id) === String(locationId));
      if (matchLoc) locationLabel = matchLoc.name;
    }

    const genresList = f.genres || [];

    const openMenu = bar.querySelector(".filter-popover.open .popover-menu");
    const focused = openMenu && openMenu.contains(document.activeElement) ? document.activeElement : null;
    const before = {
      scrollTop: openMenu ? openMenu.scrollTop : 0,
      focus: focused && focused.dataset.facet ? `input[data-facet="${focused.dataset.facet}"][data-val="${CSS.escape(focused.dataset.val)}"]` : "",
    };
    // A button of the bar itself that has focus (a filter, its ✕, Reset): the bar is drawn again below, and focus
    // must not fall to <body>. `held` says where to find it afterwards (`popover` is "" for Reset and the codes chip).
    const holder = !focused && bar.contains(document.activeElement) ? document.activeElement : null;
    const held = holder && {
      id: holder.id,
      popover: holder.closest(".filter-popover")?.id || "",
      x: holder.classList.contains("pill-x"),
    };

    // The ✕ on an active filter clears just that one. `keys` are the parameters it stands for.
    const clearX = (on, label, keys) => (on ? `<button type="button" class="pill-x" data-clear="${keys}" aria-label="Clear ${label}">${icon("close")}</button>` : "");
    const chev = `<span class="caret">${icon("chev")}</span>`;
    const done = `<button type="button" class="btn btn-ghost sheet-done" data-close-menu>Done</button>`;

    bar.innerHTML = `
      ${hasFilters ? `<button type="button" class="filter-reset-btn" id="filter-reset-btn">Reset</button>` : ""}
      <!-- Medium Dropdown -->
      <div class="filter-popover" id="popover-medium">
        <button type="button" class="filter-btn ${medium.length ? "active" : ""}" data-toggle="popover" aria-expanded="false">
          <span>${esc(mediumLabel)}</span>
          ${chev}
        </button>
        <div class="popover-menu" popover="manual" role="group" aria-label="Medium filter">
          <label class="popover-item is-all">
            <input type="checkbox" data-facet="medium" data-val="" ${medium.length === 0 ? "checked" : ""}>
            <span>All Mediums</span>
          </label>
          <label class="popover-item">
            <input type="checkbox" data-facet="medium" data-val="disc" ${medium.includes("disc") ? "checked" : ""}>
            <span>Disc (Physical)</span>
          </label>
          <label class="popover-item">
            <input type="checkbox" data-facet="medium" data-val="streaming" ${medium.includes("streaming") ? "checked" : ""}>
            <span>Streaming (Digital)</span>
          </label>
          <label class="popover-item">
            <input type="checkbox" data-facet="medium" data-val="both" ${medium.includes("both") ? "checked" : ""}>
            <span>Both Disc + Streaming</span><span class="ico-pair">${icon("disc")}${icon("cloud")}</span>
          </label>
          ${done}
        </div>
        ${clearX(medium.length, "medium", "medium,kind,both")}
      </div>

      <!-- Quality Dropdown -->
      <div class="filter-popover" id="popover-quality">
        <button type="button" class="filter-btn ${quality.length ? "active" : ""}" data-toggle="popover" aria-expanded="false">
          <span>${esc(qualityLabel)}</span>
          ${chev}
        </button>
        <div class="popover-menu" popover="manual" role="group" aria-label="Quality filter">
          <label class="popover-item is-all">
            <input type="checkbox" data-facet="quality" data-val="" ${quality.length === 0 ? "checked" : ""}>
            <span>All Qualities</span>
          </label>
          <label class="popover-item">
            <input type="checkbox" data-facet="quality" data-val="4k" ${quality.includes("4k") ? "checked" : ""}>
            <span>4K (4K UHD &amp; Digital 4K)</span>
          </label>
          <label class="popover-item">
            <input type="checkbox" data-facet="quality" data-val="hd" ${quality.includes("hd") ? "checked" : ""}>
            <span>HD (Blu-ray &amp; Digital HD)</span>
          </label>
          <label class="popover-item">
            <input type="checkbox" data-facet="quality" data-val="sd" ${quality.includes("sd") ? "checked" : ""}>
            <span>SD (DVD, VHS &amp; Digital SD)</span>
          </label>
          ${done}
        </div>
        ${clearX(quality.length, "quality", "quality,format")}
      </div>

      <!-- Genre Dropdown -->
      <div class="filter-popover" id="popover-genre">
        <button type="button" class="filter-btn ${genre.length ? "active" : ""}" data-toggle="popover" aria-expanded="false">
          <span>${esc(genreLabel)}</span>
          ${chev}
        </button>
        <div class="popover-menu" popover="manual" role="group" aria-label="Genre filter">
          <label class="popover-item is-all">
            <input type="checkbox" data-facet="genre" data-val="" ${genre.length === 0 ? "checked" : ""}>
            <span>All Genres</span>
          </label>
          ${genresList
            .map(
              (g) => `
            <label class="popover-item">
              <input type="checkbox" data-facet="genre" data-val="${esc(g)}" ${genre.includes(g) ? "checked" : ""}>
              <span>${esc(g)}</span>
            </label>
          `
            )
            .join("")}
          ${done}
        </div>
        ${clearX(genre.length, "genre", "genre")}
      </div>

      <!-- Watched Dropdown -->
      <div class="filter-popover" id="popover-watched">
        <button type="button" class="filter-btn ${watched || whoActive ? "active" : ""}" data-toggle="popover" aria-expanded="false">
          <span>${esc(watchedLabel)}</span>
          ${chev}
        </button>
        <div class="popover-menu" popover="manual" role="group" aria-label="Watched filter">
          <label class="popover-item is-all">
            <input type="checkbox" data-facet="watched" data-val="" ${!watched ? "checked" : ""}>
            <span>All Movies</span>
          </label>
          <label class="popover-item">
            <input type="checkbox" data-facet="watched" data-val="watched" ${watched === "watched" ? "checked" : ""}>
            <span>Watched (Seen)</span>
          </label>
          <label class="popover-item">
            <input type="checkbox" data-facet="watched" data-val="unwatched" ${watched === "unwatched" ? "checked" : ""}>
            <span>Unwatched (Never seen)</span>
          </label>
          ${showWho ? `
          <div class="popover-heading">Unseen by</div>
          ${[["everyone", "Everyone"], ["adults", "Adults"], ["kids", "Kids"], ...activePeople().map((p) => [String(p.id), p.name])].map(([v, label]) => `
          <label class="popover-item popover-item-who">
            <input type="checkbox" data-facet="unseen_by" data-val="${esc(v)}" ${unseenBy === v ? "checked" : ""}>
            <span>${esc(label)}</span>
          </label>`).join("")}
          <div class="popover-heading">Old watches</div>
          <label class="popover-item popover-item-who">
            <input type="checkbox" data-facet="attendance" data-val="unknown" ${attendance === "unknown" ? "checked" : ""}>
            <span>Who watched: unknown</span>
          </label>` : ""}
          ${done}
        </div>
        ${clearX(watched || whoActive, "watched", "watched,unseen_by,attendance")}
      </div>

      <!-- Rating Dropdown -->
      <div class="filter-popover" id="popover-rating">
        <button type="button" class="filter-btn ${rating || score ? "active" : ""}" data-toggle="popover" aria-expanded="false">
          <span>${esc(ratingLabel)}</span>
          ${chev}
        </button>
        <div class="popover-menu" popover="manual" role="group" aria-label="Rating filter">
          <label class="popover-item is-all">
            <input type="checkbox" data-facet="rating" data-val="" ${!rating && !score ? "checked" : ""}>
            <span>All Ratings</span>
          </label>
          ${
            score
              ? `
          <label class="popover-item">
            <input type="checkbox" data-facet="score" data-val="${esc(score)}" checked>
            <span>Exactly ★ ${esc(Number(score).toFixed(1))}</span>
          </label>`
              : ""
          }
          <label class="popover-item">
            <input type="checkbox" data-facet="rating" data-val="8+" ${rating === "8+" || rating === "8" ? "checked" : ""}>
            <span>Rated 8.0+ ★</span>
          </label>
          <label class="popover-item">
            <input type="checkbox" data-facet="rating" data-val="unrated" ${rating === "unrated" ? "checked" : ""}>
            <span>Unrated</span>
          </label>
          ${done}
        </div>
        ${clearX(rating || score, "rating", "rating,score")}
      </div>

      <!-- Location Dropdown -->
      ${
        f.locations && f.locations.length
          ? `
      <div class="filter-popover" id="popover-location"${locationId ? "" : " data-in-rail"}>
        <button type="button" class="filter-btn ${locationId ? "active" : ""}" data-toggle="popover" aria-expanded="false">
          <span>${esc(locationLabel)}</span>
          ${chev}
        </button>
        <div class="popover-menu" popover="manual" role="group" aria-label="Where">
          <label class="popover-item is-all">
            <input type="checkbox" data-facet="location" data-val="" ${!locationId ? "checked" : ""}>
            <span>All Locations</span>
          </label>
          ${f.locations
            .map(
              (loc) => `
            <label class="popover-item" style="padding-left:calc(var(--s3) + ${Number(loc.depth) * 14}px)">
              <input type="checkbox" data-facet="location" data-val="${loc.id}" ${String(locationId) === String(loc.id) ? "checked" : ""}>
              <span>${esc(loc.name)} </span><span class="popover-count">${loc.copy_count}</span>
            </label>
          `
            )
            .join("")}
          ${done}
        </div>
        ${clearX(locationId, "location", "location_id,location")}
      </div>
      `
          : ""
      }

      ${codeActive ? `<button type="button" class="filter-btn active" id="filter-code-btn">Unredeemed codes ${icon("close")}</button>` : ""}
    `;

    // Restore the open menu, where it was scrolled to and the box that had focus
    const reopened = state.openPopoverId && bar.querySelector(`#${state.openPopoverId}`);
    if (reopened) {
      openPopover(reopened, { again: true });
      reopened.querySelector(".popover-menu").scrollTop = before.scrollTop;
      if (before.focus) reopened.querySelector(before.focus)?.focus({ preventScroll: true });
    }
    // The same button again; or, when it is gone (a ✕ or Reset that was used), its filter, else the first filter.
    if (held && !bar.contains(document.activeElement)) {
      const own = held.popover ? bar.querySelector(`#${held.popover}`) : null;
      const same = held.id ? document.getElementById(held.id) : own?.querySelector(held.x ? ".pill-x" : ".filter-btn");
      const next = (same && bar.contains(same) ? same : null) || own?.querySelector(".filter-btn") || bar.querySelector(".filter-btn");
      next?.focus({ preventScroll: true });
    }

    // Dropdown toggle buttons
    bar.querySelectorAll('[data-toggle="popover"]').forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const popover = btn.closest(".filter-popover");
        const isOpen = popover.classList.contains("open");
        closeFilterPopovers();
        if (!isOpen) {
          openPopover(popover);
          state.openPopoverId = popover.id;
        }
      });
    });

    // Checkbox changes
    bar.querySelectorAll('.popover-item input[type="checkbox"]').forEach((input) => {
      input.addEventListener("change", (e) => {
        e.stopPropagation();
        const popover = input.closest(".filter-popover");
        state.openPopoverId = popover?.id || null;
        const facet = input.dataset.facet;
        const val = input.dataset.val;
        const checked = input.checked;
        const q = new URLSearchParams(state.grid.query);

        if (facet === "medium") {
          let curr = [...(state.grid.medium || [])];
          if (!val) {
            curr = [];
          } else if (val === "both") {
            curr = checked ? ["both"] : [];
          } else {
            curr = curr.filter((x) => x !== "both");
            if (checked) {
              if (!curr.includes(val)) curr.push(val);
            } else {
              curr = curr.filter((x) => x !== val);
            }
          }
          q.delete("kind");
          q.delete("both");
          if (curr.length) {
            q.set("medium", curr.join(","));
          } else {
            q.delete("medium");
          }
        } else if (facet === "quality") {
          let curr = [...(state.grid.quality || [])];
          if (!val) {
            curr = [];
          } else {
            if (checked) {
              if (!curr.includes(val)) curr.push(val);
            } else {
              curr = curr.filter((x) => x !== val);
            }
          }
          q.delete("format");
          if (curr.length) {
            q.set("quality", curr.join(","));
          } else {
            q.delete("quality");
          }
        } else if (facet === "genre") {
          let curr = [...(state.grid.genre || [])];
          if (!val) {
            curr = [];
          } else {
            if (checked) {
              if (!curr.includes(val)) curr.push(val);
            } else {
              curr = curr.filter((x) => x !== val);
            }
          }
          if (curr.length) {
            q.set("genre", curr.join(","));
          } else {
            q.delete("genre");
          }
        } else if (facet === "watched") {
          if (!val || (val === state.grid.watched && !checked)) {
            q.delete("watched");
          } else {
            q.set("watched", val);
          }
        } else if (facet === "unseen_by" || facet === "attendance") {
          const key = facet;
          if (!val || (val === state.grid[key] && !checked)) q.delete(key);
          else q.set(key, val);
        } else if (facet === "score") {
          q.delete("score");   // only ever shown checked, so a tap clears it
        } else if (facet === "rating") {
          q.delete("score");   // the 8.0+ / Unrated choices replace an exact score
          if (!val || (val === state.grid.rating && !checked)) {
            q.delete("rating");
          } else {
            q.set("rating", val);
          }
        } else if (facet === "location") {
          if (!val || (String(val) === String(state.grid.location_id) && !checked)) {
            q.delete("location_id");
            q.delete("location");
          } else {
            q.set("location_id", val);
            q.delete("location");
          }
        }

        setListQuery(q);
      });
    });

    bar.querySelectorAll("[data-clear]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.openPopoverId = null;
        const q = new URLSearchParams(state.grid.query);
        btn.dataset.clear.split(",").forEach((k) => q.delete(k));
        setListQuery(q);
      });
    });

    // The active "Unredeemed codes" chip clears just that filter
    document.getElementById("filter-code-btn")?.addEventListener("click", () => {
      const q = new URLSearchParams(state.grid.query);
      q.delete("code");
      setListQuery(q);
    });

    // Reset button
    const resetBtn = document.getElementById("filter-reset-btn");
    resetBtn?.addEventListener("click", () => {
      state.openPopoverId = null;
      const q = new URLSearchParams(state.grid.query);
      q.delete("medium");
      q.delete("quality");
      q.delete("genre");
      q.delete("rating");
      q.delete("score");
      q.delete("watched");
      q.delete("unseen_by");
      q.delete("attendance");
      q.delete("code");
      q.delete("kind");
      q.delete("both");
      q.delete("format");
      q.delete("service");
      q.delete("location_id");
      q.delete("location");
      setListQuery(q);
    });
  }

  // One copy in a row: its format, then where it is. The shelf leads and the room follows; a digital copy names its service.
  function copyLineHTML(c) {
    let lead = c.service || "Digital";
    let room = "";
    if (c.kind !== "digital") {
      const path = (c.location_path || "").split(" › ").filter(Boolean);
      lead = path.length ? path[path.length - 1] : "";
      room = path.length > 1 ? path[0] : path.length ? "" : "No location";
    }
    const full = c.kind === "digital" ? lead : c.location_path || "No location";
    return `<span class="copy-line"><span class="chip ${getChipClass(c.format)}">${getChipIcon(c.format)}${esc(c.format)}</span>`
      + `<span class="copy-place" title="${esc(full)}">${esc(lead)}${room ? `<span class="copy-room">${lead ? " · " : ""}${esc(room)}</span>` : ""}</span></span>`;
  }

  function renderGridContent() {
    const el = document.getElementById("grid-container");
    if (!el) return;

    const titles = state.grid.titles || [];
    const count = document.getElementById("grid-count");
    if (count) count.textContent = `${titles.length} ${titles.length === 1 ? "movie" : "movies"}`;

    if (titles.length === 0) {
      const q = state.grid.q;
      const hasFilters =
        (state.grid.medium && state.grid.medium.length > 0) ||
        (state.grid.quality && state.grid.quality.length > 0) ||
        (state.grid.genre && state.grid.genre.length > 0) ||
        Boolean(state.grid.rating) ||
        Boolean(state.grid.score) ||
        Boolean(state.grid.watched) ||
        Boolean(state.grid.unseen_by) ||
        Boolean(state.grid.attendance) ||
        Boolean(state.grid.code) ||
        Boolean(state.grid.location_id) ||
        state.grid.kind ||
        state.grid.both ||
        state.grid.format ||
        state.grid.service;

      if (q) {
        el.innerHTML = `
          <div class="empty-state">
            <h2>No matches</h2>
            <p>Nothing in the collection matches &#8216;${esc(q)}&#8217;.</p>
            ${
              isAdmin
                ? `<a href="#/add?q=${encodeURIComponent(q)}" class="btn">Search TMDB to add it</a>`
                : ""
            }
            ${
              isAdmin && state.me && state.me.ask
                ? `<a href="#/ask" class="btn btn-ghost" id="btn-ask-instead">Ask instead →</a>`
                : ""
            }
          </div>
        `;
        document.getElementById("btn-ask-instead")?.addEventListener("click", () => {
          state.ask.draft = q; // prefilled, not sent
        });
      } else if (hasFilters) {
        el.innerHTML = `
          <div class="empty-state">
            <h2>No movies match</h2>
            <p>No owned movies match the active filters.</p>
            <button type="button" class="btn btn-ghost" id="btn-clear-all">Clear all filters</button>
          </div>
        `;
      } else {
        el.innerHTML = `
          <div class="empty-state">
            <h2>Collection is empty</h2>
            <p>${
              isAdmin
                ? "You haven't added any movies to your collection yet."
                : "Nothing has been added to the collection yet."
            }</p>
            ${isAdmin ? `<a href="#/add" class="btn">Add your first movie</a>` : ""}
          </div>
        `;
      }
      document.getElementById("btn-clear-all")?.addEventListener("click", () => setListQuery(new URLSearchParams()));
      return;
    }

    const lastOf = (t) => (t.last_watched
      ? `<span title="${esc(formatReadableDate(t.last_watched))}">${esc(formatRelativeDate(t.last_watched).replace(/^./, (c) => c.toUpperCase()))}</span>`
      : t.watch_count ? "Date unknown" : "Never");
    const byWatch = ["last_watched", "least_watched"].includes(state.grid.sort);
    const canPlay = isAdmin && titles.some((t) => t.play);
    el.innerHTML = `
      <div class="list-cols${canPlay ? " has-play" : ""}" aria-hidden="true"><span>Title</span><span>Where</span><span>Rating</span><span>Last watched</span></div>
      <div class="grid ${gridLook === "rows" ? "rows" : "wall"}${byWatch ? " by-watch" : ""}${canPlay ? " has-play" : ""}" id="title-list">
        ${titles
          .map((t) => {
            const posterSrc = t.poster_url || (t.poster_file ? `/images/${esc(t.poster_file)}` : null);
            // only when the small file exists; custom covers never have one
            const sizes = t.poster_small_url
              ? ` srcset="${esc(t.poster_small_url)} 185w, ${esc(posterSrc)} 342w" sizes="${POSTER_SIZES[gridLook]}"` : "";
            const posterHtml = posterSrc
              ? `<img class="poster-img"${sizes} src="${esc(posterSrc)}" loading="lazy" decoding="async" alt="" data-poster-fallback="${esc(t.title)}" data-poster-year="${esc(t.year || "")}">`
              : `<div class="poster-ph" aria-hidden="true"><span>${esc(t.title)}<br><small>${t.year || ""}</small></span></div>`;
            const rated = t.user_rating !== null && t.user_rating !== undefined;
            const metaText = [t.year, formatRuntime(t.runtime), t.certification].filter(Boolean).map(esc).join(" · ");
            const copies = t.copies || [];

            return `
              <a href="#/t/${t.id}" class="movie-card" data-id="${t.id}">
                <div class="poster-wrap">${posterHtml}</div>
                <div class="card-main">
                  <div class="card-title">${esc(t.title)}</div>
                  <div class="card-meta">${metaText}<span class="card-last-inline"> · ${lastOf(t)}</span></div>
                </div>
                <div class="card-copies">${copies.map(copyLineHTML).join("")}${copies.length > 2 ? `<span class="card-more">+${copies.length - 2} more</span>` : ""}</div>
                <div class="card-rating"${rated ? ` title="Household rating: ${Number(t.user_rating).toFixed(1)}"` : ""}>${rated ? `<span class="star" aria-hidden="true">★</span> ${Number(t.user_rating).toFixed(1)}` : `<span class="unrated">Unrated</span>`}</div>
                <div class="card-last">${lastOf(t)}</div>
                ${isAdmin ? playButtonHtml(t) : ""}
              </a>
            `;
          })
          .join("")}
      </div>
    `;
  }

export { hashWithoutEditorFilters, renderGrid };
