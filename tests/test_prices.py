"""The eBay price check for the wish list (schema v16, prices.py, the check on save, ops/check_prices.py).

Spec: docs/superpowers/specs/2026-11-27-wishlist-price-watch-design.md §4, §6, §8. eBay is answered from
tests/fixtures/ebay/ (recorded once from the production API, see its README); no test calls eBay.

Scenarios:
  The Dark Knight (TMDB 155, 2008) is wanted on 4K UHD with a $15 target. eBay's cheapest real copy is
  "The Dark Knight (Ultra HD, Blu-ray, 2008) 4K UHD Art Work Got Wet", Good, $9.99 + $4.99 = $14.98, from ZIP 333**.
  Heat (1995) on 4K UHD: "Red Heat (1988)" and "In the Heat of the Night" are cheaper and are not Heat; the
  cheapest real one is "Heat (4K / Blu-ray + Digital) New" at $21.99 with free shipping.
"""
import base64
import email.message
import io
import json
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

import app as matinee
from conftest import seed_title
from test_copy_details import old_database, point_app_at

OFFER_COLUMNS = ["title_id", "item_id", "listing_title", "url", "item_cents", "shipping_cents", "total_cents",
                 "condition", "ships_from", "checked_at"]


def offer_columns(con):
    return [r[1] for r in con.execute("PRAGMA table_info(want_offers)")]


# ============================================================================== schema v16
def test_schema_version_is_at_least_16():
    assert int(matinee.SCHEMA_VERSION) >= 16


def test_a_fresh_database_has_want_offers(tmp_path, monkeypatch):
    point_app_at(monkeypatch, tmp_path, tmp_path / "fresh.db")
    matinee.init_db()
    con = matinee.connect()
    assert offer_columns(con) == OFFER_COLUMNS
    assert "seller" not in " ".join(offer_columns(con))       # public listing details only, never eBay user data
    con.close()


def test_a_v1_database_migrates_to_want_offers(tmp_path, monkeypatch):
    path = tmp_path / "v1.db"
    old_database(path, 1).close()
    point_app_at(monkeypatch, tmp_path, path)
    matinee.init_db()
    matinee.init_db()                                           # a restart on the migrated file
    con = matinee.connect()
    assert con.execute("SELECT v FROM meta WHERE k='schema'").fetchone()[0] == matinee.SCHEMA_VERSION
    assert offer_columns(con) == OFFER_COLUMNS
    assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    con.close()


def test_a_v15_database_gets_want_offers_and_keeps_its_wants(tmp_path, monkeypatch):
    path = tmp_path / "v15.db"
    seed = sqlite3.connect(path)
    seed.executescript(matinee.SCHEMA)
    matinee.migrate(seed)
    seed.execute("DROP TABLE want_offers")                     # as v15 left it
    seed.execute("""INSERT INTO titles (id, tmdb_id, imdb_id, title, sort_title, search_text, year, fetched_at)
                    VALUES (1, 155, 'tt0468569', 'The Dark Knight', 'dark knight', 'the dark knight', 2008, '2026-01-01')""")
    seed.execute("INSERT INTO wants (title_id, wanted_format, note, target_cents) VALUES (1, '4K UHD', 'steelbook', 1500)")
    seed.execute("INSERT OR REPLACE INTO meta VALUES ('schema', '15')")
    seed.commit()
    seed.close()
    point_app_at(monkeypatch, tmp_path, path)
    matinee.init_db()
    matinee.init_db()
    con = matinee.connect()
    matinee.migrate(con)
    assert con.execute("SELECT v FROM meta WHERE k='schema'").fetchone()[0] == matinee.SCHEMA_VERSION
    assert offer_columns(con) == OFFER_COLUMNS
    assert [tuple(r) for r in con.execute("SELECT title_id, wanted_format, note, target_cents FROM wants")] == [
        (1, "4K UHD", "steelbook", 1500)]
    assert con.execute("SELECT count(*) FROM want_offers").fetchone()[0] == 0
    con.close()


def test_an_offer_needs_a_want_and_goes_with_it(tmp_path, monkeypatch):
    point_app_at(monkeypatch, tmp_path, tmp_path / "t.db")
    matinee.init_db()
    con = matinee.connect()
    con.execute("""INSERT INTO titles (id, tmdb_id, title, sort_title, search_text, year, fetched_at)
                   VALUES (1, 155, 'The Dark Knight', 'dark knight', 'the dark knight', 2008, '2026-01-01')""")
    con.commit()
    with pytest.raises(sqlite3.IntegrityError):                # no want, no offer
        con.execute("INSERT INTO want_offers (title_id, checked_at) VALUES (1, '2026-12-03T04:00:00Z')")
    con.rollback()
    con.execute("INSERT INTO wants (title_id, wanted_format, target_cents) VALUES (1, '4K UHD', 1500)")
    con.execute("INSERT INTO want_offers (title_id, item_id, listing_title, url, item_cents, shipping_cents, total_cents, "
                "condition, ships_from, checked_at) VALUES (1, 'v1|840188911627|0', 'The Dark Knight 4K UHD', "
                "'https://www.ebay.com/itm/840188911627', 1700, 439, 2139, 'Brand New', 'ZIP 606**', '2026-12-03T04:00:00Z')")
    with pytest.raises(sqlite3.IntegrityError):                # a listing has a total, an empty check has none
        con.execute("UPDATE want_offers SET total_cents = NULL")
    con.rollback()
    with pytest.raises(sqlite3.IntegrityError):                # one row per want
        con.execute("INSERT INTO want_offers (title_id, checked_at) VALUES (1, '2026-12-03T04:00:00Z')")
    con.rollback()
    con.execute("DELETE FROM wants WHERE title_id = 1")
    assert con.execute("SELECT count(*) FROM want_offers").fetchone()[0] == 0
    con.close()


# ============================================================================== prices.py against the fixtures
FIXTURES_EBAY = Path(__file__).parent / "fixtures" / "ebay"
CLIENT_ID = "Matinee-test-PRD-0a1b2c3d4-e5f6a7b8"
SECRET = "PRD-0a1b2c3d4e5f-test-secret-9876"
ZIP = "10001"
TOKEN = "REDACTED-TOKEN"                       # what token-success.json answers


def fixture(name):
    return json.loads((FIXTURES_EBAY / f"{name}.json").read_text())


def listings(name):
    return fixture(name)["body"]["itemSummaries"]


class FakeHttp:
    def __init__(self, body, status=200):
        self.body, self.status = body, status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, n=-1):
        return self.body


class FakeEbay:
    """urllib.request.urlopen for eBay, answered from tests/fixtures/ebay. `token` and `search` name a fixture (an
    exception is raised instead); `search` may also be a callable of the query. Every request is kept."""

    def __init__(self, search="search-the-dark-knight-4k", token="token-success"):
        self.search, self.token, self.requests = search, token, []

    def __call__(self, req, timeout=None):
        self.requests.append(req)
        url = req.full_url
        if url == matinee.EBAY_TOKEN_URL:
            name = self.token
        elif url.startswith(matinee.EBAY_SEARCH_URL + "?"):
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)["q"][0]
            name = self.search(q) if callable(self.search) else self.search
        elif url.startswith("http://127.0.0.1:1/"):            # the Wish Lists app, down in these tests
            raise urllib.error.URLError("connection refused")
        else:
            raise AssertionError(f"unexpected request to {url}")
        if isinstance(name, BaseException):
            raise name
        f = fixture(name)
        body = json.dumps(f["body"]).encode()
        if f["status"] != 200:
            raise urllib.error.HTTPError(url, f["status"], "eBay error", email.message.Message(), io.BytesIO(body))
        return FakeHttp(body)

    def searches(self):
        return [r for r in self.requests if r.full_url.startswith(matinee.EBAY_SEARCH_URL)]

    def tokens(self):
        return [r for r in self.requests if r.full_url == matinee.EBAY_TOKEN_URL]


