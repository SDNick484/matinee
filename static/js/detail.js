// Matinee — title view: copies, ratings, watches, neighbours (7.3).
import {
  api, centsToDollars, certSlotHtml, esc, formatRuntime, getChipClass, isAdmin, redrawIfCurrent, state, toast, whileBusy,
  openPopover, closeFilterPopovers, writeThenRedraw
} from "./core.js";
import {
  BUCKET_LABELS, formatLastWatched, formatReadableDate, formatRelativeDate, getChipIcon,
  icon
} from "./icons.js";
import { navigate } from "./router.js";
import { activePeople, personDotsHTML, personTogglesHTML, readToggles } from "./people.js";
import { bindListChips, bindListsButton, listChipsHTML, listsButtonHTML } from "./lists.js";
import {
  downscaleImage, MAX_COVER_BYTES, openCopyModal, openCoverPreviewModal, openEditCopyModal
} from "./forms.js";
import { bindWantSection, wantSectionHTML } from "./wishlist.js";
import { playBarHtml, wirePlay } from "./play.js";
import { confirmModal } from "./modal.js";
import { isSplit } from "./shell.js";

  // ================================================================= 7.3 Detail Page
  // Editor-only line under a copy: the digital code (discs only, and only while it says something), the purchase date
  // and the price. The server never sends these three to a visitor, and only the admin title view calls this.
  const CODE_LABELS = { unredeemed: "Unredeemed code", redeemed: "Redeemed code", expired: "Expired code" };

  function copyExtraHTML(cp) {
    const parts = [];
    if (cp.kind === "physical" && CODE_LABELS[cp.code_status]) parts.push(CODE_LABELS[cp.code_status]);
    if (cp.purchased_on) parts.push(`Bought ${formatReadableDate(cp.purchased_on)}`);
    if (typeof cp.price_cents === "number") parts.push(centsToDollars(cp.price_cents));
    if (cp.fandango_id) parts.push("Fandango at Home link");
    if (cp.youtube_id) parts.push("YouTube link");
    return parts.length ? `<span class="copy-meta copy-extra">${esc(parts.join(" · "))}</span>` : "";
  }

  // Prev and Next follow the list. It can arrive after the title (a deep link) or change beside it, so the newest title
  // page leaves its refresh here.
  let refreshArrows = () => {};
  window.addEventListener("matinee:listloaded", () => refreshArrows());

  let drawSeq = 0;   // the page stays usable while it is redrawn, so only the newest redraw may draw
  // The newest rating given here. It outranks an answer that left the server before it was saved.
  let given = { id: null, value: null, saving: false, n: 0 };

  // ▶ on the row of the title that is open beside the list.
  window.addEventListener("matinee:played", (e) => {
    const view = document.getElementById("view");
    if (e.detail.title && view && isSplit() && String(state.route.params.id) === String(e.detail.id)) {
      renderDetail(view, state.route.params.id, e.detail.title);
    }
  });

  // `fresh` is the title's detail when the caller already has it (the play route answers with it). `arriving` is true
  // when the user has just come to this title; without it this is the same page again after a write, so it is redrawn
  // in place: no loading screen, no scroll, and focus stays on the control that was used.
  async function renderDetail(container, titleId, fresh = null, { arriving = false } = {}) {
    const seq = state.routeSeq;   // see core.js: stop after an await once the user has navigated away
    if (arriving || !container.querySelector(".detail-view")) {
      window.scrollTo({ top: 0, behavior: "instant" });
      container.innerHTML = `
        <div class="page-loading">Loading movie details…</div>
      `;
    }
    const mine = ++drawSeq;
    const gone = () => seq !== state.routeSeq || mine !== drawSeq;
    const givenBefore = given.n;

    const apiPrefix = isAdmin ? "/admin/api" : "/api";
    let title;
    try {
      title = fresh || await api(`${apiPrefix}/titles/${titleId}`);
    } catch (err) {
      if (gone()) return;
      if (err.status === 404) {
        container.innerHTML = `
          <div class="empty-state">
            <h2>Movie not found</h2>
            <p>This movie does not exist in the collection.</p>
            <a href="#/" class="btn">Back to collection</a>
          </div>
        `;
      } else {
        container.innerHTML = `
          <div class="empty-state">
            <h2>Unable to load movie</h2>
            <p>${esc(err.message)}</p>
            <a href="#/" class="btn btn-ghost">Back to collection</a>
          </div>
        `;
      }
      return;
    }

    if (given.id === String(titleId) && (given.saving || given.n !== givenBefore)) title.user_rating = given.value;

    const runtimeStr = formatRuntime(title.runtime);
    const metaParts = [];
    if (title.year) metaParts.push(esc(title.year));
    if (runtimeStr) metaParts.push(esc(runtimeStr));
    if (title.certification || isAdmin) {
      metaParts.push(`<span id="cert-slot">${certSlotHtml(title)}</span>`);
    }

    // Outside scores, each under its own name.
    const omdb = title.omdb || {};
    const has = (v) => v !== null && v !== undefined;
    const scores = [];
    if (title.tmdb_vote && title.tmdb_vote > 0) scores.push(["TMDB", title.tmdb_vote.toFixed(1)]);
    if (has(omdb.imdb_rating)) {
      const imdbId = omdb.imdb_id || title.imdb_id;
      const votes = omdb.imdb_votes ? `${Number(omdb.imdb_votes).toLocaleString()} votes` : "";
      const value = Number(omdb.imdb_rating).toFixed(1);
      scores.push(["IMDb", imdbId
        ? `<a href="https://www.imdb.com/title/${encodeURIComponent(imdbId)}/" target="_blank" rel="noopener noreferrer" title="${esc(votes || "Open on IMDb")}">${value}</a>`
        : value]);
    }
    if (has(omdb.rotten_tomatoes_score)) scores.push(["Rotten Tomatoes", `${Number(omdb.rotten_tomatoes_score)}%`]);
    if (has(omdb.metacritic_score)) scores.push(["Metacritic", String(Number(omdb.metacritic_score))]);

    const posterDetailSrc = title.poster_large_url || title.poster_url || (title.poster_file ? `/images/${esc(title.poster_file)}` : null);
    const posterHtml = posterDetailSrc
      ? `<img src="${esc(posterDetailSrc)}" alt="${esc(title.title)}" data-poster-fallback="${esc(title.title)}">`
      : `<div class="poster-ph" style="height:100%">${esc(title.title)}</div>`;

    const copies = title.copies || [];

    // "Who watched" (editors only, and only once a person exists): otherwise this view is exactly as before.
    if (isAdmin && state.peopleReady) await state.peopleReady;   // started once by router.js
    if (gone()) return;
    document.title = `${title.title}${title.year ? ` (${title.year})` : ""} · Matinee`;   // router.js resets it elsewhere
    const people = isAdmin ? activePeople() : [];
    const showWho = people.length > 0;
    const whoLabel = "Who watched";
    // A recent watch of an R, PG-13 or NC-17 movie starts with the adults only (people.ADULT_CERTS; the MCP differs for
    // PG-13). title.certification is the effective one (override, else TMDB). With no active adult: everyone.
    const ratedIds = () => {
      const adultsOnly = ["R", "PG-13", "NC-17"].includes(title.certification) && people.some((p) => p.kind === "adult");
      return people.filter((p) => !adultsOnly || p.kind === "adult").map((p) => p.id);
    };
    const whoRowHTML = () =>
      `<div class="log-line who-watched" id="who-watched-row"><span class="log-label who-watched-label">Who watched</span>${personTogglesHTML(ratedIds(), whoLabel)}</div>`;
    // "Everyone", "Adults", "Kids", or the names.
    const whoSummary = (ids) => {
      const of = (kind) => people.filter((p) => p.kind === kind).map((p) => p.id);
      const same = (list) => list.length > 0 && list.length === ids.length && list.every((id) => ids.includes(id));
      if (!ids.length) return "Nobody";
      if (same(people.map((p) => p.id))) return "Everyone";
      if (same(of("adult"))) return "Adults";
      if (same(of("kid"))) return "Kids";
      return people.filter((p) => ids.includes(p.id)).map((p) => p.name).join(", ");
    };
    const watchDatesHTML = (w) =>
      w.date_bucket && BUCKET_LABELS[w.date_bucket]
        ? (w.date_bucket === "unknown"
            ? `<span class="watch-row-date">Watched (Date unknown)</span><span class="badge badge-subtle">Historical</span>`
            : `<span class="watch-row-date">Watched ${esc(BUCKET_LABELS[w.date_bucket])}</span><span class="badge badge-subtle">Estimated</span>`
          )
        : (w.watched_date
            ? `<span class="watch-row-date">${formatReadableDate(w.watched_date)}</span><span class="watch-row-rel">${formatRelativeDate(w.watched_date)}</span>`
            : `<span class="watch-row-date">Watched (Date unknown)</span><span class="badge badge-subtle">Historical</span>`
          );
    const watchWhoHTML = (w) => {
      if (!showWho) return "";
      const assumed = w.attendance === "assumed_adults" ? "adults" : w.attendance === "assumed_everyone" ? "everyone" : null;
      return `<button type="button" class="watch-who-btn" aria-expanded="false">${personDotsHTML(w.attendees || [], { assumed })}<span class="sr-only">, change who watched</span></button>`;
    };
    const watchRowHTML = (w, idx) => `
                <div class="watch-row ${idx >= 3 ? "watch-row-extra hidden" : ""}" data-watch-id="${w.id}">
                  <div class="watch-row-main">
                    ${watchDatesHTML(w)}
                    ${watchWhoHTML(w)}
                  </div>
                  ${w.notes ? `<div class="watch-row-notes">${esc(w.notes)}</div>` : ""}
                  ${
                    isAdmin
                      ? `<button type="button" class="btn-ico btn-delete-watch" data-id="${w.id}" title="Delete watch entry" aria-label="Delete this watch">${icon("trash")}</button>`
                      : ""
                  }
                </div>
              `;

    // Prev/Next come from the whole collection, which a deep link has not loaded yet: draw the page now with the arrows
    // off and fill them in when the list arrives (below, after the page is drawn).
    const titlesList = state.grid.titles || [];
    const adjacentOf = (list) => {
      const i = list.findIndex((t) => t.id === Number(titleId));
      return [i > 0 ? list[i - 1] : null, i >= 0 && i < list.length - 1 ? list[i + 1] : null];
    };
    const [prevMovie, nextMovie] = adjacentOf(titlesList);

    const arrow = (id, movie, label, key, text) => `<a href="${movie ? `#/t/${movie.id}` : "#"}" class="nav-arrow-btn ${!movie ? "disabled" : ""}" id="${id}"
               title="${movie ? `${label}: ${esc(movie.title)} (${key})` : `No ${label.toLowerCase()} movie`}" aria-label="${label} movie"
               ${!movie ? 'aria-disabled="true" tabindex="-1"' : ""}>${text}</a>`;
    const rated = title.user_rating !== null && title.user_rating !== undefined;
    const ratingText = (v) => (v !== null && v !== undefined
      ? `<span class="star" aria-hidden="true">★</span> ${Number(v).toFixed(1)} <small>/ 10</small>` : "Unrated");

    const copyHTML = (cp) => {
      const digital = cp.kind === "digital";
      const path = (cp.location_path || "").split(" › ").filter(Boolean);
      const lead = digital ? cp.service || "Digital" : path.length ? path[path.length - 1] : "No location";
      const rest = digital ? "" : path.slice(0, -1).join(" › ");
      const edition = cp.edition ? `<span class="copy-edition">${esc(cp.edition)}</span>` : "";
      const addedInfo = cp.added_by ? `<span class="copy-meta">Added by ${esc(cp.added_by)}</span>` : "";
      return `
                    <div class="copy-row" data-copy-id="${cp.id}">
                      <div class="copy-info">
                        <span class="copy-lead${digital || path.length ? "" : " is-missing"}">${esc(lead)}</span>
                        ${rest ? `<span class="copy-location">${esc(rest)}</span>` : ""}
                        ${edition}
                        ${isAdmin ? copyExtraHTML(cp) : ""}
                        ${addedInfo}
                      </div>
                      <span class="chip ${getChipClass(cp.format)}">${getChipIcon(cp.format)}${esc(cp.format)}</span>
                      ${
                        isAdmin
                          ? `
                        <div class="copy-actions">
                          <button type="button" class="btn-ico btn-edit-copy" data-copy="${esc(JSON.stringify(cp))}" aria-label="Edit ${esc(cp.format)} copy" title="Edit">${icon("edit")}</button>
                          <button type="button" class="btn-ico btn-delete-copy" data-id="${cp.id}" aria-label="Delete ${esc(cp.format)} copy" title="Delete">${icon("trash")}</button>
                        </div>
                      `
                          : ""
                      }
                    </div>
                  `;
    };

    const busy = container.querySelector("[data-had-focus]");   // the button that made the change (core.js whileBusy)
    let had = busy ? busy.id : container.contains(document.activeElement) ? document.activeElement.id : "";
    if (busy && !had) had = busy.matches(".btn-delete-copy") ? "btn-add-copy" : busy.matches(".btn-delete-watch") ? "btn-log-watch" : "";
    container.innerHTML = `
      <div class="detail-view">
        <div class="detail-nav-bar">
          <a href="${state.grid.lastHash || "#/"}" class="back-link" id="btn-back">${icon("left")}Collection</a>
          <div class="detail-adjacent-nav">
            ${arrow("btn-prev-movie", prevMovie, "Previous", "←", `${icon("left")}<span>Prev</span>`)}
            ${arrow("btn-next-movie", nextMovie, "Next", "→", `<span>Next</span>${icon("right")}`)}
            ${isAdmin ? `
            <div class="filter-popover" id="popover-more">
              <button type="button" class="btn-ico" id="btn-more" aria-expanded="false" aria-label="More" title="More">${icon("more")}</button>
              <div class="popover-menu" popover="manual" role="group" aria-label="More for this movie">
                <button type="button" class="menu-item" id="btn-refresh-tmdb">${icon("refresh")}Refresh from TMDB</button>
                <button type="button" class="menu-item" id="btn-change-cover">${icon("image")}Change cover</button>
                ${title.custom_poster ? `<button type="button" class="menu-item" id="btn-revert-cover">${icon("undo")}Use TMDB poster</button>` : ""}
                <button type="button" class="menu-item is-danger" id="btn-delete-title">${icon("trash")}Delete title</button>
                <button type="button" class="btn btn-ghost sheet-done" data-close-menu>Cancel</button>
              </div>
            </div>
            <input type="file" id="input-cover" accept="image/jpeg,image/png,image/webp,image/*" hidden>` : ""}
          </div>
        </div>

        <article class="detail-doc">
        <section class="hero">
          <div class="hero-poster">
            ${posterHtml}
          </div>
          <div class="hero-head">
            <h1 class="hero-title${title.title.length > 60 ? " is-long" : ""}">${esc(title.title)}</h1>
            <div class="meta-line">${metaParts.join('<span class="sep" aria-hidden="true">·</span>')}</div>
            ${title.genres && title.genres.length > 0 ? `<div class="hero-line">${title.genres.map(esc).join(", ")}</div>` : ""}
            ${title.collection_name ? `<div class="hero-line">${esc(title.collection_name)}</div>` : ""}
          </div>
          <div class="hero-info">
            ${isAdmin ? playBarHtml(title) : ""}
            ${scores.length ? `<dl class="scores">${scores.map(([k, v]) => `<div><dt>${k}</dt><dd>${v}</dd></div>`).join("")}</dl>` : ""}
            ${(title.lists || []).length || isAdmin ? `<div class="lists-line">${listChipsHTML(title)}${isAdmin ? listsButtonHTML() : ""}</div>` : ""}
            ${
              isAdmin
                ? `
            <div class="watch-now">
              <button type="button" class="btn" id="btn-watched-today">+ Watched Today</button>
              ${showWho ? `
              <div class="filter-popover" id="popover-who">
                <button type="button" class="btn btn-ghost" id="btn-who" aria-expanded="false"><span class="sr-only">Who watched: </span><span id="who-summary">${esc(whoSummary(ratedIds()))}</span>${icon("chev", "chev")}</button>
                <div class="popover-menu who-menu" popover="manual" role="group" aria-label="Who watched">
                  ${personTogglesHTML(ratedIds(), "Who is watching")}
                  <button type="button" class="btn btn-ghost sheet-done" data-close-menu>Done</button>
                </div>
              </div>` : ""}
            </div>`
                : ""
            }
          </div>
        </section>

        <section class="detail-section">
          <div class="section-head">
            <h2>Where it is</h2>
            ${isAdmin ? `<button type="button" class="btn btn-ghost" id="btn-add-copy">${icon("plus")}Add copy</button>` : ""}
          </div>
          ${
            copies.length === 0
              ? `<div class="section-empty">Not in the collection right now.</div>`
              : `<div class="copies-list lines">${copies.map(copyHTML).join("")}</div>`
          }
        </section>

        ${
          isAdmin
            ? `
        <section class="detail-section" aria-label="Household rating">
          <div class="rating-widget" id="rating-widget">
            <div class="rating-header">
              <span class="rating-score-display" id="rating-display">${ratingText(title.user_rating)}</span>
              <span class="rating-label">Household rating</span>
            </div>
            <div class="rating-controls">
              <button type="button" class="btn btn-ghost rating-step-btn" id="btn-rating-minus" aria-label="Decrease rating by 0.5">−</button>
              <input type="range" class="rating-slider" id="rating-slider" min="0" max="10" step="0.5" value="${rated ? title.user_rating : 7.0}" aria-label="Household rating" aria-valuetext="${rated ? Number(title.user_rating).toFixed(1) : "Unrated"}">
              <button type="button" class="btn btn-ghost rating-step-btn" id="btn-rating-plus" aria-label="Increase rating by 0.5">+</button>
              <button type="button" class="btn btn-ghost" id="btn-rating-clear" ${rated ? "" : "disabled"}>Clear</button>
            </div>
          </div>
        </section>`
            : rated
            ? `
        <section class="detail-section" aria-label="Household rating">
          <div class="rating-widget rating-widget-public">
            <div class="rating-header">
              <span class="rating-score-display">${ratingText(title.user_rating)}</span>
              <span class="rating-label">Household rating</span>
            </div>
          </div>
        </section>`
            : ""
        }

        ${
          title.overview
            ? `
        <section class="detail-section">
          <div class="section-head"><h2>Overview</h2></div>
          <p class="overview-text">${esc(title.overview)}</p>
        </section>`
            : ""
        }

        <section class="detail-section watch-section">
          <div class="section-head">
            <div>
              <h2>Watch history</h2>
              <div class="last-watched-tag" id="last-watched-tag">${formatLastWatched(title.last_watched, title.watch_count)}</div>
            </div>
          </div>
          ${
            isAdmin
              ? `
          <div class="watch-log-form lines">
            ${showWho ? whoRowHTML() : ""}
            <div class="log-line">
              <label class="log-label" for="input-watch-date">On a date</label>
              <div class="watch-log-inputs">
                <input type="date" id="input-watch-date" class="watch-date-input" max="${new Date().toISOString().slice(0, 10)}">
                <button type="button" class="btn btn-ghost" id="btn-log-watch">Log Date</button>
              </div>
            </div>
            <div class="log-line">
              <span class="log-label" id="bucket-label">Not sure when</span>
              <div class="watch-bucket-buttons" role="group" aria-labelledby="bucket-label">
                ${Object.entries(BUCKET_LABELS).map(([k, l]) => `<button type="button" class="btn btn-watch-bucket" data-bucket="${k}"${showWho ? ' aria-pressed="false"' : ""}>${l}</button>`).join("")}
                ${showWho ? `<button type="button" class="btn btn-ghost" id="btn-log-bucket" hidden>Log</button>` : ""}
              </div>
            </div>
          </div>
          `
              : ""
          }
          ${
            !title.watches || title.watches.length === 0
              ? `<div class="section-empty">No recorded watches yet.</div>`
              : `
          <div class="watch-log-list lines" id="watch-log-list">${title.watches.map((w, idx) => watchRowHTML(w, idx)).join("")}</div>
          ${title.watches.length > 3 ? `<button type="button" class="btn btn-ghost watch-toggle-btn" id="btn-toggle-watches">Show all ${title.watches.length} watches</button>` : ""}
          `
          }
        </section>

        ${isAdmin ? `<section class="detail-section"><div class="section-head"><h2>Wanted</h2></div>${wantSectionHTML(title)}</section>` : ""}
        </article>
      </div>
    `;
    if (had) document.getElementById(had)?.focus({ preventScroll: true });

    const setArrow = (id, movie, label, key) => {
      const a = document.getElementById(id);
      if (!a) return;
      a.href = movie ? `#/t/${movie.id}` : "#";
      a.classList.toggle("disabled", !movie);
      a.title = movie ? `${label}: ${movie.title} (${key})` : `No ${label.toLowerCase()} movie`;
      if (movie) {
        a.removeAttribute("aria-disabled");
        a.removeAttribute("tabindex");
      } else {
        a.setAttribute("aria-disabled", "true");
        a.tabIndex = -1;
      }
    };
    refreshArrows = () => {
      if (seq !== state.routeSeq) return;
      const [prev, next] = adjacentOf(state.grid.titles || []);
      setArrow("btn-prev-movie", prev, "Previous", "←");
      setArrow("btn-next-movie", next, "Next", "→");
    };
    if (!titlesList.length && !isSplit()) {   // beside the list, the list brings it
      api(`${apiPrefix}/titles?sort=title`).then((data) => {
        if (seq !== state.routeSeq) return;   // the user left this title: the grid loads its own list
        state.grid.titles = data.titles || [];
        refreshArrows();
      }).catch(() => {});   // no arrows: the page itself is fine
    }

    // The More and Who watched menus
    [["btn-more", "popover-more"], ["btn-who", "popover-who"]].forEach(([btnId, popId]) => {
      const popover = document.getElementById(popId);
      document.getElementById(btnId)?.addEventListener("click", () => {
        const wasOpen = popover.classList.contains("open");
        closeFilterPopovers();
        if (!wasOpen) openPopover(popover);
      });
    });
    // A choice in More closes it, and focus waits on its button for whatever the choice opens.
    document.getElementById("popover-more")?.querySelectorAll(".menu-item").forEach((b) => {
      b.addEventListener("click", () => {
        closeFilterPopovers();
        document.getElementById("btn-more")?.focus({ preventScroll: true });
      });
    });

    // Hook up Back button to maintain scroll and active filters
    document.getElementById("btn-back")?.addEventListener("click", (e) => {
      e.preventDefault();
      location.hash = state.grid.lastHash || "#/";
    });

    // List chips (everyone) and the editor's Lists sheet, which re-renders this page after a change.
    bindListChips(container);
    bindListsButton(container, title, () => redrawIfCurrent(seq, () => renderDetail(container, titleId)));

    // Editor controls (7.4)
    if (isAdmin) {
      // Play on the TV: after a start, draw this page again from the answer so the new watch shows.
      wirePlay(container.querySelector(".detail-view"), () => title, undefined, (res) => {
        if (res.detail) redrawIfCurrent(seq, () => renderDetail(container, titleId, res.detail));
      });

      const bindCertOverride = () => {
        document.getElementById("cert-override")?.addEventListener("change", async (e) => {
          const sel = e.target;
          try {
            const res = await api(`/admin/api/titles/${title.id}/certification`, {
              method: "PUT",
              body: { certification: sel.value === "" ? null : sel.value },
            });
            title.certification = res.certification;
            title.certification_tmdb = res.certification_tmdb;
            title.certification_override = res.certification_override;
            if (!whoByHand) setToggles(defaultIds(currentWhen()));   // the new certification's default, unless changed by hand
            const slot = document.getElementById("cert-slot");
            if (slot) slot.innerHTML = certSlotHtml(title);
            bindCertOverride();
            toast("Certification updated");
          } catch (err) {
            sel.value = title.certification_override || "";
            toast(err.message || "Failed to update certification");
          }
        });
      };
      bindCertOverride();

      document.getElementById("btn-add-copy")?.addEventListener("click", () => {
        openCopyModal({ tmdb_id: title.tmdb_id, title_id: title.id, title: title.title });
      });

      bindWantSection(title, () => redrawIfCurrent(seq, () => renderDetail(container, titleId)));

      container.querySelectorAll(".btn-edit-copy").forEach((btn) => {
        btn.addEventListener("click", () => {
          const cp = JSON.parse(btn.dataset.copy);
          openEditCopyModal(cp, title);
        });
      });

      container.querySelectorAll(".btn-delete-copy").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const copyId = btn.dataset.id;
          const cp = copies.find((c) => String(c.id) === copyId) || {};
          const last = copies.length === 1 ? " It is the only copy, so the movie leaves the collection. Its rating and watch history stay." : " The movie, its rating and its watch history stay.";
          if (!await confirmModal({ title: "Delete this copy?", body: `${cp.format || "Copy"}${cp.location_path || cp.service ? `, ${cp.location_path || cp.service}` : ""}.${last}`, action: "Delete copy" })) return;
          await whileBusy(btn, async () => {
            try {
              await writeThenRedraw(
                () => api(`/admin/api/copies/${copyId}`, { method: "DELETE" }),
                () => renderDetail(container, titleId)
              );
              toast("Copy deleted");
            } catch (err) {
              toast(err.message || "Failed to delete copy");
            }
          });
        });
      });

      document.getElementById("btn-refresh-tmdb")?.addEventListener("click", async () => {
        await whileBusy(document.getElementById("btn-refresh-tmdb"), async () => {
          try {
            await writeThenRedraw(
              () => api(`/admin/api/titles/${titleId}/refresh`, { method: "POST" }),
              () => renderDetail(container, titleId)
            );
            toast("Refreshed from TMDB");
          } catch (err) {
            toast(err.message || "Failed to refresh");
          }
        });
      });

      const coverInput = document.getElementById("input-cover");
      document.getElementById("btn-change-cover")?.addEventListener("click", () => coverInput?.click());
      coverInput?.addEventListener("change", async () => {
        const file = coverInput.files && coverInput.files[0];
        coverInput.value = "";
        if (!file) return;
        const blob = await downscaleImage(file);
        if (blob.size > MAX_COVER_BYTES) {
          toast("That image is over 8 MB. Try a smaller photo.");
          return;
        }
        openCoverPreviewModal(title, blob, async () => {
          const form = new FormData();
          form.append("poster", blob, blob.type === "image/jpeg" ? "cover.jpg" : file.name);
          await writeThenRedraw(
            () => api(`/admin/api/titles/${titleId}/poster`, { method: "POST", body: form }),
            () => renderDetail(container, titleId)
          );
          toast("Cover updated");
        });
      });

      document.getElementById("btn-revert-cover")?.addEventListener("click", async (e) => {
        const btn = e.currentTarget;
        if (!await confirmModal({ title: "Use the TMDB poster?", body: `Your own cover for ${title.title} is deleted.`, action: "Delete my cover" })) return;
        await whileBusy(btn, async () => {
          try {
            await writeThenRedraw(
              () => api(`/admin/api/titles/${titleId}/poster`, { method: "DELETE" }),
              () => renderDetail(container, titleId)
            );
            toast("Using the TMDB poster");
          } catch (err) {
            toast(err.message || "Failed to remove cover");
          }
        });
      });

      document.getElementById("btn-delete-title")?.addEventListener("click", async (e) => {
        const btn = e.currentTarget;
        if (!await confirmModal({ title: `Delete ${title.title}?`, body: "Its copies, rating and watch history are deleted with it. This cannot be undone.", action: "Delete title" })) return;
        await whileBusy(btn, async () => {
          try {
            // The user may have moved on while it deleted: then they stay where they are.
            await writeThenRedraw(() => api(`/admin/api/titles/${titleId}`, { method: "DELETE" }), () => navigate("#/"));
            toast("Title deleted");
          } catch (err) {
            toast(err.message || "Failed to delete title");
          }
        });
      });

      // Rating control listeners
      const slider = document.getElementById("rating-slider");
      const display = document.getElementById("rating-display");
      const clearBtn = document.getElementById("btn-rating-clear");
      const minusBtn = document.getElementById("btn-rating-minus");
      const plusBtn = document.getElementById("btn-rating-plus");

      // The filled part of the track, amber up to the rating and empty while there is none.
      const paintSlider = (val) => {
        const none = val === null || val === undefined;
        slider.style.setProperty("--v", `${none ? 0 : val * 10}%`);
        slider.classList.toggle("is-unrated", none);
        slider.setAttribute("aria-valuetext", none ? "Unrated" : Number(val).toFixed(1));
      };
      if (slider) paintSlider(title.user_rating);

      let currentRating = title.user_rating;
      let saveTimer = null;

      const triggerSave = (val) => {
        currentRating = val;
        if (display) display.innerHTML = ratingText(val);
        if (clearBtn) clearBtn.disabled = val === null || val === undefined;
        if (slider) {
          if (val !== null && val !== undefined) slider.value = val;
          paintSlider(val);
        }

        const n = given.n + 1;
        given = { id: String(titleId), value: val, saving: true, n };
        const settle = () => { if (given.n === n) given.saving = false; };
        clearTimeout(saveTimer);
        saveTimer = setTimeout(async () => {
          try {
            await api(`${apiPrefix}/titles/${titleId}/rating`, {
              method: "PUT",
              body: { rating: val },
            });
            settle();
            title.user_rating = val;
            if (state.grid.titles) {
              const gt = state.grid.titles.find((t) => t.id === Number(titleId));
              if (gt) gt.user_rating = val;
            }
            toast(val !== null && val !== undefined ? `Rating saved (★ ${Number(val).toFixed(1)})` : "Rating cleared");
          } catch (e) {
            settle();
            toast(e.message || "Failed to save rating");
          }
        }, 300);
      };

      slider?.addEventListener("input", (e) => {
        triggerSave(Number(e.target.value));
      });

      minusBtn?.addEventListener("click", () => {
        const base = currentRating !== null && currentRating !== undefined ? currentRating : 7.0;
        const val = Math.max(0.0, Math.round((base - 0.5) * 2) / 2);
        triggerSave(val);
      });

      plusBtn?.addEventListener("click", () => {
        const base = currentRating !== null && currentRating !== undefined ? currentRating : 7.0;
        const val = Math.min(10.0, Math.round((base + 0.5) * 2) / 2);
        triggerSave(val);
      });

      clearBtn?.addEventListener("click", () => {
        triggerSave(null);
      });

      // Watch history listeners
      const inputWatchDate = document.getElementById("input-watch-date");
      const btnLogWatch = document.getElementById("btn-log-watch");
      const whoRow = document.getElementById("who-watched-row");
      // With the Who watched row a bucket button only chooses a bucket (and resets the toggles), so it stays enabled.
      const logButtons = () => [
        document.getElementById("btn-watched-today"),
        btnLogWatch,
        document.getElementById("btn-log-bucket"),
        ...(whoRow ? [] : container.querySelectorAll(".btn-watch-bucket")),
      ].filter(Boolean);
      // With every "Who watched" toggle off there is nobody to log, so every log button is disabled.
      let logging = false;   // a watch is being logged: every log button stays off until the answer and the redraw
      const syncLogButtons = () => {
        const none = !!whoRow && readToggles(whoRow).length === 0;
        logButtons().forEach((b) => { b.disabled = none || logging; });
      };
      // One log request at a time: "+ Watched Today", Log Date and the bucket buttons all add a watch, and the server
      // does not dedupe, so a second tap while one is out would log twice.
      const logWhileBusy = async (fn) => {
        if (logging) return;
        logging = true;
        await whileBusy(logButtons(), fn, () => { logging = false; syncLogButtons(); });
      };
      // Who a log records when the page sends no attendees (app.default_attendees): every active person, or only
      // the active adults for a watch over ten years old, the "10+ Years" bucket (ruling R21) or a date before
      // today minus ten years (decision D2), or when the title is rated R, PG-13 or NC-17 (ratedIds). The page sends `attendees` only when the toggles differ from that
      // default, so an untouched row leaves the choice to the server; absent entirely when no people exist.
      // The cutoff uses the UTC date, as the server does.
      const tenYearsAgo = (() => {
        const [y, m, d] = new Date().toISOString().slice(0, 10).split("-");
        return m === "02" && d === "29" ? `${Number(y) - 10}-03-01` : `${Number(y) - 10}-${m}-${d}`;
      })();
      const isOld = ({ bucket, date } = {}) => bucket === "over_10_years" || Boolean(date && date < tenYearsAgo);
      const defaultIds = (when) => (isOld(when) ? people.filter((p) => p.kind === "adult").map((p) => p.id) : ratedIds());
      let whoByHand = false;   // set once the editor taps a toggle; a certification change then leaves them alone
      const currentWhen = () => (chosenBucket ? { bucket: chosenBucket } : { date: inputWatchDate?.value });
      const attendeesBody = (when) => {
        if (!whoRow) return {};
        const picked = readToggles(whoRow);
        const def = defaultIds(when);
        const same = picked.length === def.length && def.every((id) => picked.includes(id));
        return same ? {} : { attendees: picked };
      };
      // Who watched is one choice shown twice: in the log form and in the menu beside "+ Watched Today".
      const whoMenu = document.querySelector("#popover-who .popover-menu");
      const setToggles = (ids) => {
        [whoRow, whoMenu].forEach((root) => root?.querySelectorAll(".person-toggle").forEach((t) => {
          t.setAttribute("aria-pressed", ids.includes(parseInt(t.dataset.personId, 10)) ? "true" : "false");
        }));
        const summary = document.getElementById("who-summary");
        if (summary) summary.textContent = whoSummary(ids);
        syncLogButtons();
      };
      [whoRow, whoMenu].forEach((root) => root?.addEventListener("click", (e) => {
        const t = e.target.closest(".person-toggle");
        if (!t) return;
        whoByHand = true;
        const id = parseInt(t.dataset.personId, 10);
        const ids = readToggles(whoRow);
        setToggles(ids.includes(id) ? ids.filter((x) => x !== id) : [...ids, id]);
      }));

      // Undo for a watch just logged: delete it, and put the title back on any list the watch took it off.
      const undoWatch = (res) => ({
        label: "Undo",
        run: async () => {
          try {
            await writeThenRedraw(async () => {
              await api(`${apiPrefix}/titles/${titleId}/watches/${res.watch.id}`, { method: "DELETE" });
              for (const l of (title.lists || []).filter((x) => (res.removed_from || []).includes(x.name))) {
                await api(`${apiPrefix}/lists/${l.id}/titles/${titleId}`, { method: "PUT" });
              }
            }, () => {   // the message outlives the page: redraw only while this title is still the one open
              if (state.route.path === "/t/:id" && String(state.route.params.id) === String(titleId)) return renderDetail(container, titleId);
            });
            toast("Watch removed");
          } catch (err) {
            toast(err.message || "Could not undo");
          }
        },
      });
      const UNDO_MS = 8000;

      document.getElementById("btn-watched-today")?.addEventListener("click", () => logWhileBusy(async () => {
        try {
          const todayIso = new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 10);
          const res = await writeThenRedraw(() => api(`${apiPrefix}/titles/${titleId}/watches`, {
            method: "POST",
            // The live flag is what lets Home Assistant hear about it; Log Date and MCP never send it.
            body: { watched_date: todayIso, live: true, ...attendeesBody({ date: todayIso }) },
          }), () => renderDetail(container, titleId));
          toast("Marked as watched today!", UNDO_MS, undoWatch(res));
        } catch (e) {
          toast(e.message || "Failed to mark as watched");
        }
      }));

      // Picking a date more than ten years back switches the kids off (decision D2); back inside ten years, everyone.
      // The toggles are reset only when that changes, so a correction made for one recent date survives another.
      let dateIsOld = false;
      inputWatchDate?.addEventListener("input", () => {
        const old = isOld({ date: inputWatchDate.value });
        if (old === dateIsOld) return;
        dateIsOld = old;
        setToggles(defaultIds({ date: inputWatchDate.value }));
      });

      btnLogWatch?.addEventListener("click", () => {
        const val = inputWatchDate?.value?.trim();
        if (!val) {
          toast("Please choose a date");
          return;
        }
        logWhileBusy(async () => {
          try {
            const res = await writeThenRedraw(() => api(`${apiPrefix}/titles/${titleId}/watches`, {
              method: "POST",
              body: { watched_date: val, ...attendeesBody({ date: val }) },
            }), () => renderDetail(container, titleId));
            toast(`Logged watch date: ${val}`, UNDO_MS, undoWatch(res));
          } catch (e) {
            toast(e.message || "Failed to log watch date");
          }
        });
      });

      const logBucket = (bucket) => logWhileBusy(async () => {
        const label = BUCKET_LABELS[bucket] || bucket;
        try {
          const res = await writeThenRedraw(() => api(`${apiPrefix}/titles/${titleId}/watches`, {
            method: "POST",
            body: { date_bucket: bucket, ...attendeesBody({ bucket }) },
          }), () => renderDetail(container, titleId));
          toast(`Logged watch: ${label}`, UNDO_MS, undoWatch(res));
        } catch (e) {
          toast(e.message || "Failed to log watch");
        }
      });
      // Without people a bucket logs on one tap, as before. With the Who watched row a bucket is chosen first: the
      // toggles switch to that bucket's default (kids off for "10+ Years"), the editor can change them, then Log.
      const btnLogBucket = document.getElementById("btn-log-bucket");
      let chosenBucket = null;
      container.querySelectorAll(".btn-watch-bucket").forEach((btn) => {
        btn.addEventListener("click", () => {
          const bucket = btn.dataset.bucket;
          if (!whoRow) {
            logBucket(bucket);
            return;
          }
          chosenBucket = chosenBucket === bucket ? null : bucket;
          container.querySelectorAll(".btn-watch-bucket").forEach((b) => {
            b.setAttribute("aria-pressed", b.dataset.bucket === chosenBucket ? "true" : "false");
          });
          setToggles(defaultIds({ bucket: chosenBucket }));
          if (btnLogBucket) {
            btnLogBucket.hidden = !chosenBucket;
            btnLogBucket.textContent = chosenBucket ? `Log ${BUCKET_LABELS[chosenBucket] || chosenBucket}` : "Log";
          }
        });
      });
      btnLogBucket?.addEventListener("click", () => {
        if (chosenBucket) logBucket(chosenBucket);
      });

      // Inline "who watched" editor on a saved watch: tap the dots, adjust, Save (PUT) or Cancel.
      const openWhoEditor = (row, w) => {
        if (row.querySelector(".watch-who-editor")) return;
        const editor = document.createElement("div");
        editor.className = "watch-who-editor";
        editor.innerHTML = `
          ${personTogglesHTML(w.attendees || [], "Who watched this time")}
          <div class="watch-who-actions">
            <button type="button" class="btn btn-ghost watch-who-save">Save</button>
            <button type="button" class="btn btn-ghost watch-who-cancel">Cancel</button>
          </div>
          <div class="watch-who-error" role="alert"></div>`;
        row.classList.add("is-editing");
        row.querySelector(".watch-who-btn")?.setAttribute("aria-expanded", "true");
        row.appendChild(editor);
        const save = editor.querySelector(".watch-who-save");
        const syncSave = () => { save.disabled = readToggles(editor).length === 0; };
        editor.querySelector(".person-toggles").addEventListener("click", (e) => {
          const t = e.target.closest(".person-toggle");
          if (!t) return;
          t.setAttribute("aria-pressed", t.getAttribute("aria-pressed") === "true" ? "false" : "true");
          syncSave();
        });
        editor.querySelector(".watch-who-cancel").addEventListener("click", () => refreshRow(row, w));
        save.addEventListener("click", async () => {
          save.disabled = true;
          try {
            const res = await api(`${apiPrefix}/titles/${titleId}/watches/${w.id}/attendees`, {
              method: "PUT",
              body: { attendees: readToggles(editor) },
            });
            w.attendance = res.watch.attendance;
            w.attendees = res.watch.attendees;
            refreshRow(row, w);
            toast("Updated who watched");
          } catch (err) {
            editor.querySelector(".watch-who-error").textContent = err.message || "Could not save";
            syncSave();
          }
        });
      };

      const bindWatchRow = (row) => {
        const w = (title.watches || []).find((x) => x.id === Number(row.dataset.watchId));
        row.querySelector(".watch-who-btn")?.addEventListener("click", () => {
          if (w) openWhoEditor(row, w);
        });
        row.querySelector(".btn-delete-watch")?.addEventListener("click", async (e) => {
          const btn = e.currentTarget;
          const watchId = btn.dataset.id;
          if (!await confirmModal({ title: "Delete this watch?", body: "The date, who watched and any note go with it. The movie and its copies stay.", action: "Delete watch" })) return;
          await whileBusy(btn, async () => {
            try {
              await writeThenRedraw(
                () => api(`${apiPrefix}/titles/${titleId}/watches/${watchId}`, { method: "DELETE" }),
                () => renderDetail(container, titleId)
              );
              toast("Watch entry removed");
            } catch (err) {
              toast(err.message || "Failed to delete watch entry");
            }
          });
        });
      };
      // Re-render one saved watch in place (after Save or Cancel), keeping its place in the Show-all fold.
      function refreshRow(row, w) {
        const idx = title.watches.indexOf(w);
        const hidden = row.classList.contains("hidden");
        const tmp = document.createElement("div");
        tmp.innerHTML = watchRowHTML(w, idx).trim();
        const fresh = tmp.firstElementChild;
        fresh.classList.toggle("hidden", hidden);   // keep the row's current visibility (Show all)
        row.replaceWith(fresh);
        bindWatchRow(fresh);
      }
      container.querySelectorAll(".watch-row").forEach(bindWatchRow);
    }

    // Toggle extra watches
    const toggleWatchesBtn = document.getElementById("btn-toggle-watches");
    toggleWatchesBtn?.addEventListener("click", () => {
      const extras = container.querySelectorAll(".watch-row-extra");
      const isHidden = extras[0]?.classList.contains("hidden");
      extras.forEach((el) => el.classList.toggle("hidden", !isHidden));
      toggleWatchesBtn.textContent = isHidden ? "Show fewer" : `Show all ${title.watches.length} watches`;
    });
  }

export { renderDetail };
