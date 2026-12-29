"""Playwright test for the collection page's layout shift while it loads (issue #112): the page must not jump as the
list, the filters and the places arrive; and the same for a title page and the stats page on a wide screen, where the
rail's links wait for the places (issue #119). Layout shift is summed from every "layout-shift" entry, including the ones
marked hadRecentInput, so a phone's early shifts count too.

The three answers the page waits for (/api/titles, /api/facets, /api/locations) are held for a moment through
page.route, so the loading state is on screen long enough to be measured. The collection is synthetic: 299 titles,
about the size of the collection that produced the numbers in the issue, with made-up names and TMDB ids.

Same harness and skip guard as tests/test_tactile_ui.py; the CI "ui-smoke" job runs it and fails if any test is skipped.
"""
import datetime
import json
import time
from urllib.parse import urlparse

import pytest

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect

import test_play_ui as harness  # noqa: E402

server, browser = harness.server, harness.browser   # the same fixtures
TITLES = 299
ROOMS = ("Office", "Den", "Garage")   # with Family Room and its shelf: places enough to move the rail's links 300 px
HELD = ("/api/titles", "/api/facets", "/api/locations")
HOLD_SECONDS = 0.6   # long enough that the loading state is painted before the answer arrives

# Collects every layout-shift entry from the start of the page, buffered so nothing before the script runs is lost.
OBSERVE = """
window.__shifts = [];
new PerformanceObserver((list) => {
  for (const e of list.getEntries()) window.__shifts.push({ value: e.value, recent: e.hadRecentInput });
}).observe({ type: "layout-shift", buffered: true });
"""


@pytest.fixture
def big(server):
    """299 synthetic titles on one physical copy each, in two places of five; enough to make the list taller than a phone."""
    import app as core
    con = core.connect()
    room = con.execute("INSERT INTO locations (name) VALUES ('Family Room')").lastrowid
    shelf = con.execute("INSERT INTO locations (parent_id, name) VALUES (?, 'Shelf 1')", (room,)).lastrowid
    con.executemany("INSERT INTO locations (name) VALUES (?)", [(r,) for r in ROOMS])
    for i in range(TITLES):
        name = f"Synthetic Film {i:03d}"
        tid = con.execute(
            "INSERT INTO titles (tmdb_id, title, sort_title, search_text, year, fetched_at) "
            "VALUES (?, ?, ?, ?, ?, '2026-01-01T00:00:00Z')",
            (800000 + i, name, name, name.lower(), 1950 + i % 70),
        ).lastrowid
        con.execute(
            "INSERT INTO copies (title_id, kind, format, location_id) VALUES (?, 'physical', ?, ?)",
            (tid, "Blu-ray" if i % 3 else "DVD", shelf if i % 2 else None),
        )
    con.commit()
    con.close()
    return TITLES


def _held_answer(page, delay=HOLD_SECONDS, paths=HELD):
    """Route handler: fetch the real answer, wait a moment, then hand it over. Keeps the loading state on screen."""
    def handle(route):
        response = route.fetch()
        time.sleep(delay)
        route.fulfill(response=response)
    page.route(lambda url: urlparse(url).path in paths, handle)


def _shift_total(page):
    return page.evaluate("window.__shifts.reduce((sum, e) => sum + e.value, 0)")


@pytest.mark.parametrize("width,height", [(390, 844), (1280, 900)])
def test_the_collection_page_does_not_jump_while_it_loads(server, browser, big, width, height):
    page = browser.new_page(viewport={"width": width, "height": height})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.add_init_script(OBSERVE)
    _held_answer(page)
    page.goto(f"{server}/#/")

    # The loaded list is on screen: its count reads the whole collection, and the rows are drawn.
    expect(page.locator("#grid-count")).to_contain_text(str(TITLES))
    expect(page.locator(".movie-card").first).to_be_visible()
    expect(page.locator("#grid-container .page-loading")).to_have_count(0)
    if width >= 1100:   # the rail draws its places when the facets arrive; they are part of the load too
        expect(page.locator("#places .place").first).to_be_visible()
    assert not errors

    shifted = _shift_total(page)
    assert shifted < 0.1, f"layout shift while the collection loaded: {shifted:.3f} at {width}x{height}"


# ------------------------------------------------------------------- A title and Stats on a wide screen (issue #119)
def _page(browser, width=1280, height=900):
    page = browser.new_page(viewport={"width": width, "height": height}, service_workers="block")
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    return page, errors


