"""Playwright tests for the tactile redesign (docs/superpowers/specs/2026-12-23-tactile-redesign-design.md): the list that
says where each copy is, the menu and sheets of a phone (412 px), the list and a title side by side (1440 px), Undo after
"+ Watched Today", and what a signed-out visitor must not see.

Same harness and skip guard as tests/test_modal_ui.py; the CI "ui-smoke" job runs it and fails if any test here is skipped.

Scenario: The Dark Knight is a 4K UHD steelbook on Shelf 1 in the Family Room and Digital HD on Movies Anywhere, is on
Watch Soon, and was watched with a note. Elf is a 4K UHD disc on Shelf 2. Spirited Away is a Blu-ray with no location.
"""
import pytest

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect

from conftest import seed_title  # noqa: E402
import test_play_ui as harness  # noqa: E402

server, browser = harness.server, harness.browser   # the same fixtures
NOTE = "Popcorn and a storm outside."


@pytest.fixture
def ids(server):
    import app as core
    con = core.connect()
    room = con.execute("INSERT INTO locations (name) VALUES ('Family Room')").lastrowid
    one, two = (con.execute("INSERT INTO locations (parent_id, name) VALUES (?, ?)", (room, n)).lastrowid
                for n in ("Shelf 1", "Shelf 2"))
    out = {"one": one, "two": two}
    for key, tmdb in (("dark_knight", 155), ("elf", 10719), ("spirited", 129)):
        out[key] = seed_title(con, tmdb, copies=())
    copy = "INSERT INTO copies (title_id, kind, format, service, location_id, edition) VALUES (?, ?, ?, ?, ?, ?)"
    con.execute(copy, (out["dark_knight"], "physical", "4K UHD", None, one, "Steelbook"))
    con.execute(copy, (out["dark_knight"], "digital", "Digital HD", "Movies Anywhere", None, None))
    con.execute(copy, (out["elf"], "physical", "4K UHD", None, two, None))
    con.execute(copy, (out["spirited"], "physical", "Blu-ray", None, None, None))
    out["people"] = [con.execute("INSERT INTO people (name, kind, color, sort_order) VALUES (?, ?, ?, ?)", p).lastrowid
                     for p in (("Alex", "adult", "green", 0), ("Sam", "adult", "blue", 1), ("Jordan", "kid", "red", 2))]
    watch = con.execute("INSERT INTO watches (title_id, watched_date, notes) VALUES (?, '2025-11-07', ?)",
                        (out["dark_knight"], NOTE)).lastrowid
    con.execute("INSERT INTO watch_people (watch_id, person_id) VALUES (?, ?)", (watch, out["people"][0]))
    soon = con.execute("SELECT id FROM lists WHERE kind='watch_soon'").fetchone()[0]
    con.execute("INSERT INTO list_titles (list_id, title_id) VALUES (?, ?)", (soon, out["dark_knight"]))
    con.commit()
    con.close()
    return out


def _page(browser, url, width=412, height=915):
    page = browser.new_page(viewport={"width": width, "height": height})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(url)
    return page, errors


def _rows(sql, *args):
    import app as core
    con = core.connect()
    try:
        return [tuple(r) for r in con.execute(sql, args)]
    finally:
        con.close()


def _fits(page):
    return page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def _card(page, tid):
    return page.locator(f'.movie-card[data-id="{tid}"]')


# --------------------------------------------------------------------------------------------- a phone
@pytest.mark.parametrize("width", [360, 412])
def test_a_row_says_the_format_and_where_each_copy_is(server, browser, ids, width):
    page, errors = _page(browser, f"{server}/#/", width)
    lines = _card(page, ids["dark_knight"]).locator(".copy-line")
    expect(lines).to_have_count(2)
    assert "4K UHD" in lines.nth(0).inner_text() and "Shelf 1" in lines.nth(0).inner_text()
    assert "Digital HD" in lines.nth(1).inner_text() and "Movies Anywhere" in lines.nth(1).inner_text()
    expect(_card(page, ids["spirited"]).locator(".copy-line")).to_contain_text("No location")
    assert _fits(page) and errors == []


def test_rows_or_posters_is_remembered(server, browser, ids):
    page, errors = _page(browser, f"{server}/#/")
    expect(page.locator("#title-list.rows")).to_be_visible()
    page.click('[data-look="posters"]')
    expect(page.locator("#title-list.wall")).to_be_visible()
    assert _fits(page)
    page.reload()
    expect(page.locator("#title-list.wall")).to_be_visible()
    assert page.get_attribute('[data-look="posters"]', "aria-checked") == "true" and errors == []


