// Matinee — hash router, header, /admin/api/me and handleRoute.
import { api, closeFilterPopovers, isAdmin, state } from "./core.js";
import { icon } from "./icons.js";
import { hashWithoutEditorFilters, renderGrid } from "./grid.js";
import { renderDetail } from "./detail.js";
import { renderAdd, stopBarcodeScanner } from "./add.js";
import { closeModal } from "./forms.js";
import { renderStats } from "./stats.js";
import { renderCalendar } from "./calendar.js";
import { renderAbout, renderNotFound } from "./about.js";
import { renderAsk } from "./ask.js";
import { openMovieNightModal } from "./movie-night.js";
import { loadPeople } from "./people.js";
import { renderWanted } from "./wishlist.js";
import { renderSettings } from "./settings.js";
import { ensurePlaces, isSplit, setNavOpen, showPanes, splitQuery } from "./shell.js";

  // ================================================================= Router
  function parseHash(hashStr) {
    const raw = (hashStr || "").replace(/^#/, "").trim();
    if (!raw || raw === "/") {
      return { path: "/", params: {}, query: new URLSearchParams() };
    }

    const [pathPart, queryPart] = raw.split("?");
    const query = new URLSearchParams(queryPart || "");
    const segments = pathPart.replace(/^\/+|\/+$/g, "").split("/");

    if (segments.length === 0 || segments[0] === "") {
      return { path: "/", params: {}, query };
    }
    if (segments[0] === "t" && segments[1]) {
      return { path: "/t/:id", params: { id: segments[1] }, query };
    }
    if (segments[0] === "add") {
      return { path: "/add", params: {}, query };
    }
    if (segments[0] === "about") {
      return { path: "/about", params: {}, query };
    }
    if (segments[0] === "stats") {
      return { path: "/stats", params: {}, query };
    }
    if (segments[0] === "calendar") {
      const month = segments[1] || null;   // YYYY-MM, or null for this month
      const m = month && /^(\d{4})-(\d{2})$/.exec(month);
      if (segments.length > 2 || (month && !(m && +m[1] >= 1 && +m[2] >= 1 && +m[2] <= 12))) {
        return { path: "/404", params: {}, query };
      }
      return { path: "/calendar", params: { month }, query };
    }
    if (segments[0] === "ask") {
      return { path: "/ask", params: {}, query };
    }
    if (segments[0] === "wanted") {
      return { path: "/wanted", params: {}, query };
    }
    if (segments[0] === "settings") {
      return { path: "/settings", params: {}, query };
    }

    return { path: "/404", params: {}, query };
  }

  function updateHeader() {
    const brand = document.getElementById("brand-link");
    const nav = document.getElementById("nav-actions");
    if (!brand || !nav) return;

    brand.href = "#/";
    brand.innerHTML = `<span>Matinee</span>${isAdmin ? '<span class="badge-admin">Admin</span>' : ""}`;

    // Under 1100 px this is the menu behind the top bar's button; from there up it is the rail beside the page.
    const night = `
        <button type="button" class="btn btn-ghost nav-night" id="btn-header-movie-night" title="Movie Night Picker">
          ${icon("dice")} Movie Night
        </button>
        <div class="places" id="places"></div>
        <a href="#/" class="nav-row nav-first" id="btn-header-collection">
          ${icon("rows")} Collection
        </a>`;
    if (isAdmin) {
      nav.innerHTML = `${night}
        ${state.me && state.me.ask ? `<a href="#/ask" class="nav-row" id="btn-header-ask" title="Ask about the collection">
          ${icon("chat")} Ask
        </a>` : ""}
        <a href="#/wanted" class="nav-row" id="btn-header-wanted" title="Movies we want to buy">
          ${icon("tag")} Wanted
        </a>
        <a href="#/calendar" class="nav-row" id="btn-header-calendar">
          ${icon("calendar")} Calendar
        </a>
        <a href="#/stats" class="nav-row" id="btn-header-stats">
          ${icon("bars")} Stats
        </a>
        <a href="#/add" class="nav-row" id="btn-header-add">
          ${icon("plus")} Add Movie
        </a>
        <a href="#/settings" class="nav-row" id="btn-header-settings" aria-label="Settings">
          ${icon("gear")} Settings
        </a>
      `;
    } else {
      nav.innerHTML = `${night}
        <a href="#/calendar" class="nav-row" id="btn-header-calendar">
          ${icon("calendar")} Calendar
        </a>
        <a href="#/stats" class="nav-row" id="btn-header-stats">
          ${icon("bars")} Stats
        </a>
        <a href="/admin${location.hash || ""}" class="nav-row" id="btn-header-signin">
          ${icon("signin")} Sign In
        </a>
      `;
    }
    document.getElementById("btn-header-movie-night")?.addEventListener("click", () => openMovieNightModal());

    const activeId = { "/": "btn-header-collection", "/ask": "btn-header-ask", "/wanted": "btn-header-wanted", "/calendar": "btn-header-calendar", "/stats": "btn-header-stats", "/add": "btn-header-add", "/settings": "btn-header-settings" }[state.route?.path];
    if (activeId) document.getElementById(activeId)?.setAttribute("aria-current", "page");
    ensurePlaces();

    updateFooterLinks();
  }

  // The links that carry the current hash: the footer's, and the header's Sign In (a visitor). Searching rewrites the
  // hash without a hashchange, so the grid asks for them to be refreshed.
  function updateFooterLinks() {
    const signIn = document.getElementById("btn-header-signin");
    if (signIn) signIn.href = `/admin${location.hash || ""}`;
    const footerLinks = document.getElementById("footer-links");
    if (footerLinks) {
      if (isAdmin) {
        footerLinks.innerHTML = `
          <a href="#/">Collection</a> &nbsp;·&nbsp;
          <a href="#/calendar">Calendar</a> &nbsp;·&nbsp;
          <a href="#/stats">Stats</a> &nbsp;·&nbsp;
          <a href="#/about">About &amp; TMDB Attribution</a> &nbsp;·&nbsp;
          <a href="/${location.hash ? hashWithoutEditorFilters(location.hash) : ""}">Public View</a>
        `;
      } else {
        footerLinks.innerHTML = `
          <a href="#/">Collection</a> &nbsp;·&nbsp;
          <a href="#/calendar">Calendar</a> &nbsp;·&nbsp;
          <a href="#/stats">Stats</a> &nbsp;·&nbsp;
          <a href="#/about">About &amp; TMDB Attribution</a> &nbsp;·&nbsp;
          <a href="/admin${location.hash || ""}">Admin Sign In</a>
        `;
      }
    }
  }

  window.addEventListener("matinee:hashreplaced", updateFooterLinks);
  document.getElementById("btn-dock-movie-night")?.insertAdjacentHTML("afterbegin", icon("dice"));
  document.getElementById("btn-dock-movie-night")?.addEventListener("click", () => openMovieNightModal());

  function navigate(hash) {
    location.hash = hash;
  }

  // Editor capabilities (e.g. the Ask flag). Plain fetch, not api(): a 401 here
  // just means "no Ask entry points", not a sign-in-expired toast.
  async function loadMe() {
    try {
      const res = await fetch("/admin/api/me", { headers: { Accept: "application/json" } });
      state.me = res.ok ? await res.json() : null;
    } catch {
      state.me = null;
    }
  }
  // Do not let a slow /admin/api/me hold first paint: wait at most 2.5 s, then
  // refresh the header once it lands so the Ask button still appears.
  const mePromise = isAdmin ? loadMe() : Promise.resolve();
  const meReady = isAdmin
    ? Promise.race([mePromise, new Promise((r) => setTimeout(r, 2500))])
    : mePromise;
  mePromise.then(() => {
    if (isAdmin) updateHeader();
  });
  // People (editors only): never awaited, so it cannot hold first paint.
  if (isAdmin) state.peopleReady = loadPeople();

  async function handleRoute() {
    closeModal();
    setNavOpen(false);
    stopBarcodeScanner();
    const prevRoute = state.route;
    state.route = parseHash(location.hash);
    state.routeSeq += 1;
    document.title = "Matinee";   // a title page sets its own once it has loaded
    if (state.route.path !== "/" || prevRoute.path !== "/") closeFilterPopovers();   // a filter change keeps its menu
    const seq = state.routeSeq;
    await meReady;
    if (seq !== state.routeSeq) return;   // a newer hashchange already took over
    updateHeader();

    const view = document.getElementById("view");
    const browse = document.getElementById("browse");
    if (!view || !browse) return;

    const path = state.route.path;
    if (prevRoute.path === "/" && path !== "/") {   // for the way back to this same list
      state.grid.scrollY = window.scrollY;
      state.grid.scrollFor = state.grid.lastHash;
    }
    showPanes(path);
    ensurePlaces();

    if (path === "/") {
      state.grid.lastHash = location.hash || "#/";
      state.grid.query = state.route.query;
      state.grid.backFrom = prevRoute.path === "/t/:id" ? prevRoute.params.id : null;   // its row takes focus (grid.js)
      await renderGrid(browse, { arriving: prevRoute.path !== "/" });
    } else if (path === "/t/:id") {
      if (isSplit()) renderGrid(browse, { beside: true });   // drawn on its own: neither pane waits for the other
      await renderDetail(view, state.route.params.id, null, { arriving: true });
    } else if (path === "/add") {
      await renderAdd(view);
    } else if (path === "/stats") {
      await renderStats(view);
    } else if (path === "/calendar") {
      await renderCalendar(view, state.route.params.month);
    } else if (path === "/about") {
      renderAbout(view);
    } else if (state.route.path === "/ask" && isAdmin) {
      renderAsk(view);
    } else if (path === "/wanted") {
      await renderWanted(view);
    } else if (path === "/settings") {
      await renderSettings(view);
    } else {
      renderNotFound(view);
    }
  }

  // Crossing the width where a title sits beside the list: bring the list in, or let the title have the page.
  splitQuery.addEventListener("change", () => {
    if (state.route.path !== "/t/:id") return;
    showPanes(state.route.path);
    ensurePlaces();
    if (isSplit()) renderGrid(document.getElementById("browse"), { beside: true });
  });

export { handleRoute, navigate };
