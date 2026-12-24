"""Playwright test for the collection page's layout shift while it loads (issue #112): the page must not jump as the
list, the filters and the places arrive. Layout shift is summed from every "layout-shift" entry, including the ones
marked hadRecentInput, so a phone's early shifts count too.

The three answers the page waits for (/api/titles, /api/facets, /api/locations) are held for a moment through
page.route, so the loading state is on screen long enough to be measured. The collection is synthetic: 299 titles,
about the size of the collection that produced the numbers in the issue, with made-up names and TMDB ids.

Same harness and skip guard as tests/test_tactile_ui.py; the CI "ui-smoke" job runs it and fails if any test is skipped.
"""
import time
from urllib.parse import urlparse

import pytest

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect

import test_play_ui as harness  # noqa: E402

server, browser = harness.server, harness.browser   # the same fixtures
TITLES = 299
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
    """299 synthetic titles on one physical copy each, in two places; enough to make the list taller than a phone."""
    import app as core
    con = core.connect()
    room = con.execute("INSERT INTO locations (name) VALUES ('Family Room')").lastrowid
    shelf = con.execute("INSERT INTO locations (parent_id, name) VALUES (?, 'Shelf 1')", (room,)).lastrowid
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


def _held_answer(page, delay=HOLD_SECONDS):
    """Route handler: fetch the real answer, wait a moment, then hand it over. Keeps the loading state on screen."""
    def handle(route):
        response = route.fetch()
        time.sleep(delay)
        route.fulfill(response=response)
    page.route(lambda url: urlparse(url).path in HELD, handle)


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