@pytest.fixture
def ebay(monkeypatch):
    """eBay configured with test credentials and a ZIP, answered by a FakeEbay; the token cache starts empty."""
    fake = FakeEbay()
    monkeypatch.setattr("app.EBAY_CLIENT_ID", CLIENT_ID)
    monkeypatch.setattr("app.EBAY_CLIENT_SECRET", SECRET)
    monkeypatch.setattr("app.EBAY_SHIP_ZIP", ZIP)
    monkeypatch.setattr(urllib.request, "urlopen", fake)
    matinee.EBAY_TOKEN_CACHE.clear()
    yield fake
    matinee.EBAY_TOKEN_CACHE.clear()


def no_secrets(text):
    return CLIENT_ID not in text and SECRET not in text and ZIP not in text and TOKEN not in text


# ------------------------------------------------------------------------------ pick and filter
@pytest.mark.parametrize("name, film, year, title, cents", [
    ("search-the-dark-knight-4k", "The Dark Knight", 2008,
     "The Dark Knight (Ultra HD, Blu-ray, 2008) 4K UHD Art Work Got Wet", (999, 499, 1498)),
    ("search-heat-4k", "Heat", 1995, "Heat (4K / Blu-ray + Digital) New", (2199, 0, 2199)),
    ("search-mad-max-fury-road-4k", "Mad Max: Fury Road", 2015, "Mad Max: Fury Road (4K Ultra HD)", (1274, 0, 1274)),
])
def test_the_cheapest_real_copy_is_picked_from_a_recorded_search(name, film, year, title, cents):
    best = matinee.best_offer(listings(name), film, year, "4K UHD")
    assert best["listing_title"] == title
    assert (best["item_cents"], best["shipping_cents"], best["total_cents"]) == cents
    assert best["url"].startswith("https://www.ebay.com/itm/") and best["item_id"].startswith("v1|")


def test_the_dark_knight_pick_has_every_field():
    best = matinee.best_offer(listings("search-the-dark-knight-4k"), "The Dark Knight", 2008, "4K UHD")
    assert best == {"item_id": "v1|287721504756|0",
                    "listing_title": "The Dark Knight (Ultra HD, Blu-ray, 2008) 4K UHD Art Work Got Wet",
                    "url": best["url"], "item_cents": 999, "shipping_cents": 499, "total_cents": 1498,
                    "condition": "Good", "ships_from": "ZIP 333**"}
    assert "seller" not in json.dumps(best).lower()


def test_heat_is_not_red_heat_or_in_the_heat_of_the_night():
    items = listings("search-heat-4k")
    picked = [i["title"] for i in items if matinee.listing_matches(i, "Heat", 1995, "4K UHD")]
    assert picked and all(t.lower().startswith("heat") for t in picked), picked
    cheaper = [i for i in items if float(i["price"]["value"]) + float(i["shippingOptions"][0]["shippingCost"]["value"]) < 21.99]
    assert any("Red Heat" in i["title"] for i in cheaper) and any("Heat of the Night" in i["title"] for i in cheaper)


def test_variation_lots_are_skipped():
    lot = next(i for i in listings("search-heat-4k") if i.get("itemGroupType"))
    lot = dict(lot, title="Heat 4K UHD Blu-ray - You Pick")
    assert not matinee.listing_matches(lot, "Heat", 1995, "4K UHD")


@pytest.mark.parametrize("listing, film, year, fmt, ok", [
    # the film's own listings, however the seller wrote them
    ("Batman - The Dark Knight - 4K UHD + Blu-Ray w/ SLIPCOVER!!!", "The Dark Knight", 2008, "4K UHD", True),
    ("Dark Knight (4K UHD) Brand NEW (Sealed) - Free Shipping with Tracking", "The Dark Knight", 2008, "4K UHD", True),
    ("WARNER BROS. THE DARK KNIGHT 4K UHD + BLU-RAY #204736#", "The Dark Knight", 2008, "4K UHD", True),
    ("Brand NEW & SEALED!!! Mad Max: Fury Road [4K Ultra HD]", "Mad Max: Fury Road", 2015, "4K UHD", True),
    ("Mad Max [ Fury Road ] (4K Ultra HD + Blu-ray) NEW", "Mad Max: Fury Road", 2015, "4K UHD", True),
    ("Mad Max: Fury Road (4K UltraHD/Blu-ray, 2016) Tom Hardy, Charlize Theron", "Mad Max: Fury Road", 2015, "4K UHD", True),
    ("Heat Feature 4K UHD (4K UHD Blu-ray) Al Pacino Robert De Niro Val Kilmer", "Heat", 1995, "4K UHD", True),
    ("RED HEAT (4K + Blu-ray-No Digital Code)-Free Shipping with Tracking", "Red Heat", 1988, "4K UHD", True),
    ("1917 4K UHD + Blu-ray + Digital", "1917", 2019, "4K UHD", True),
    # other films
    ("RED HEAT (1988) 4K UHD / BLU-RAY Schwarzenegger Belushi", "Heat", 1995, "4K UHD", False),
    ("Red Heat 4K UHD + Blu-ray 1988", "Heat", 1995, "4K UHD", False),
    ("In the Heat of the Night 4K Blu-ray 1967 [Kino Lorber] Sidney Poitier", "Heat", 1995, "4K UHD", False),
    ("Heat (1986) 4K UHD Burt Reynolds", "Heat", 1995, "4K UHD", False),
    ("The Dark Knight Rises 4K UHD Blu-ray Christian Bale NEW", "The Dark Knight", 2008, "4K UHD", False),
    ("The Dark Knight Trilogy 4K UHD Blu-ray Christian Bale NEW", "The Dark Knight", 2008, "4K UHD", False),
    ("Transformers: The Last Knight [4K UHD Blu-ray] + Dark Of The Moon No Digital", "The Dark Knight", 2008, "4K UHD", False),
    # not a disc
    ("4K In The Heat Of The Night Slipcover Only (No discs)", "In the Heat of the Night", 1967, "4K UHD", False),
    ("NO DISCS The Dark Knight Trilogy 4K SET SLIPCOVER  & PACKAGING ONLY", "The Dark Knight Trilogy", 2012, "4K UHD", False),
    ("The Dark Knight 4K Digital Code", "The Dark Knight", 2008, "4K UHD", False),
    ("The Dark Knight 4K UHD Poster 24x36", "The Dark Knight", 2008, "4K UHD", False),
    # the wrong format
    ("The Dark Knight (Blu-ray, 2008)", "The Dark Knight", 2008, "4K UHD", False),
    ("The Dark Knight 4K UHD", "The Dark Knight", 2008, "Blu-ray", False),
    ("The Dark Knight 4K UHD + Blu-ray", "The Dark Knight", 2008, "Blu-ray", True),
    ("The Dark Knight (Blue-Ray)", "The Dark Knight", 2008, "Blu-ray", True),
    ("The Dark Knight Blu-ray", "The Dark Knight", 2008, "3D Blu-ray", False),
    ("Avatar 3D Blu-ray + Blu-ray", "Avatar", 2009, "3D Blu-ray", True),
    ("The Dark Knight DVD Widescreen", "The Dark Knight", 2008, "DVD", True),
    ("Heat VHS 1996 Warner Al Pacino", "Heat", 1995, "VHS", True),
    ("Heat DVD", "Heat", 1995, "VHS", False),
])
def test_what_counts_as_a_match(listing, film, year, fmt, ok):
    base = next(i for i in listings("search-the-dark-knight-4k") if not i.get("itemGroupType"))
    assert matinee.listing_matches(dict(base, title=listing), film, year, fmt) is ok


