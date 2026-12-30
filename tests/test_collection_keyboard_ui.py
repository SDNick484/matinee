"""Playwright tests for the collection page from the keyboard: a control that removes itself, or the page that held
it, must not drop focus on <body>, or Tab starts again at the top of the page.

Clear search leaves focus in the search box; the ✕ of one filter hands focus to that filter; Reset hands it to the first
filter; and coming back from a title on a phone returns focus to the row that opened it.

Same harness and skip guard as tests/test_grid_search_ui.py (a live app on a temp database, Chromium); the CI "ui-smoke"
job runs this file and fails if any test here is skipped.

Scenario: The Dark Knight (Action, Crime, Drama, Thriller), Elf and Spirited Away are each owned on Blu-ray.
"""
import pytest

sync_api = pytest.importorskip("playwright.sync_api")

import app as core  # noqa: E402
from conftest import seed_title  # noqa: E402
import test_people_ui as harness  # noqa: E402

server, browser = harness.server, harness.browser   # the same fixtures

FOCUSED = "document.activeElement && document.activeElement.matches(%r)"


@pytest.fixture
def ids(server):
    con = core.connect()
    out = {key: seed_title(con, tmdb) for key, tmdb in (("dark_knight", 155), ("elf", 10719), ("spirited", 129))}
    con.close()
    return out


def _open(browser, url, width=412):
    page = browser.new_page(viewport={"width": width, "height": 915}, service_workers="block")
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(url)
    page.wait_for_selector(".movie-card", timeout=10000)
    return page, errors


def _cards(page, n):
    page.wait_for_function(f"document.querySelectorAll('.movie-card').length === {n}")


@pytest.mark.parametrize("width", [412, 1280])
def test_clear_search_from_the_keyboard_leaves_focus_in_the_search_box(server, browser, ids, width):
    page, errors = _open(browser, f"{server}/", width)
    page.focus("#grid-search")
    page.keyboard.type("dark")
    _cards(page, 1)
    page.keyboard.press("Tab")
    assert page.evaluate("document.activeElement.id") == "grid-clear-search"
    page.keyboard.press("Enter")
    _cards(page, 3)
    assert page.locator("#grid-clear-search").is_hidden()
    assert page.evaluate("document.activeElement.id") == "grid-search"
    assert errors == []
    page.close()

    # A tap on a touch screen clears the same way, but must not bring the keyboard up over the list.
    ctx = browser.new_context(viewport={"width": width, "height": 915}, has_touch=True, service_workers="block")
    page = ctx.new_page()
    page.goto(f"{server}/")
    page.fill("#grid-search", "dark")
    _cards(page, 1)
    page.evaluate("document.activeElement.blur()")
    page.tap("#grid-clear-search")
    _cards(page, 3)
    assert page.evaluate("document.activeElement.id") != "grid-search"
    ctx.close()


@pytest.mark.parametrize("width", [412, 1280])
def test_clearing_one_filter_hands_focus_to_that_filter(server, browser, ids, width):
    page, errors = _open(browser, f"{server}/#/?genre=Action&watched=unwatched", width)
    _cards(page, 1)
    page.focus("#popover-genre .pill-x")
    page.keyboard.press("Enter")
    _cards(page, 3)
    page.wait_for_selector("#popover-genre .pill-x", state="detached")
    assert page.evaluate(FOCUSED % "#popover-genre .filter-btn")
    assert page.inner_text("#popover-genre .filter-btn").strip() == "Genre"
    assert page.locator("#popover-genre").get_attribute("class") == "filter-popover"   # handed focus, not opened
    assert page.locator("#popover-watched .pill-x").count() == 1                        # the other filter is kept
    assert errors == []
    page.close()


@pytest.mark.parametrize("width", [412, 1280])
def test_reset_hands_focus_to_the_first_filter(server, browser, ids, width):
    page, errors = _open(browser, f"{server}/#/?genre=Action&watched=unwatched", width)
    _cards(page, 1)
    page.focus("#filter-reset-btn")
    page.keyboard.press("Enter")
    _cards(page, 3)
    page.wait_for_selector("#filter-reset-btn", state="detached")
    assert page.evaluate(FOCUSED % "#popover-medium .filter-btn")
    assert errors == []
    page.close()


def test_a_filter_button_keeps_focus_when_the_bar_is_drawn_again(server, browser, ids):
    """Choosing in one menu redraws the whole bar: focus left on another filter's button must stay on it."""
    page, errors = _open(browser, f"{server}/#/?genre=Action", 1280)
    _cards(page, 1)
    page.focus("#popover-quality .filter-btn")
    page.evaluate("location.hash = '#/?genre=Action&watched=unwatched'")   # as a shared link or the rail would
    page.wait_for_selector("#popover-watched .pill-x")
    assert page.evaluate(FOCUSED % "#popover-quality .filter-btn")
    assert errors == []
    page.close()


def test_back_from_a_title_on_a_phone_returns_focus_to_its_row(server, browser, ids):
    page, errors = _open(browser, f"{server}/")
    first, second = page.evaluate("[...document.querySelectorAll('.movie-card')].slice(0, 2).map((c) => c.dataset.id)")
    row = f'.movie-card[data-id="{first}"]'
    page.focus(row)
    page.keyboard.press("Enter")
    page.wait_for_selector(".detail-view")
    page.go_back()
    page.wait_for_selector(row)
    page.wait_for_function(FOCUSED % row)
    page.keyboard.press("Tab")   # and Tab goes on from there, not from the top of the page
    assert page.evaluate("document.activeElement.dataset.id") == second

    # Only the way back from a title does this: a link to the collection keeps the focus it was given.
    page.evaluate("location.hash = '#/about'")
    page.wait_for_selector(".movie-card", state="detached")
    page.focus('#footer-links a[href="#/"]')
    page.keyboard.press("Enter")
    page.wait_for_selector(".movie-card")
    assert not page.evaluate("document.activeElement.matches('.movie-card')")
    assert errors == []
    page.close()
