"""The eBay price check for the wish list (schema v16, prices.py, the check on save, ops/check_prices.py).

Spec: docs/superpowers/specs/2026-11-27-wishlist-price-watch-design.md §4, §6, §8. eBay is answered from
tests/fixtures/ebay/ (recorded once from the production API, see its README); no test calls eBay.

Scenarios:
  The Dark Knight (TMDB 155, 2008) is wanted on 4K UHD with a $15 target. eBay's cheapest real copy is
  "The Dark Knight (Ultra HD, Blu-ray, 2008) 4K UHD Art Work Got Wet", Good, $9.99 + $4.99 = $14.98, from ZIP 333**.
  Heat (1995) on 4K UHD: "Red Heat (1988)" and "In the Heat of the Night" are cheaper and are not Heat; the
  cheapest real one is "Heat (4K / Blu-ray + Digital) New" at $21.99 with free shipping.
"""
import sqlite3

import pytest

import app as matinee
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