def test_listings_with_no_total_or_the_wrong_shape_are_left_out():
    """search-heat-4k-edge-cases: each listing cheaper than the match is out for one reason."""
    items = listings("search-heat-4k-edge-cases")
    best = matinee.best_offer(items, "Heat", 1995, "4K UHD")
    assert best["item_id"] == "v1|900000000007|0"
    assert (best["item_cents"], best["shipping_cents"], best["total_cents"]) == (999, 349, 1348)
    assert best["ships_from"] is None and best["condition"] == "Brand New"
    no_cost, no_options, cad, parts, not_ebay = items[1:6]
    assert matinee.listing_offer(no_cost) is None and matinee.listing_offer(no_options) is None
    assert matinee.listing_offer(cad) is None and matinee.listing_offer(not_ebay) is None
    assert not matinee.listing_matches(parts, "Heat", 1995, "4K UHD")
    assert not matinee.listing_matches(items[0], "Heat", 1995, "4K UHD")          # slipcover only


def test_free_shipping_is_zero_and_the_cheaper_total_wins_over_the_cheaper_price():
    items = [i for i in listings("search-mad-max-fury-road-4k")][:2]
    assert [(i["price"]["value"], i["shippingOptions"][0]["shippingCost"]["value"]) for i in items] == [
        ("12.74", "0.00"), ("9.99", "4.39")]
    best = matinee.best_offer(items, "Mad Max: Fury Road", 2015, "4K UHD")
    assert (best["item_cents"], best["shipping_cents"], best["total_cents"]) == (1274, 0, 1274)


def test_nothing_matches_in_an_empty_search():
    assert matinee.best_offer([], "The Dark Knight", 2008, "4K UHD") is None


# ------------------------------------------------------------------------------ token and search requests
def test_the_token_request_is_client_credentials_and_is_reused(ebay):
    assert matinee.ebay_token() == TOKEN
    assert matinee.ebay_token() == TOKEN                     # cached: one request for both
    (req,) = ebay.tokens()
    assert req.get_method() == "POST"
    assert req.get_header("Authorization") == "Basic " + base64.b64encode(f"{CLIENT_ID}:{SECRET}".encode()).decode()
    assert urllib.parse.parse_qs(req.data.decode()) == {"grant_type": ["client_credentials"],
                                                        "scope": ["https://api.ebay.com/oauth/api_scope"]}


def test_a_refused_key_is_an_auth_error_that_names_no_secret(ebay):
    ebay.token = "token-failure"
    with pytest.raises(matinee.PriceError) as e:
        matinee.ebay_token()
    assert e.value.reason == "auth" and "401" in e.value.message and no_secrets(e.value.message)
    assert matinee.EBAY_TOKEN_CACHE == {}


def test_not_configured_is_its_own_error_and_asks_nothing(ebay, monkeypatch):
    monkeypatch.setattr("app.EBAY_CLIENT_SECRET", "")
    assert not matinee.ebay_configured()
    with pytest.raises(matinee.PriceError) as e:
        matinee.ebay_token()
    assert e.value.reason == "not_configured" and ebay.requests == []


def test_the_search_request(ebay):
    items = matinee.ebay_search(TOKEN, "The Dark Knight", "4K UHD")
    assert len(items) == 100
    (req,) = ebay.searches()
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(req.full_url).query)
    assert q == {"q": ["The Dark Knight 4K"], "category_ids": ["617"], "sort": ["price"], "limit": ["100"],
                 "filter": ["buyingOptions:{FIXED_PRICE},itemLocationCountry:US"]}
    assert req.get_header("Authorization") == f"Bearer {TOKEN}"
    assert req.get_header("X-ebay-c-marketplace-id") == "EBAY_US"
    assert req.get_header("X-ebay-c-enduserctx") == "contextualLocation=country%3DUS%2Czip%3D10001"


@pytest.mark.parametrize("fmt, words, category", [("Blu-ray", "Blu-ray", "617"), ("3D Blu-ray", "3D Blu-ray", "617"),
                                                  ("DVD", "DVD", "617"), ("VHS", "VHS", "11232")])
def test_each_format_searches_its_word_and_category(ebay, fmt, words, category):
    ebay.search = "search-no-results"
    assert matinee.ebay_search(TOKEN, "Heat", fmt) == []
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(ebay.searches()[0].full_url).query)
    assert q["q"] == [f"Heat {words}"] and q["category_ids"] == [category]


@pytest.mark.parametrize("zip_code", ["", "1000", "10001; rm", "ABCDE"])
def test_no_zip_header_without_a_zip_that_looks_like_one(ebay, monkeypatch, zip_code):
    monkeypatch.setattr("app.EBAY_SHIP_ZIP", zip_code)
    matinee.ebay_search(TOKEN, "The Dark Knight", "4K UHD")
    assert ebay.searches()[0].get_header("X-ebay-c-enduserctx") is None


@pytest.mark.parametrize("answer, reason, words", [
    ("error-429", "rate_limited", ["429", "2001"]),
    ("error-500", "unavailable", ["500", "12000"]),
    ("search-bad-token", "auth", ["401", "1001"]),
    (urllib.error.URLError("timed out"), "unavailable", ["URLError"]),
    (TimeoutError(), "unavailable", ["TimeoutError"]),
])
def test_search_errors_say_the_status_and_error_id_only(ebay, answer, reason, words):
    matinee.EBAY_TOKEN_CACHE.update(value=TOKEN, expires=9e18)
    ebay.search = answer
    with pytest.raises(matinee.PriceError) as e:
        matinee.ebay_search(TOKEN, "The Dark Knight", "4K UHD")
    assert e.value.reason == reason and all(w in e.value.message for w in words), e.value.message
    assert "Invalid access token" not in e.value.message and "too many requests" not in e.value.message.lower()
    assert no_secrets(e.value.message)
    assert (matinee.EBAY_TOKEN_CACHE == {}) is (reason == "auth")        # a refused token is not used again


def test_an_unreadable_answer_is_unavailable(ebay, monkeypatch):
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=None: FakeHttp(b"<html>maintenance</html>"))
    with pytest.raises(matinee.PriceError) as e:
        matinee.ebay_search(TOKEN, "The Dark Knight", "4K UHD")
    assert e.value.reason == "unavailable"


# ============================================================================== the check on save and the API
API_KEY = "test-write-key-0123456789"
DK_LISTING = "The Dark Knight (Ultra HD, Blu-ray, 2008) 4K UHD Art Work Got Wet"


def bearer():
    return {"Authorization": f"Bearer {API_KEY}"}