def test_the_menu_covers_the_page_and_gives_focus_back(server, browser, ids):
    page, errors = _page(browser, f"{server}/admin#/")
    expect(page.locator(".movie-card").first).to_be_visible()
    toggle = page.locator("#btn-nav")
    expect(page.locator("#btn-header-stats")).to_be_hidden()
    toggle.click()
    expect(page.locator("#btn-header-stats")).to_be_visible()
    assert toggle.get_attribute("aria-expanded") == "true"
    assert page.evaluate("document.querySelector('#panes').inert && document.querySelector('#dock').inert")
    page.keyboard.press("Escape")
    expect(page.locator("#btn-header-stats")).to_be_hidden()
    assert page.evaluate("document.activeElement.id") == "btn-nav"
    assert not page.evaluate("document.querySelector('#panes').inert")
    toggle.click()
    page.click("#btn-header-stats")                                   # following a link closes it
    page.wait_for_selector(".stats-grid-overview")
    expect(page.locator("#nav-actions")).to_be_hidden()
    assert errors == []


def test_a_filter_is_a_sheet_and_a_tap_outside_only_closes_it(server, browser, ids):
    page, errors = _page(browser, f"{server}/#/")
    expect(page.locator(".movie-card").first).to_be_visible()
    page.click("#popover-medium .filter-btn")
    menu = page.locator("#popover-medium .popover-menu")
    expect(menu).to_be_visible()
    menu.evaluate("m => Promise.all(m.getAnimations().map(a => a.finished))")
    box = menu.bounding_box()
    assert box["x"] == 0 and box["width"] == 412 and abs(box["y"] + box["height"] - 915) < 1
    assert box["y"] > 200                                             # there is a movie behind it at y=260 or so
    page.mouse.click(200, min(box["y"] - 20, 300))
    expect(menu).to_be_hidden()
    assert page.evaluate("location.hash") in ("", "#/")               # that tap did not open a movie
    assert errors == []


def test_watched_today_is_in_reach_and_undo_puts_everything_back(server, browser, ids):
    tid = ids["dark_knight"]
    page, errors = _page(browser, f"{server}/admin#/t/{tid}")
    button = page.locator("#btn-watched-today")
    box = button.bounding_box()
    assert box["y"] + box["height"] <= 915 and round(box["height"], 2) >= 44
    before = _rows("SELECT id FROM watches WHERE title_id=?", tid)
    button.click()
    expect(page.locator("#toast")).to_contain_text("Marked as watched today!")
    assert len(_rows("SELECT id FROM watches WHERE title_id=?", tid)) == len(before) + 1
    expect(page.locator(".list-chip", has_text="Watch Soon")).to_have_count(0)
    page.click("#toast .toast-action")
    expect(page.locator("#toast")).to_contain_text("Watch removed")
    expect(page.locator(".list-chip", has_text="Watch Soon")).to_have_count(1)
    assert _rows("SELECT id FROM watches WHERE title_id=?", tid) == before
    assert _rows("SELECT COUNT(*) FROM list_titles WHERE title_id=?", tid) == [(1,)]
    assert errors == []


def test_who_watched_is_one_choice_in_both_places(server, browser, ids):
    page, errors = _page(browser, f"{server}/admin#/t/{ids['elf']}")
    summary = page.locator("#who-summary")
    expect(summary).to_have_text("Everyone")
    page.click("#btn-who")
    page.click(f'#popover-who [data-person-id="{ids["people"][2]}"]')
    expect(summary).to_have_text("Adults")
    assert page.get_attribute(f'#who-watched-row [data-person-id="{ids["people"][2]}"]', "aria-pressed") == "false"
    page.click("#popover-who .sheet-done")
    page.click("#btn-watched-today")
    expect(page.locator("#toast")).to_contain_text("Marked as watched today!")
    got = _rows("SELECT person_id FROM watch_people JOIN watches ON watches.id=watch_id WHERE title_id=? ORDER BY 1", ids["elf"])
    assert [p for (p,) in got] == ids["people"][:2] and errors == []


def test_deleting_asks_first_and_cancel_keeps_the_copy(server, browser, ids):
    page, errors = _page(browser, f"{server}/admin#/t/{ids['elf']}")
    page.click(".btn-delete-copy")
    dialog = page.locator(".confirm-dialog")
    expect(dialog).to_contain_text("only copy")
    dialog.get_by_role("button", name="Cancel").click()
    expect(dialog).to_have_count(0)
    assert _rows("SELECT COUNT(*) FROM copies WHERE title_id=?", ids["elf"]) == [(1,)]
    page.click(".btn-delete-copy")
    page.click("#btn-confirm")
    expect(page.locator(".copy-row")).to_have_count(0)
    assert _rows("SELECT COUNT(*) FROM copies WHERE title_id=?", ids["elf"]) == [(0,)] and errors == []


