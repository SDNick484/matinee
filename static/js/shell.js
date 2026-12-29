// Matinee — the frame around the pages: the rail (a menu under 1100 px), the places in it, the two panes, and the
// button docked at the foot of a phone (spec 2026-12-23-tactile-redesign-design).
import { api, closeFilterPopovers, esc, isAdmin, state } from "./core.js";
import { icon } from "./icons.js";

  const railQuery = window.matchMedia("(min-width: 1100px)");    // the rail replaces the top bar
  const splitQuery = window.matchMedia("(min-width: 1240px)");   // an open title sits beside the list

  // True while the list is on screen beside an open title.
  function isSplit() {
    return document.body.classList.contains("split");
  }

  // ================================================================= Panes
  // "/" shows the list alone, a title shows beside it on a wide screen, and every other page has the width to itself.
  // A pane that is not on screen is emptied, so nothing in it is found, read out or left running.
  function showPanes(path) {
    const browse = document.getElementById("browse");
    const view = document.getElementById("view");
    if (!browse || !view) return;
    const list = path === "/";
    const split = path === "/t/:id" && splitQuery.matches;
    document.body.classList.toggle("split", split);
    document.body.dataset.route = path;
    browse.hidden = !list && !split;
    view.hidden = list;
    if (browse.hidden) browse.innerHTML = "";
    if (list) view.innerHTML = "";
    drawDock(path);
  }

  // Movie Night at the foot of the collection, in reach of a thumb. The title page docks its own "+ Watched Today".
  function drawDock(path) {
    const dock = document.getElementById("dock");
    if (dock) dock.hidden = path !== "/";
  }

  // ================================================================= Menu (under 1100 px)
  function setNavOpen(on) {
    const btn = document.getElementById("btn-nav");
    document.body.classList.toggle("nav-open", on);
    if (btn) {
      btn.setAttribute("aria-expanded", on ? "true" : "false");
      btn.setAttribute("aria-label", on ? "Close menu" : "Menu");
    }
    ["panes", "dock", "site-footer"].forEach((id) => {   // the menu covers these
      const el = document.getElementById(id);
      if (el) el.inert = on;
    });
  }

  function isNavOpen() {
    return document.body.classList.contains("nav-open");
  }

  document.addEventListener("click", (e) => {
    if (!(e.target instanceof Element)) return;
    if (e.target.closest("#btn-nav")) {
      closeFilterPopovers();
      setNavOpen(!isNavOpen());
    } else if (isNavOpen() && e.target.closest("#nav-actions a, #nav-actions button, #brand-link")) {
      setNavOpen(false);
    }
  });
  railQuery.addEventListener("change", () => {
    setNavOpen(false);
    ensurePlaces();
  });

  // ================================================================= Places
  // The query a place gives the list: it keeps the filters of the list on screen, and starts clean from another page.
  function placeQuery(place) {
    const q = new URLSearchParams(state.route.path === "/" || isSplit() ? state.grid.query : "");
    q.delete("location");
    q.delete("location_id");
    if (place === "digital") {
      ["kind", "both"].forEach((k) => q.delete(k));
      q.set("medium", "streaming");
    } else {
      if (q.get("medium") === "streaming") q.delete("medium");
      if (q.get("kind") === "digital") q.delete("kind");
      if (place) q.set("location_id", place);
    }
    return q;
  }

  // The locations in tree order with every copy at or under them: a location's own count, plus the deeper rows below it.
  function placeCounts(locations) {
    return locations.map((l, i) => {
      let n = l.copy_count || 0;
      for (let j = i + 1; j < locations.length && locations[j].depth > l.depth; j++) n += locations[j].copy_count || 0;
      return { ...l, n };
    });
  }

  // The wait for the places (style.css) ends once, and for good: with an answer, with a failed one (ensurePlaces), or
  // after a second, so the links are never left hidden, or taken away again when the rail is drawn anew.
  let placesTimer = null;
  function settlePlaces() {
    document.body.classList.add("places-settled");
  }

  function drawPlaces() {
    const el = document.getElementById("places");
    if (!el) return;
    const f = state.grid.facets;
    if (f) settlePlaces();
    else if (!placesTimer) placesTimer = setTimeout(settlePlaces, 1000);
    if (!f || !f.copy_counts) {
      el.innerHTML = "";
      return;
    }
    const onList = state.route.path === "/" || isSplit();
    const loc = state.grid.location_id || "";
    const medium = (state.grid.medium || []).join(",");
    const current = !onList ? null : loc || (medium === "streaming" ? "digital" : medium ? null : "");
    const row = (place, label, n, depth, ico) => {
      const qStr = placeQuery(place).toString();
      return `<a class="nav-row place" style="--depth:${Number(depth)}" data-place="${esc(place)}" href="#/${qStr ? `?${esc(qStr)}` : ""}"${String(current) === String(place) && current !== null ? ' aria-current="true"' : ""}>`
        + `${ico ? icon(ico) : ""}<span class="nav-row-label">${esc(label)}</span><span class="nav-row-count">${Number(n)}<span class="sr-only"> copies</span></span></a>`;
    };
    el.innerHTML = `<div class="nav-heading">Where</div>${row("", "Everywhere", f.copy_counts.total, 0, "disc")}`
      + placeCounts(f.locations || []).map((l) => row(String(l.id), l.name, l.n, l.depth, l.depth ? "" : "pin")).join("")
      + row("digital", "Digital", f.copy_counts.digital, 0, "cloud");
  }

  // The rail shows the places on every page, and only the list loads the facets: fetch them once for the others.
  let facetsAsked = false;
  function ensurePlaces() {
    drawPlaces();
    if (state.grid.facets || facetsAsked || !railQuery.matches || state.route.path === "/" || isSplit()) return;
    facetsAsked = true;
    api(`${isAdmin ? "/admin/api" : "/api"}/facets`).then((f) => {
      if (!state.grid.facets) state.grid.facets = f;
      drawPlaces();
    }).catch(settlePlaces).finally(() => { facetsAsked = false; });   // no places: the pages themselves are fine
  }

  // After a write on a page without the list. The list brings its own facets (grid.js).
  window.addEventListener("matinee:changed", () => {
    if (document.getElementById("grid-container")) return;
    if (!railQuery.matches) {
      state.grid.facets = null;   // asked for again when the rail or the list needs them
      return;
    }
    api(`${isAdmin ? "/admin/api" : "/api"}/facets`).then((f) => {
      state.grid.facets = f;
      drawPlaces();
    }).catch(() => {});
  });

export { drawPlaces, ensurePlaces, isNavOpen, isSplit, placeQuery, setNavOpen, showPanes, splitQuery };