def _hold_script(page):
    """Hold the app's entry script, so the document is painted before the route is known, as on a slow network."""
    def handle(route):
        response = route.fetch()
        time.sleep(HOLD_SECONDS)
        route.fulfill(response=response)
    page.route(lambda url: urlparse(url).path == "/static/js/main.js", handle)


def _stop_the_clock(page):
    """The page's timers run only when the test says so, so the rail's wait cannot run out by itself on a slow run."""
    start = datetime.datetime(2026, 1, 1)
    page.clock.install(time=start)
    page.clock.pause_at(start + datetime.timedelta(seconds=1))


def _facets(page, handler):
    page.route(lambda url: urlparse(url).path in ("/api/facets", "/admin/api/facets"), handler)


def _first_title():
    import app as core
    con = core.connect()
    tid = con.execute("SELECT id FROM titles ORDER BY sort_title LIMIT 1").fetchone()[0]
    con.close()
    return tid


@pytest.mark.parametrize("root", ["", "/admin"])
@pytest.mark.parametrize("where", ["title", "stats"])
def test_a_wide_page_does_not_jump_while_it_loads(server, browser, big, where, root):
    page, errors = _page(browser)
    page.add_init_script(OBSERVE)
    _held_answer(page)
    _facets(page, lambda route: (time.sleep(HOLD_SECONDS / 2), route.continue_()))
    _hold_script(page)
    page.goto(f"{server}{root}#/t/{_first_title()}" if where == "title" else f"{server}{root}#/stats")

    expect(page.locator("#places .place").first).to_be_visible()
    expect(page.locator("#btn-header-stats")).to_be_visible()
    if where == "title":
        expect(page.locator("#view .hero-title")).to_be_visible()
        expect(page.locator(".movie-card").first).to_be_visible()
    expect(page.locator(".page-loading")).to_have_count(0)
    page.evaluate("new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))")
    assert not errors

    shifted = _shift_total(page)
    assert shifted < 0.1, f"layout shift while the {where} page loaded ({root or 'visitor'}): {shifted:.3f}"


@pytest.mark.parametrize("width,painted", [(390, True), (1100, True), (1240, False)])
def test_the_page_is_not_painted_before_its_route_only_where_a_title_can_split(server, browser, width, painted):
    page, _ = _page(browser, width)
    page.route(lambda url: urlparse(url).path == "/static/js/main.js", lambda route: route.abort())
    page.goto(f"{server}/#/")
    expect(page.locator("#view")).to_be_visible(visible=painted)


def _links(root):
    last = "#btn-header-settings" if root else "#btn-header-signin"
    return ("#btn-header-collection", "#btn-header-calendar", "#btn-header-stats", last)


def _expect_links(page, root, visible=True):
    for link in _links(root):
        expect(page.locator(link)).to_be_visible(visible=visible)


def _links_shown_now(page, root):
    """Without waiting: whether each link can be seen (and so focused and read out) this moment."""
    return page.evaluate(
        "(ids) => ids.every((s) => getComputedStyle(document.querySelector(s)).visibility === 'visible')",
        list(_links(root)))


def _fail(route):
    route.fulfill(status=500, content_type="application/json", body='{"error": "no"}')


def _no_places(route):
    route.fulfill(status=200, content_type="application/json", body=json.dumps({}))


@pytest.mark.parametrize("root", ["", "/admin"])
def test_the_rail_links_wait_for_the_places(server, browser, big, root):
    page, errors = _page(browser)
    held = []
    _facets(page, held.append)
    _stop_the_clock(page)
    page.goto(f"{server}{root}#/stats")
    expect(page.locator("#btn-header-stats")).to_be_attached()
    _expect_links(page, root, visible=False)
    held.pop().continue_()
    expect(page.locator("#places .place").first).to_be_visible()
    _expect_links(page, root)
    assert not errors


@pytest.mark.parametrize("root", ["", "/admin"])
@pytest.mark.parametrize("path", ["#/", "#/stats"])
@pytest.mark.parametrize("answer", ["fails", "never", "no places"])
def test_the_rail_links_come_back_without_places(server, browser, big, root, path, answer):
    page, errors = _page(browser)
    held = []
    _facets(page, {"fails": _fail, "never": held.append, "no places": _no_places}[answer])
    page.goto(f"{server}{root}{path}")
    _expect_links(page, root)
    expect(page.locator("#places .place")).to_have_count(0)
    # The rail is drawn again on every page: the links are not taken away a second time.
    page.evaluate("location.hash = '#/about'")
    expect(page.locator("#btn-header-collection")).not_to_have_attribute("aria-current", "page")
    expect(page.locator("#view h1, #view h2").first).to_be_visible()
    assert _links_shown_now(page, root)
    if answer != "no places":   # {} is not a whole answer for the list's filters
        assert not errors