# ------------------------------------------------------------------------------------------ a wide screen
def test_a_title_opens_beside_the_list_and_filtering_keeps_it(server, browser, ids):
    page, errors = _page(browser, f"{server}/admin#/", 1440, 900)
    _card(page, ids["elf"]).click()
    expect(page.locator(".hero-title")).to_have_text("Elf")
    expect(page.locator("#browse")).to_be_visible()
    assert _card(page, ids["elf"]).get_attribute("aria-current")
    page.fill("#browse .search-input", "dark")
    expect(page.locator(".movie-card")).to_have_count(1)
    expect(page.locator(".hero-title")).to_have_text("Elf")          # the open title stays
    assert page.evaluate("location.hash") == f"#/t/{ids['elf']}"
    _card(page, ids["dark_knight"]).click()
    expect(page.locator(".hero-title")).to_have_text("The Dark Knight")
    assert _fits(page) and errors == []


def test_the_rail_filters_by_place_and_counts_copies(server, browser, ids):
    page, errors = _page(browser, f"{server}/#/", 1440, 900)
    expect(page.locator(".movie-card")).to_have_count(3)
    expect(page.locator("#places .place").first).to_contain_text("4")   # four copies of three movies
    shelf = page.locator("#places .place", has_text="Shelf 2")
    shelf.click()
    expect(page.locator(".movie-card")).to_have_count(1)
    expect(_card(page, ids["elf"])).to_be_visible()
    assert shelf.get_attribute("aria-current") == "true"
    assert f"location_id={ids['two']}" in page.url and errors == []


def test_narrowing_the_window_leaves_the_title_alone(server, browser, ids):
    page, errors = _page(browser, f"{server}/admin#/t/{ids['elf']}", 1440, 900)
    expect(page.locator("#browse .movie-card")).to_have_count(3)
    page.set_viewport_size({"width": 1000, "height": 900})
    expect(page.locator("#browse")).to_be_hidden()
    expect(page.locator(".hero-title")).to_have_text("Elf")
    page.set_viewport_size({"width": 1440, "height": 900})
    expect(page.locator("#browse .movie-card")).to_have_count(3)
    assert errors == []


def test_a_change_to_the_title_shows_in_the_list_beside_it(server, browser, ids):
    page, errors = _page(browser, f"{server}/admin#/t/{ids['elf']}", 1440, 900)
    row = _card(page, ids["elf"]).locator(".card-rating")
    expect(row).to_have_text("Unrated")
    page.click("#btn-rating-plus")
    expect(row).to_contain_text("★")
    assert errors == []


# ------------------------------------------------------------------------- every part of the page keeps up
def test_a_rating_given_while_the_page_redraws_is_kept(server, browser, ids):
    page, errors = _page(browser, f"{server}/admin#/t/{ids['elf']}")
    page.wait_for_selector("#btn-watched-today")                       # the first load is not the one to hold
    held = []
    page.route(f"**/admin/api/titles/{ids['elf']}", lambda r: held.append((r, r.fetch())))   # answered before the rating
    page.click("#btn-watched-today")
    for _ in range(100):
        if held:
            break
        page.wait_for_timeout(30)
    page.click("#btn-rating-plus")
    expect(page.locator("#rating-display")).to_contain_text("7.5")
    expect(page.locator("#toast")).to_contain_text("Rating saved")
    for route, answer in held:
        route.fulfill(response=answer)
    expect(page.locator(".watch-row")).to_have_count(1)                # that answer was drawn
    expect(page.locator("#rating-display")).to_contain_text("7.5")
    assert errors == []


def test_undo_from_the_list_updates_its_row(server, browser, ids):
    page, errors = _page(browser, f"{server}/admin#/t/{ids['elf']}", 1000, 900)
    page.click("#btn-watched-today")
    expect(page.locator("#toast")).to_contain_text("Undo")
    page.click("#btn-back")
    last = _card(page, ids["elf"]).locator(".card-last")
    expect(last).to_have_text("Today")
    page.click("#toast .toast-action")
    expect(last).to_have_text("Never")
    assert errors == []