@pytest.fixture
def client(tmp_path, monkeypatch):
    from test_wishlist import FakeTmdb
    monkeypatch.setattr("app.DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr("app.DATA_DIR", tmp_path)
    monkeypatch.setattr("app.IMAGE_DIR", tmp_path / "images")
    monkeypatch.setattr("app._standalone_db", None)
    monkeypatch.setattr("app.LAN_EDIT", False)
    monkeypatch.setattr("app.PUBLIC_VIEW", True)
    monkeypatch.setattr("app.MATINEE_API_KEY", API_KEY)
    monkeypatch.setattr("app.TMDB_READ_TOKEN", "test-token")
    monkeypatch.setattr("app.tmdb_get", FakeTmdb())
    monkeypatch.setattr("app.WISHLIST_URL", "http://127.0.0.1:1")
    matinee.init_db()
    with matinee.app.test_client() as c:
        yield c


@pytest.fixture
def dark_knight(client):
    return seed_title(matinee.db(), 155, copies=(), digital=("Digital HD",))


def want(client, **body):
    return client.post("/admin/api/wants", headers=bearer(), json=body)


def offer_row(tid):
    r = matinee.db().execute("SELECT * FROM want_offers WHERE title_id=?", (tid,)).fetchone()
    return dict(r) if r else None


def test_saving_a_target_checks_that_title_and_returns_the_listing(client, ebay, dark_knight):
    res = want(client, title_id=dark_knight, format="4K UHD", target_price=15)
    assert res.status_code == 201
    offer = res.get_json()["want"]["offer"]
    assert offer == {"found": True, "listing_title": DK_LISTING, "url": offer["url"], "item_price": 9.99,
                     "shipping_price": 4.99, "total_price": 14.98, "condition": "Good", "ships_from": "ZIP 333**",
                     "checked_at": offer["checked_at"], "meets_target": True}
    assert offer["url"].startswith("https://www.ebay.com/itm/287721504756") and offer["checked_at"].endswith("Z")
    assert len(ebay.tokens()) == 1 and len(ebay.searches()) == 1
    assert offer_row(dark_knight)["item_id"] == "v1|287721504756|0"


def test_a_lower_target_is_checked_again_with_the_same_token(client, ebay, dark_knight):
    want(client, title_id=dark_knight, format="4K UHD", target_price=15)
    offer = want(client, title_id=dark_knight, format="4K UHD", target_price=14).get_json()["want"]["offer"]
    assert offer["total_price"] == 14.98 and offer["meets_target"] is False
    assert len(ebay.tokens()) == 1 and len(ebay.searches()) == 2


def test_a_save_that_keeps_the_target_and_format_does_not_check(client, ebay, dark_knight):
    want(client, title_id=dark_knight, format="4K UHD", target_price=15)
    want(client, title_id=dark_knight, format="4K UHD", note="steelbook")              # no target_price key: kept
    want(client, title_id=dark_knight, format="4K UHD", target_price="15.00", note="x")
    assert len(ebay.searches()) == 1


def test_no_target_and_no_physical_format_means_no_check(client, ebay, dark_knight):
    want(client, title_id=dark_knight, format="4K UHD")
    want(client, title_id=dark_knight, format=None)
    assert ebay.requests == [] and offer_row(dark_knight) is None


@pytest.mark.parametrize("token, search, words", [
    ("token-success", "error-500", ["500", "12000"]),
    ("token-success", "error-429", ["429", "2001"]),
    ("token-failure", "search-the-dark-knight-4k", ["401"]),
    ("token-success", urllib.error.URLError("no route"), ["URLError"]),
])
def test_the_save_stands_when_the_check_fails(client, ebay, dark_knight, caplog, token, search, words):
    ebay.token, ebay.search = token, search
    with caplog.at_level("WARNING"):
        res = want(client, title_id=dark_knight, format="4K UHD", target_price=15)
    assert res.status_code == 201
    body = res.get_json()["want"]
    assert body["target_price"] == 15 and body["offer"] is None
    assert offer_row(dark_knight) is None
    log = caplog.text
    assert "eBay" in log and all(w in log for w in words), log
    assert no_secrets(log) and "Invalid access token" not in log


def test_an_unexpected_error_in_the_check_does_not_fail_the_save(client, ebay, dark_knight, monkeypatch, caplog):
    monkeypatch.setattr("app.check_want", lambda con, title_id, token=None: 1 / 0)
    with caplog.at_level("WARNING"):
        assert want(client, title_id=dark_knight, format="4K UHD", target_price=15).status_code == 201
    assert "ZeroDivisionError" in caplog.text


def test_with_ebay_off_nothing_is_asked(client, ebay, dark_knight, monkeypatch):
    monkeypatch.setattr("app.EBAY_CLIENT_ID", "")
    res = want(client, title_id=dark_knight, format="4K UHD", target_price=15)
    assert res.status_code == 201 and res.get_json()["want"]["offer"] is None and ebay.requests == []


def test_nothing_found_is_kept_with_its_time(client, ebay, dark_knight):
    ebay.search = "search-no-results"
    offer = want(client, title_id=dark_knight, format="4K UHD", target_price=15).get_json()["want"]["offer"]
    assert offer == {"found": False, "listing_title": None, "url": None, "item_price": None, "shipping_price": None,
                     "total_price": None, "condition": None, "ships_from": None, "checked_at": offer["checked_at"],
                     "meets_target": False}
    assert offer_row(dark_knight)["item_id"] is None and offer_row(dark_knight)["checked_at"] == offer["checked_at"]


def test_a_failed_check_keeps_the_listing_from_before(client, ebay, dark_knight):
    first = want(client, title_id=dark_knight, format="4K UHD", target_price=15).get_json()["want"]["offer"]
    ebay.search = "error-500"
    offer = want(client, title_id=dark_knight, format="4K UHD", target_price=12).get_json()["want"]["offer"]
    assert offer["listing_title"] == DK_LISTING and offer["checked_at"] == first["checked_at"]
    assert offer["meets_target"] is False                       # against the new target


def test_a_new_physical_format_drops_the_listing_and_looks_again(client, ebay, dark_knight, monkeypatch):
    want(client, title_id=dark_knight, format="4K UHD", target_price=15)
    asked = []
    ebay.search = lambda q: asked.append(q) or "search-no-results"
    offer = want(client, title_id=dark_knight, format="Blu-ray").get_json()["want"]["offer"]
    assert asked == ["The Dark Knight Blu-ray"] and offer["found"] is False
    monkeypatch.setattr("app.EBAY_CLIENT_ID", "")              # with eBay off the old listing still goes
    want(client, title_id=dark_knight, format="4K UHD", target_price=15)
    assert offer_row(dark_knight) is None


@pytest.mark.parametrize("body", [{"format": None}, {"format": "Digital 4K"}, {"format": "4K UHD", "target_price": None}])
def test_clearing_the_target_drops_the_listing(client, ebay, dark_knight, body):
    want(client, title_id=dark_knight, format="4K UHD", target_price=15)
    res = want(client, title_id=dark_knight, **body)
    assert res.get_json()["want"]["target_price"] is None and res.get_json()["want"]["offer"] is None
    assert offer_row(dark_knight) is None


def test_the_listing_goes_with_the_want(client, ebay, dark_knight):
    want(client, title_id=dark_knight, format="4K UHD", target_price=15)
    assert client.delete(f"/admin/api/titles/{dark_knight}/want", headers=bearer()).status_code == 200
    assert offer_row(dark_knight) is None
    want(client, title_id=dark_knight, format="4K UHD", target_price=15)
    assert client.post("/admin/api/copies", headers=bearer(),
                       json={"title_id": dark_knight, "kind": "physical", "format": "4K UHD"}).status_code == 201
    assert offer_row(dark_knight) is None


def test_the_wants_list_carries_the_offer_and_when_prices_were_checked(client, ebay, dark_knight, monkeypatch):
    body = client.get("/admin/api/wants", headers=bearer()).get_json()
    assert body["prices"] == {"configured": True, "checked_at": None}
    checked = want(client, title_id=dark_knight, format="4K UHD", target_price=15).get_json()["want"]["offer"]["checked_at"]
    body = client.get("/admin/api/wants", headers=bearer()).get_json()
    assert body["prices"] == {"configured": True, "checked_at": checked}
    assert body["wants"][0]["offer"]["listing_title"] == DK_LISTING and body["wants"][0]["offer"]["meets_target"]
    monkeypatch.setattr("app.EBAY_CLIENT_SECRET", "")
    assert client.get("/admin/api/wants", headers=bearer()).get_json()["prices"]["configured"] is False
    assert client.get("/admin/api/me", headers=bearer()).get_json()["prices"] is False
    monkeypatch.setattr("app.EBAY_CLIENT_SECRET", SECRET)
    assert client.get("/admin/api/me", headers=bearer()).get_json()["prices"] is True


def test_listings_are_editor_only(client, ebay, dark_knight):
    want(client, title_id=dark_knight, format="4K UHD", target_price=15)
    for url in (f"/api/titles/{dark_knight}", "/api/titles", "/api/stats", "/api/search?q=dark"):
        text = client.get(url).get_data(as_text=True)
        assert "offer" not in text and "Art Work Got Wet" not in text and "ebay" not in text.lower(), url
        assert "14.98" not in text and "333**" not in text, url
    assert client.get("/admin/api/wants").status_code == 401


def test_no_response_carries_the_secret_or_the_zip(client, ebay, dark_knight):
    texts = [want(client, title_id=dark_knight, format="4K UHD", target_price=15).get_data(as_text=True)]
    for url in ("/admin/api/wants", f"/admin/api/titles/{dark_knight}", "/admin/api/me", f"/api/titles/{dark_knight}"):
        texts.append(client.get(url, headers=bearer()).get_data(as_text=True))
    for text in texts:
        assert no_secrets(text)



# ============================================================================== ops/check_prices.py
def nightly(monkeypatch, *extra):
    import ops.check_prices as cli
    monkeypatch.setattr("sys.argv", ["check_prices.py", "--delay", "0", *extra])
    return cli.main()


@pytest.fixture
def watched(client, dark_knight):
    """The Dark Knight and Spirited Away wanted on 4K UHD with a target; Paddington 2 wanted in any format and a
    Blu-ray want with no target are not watched."""
    con = matinee.db()
    spirited = seed_title(con, 129, copies=())
    paddington = seed_title(con, 346648, copies=())
    toy_story = seed_title(con, 862, copies=())
    con.executemany("INSERT INTO wants (title_id, wanted_format, target_cents) VALUES (?, ?, ?)", [
        (dark_knight, "4K UHD", 1500), (spirited, "4K UHD", 2000), (paddington, None, None), (toy_story, "Blu-ray", None)])
    con.commit()
    return {"dark_knight": dark_knight, "spirited": spirited}


def by_query(answers):
    return lambda q: answers.get(q, "search-no-results")


def test_the_nightly_run_checks_every_watched_want_with_one_token(client, ebay, watched, monkeypatch, capsys):
    asked = []
    ebay.search = lambda q: asked.append(q) or ("search-the-dark-knight-4k" if q.startswith("The Dark Knight") else "search-no-results")
    assert nightly(monkeypatch) == 0
    assert sorted(asked) == ["Spirited Away 4K", "The Dark Knight 4K"] and len(ebay.tokens()) == 1
    assert offer_row(watched["dark_knight"])["listing_title"] == DK_LISTING
    assert offer_row(watched["spirited"])["item_id"] is None and offer_row(watched["spirited"])["checked_at"]
    out = capsys.readouterr()
    assert out.out.strip().splitlines()[-1].endswith("eBay price check: 2 checked, 1 with a listing, 1 with none, 0 errors.")
    assert len(out.out.strip().splitlines()) == 1 and out.err == ""
    assert no_secrets(out.out) and "Art Work" not in out.out          # counts only


def test_the_oldest_check_goes_first(client, ebay, watched, monkeypatch):
    con = matinee.db()
    con.execute("INSERT INTO want_offers (title_id, checked_at) VALUES (?, '2026-12-01T04:00:00Z')", (watched["dark_knight"],))
    con.commit()
    asked = []
    ebay.search = lambda q: asked.append(q) or "search-no-results"
    nightly(monkeypatch)
    assert asked == ["Spirited Away 4K", "The Dark Knight 4K"]                  # never checked, then the oldest


def test_one_title_failing_does_not_end_the_run(client, ebay, watched, monkeypatch, capsys):
    ebay.search = lambda q: "error-500" if q.startswith("Spirited") else "search-the-dark-knight-4k"
    assert nightly(monkeypatch) == 0
    assert offer_row(watched["dark_knight"])["listing_title"] == DK_LISTING and offer_row(watched["spirited"]) is None
    out = capsys.readouterr()
    assert f"title {watched['spirited']}: " in out.err and "HTTP 500, errorId 12000" in out.err
    assert "1 checked, 1 with a listing, 0 with none, 1 errors." in out.out
    assert no_secrets(out.out + out.err)


def test_a_used_up_quota_ends_the_run(client, ebay, watched, monkeypatch, capsys):
    ebay.search = "error-429"
    assert nightly(monkeypatch) == 0
    assert len(ebay.searches()) == 1
    assert "0 checked, 0 with a listing, 0 with none, 1 errors; stopped early (rate_limited)." in capsys.readouterr().out


def test_a_refused_key_ends_the_run_with_one_line(client, ebay, watched, monkeypatch, capsys):
    con = matinee.db()
    con.execute("INSERT INTO want_offers (title_id, checked_at) VALUES (?, '2026-12-01T04:00:00Z')", (watched["dark_knight"],))
    con.commit()
    ebay.token = "token-failure"
    assert nightly(monkeypatch) == 0
    out = capsys.readouterr()
    assert ebay.searches() == [] and offer_row(watched["dark_knight"])["checked_at"] == "2026-12-01T04:00:00Z"
    lines = (out.out + out.err).strip().splitlines()
    assert len(lines) == 1 and "eBay price check stopped" in lines[0] and "HTTP 401" in lines[0]
    assert no_secrets(lines[0])


def test_without_ebay_the_run_skips(client, ebay, watched, monkeypatch, capsys):
    monkeypatch.setattr("app.EBAY_CLIENT_ID", "")
    assert nightly(monkeypatch) == 0
    assert ebay.requests == [] and "eBay is not configured" in capsys.readouterr().out


def test_nothing_watched_asks_nothing(client, ebay, monkeypatch, capsys):
    assert nightly(monkeypatch) == 0
    assert ebay.requests == [] and "nothing to check" in capsys.readouterr().out


# ============================================================================== schema v17: want_notified
NOTIFIED_COLUMNS = ["title_id", "item_id", "total_cents", "notified_at"]


def notified_columns(con):
    return [r[1] for r in con.execute("PRAGMA table_info(want_notified)")]


def test_a_fresh_database_has_want_notified(tmp_path, monkeypatch):
    point_app_at(monkeypatch, tmp_path, tmp_path / "fresh.db")
    matinee.init_db()
    con = matinee.connect()
    assert int(matinee.SCHEMA_VERSION) >= 17
    assert notified_columns(con) == NOTIFIED_COLUMNS            # listing details only: no seller, no title, no URL
    con.close()


def test_a_v1_database_migrates_to_want_notified(tmp_path, monkeypatch):
    path = tmp_path / "v1.db"
    old_database(path, 1).close()
    point_app_at(monkeypatch, tmp_path, path)
    matinee.init_db()
    matinee.init_db()                                           # a restart on the migrated file
    con = matinee.connect()
    assert con.execute("SELECT v FROM meta WHERE k='schema'").fetchone()[0] == matinee.SCHEMA_VERSION
    assert notified_columns(con) == NOTIFIED_COLUMNS
    assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    con.close()


def test_a_v16_database_gets_want_notified_and_keeps_its_offers(tmp_path, monkeypatch):
    path = tmp_path / "v16.db"
    seed = sqlite3.connect(path)
    seed.executescript(matinee.SCHEMA)
    matinee.migrate(seed)
    seed.execute("DROP TABLE want_notified")                   # as v16 left it
    seed.execute("""INSERT INTO titles (id, tmdb_id, imdb_id, title, sort_title, search_text, year, fetched_at)
                    VALUES (1, 155, 'tt0468569', 'The Dark Knight', 'dark knight', 'the dark knight', 2008, '2026-01-01')""")
    seed.execute("INSERT INTO wants (title_id, wanted_format, note, target_cents) VALUES (1, '4K UHD', 'steelbook', 1500)")
    seed.execute("INSERT INTO want_offers (title_id, item_id, listing_title, url, item_cents, shipping_cents, total_cents, "
                 "condition, ships_from, checked_at) VALUES (1, 'v1|287721504756|0', 'The Dark Knight 4K UHD', "
                 "'https://www.ebay.com/itm/287721504756', 999, 499, 1498, 'Good', 'ZIP 333**', '2026-12-03T04:00:00Z')")
    seed.execute("INSERT OR REPLACE INTO meta VALUES ('schema', '16')")
    seed.commit()
    seed.close()
    point_app_at(monkeypatch, tmp_path, path)
    matinee.init_db()
    matinee.init_db()
    con = matinee.connect()
    matinee.migrate(con)
    assert con.execute("SELECT v FROM meta WHERE k='schema'").fetchone()[0] == matinee.SCHEMA_VERSION
    assert notified_columns(con) == NOTIFIED_COLUMNS
    assert con.execute("SELECT count(*) FROM want_notified").fetchone()[0] == 0
    assert con.execute("SELECT total_cents FROM want_offers").fetchone()[0] == 1498
    assert con.execute("SELECT target_cents FROM wants").fetchone()[0] == 1500
    con.close()


def test_a_notification_needs_a_want_is_one_per_listing_and_goes_with_the_want(tmp_path, monkeypatch):
    point_app_at(monkeypatch, tmp_path, tmp_path / "t.db")
    matinee.init_db()
    con = matinee.connect()
    con.execute("""INSERT INTO titles (id, tmdb_id, title, sort_title, search_text, year, fetched_at)
                   VALUES (1, 155, 'The Dark Knight', 'dark knight', 'the dark knight', 2008, '2026-01-01')""")
    con.commit()
    with pytest.raises(sqlite3.IntegrityError):                # no want, no record
        con.execute("INSERT INTO want_notified VALUES (1, 'v1|287721504756|0', 1498, '2026-12-03T04:00:00Z')")
    con.rollback()
    con.execute("INSERT INTO wants (title_id, wanted_format, target_cents) VALUES (1, '4K UHD', 1500)")
    con.execute("INSERT INTO want_notified VALUES (1, 'v1|287721504756|0', 1498, '2026-12-03T04:00:00Z')")
    con.execute("INSERT INTO want_notified VALUES (1, 'v1|125557276468|0', 1499, '2026-12-04T04:00:00Z')")   # two listings
    con.commit()
    with pytest.raises(sqlite3.IntegrityError):                # one row per want and listing
        con.execute("INSERT INTO want_notified VALUES (1, 'v1|287721504756|0', 1400, '2026-12-05T04:00:00Z')")
    con.rollback()
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("UPDATE want_notified SET total_cents = -1")
    con.rollback()
    con.execute("DELETE FROM wants WHERE title_id = 1")
    assert con.execute("SELECT count(*) FROM want_notified").fetchone()[0] == 0
    con.close()


# ============================================================================== the price drop notification
HOOK_ID = "Zq8Lm3-price-drop-secret-id"
HOOK_URL = f"http://homeassistant.example.com:8123/api/webhook/{HOOK_ID}"
ITEM_A, ITEM_B = "287721504756", "125557276468"                  # the two cheapest real copies in the recorded search


class Hook:
    """Every POST to the price webhook, decoded. `exc` makes the next calls raise; `status` is the answer."""

    def __init__(self):
        self.calls, self.exc, self.status = [], None, 200

    def __len__(self):
        return len(self.calls)

    def __getitem__(self, i):
        return self.calls[i]


@pytest.fixture
def hook(ebay, monkeypatch):
    """HA_PRICE_WEBHOOK_URL set and answered by a Hook, layered over the FakeEbay."""
    h = Hook()

    def urlopen(req, timeout=None):
        if req.full_url != HOOK_URL:
            return ebay(req, timeout)
        h.calls.append({"method": req.get_method(), "timeout": timeout, "body": json.loads(req.data),
                        "headers": {k.lower(): v for k, v in req.header_items()}})
        if h.exc is not None:
            raise h.exc
        if h.status >= 400:
            raise urllib.error.HTTPError(HOOK_URL, h.status, "Home Assistant error", email.message.Message(), io.BytesIO(b""))
        return FakeHttp(b"", h.status)

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    monkeypatch.setattr("app.HA_PRICE_WEBHOOK_URL", HOOK_URL)
    return h


def dk_listing(item_no, price, shipping="0.00"):
    """A copy of the recorded The Dark Knight listing "NEW ... Christian Bale" with its own item id and money."""
    import copy
    item = copy.deepcopy(next(i for i in listings("search-the-dark-knight-4k") if i["itemId"] == f"v1|{ITEM_B}|0"))
    item["itemId"] = f"v1|{item_no}|0"
    item["itemWebUrl"] = f"https://www.ebay.com/itm/{item_no}"
    item["price"]["value"] = price
    item["shippingOptions"][0]["shippingCost"] = {"value": shipping, "currency": "USD"}
    return item


@pytest.fixture
def shelf(ebay, monkeypatch):
    """What eBay's search answers, as a list the test changes between checks."""
    items = []
    monkeypatch.setattr("app.ebay_search", lambda token, title, fmt: list(items))
    return items


@pytest.fixture
def target(client, dark_knight):
    """The Dark Knight wanted on 4K UHD with a $15 target, stored without a check; returns its title id."""
    con = matinee.db()
    con.execute("INSERT INTO wants (title_id, wanted_format, target_cents) VALUES (?, '4K UHD', 1500)", (dark_knight,))
    con.commit()
    return dark_knight


def check(tid):
    return matinee.check_want(matinee.db(), tid)


def notified(tid):
    return [tuple(r) for r in matinee.db().execute(
        "SELECT item_id, total_cents FROM want_notified WHERE title_id=? ORDER BY item_id", (tid,))]


def test_the_first_deal_posts_one_event_with_the_listing_and_is_recorded(target, hook, shelf):
    shelf.append(dk_listing(ITEM_A, "9.99", "3.49"))
    offer = check(target)
    assert offer["meets_target"] and offer["total_price"] == 13.48
    assert len(hook) == 1
    call = hook[0]
    assert call["method"] == "POST" and call["headers"]["content-type"] == "application/json"
    assert 0 < call["timeout"] <= 10
    assert call["body"] == {
        "event": "matinee_price_drop", "title": "The Dark Knight", "year": 2008, "title_id": target,
        "wanted_format": "4K UHD", "target_price": 15.0, "total_price": 13.48, "item_price": 9.99,
        "shipping_price": 3.49, "condition": offer["condition"],
        "ships_from": offer["ships_from"], "listing_title": offer["listing_title"], "url": f"https://www.ebay.com/itm/{ITEM_A}"}
    assert notified(target) == [(f"v1|{ITEM_A}|0", 1348)]


def test_the_same_listing_at_the_same_price_the_next_night_does_not_post_again(target, hook, shelf):
    shelf.append(dk_listing(ITEM_A, "9.99", "3.49"))
    check(target)
    check(target)
    check(target)
    assert len(hook) == 1


def test_the_same_listing_dropping_further_posts_again_and_a_rise_does_not(target, hook, shelf):
    shelf[:] = [dk_listing(ITEM_A, "9.99", "3.49")]
    check(target)
    shelf[:] = [dk_listing(ITEM_A, "8.99", "3.49")]                # 12.48
    check(target)
    assert [c["body"]["total_price"] for c in hook.calls] == [13.48, 12.48]
    assert notified(target) == [(f"v1|{ITEM_A}|0", 1248)]
    shelf[:] = [dk_listing(ITEM_A, "10.99", "3.49")]               # 14.48: still under the target, higher than before
    check(target)
    shelf[:] = [dk_listing(ITEM_A, "8.99", "3.49")]                # back to 12.48
    check(target)
    assert len(hook) == 2
    assert notified(target) == [(f"v1|{ITEM_A}|0", 1248)]


def test_a_new_listing_posts_even_at_the_same_total(target, hook, shelf):
    shelf[:] = [dk_listing(ITEM_A, "9.99", "3.49")]
    check(target)
    shelf[:] = [dk_listing(ITEM_B, "9.99", "3.49")]
    check(target)
    assert [c["body"]["url"] for c in hook.calls] == [f"https://www.ebay.com/itm/{ITEM_A}", f"https://www.ebay.com/itm/{ITEM_B}"]
    assert sorted(notified(target)) == sorted([(f"v1|{ITEM_A}|0", 1348), (f"v1|{ITEM_B}|0", 1348)])


def test_a_listing_back_in_the_cheapest_spot_does_not_post_again(target, hook, shelf):
    # two sellers trading the cheapest spot (decision 20): A, then B undercuts it, then A is the cheapest again
    shelf[:] = [dk_listing(ITEM_A, "9.99", "3.49")]
    check(target)
    shelf[:] = [dk_listing(ITEM_B, "8.00", "3.49"), dk_listing(ITEM_A, "9.99", "3.49")]
    check(target)
    shelf[:] = [dk_listing(ITEM_A, "9.99", "3.49")]
    check(target)
    shelf[:] = [dk_listing(ITEM_A, "9.99", "3.49"), dk_listing(ITEM_B, "12.00", "3.49")]
    check(target)
    assert len(hook) == 2
    assert [c["body"]["item_price"] for c in hook.calls] == [9.99, 8.0]


def test_a_listing_above_the_target_posts_nothing_and_a_raised_target_posts_it(target, hook, shelf):
    shelf[:] = [dk_listing(ITEM_A, "12.00", "4.00")]               # 16.00 against a $15 target
    assert check(target)["meets_target"] is False
    assert len(hook) == 0 and notified(target) == []
    con = matinee.db()
    con.execute("UPDATE wants SET target_cents=1700 WHERE title_id=?", (target,))
    con.commit()
    check(target)
    assert len(hook) == 1 and hook[0]["body"]["target_price"] == 17.0 and hook[0]["body"]["total_price"] == 16.0
    check(target)
    assert len(hook) == 1


def test_the_total_exactly_at_the_target_posts(target, hook, shelf):
    shelf[:] = [dk_listing(ITEM_A, "11.00", "4.00")]
    check(target)
    assert len(hook) == 1 and hook[0]["body"]["total_price"] == hook[0]["body"]["target_price"] == 15.0


def test_nothing_found_posts_nothing(target, hook, shelf):
    assert check(target)["found"] is False
    assert len(hook) == 0 and notified(target) == []


def test_changing_the_target_or_the_format_does_not_clear_what_was_notified(client, ebay, hook, shelf, dark_knight):
    shelf[:] = [dk_listing(ITEM_A, "9.99", "3.49")]
    assert want(client, title_id=dark_knight, format="4K UHD", target_price=15).status_code == 201
    assert len(hook) == 1
    assert want(client, title_id=dark_knight, format="4K UHD", target_price=14).status_code == 200      # a new target
    assert want(client, title_id=dark_knight, format="Blu-ray", target_price=14).status_code == 200     # a new format
    assert want(client, title_id=dark_knight, format="4K UHD", target_price=14).status_code == 200
    assert want(client, title_id=dark_knight, format="4K UHD", target_price=None).status_code == 200    # cleared
    assert want(client, title_id=dark_knight, format="4K UHD", target_price=15).status_code == 200
    assert len(hook) == 1                                          # the same listing at the same price: still one deal
    assert notified(dark_knight) == [(f"v1|{ITEM_A}|0", 1348)]


def test_removing_the_want_forgets_what_was_notified(client, ebay, hook, shelf, dark_knight):
    shelf[:] = [dk_listing(ITEM_A, "9.99", "3.49")]
    want(client, title_id=dark_knight, format="4K UHD", target_price=15)
    assert client.delete(f"/admin/api/titles/{dark_knight}/want", headers=bearer()).status_code == 200
    assert notified(dark_knight) == []
    want(client, title_id=dark_knight, format="4K UHD", target_price=15)       # wanted afresh: a new deal
    assert len(hook) == 2


def test_the_save_posts_and_the_response_does_not_say_so(client, ebay, hook, shelf, dark_knight):
    shelf[:] = [dk_listing(ITEM_A, "9.99", "3.49")]
    res = want(client, title_id=dark_knight, format="4K UHD", target_price=15)
    assert res.status_code == 201 and len(hook) == 1
    assert "notif" not in res.get_data(as_text=True).lower() and HOOK_ID not in res.get_data(as_text=True)


# --------------------------------------------------------------------------- no webhook, a failed POST
def test_with_no_webhook_nothing_is_sent_or_recorded_until_there_is_one(target, hook, shelf, monkeypatch):
    monkeypatch.setattr("app.HA_PRICE_WEBHOOK_URL", "")
    shelf[:] = [dk_listing(ITEM_A, "9.99", "3.49")]
    assert check(target)["meets_target"]                           # the listing still shows in the app
    assert len(hook) == 0 and notified(target) == []
    monkeypatch.setattr("app.HA_PRICE_WEBHOOK_URL", HOOK_URL)      # the owner sets the webhook up later
    check(target)
    assert len(hook) == 1 and len(notified(target)) == 1


def test_the_watch_webhook_is_not_the_price_webhook(target, hook, shelf, monkeypatch):
    monkeypatch.setattr("app.HA_WEBHOOK_URL", "http://homeassistant.example.com:8123/api/webhook/watch-logged-id")
    monkeypatch.setattr("app.HA_PRICE_WEBHOOK_URL", "")
    shelf[:] = [dk_listing(ITEM_A, "9.99", "3.49")]
    check(target)                                                  # an unexpected URL would reach FakeEbay and raise
    assert len(hook) == 0 and notified(target) == []


@pytest.mark.parametrize("exc, status, words", [
    (urllib.error.URLError("connection refused http://homeassistant.example.com:8123/api/webhook/" + HOOK_ID), 200,
     "failed: URLError"),
    (TimeoutError(HOOK_URL), 200, "failed: TimeoutError"),
    (None, 500, "answered HTTP 500"),
    (None, 404, "answered HTTP 404"),
    (None, 302, "answered HTTP 302"),
])
def test_a_failed_post_is_not_recorded_logs_the_host_only_and_is_retried(target, hook, shelf, caplog, exc, status, words):
    shelf[:] = [dk_listing(ITEM_A, "9.99", "3.49")]
    hook.exc, hook.status = exc, status
    with caplog.at_level("WARNING"):
        offer = check(target)                                      # the check itself still succeeds
    assert offer["meets_target"] and offer["found"]
    assert notified(target) == []
    warnings = [r for r in caplog.records if r.getMessage().startswith("Price watch")]
    assert len(warnings) == 1
    text = warnings[0].getMessage()
    assert "homeassistant.example.com" in text and words in text
    assert HOOK_ID not in caplog.text and "webhook/" not in caplog.text
    assert all(not r.exc_info and HOOK_ID not in str(r.args) for r in caplog.records)
    hook.exc, hook.status = None, 200                              # Home Assistant is back: the next check sends it
    check(target)
    assert len(hook) == 2                                          # the failed attempt, then the one that got through
    assert notified(target) == [(f"v1|{ITEM_A}|0", 1348)]
    check(target)
    assert len(notified(target)) == 1 and hook.calls[-1]["body"]["total_price"] == 13.48


def test_a_bad_webhook_url_is_a_warning_not_an_error(target, hook, shelf, monkeypatch, caplog):
    monkeypatch.setattr("app.HA_PRICE_WEBHOOK_URL", "not a url at all")
    shelf[:] = [dk_listing(ITEM_A, "9.99", "3.49")]
    with caplog.at_level("WARNING"):
        assert check(target)["found"]
    assert notified(target) == [] and "not a url" not in caplog.text and "ValueError" in caplog.text


def test_the_event_and_the_logs_carry_no_seller_zip_or_credential(target, hook, shelf, caplog):
    item = dk_listing(ITEM_A, "9.99", "3.49")
    item["seller"] = {"username": "disc_dealer_42", "feedbackPercentage": "99.8", "feedbackScore": 1200}
    shelf[:] = [item]
    with caplog.at_level("DEBUG"):
        check(target)
    sent = json.dumps(hook[0]["body"]) + json.dumps(hook[0]["headers"])
    assert "disc_dealer_42" not in sent and "seller" not in sent and "feedback" not in sent
    assert no_secrets(sent) and HOOK_ID not in sent
    assert "disc_dealer_42" not in caplog.text and no_secrets(caplog.text)
    assert set(hook[0]["body"]) == {"event", "title", "year", "title_id", "wanted_format", "target_price", "total_price",
                                    "item_price", "shipping_price", "condition", "ships_from", "listing_title", "url"}
    row = matinee.db().execute("SELECT * FROM want_notified").fetchone()
    assert "disc_dealer_42" not in str(tuple(row))


def test_the_webhook_url_is_never_served(client, ebay, hook, shelf, dark_knight):
    shelf[:] = [dk_listing(ITEM_A, "9.99", "3.49")]
    texts = [want(client, title_id=dark_knight, format="4K UHD", target_price=15).get_data(as_text=True)]
    for url in ("/admin/api/wants", f"/admin/api/titles/{dark_knight}", "/admin/api/me", "/healthz",
                f"/api/titles/{dark_knight}", "/api/stats"):
        texts.append(client.get(url, headers=bearer()).get_data(as_text=True))
    for text in texts:
        assert HOOK_ID not in text and "webhook" not in text.lower()


def test_an_unexpected_error_while_notifying_never_fails_the_check(target, hook, shelf, monkeypatch, caplog):
    shelf[:] = [dk_listing(ITEM_A, "9.99", "3.49")]
    monkeypatch.setattr("app.post_price_drop", lambda payload, log: 1 / 0)
    with caplog.at_level("WARNING"):
        assert check(target)["found"]
    assert notified(target) == [] and "ZeroDivisionError" in caplog.text
    assert offer_row(target)["item_id"] == f"v1|{ITEM_A}|0"        # the listing is stored all the same


# --------------------------------------------------------------------------- the nightly script waits for the POST
def test_the_nightly_run_posts_directly_and_waits_for_each_answer(client, ebay, hook, watched, monkeypatch, capsys):
    import threading
    started = []
    monkeypatch.setattr(threading.Thread, "start", lambda self: started.append(self))    # a daemon thread would be lost
    ebay.search = lambda q: "search-the-dark-knight-4k" if q.startswith("The Dark Knight") else "search-no-results"
    assert nightly(monkeypatch) == 0
    assert started == [] and len(hook) == 1
    assert hook[0]["body"]["title"] == "The Dark Knight" and hook[0]["body"]["total_price"] == 14.98
    out = capsys.readouterr()
    assert len(out.out.strip().splitlines()) == 1 and out.err == ""      # counts only
    assert "Art Work" not in out.out and HOOK_ID not in out.out and "homeassistant" not in out.out
    assert nightly(monkeypatch) == 0                                     # the next night: the same deal, silently
    assert len(hook) == 1


def test_a_failed_post_in_the_nightly_run_is_one_warning_and_the_run_goes_on(client, ebay, hook, watched, monkeypatch, capsys, caplog):
    hook.exc = TimeoutError(HOOK_URL)
    ebay.search = lambda q: "search-the-dark-knight-4k" if q.startswith("The Dark Knight") else "search-no-results"
    with caplog.at_level("WARNING"):
        assert nightly(monkeypatch) == 0
    out = capsys.readouterr()
    assert "2 checked, 1 with a listing, 1 with none, 0 errors." in out.out        # the run went on to Spirited Away
    messages = [r.getMessage() for r in caplog.records]
    assert messages == ["Price watch: Home Assistant (host homeassistant.example.com) failed: TimeoutError"]
    assert HOOK_ID not in out.out + out.err + caplog.text and "webhook/" not in out.out + out.err + caplog.text
    assert len(hook) == 1 and notified(watched["dark_knight"]) == []
    hook.exc = None
    assert nightly(monkeypatch) == 0                                     # retried the next night
    assert len(hook) == 2 and len(notified(watched["dark_knight"])) == 1
    assert nightly(monkeypatch) == 0
    assert len(hook) == 2