@pytest.mark.parametrize("root", ["", "/admin"])
def test_the_menu_under_1100_px_never_waits_for_the_places(server, browser, big, root):
    page, errors = _page(browser)
    held = []
    _facets(page, held.append)
    _stop_the_clock(page)
    page.goto(f"{server}{root}#/stats")
    expect(page.locator("#btn-header-stats")).to_be_attached()
    _expect_links(page, root, visible=False)
    page.set_viewport_size({"width": 1000, "height": 900})
    page.click("#btn-nav")
    _expect_links(page, root)
    page.set_viewport_size({"width": 1280, "height": 900})
    _expect_links(page, root, visible=False)
    page.clock.run_for(1100)
    _expect_links(page, root)
    assert not errors


# ------------------------------------------- The footer on a phone while a title or Stats loads (issue #120)
PHONE = (390, 844)
WIDE = (1280, 900)


def _own_answer(where, root, tid):
    """The one answer a title or the stats page waits for, as its path on the wire."""
    return f"{root}/api/titles/{tid}" if where == "title" else f"{root}/api/stats"


def _footer_geometry(page):
    """Where the footer sits against the main pane: the gap between them, the footer's top and the pane's min-height."""
    return page.evaluate("""() => {
      const panes = document.querySelector('#panes');
      const footer = document.querySelector('#site-footer').getBoundingClientRect();
      return {
        gap: footer.top - panes.getBoundingClientRect().bottom,
        footerTop: footer.top,
        panesMinHeight: getComputedStyle(panes).minHeight,
        viewport: innerHeight,
      };
    }""")


@pytest.mark.parametrize("width,height", [PHONE, WIDE])
@pytest.mark.parametrize("where", ["title", "stats"])
@pytest.mark.parametrize("root", ["", "/admin"])
def test_a_title_or_stats_does_not_jump_on_a_phone_first_or_repeat(server, browser, big, width, height, where, root):
    """Both visits share one browser context, so the repeat visit has the assets cached, as a returning user does."""
    context = browser.new_context(viewport={"width": width, "height": height}, service_workers="block")
    tid = _first_title() if where == "title" else None
    url = f"{server}{root}#/t/{tid}" if where == "title" else f"{server}{root}#/stats"
    for visit in ("first", "repeat"):
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.add_init_script(OBSERVE)
        _held_answer(page, paths=HELD + (_own_answer(where, root, tid),))
        _hold_script(page)
        page.goto(url)

        if where == "title":
            expect(page.locator("#view .hero-title")).to_be_visible()
        else:
            expect(page.locator(".stats-view")).to_be_visible()
        expect(page.locator(".page-loading")).to_have_count(0)
        page.evaluate("new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))")
        assert not errors

        shifted = _shift_total(page)
        assert shifted < 0.1, f"layout shift on the {visit} visit to {where} at {width}x{height} ({root or 'visitor'}): {shifted:.3f}"
        page.close()
    context.close()


@pytest.mark.parametrize("root", ["", "/admin"])
def test_about_keeps_its_footer_right_under_its_short_page_on_a_phone(server, browser, big, root):
    page, errors = _page(browser, *PHONE)
    page.goto(f"{server}{root}#/about")
    expect(page.locator("#view h1, #view h2").first).to_be_visible()
    geometry = _footer_geometry(page)
    assert geometry["panesMinHeight"] != f"{PHONE[1]}px", geometry
    assert abs(geometry["gap"]) < 1, geometry
    assert geometry["footerTop"] < PHONE[1], geometry
    assert not errors


@pytest.mark.parametrize("root", ["", "/admin"])
@pytest.mark.parametrize("where", ["title", "stats"])
def test_an_error_on_a_phone_keeps_its_footer_right_under_its_message(server, browser, big, root, where):
    page, errors = _page(browser, *PHONE)
    tid = _first_title()
    page.route(lambda url: urlparse(url).path == _own_answer(where, root, tid), _fail)
    page.goto(f"{server}{root}#/t/{tid}" if where == "title" else f"{server}{root}#/stats")
    expect(page.locator("#view h2").first).to_be_visible()
    geometry = _footer_geometry(page)
    assert geometry["panesMinHeight"] != f"{PHONE[1]}px", geometry
    assert abs(geometry["gap"]) < 1, geometry
    assert geometry["footerTop"] < PHONE[1], geometry
    assert not errors
