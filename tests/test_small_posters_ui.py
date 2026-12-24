"""Playwright: which poster file the collection list downloads, by look, window width and screen density, and that a
copy saved by the service worker at one size still shows offline where the page asks for the other.

Scenario: The Dark Knight has its small (w185) and w342 posters, Elf has only the w342 one (not filled in yet), and
Spirited Away has an uploaded cover. Same harness and skip guard as tests/test_offline_ui.py.
"""
import struct
import zlib

import pytest

sync_api = pytest.importorskip("playwright.sync_api")
expect = sync_api.expect

import app as core  # noqa: E402
import test_offline_ui as harness  # noqa: E402
from conftest import seed_title  # noqa: E402

browser = harness.browser
server = harness.server


def png(width, height):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(b"\x00" + b"\x80" * width for _ in range(height))))
            + chunk(b"IEND", b""))


@pytest.fixture
def shelf(tmp_path, monkeypatch):
    """Overrides the harness's collection (its `server` fixture depends on the name)."""
    monkeypatch.setattr("app.DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr("app.DATA_DIR", tmp_path)
    monkeypatch.setattr("app.IMAGE_DIR", tmp_path / "images")
    monkeypatch.setattr("app.LAN_EDIT", False)
    monkeypatch.setattr("app.PUBLIC_VIEW", True)
    monkeypatch.setattr("app.WISHLIST_URL", "")
    monkeypatch.setattr("app._standalone_db", None)
    core.init_db()
    monkeypatch.setattr("app._standalone_db", None)
    images = tmp_path / "images"
    images.mkdir(exist_ok=True)
    for name, width in (("155-p185", 185), ("155-p342", 342), ("10719-p342", 342)):
        (images / f"{name}.jpg").write_bytes(png(width, width * 3 // 2))
    (images / "129-custom-0123456789.png").write_bytes(png(600, 900))
    con = core.connect()
    ids = {"dark_knight": seed_title(con, 155), "elf": seed_title(con, 10719), "spirited": seed_title(con, 129)}
    for tmdb_id in (155, 10719, 129):
        con.execute("UPDATE titles SET poster_file=? WHERE tmdb_id=?", (f"{tmdb_id}-p342.jpg", tmdb_id))
    con.execute("UPDATE titles SET custom_poster_file='129-custom-0123456789.png' WHERE tmdb_id=129")
    con.commit()
    con.close()
    return ids


def _img(page, tid):
    return page.locator(f'.movie-card[data-id="{tid}"] img.poster-img')


def _open(browser, server, width, scale, look="rows"):
    context = browser.new_context(viewport={"width": width, "height": 900}, device_scale_factor=scale)
    context.add_init_script(f"localStorage.setItem('matinee.look', '{look}')")
    page = context.new_page()
    page.goto(f"{server}/#/")
    page.wait_for_selector(".movie-card")
    return context, page


def _picked(page, tid):
    """The file name the browser chose for this card's poster, once it has loaded."""
    img = _img(page, tid)
    img.scroll_into_view_if_needed()
    handle = img.element_handle()
    page.wait_for_function("img => img.complete && img.currentSrc !== ''", arg=handle)
    return handle.evaluate("img => new URL(img.currentSrc).pathname.split('/').pop()")


# Rows show a 56 px poster (40 px from 760 px wide); the wall's posters are 147 to 178 px at these widths.
@pytest.mark.parametrize("look, width, scale, size", [
    ("rows", 390, 1, "p185"), ("rows", 390, 2, "p185"), ("rows", 390, 3, "p185"),
    ("rows", 1000, 1, "p185"), ("rows", 1000, 2, "p185"), ("rows", 1000, 3, "p185"),
    ("rows", 1440, 1, "p185"), ("rows", 1440, 2, "p185"), ("rows", 1440, 3, "p185"),
    ("posters", 390, 1, "p185"), ("posters", 390, 2, "p342"), ("posters", 390, 3, "p342"),
    ("posters", 1000, 1, "p185"), ("posters", 1000, 2, "p342"), ("posters", 1000, 3, "p342"),
    ("posters", 1440, 1, "p185"), ("posters", 1440, 2, "p342"), ("posters", 1440, 3, "p342"),
])
def test_the_browser_picks_the_file_for_the_width_and_density(server, browser, shelf, look, width, scale, size):
    context, page = _open(browser, server, width, scale, look)
    try:
        assert _picked(page, shelf["dark_knight"]) == f"155-{size}.jpg"
        assert _picked(page, shelf["elf"]) == "10719-p342.jpg"
        assert _picked(page, shelf["spirited"]) == "129-custom-0123456789.png"
        assert _img(page, shelf["elf"]).get_attribute("srcset") is None
        assert _img(page, shelf["spirited"]).get_attribute("srcset") is None
    finally:
        context.close()


# What the browser would use from `sizes`, laid out as a width, beside the width the poster really has.
_WIDTHS = """img => {
  const [, condition, length] = img.sizes.split(/,(?![^()]*\\))/).map((s) => s.trim())
    .map((s) => /^(\\([^)]*\\))?\\s*(.+)$/.exec(s)).find(([, c]) => !c || matchMedia(c).matches);
  const probe = document.body.appendChild(document.createElement("div"));
  probe.style.width = length;
  const said = probe.getBoundingClientRect().width;
  probe.remove();
  return [said, img.getBoundingClientRect().width];
}"""


@pytest.mark.parametrize("width", [320, 339, 340, 390, 501, 502, 663, 664, 759, 760, 841, 842, 1000, 1003, 1004,
                                   1099, 1100, 1105, 1106, 1267, 1268, 1429, 1430, 1440, 1591])
def test_sizes_says_the_rendered_width_in_both_looks(server, browser, shelf, width):
    context, page = _open(browser, server, width, 1)
    try:
        for look in ("rows", "posters"):
            page.click(f'[data-look="{look}"]')
            said, real = _img(page, shelf["dark_knight"]).evaluate(_WIDTHS)
            assert abs(said - real) <= 2, (look, width, said, real)
    finally:
        context.close()


def test_switching_to_posters_takes_the_larger_file(server, browser, shelf):
    context, page = _open(browser, server, 390, 2)
    try:
        assert _picked(page, shelf["dark_knight"]) == "155-p185.jpg"
        page.click('[data-look="posters"]')
        handle = _img(page, shelf["dark_knight"]).element_handle()
        page.wait_for_function("img => img.currentSrc.includes('155-p342')", arg=handle)
    finally:
        context.close()


def test_offline_the_size_saved_online_stands_in_for_the_other(server, browser, shelf):
    context = browser.new_context(viewport={"width": 390, "height": 900}, device_scale_factor=2,
                                  service_workers="allow")
    try:
        page = context.new_page()
        page.goto(f"{server}/#/")
        harness._controlled(page)
        page.reload()                                   # now every poster request goes through the worker
        assert _picked(page, shelf["dark_knight"]) == "155-p185.jpg"
        url = _img(page, shelf["dark_knight"]).evaluate("img => img.currentSrc")
        harness._wait_for_cached(page, url)
        assert not page.evaluate("url => caches.match(url).then(Boolean)", url.replace("p185", "p342"))
        context.set_offline(True)
        page.reload()
        page.wait_for_selector(".movie-card")
        page.click('[data-look="posters"]')             # 171 px at 2x: the page asks for the w342 file
        handle = _img(page, shelf["dark_knight"]).element_handle()
        page.wait_for_function("img => img.currentSrc.includes('155-p342') && img.complete && img.naturalWidth > 0",
                               arg=handle)
        expect(_img(page, shelf["dark_knight"])).to_be_visible()
    finally:
        context.close()