def test_the_rail_keeps_up_with_changes_and_with_the_window(server, browser, ids):
    page, errors = _page(browser, f"{server}/admin#/stats", 900, 900)
    page.wait_for_selector(".stats-grid-overview")
    page.set_viewport_size({"width": 1150, "height": 900})             # no list on this page
    total = page.locator("#places .place").first
    expect(total).to_contain_text("4")
    page.goto(f"{server}/admin#/t/{ids['elf']}")
    page.click(".btn-delete-copy")
    page.click("#btn-confirm")
    expect(total).to_contain_text("3")
    assert errors == []


def test_a_new_certification_reaches_the_row_beside_it(server, browser, ids):
    page, errors = _page(browser, f"{server}/admin#/t/{ids['elf']}", 1440, 900)
    meta = _card(page, ids["elf"]).locator(".card-meta")
    expect(meta).not_to_contain_text("PG-13")
    page.select_option("#cert-override", "PG-13")
    expect(meta).to_contain_text("PG-13")
    assert errors == []


def test_a_place_opens_its_list_at_the_top_and_back_returns_to_where_you_were(server, browser, ids):
    page, errors = _page(browser, f"{server}/#/", 1150, 260)
    expect(page.locator(".movie-card")).to_have_count(3)
    page.evaluate("window.scrollTo(0, 150)")
    page.click("#btn-header-stats", force=True)
    page.wait_for_selector(".stats-grid-overview")
    page.go_back()
    expect(page.locator(".movie-card")).to_have_count(3)
    page.wait_for_function("window.scrollY === 150")
    page.evaluate("location.hash = '#/stats'")
    page.wait_for_selector(".stats-grid-overview")
    page.locator("#places .place", has_text="Family Room").evaluate("a => a.click()")
    expect(page.locator(".movie-card")).to_have_count(2)
    assert page.evaluate("window.scrollY") == 0 and errors == []


def test_a_list_that_failed_beside_a_title_recovers_online(server, browser, ids):
    page, errors = _page(browser, f"{server}/admin#/t/{ids['elf']}", 1440, 900)
    expect(page.locator(".movie-card")).to_have_count(3)
    page.route("**/admin/api/titles?*", lambda r: r.abort())
    page.locator("#places .place", has_text="Shelf 1").click()
    expect(page.locator("#browse")).to_contain_text("Unable to load collection")
    page.unroute("**/admin/api/titles?*")
    page.evaluate("window.dispatchEvent(new Event('online'))")
    expect(page.locator(".movie-card")).to_have_count(1)
    assert errors == []


def test_focus_stays_with_what_was_used(server, browser, ids):
    page, errors = _page(browser, f"{server}/admin#/t/{ids['elf']}")
    page.focus("#btn-watched-today")
    page.keyboard.press("Enter")
    expect(page.locator(".watch-row")).to_have_count(1)
    page.wait_for_function("document.activeElement.id === 'btn-watched-today'")
    page.click("#btn-nav")
    page.click("#btn-header-movie-night")
    page.locator(".movie-night-dialog").wait_for()
    page.keyboard.press("Escape")
    expect(page.locator(".movie-night-dialog")).to_have_count(0)
    assert page.evaluate("document.activeElement.id") == "btn-nav" and errors == []


def test_choosing_in_a_sheet_does_not_slide_it_in_again(server, browser, ids):
    page, errors = _page(browser, f"{server}/#/")
    expect(page.locator(".movie-card")).to_have_count(3)
    page.click("#popover-genre .filter-btn")
    menu = page.locator("#popover-genre .popover-menu")
    menu.evaluate("m => Promise.all(m.getAnimations().map(a => a.finished))")
    menu.locator("input[type=checkbox]").nth(1).click()
    expect(page.locator("#popover-genre .pill-x")).to_be_attached()    # the toolbar was redrawn
    expect(menu).to_be_visible()
    assert menu.evaluate("m => getComputedStyle(m).animationName") == "none" and errors == []


# -------------------------------------------------------------------------------------- signed out
@pytest.mark.parametrize("width", [412, 1440])
def test_a_visitor_sees_no_trace_of_people_notes_or_ask(server, browser, ids, width):
    page, errors = _page(browser, f"{server}/#/t/{ids['dark_knight']}", width)
    expect(page.locator(".hero-title")).to_have_text("The Dark Knight")
    expect(page.locator(".list-chip")).to_have_text("Watch Soon")
    html = page.content()
    for private in (NOTE, "Alex", "Jordan", "btn-header-ask", "who-watched", "popover-who", "watch-now", "btn-more"):
        assert private not in html, private
    text = page.locator("body").inner_text().lower()
    for hint in ("who watched", "attendance", "unseen by"):
        assert hint not in text, hint
    assert _fits(page) and errors == []
