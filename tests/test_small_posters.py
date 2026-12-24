"""The w185 poster the collection list loads: cached beside w342 and w780, offered in /api/titles only when its file is
there and replaced together with the others.
No image is downloaded from the network."""
import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="matinee-test-"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app as matinee  # noqa: E402
from conftest import FIXTURES_TMDB  # noqa: E402

DARK_KNIGHT, INSIDE_OUT = 155, 150540


@pytest.fixture
def env(tmp_path, monkeypatch):
    """A temp database and image folder. `net.fail` holds substrings of image URLs that fail; `net.got` what was asked."""
    class Net:
        fail, got, art = set(), [], "old"
    net = Net()
    net.fail, net.got = set(), []

    def http_bytes(url, timeout=15):
        net.got.append(url)
        if any(f in url for f in net.fail):
            raise OSError("HTTP Error 404")
        return url.encode()

    def tmdb_get(path, **params):
        d = json.loads((FIXTURES_TMDB / f"movie-{path.rsplit('/', 1)[1]}.json").read_text())
        d["poster_path"] = f"/{net.art}-{d['id']}.jpg"
        return d

    monkeypatch.setattr(matinee, "DB_PATH", tmp_path / "matinee.db")
    monkeypatch.setattr(matinee, "IMAGE_DIR", tmp_path / "images")
    monkeypatch.setattr(matinee, "TMDB_READ_TOKEN", "test-token")
    monkeypatch.setattr(matinee, "OMDB_API_KEY", "")
    monkeypatch.setattr(matinee, "PUBLIC_VIEW", True)
    monkeypatch.setattr(matinee, "_standalone_db", None)
    monkeypatch.setattr(matinee, "http_bytes", http_bytes)
    monkeypatch.setattr(matinee, "tmdb_get", tmdb_get)
    matinee.init_db()
    return net


def add(tmdb_id):
    """A title as the app adds one: its details, then its images."""
    con = matinee.connect()
    try:
        title_id = matinee.ensure_title(con, {"tmdb_id": tmdb_id})
        con.execute("INSERT INTO copies (title_id, kind, format) VALUES (?, 'physical', 'Blu-ray')", (title_id,))
        con.commit()
        return title_id
    finally:
        con.close()


def one(sql, *args):
    con = matinee.connect()
    try:
        return dict(con.execute(sql, args).fetchone())
    finally:
        con.close()


def refresh(title_id):
    con = matinee.connect()
    try:
        matinee.refresh_from_tmdb(con, title_id, one("SELECT tmdb_id FROM titles WHERE id=?", title_id)["tmdb_id"])
        con.commit()
    finally:
        con.close()


def cards():
    body = matinee.app.test_client().get("/api/titles").get_json()
    return {c["id"]: c for c in body["titles"]}


def art(tag, tmdb_id=DARK_KNIGHT):
    f = matinee.IMAGE_DIR / f"{tmdb_id}-{tag}.jpg"
    return f.read_bytes().decode().rsplit("/", 2)[-2:] if f.exists() else None


def small(tmdb_id=DARK_KNIGHT):
    return matinee.IMAGE_DIR / f"{tmdb_id}-p185.jpg"


# ----------------------------------------------------------------------------------------------- the files
def test_a_new_title_caches_three_posters_and_offers_the_small_one(env):
    title_id = add(DARK_KNIGHT)
    assert art("p185") == ["w185", "old-155.jpg"]
    assert art("p342") == ["w342", "old-155.jpg"] and art("p780") == ["w780", "old-155.jpg"]
    card = cards()[title_id]
    assert card["poster_url"].startswith("/images/155-p342.jpg?v=")
    assert card["poster_small_url"] == card["poster_url"].replace("p342", "p185")


def test_no_small_url_without_the_file(env):
    title_id = add(DARK_KNIGHT)
    small().unlink()
    assert cards()[title_id]["poster_small_url"] is None


def test_the_small_file_never_stands_in_for_the_poster(env):
    env.fail = {"/w342/", "/w780/"}
    title_id = add(DARK_KNIGHT)
    assert one("SELECT poster_file FROM titles WHERE id=?", title_id)["poster_file"] is None
    assert cards()[title_id]["poster_url"] is None and cards()[title_id]["poster_small_url"] is None


def test_the_780_fallback_poster_gets_no_small_url(env):
    env.fail = {"/w342/"}
    title_id = add(DARK_KNIGHT)
    assert cards()[title_id]["poster_url"].startswith("/images/155-p780.jpg")
    assert cards()[title_id]["poster_small_url"] is None


def test_a_custom_cover_has_no_small_url(env):
    title_id = add(DARK_KNIGHT)
    con = matinee.connect()
    con.execute("UPDATE titles SET custom_poster_file='155-custom-0123456789.jpg' WHERE id=?", (title_id,))
    con.commit()
    con.close()
    card = cards()[title_id]
    assert card["poster_url"].startswith("/images/155-custom-") and card["poster_small_url"] is None


def test_deleting_a_title_removes_the_small_poster(env, monkeypatch):
    monkeypatch.setattr(matinee, "LAN_EDIT", True)
    title_id = add(DARK_KNIGHT)
    r = matinee.app.test_client().delete(f"/admin/api/titles/{title_id}",
                                         headers={"X-Requested-With": "fetch"})
    assert r.status_code == 200, r.get_data(as_text=True)
    assert not list(matinee.IMAGE_DIR.glob("155-*"))


# ----------------------------------------------------------------------------------------------- a refresh
def test_refresh_with_new_art_replaces_all_three(env):
    title_id = add(DARK_KNIGHT)
    env.art = "new"
    refresh(title_id)
    assert [art(t)[1] for t in ("p185", "p342", "p780")] == ["new-155.jpg"] * 3


@pytest.mark.parametrize("size, tag", [("w185", "p185"), ("w342", "p342"), ("w780", "p780")])
def test_a_size_that_fails_with_new_art_leaves_no_old_art_behind(env, size, tag):
    title_id = add(DARK_KNIGHT)
    env.art, env.fail = "new", {f"/{size}/"}
    refresh(title_id)
    assert art(tag) is None
    assert {art(t)[1] for t in ("p185", "p342", "p780") if t != tag} == {"new-155.jpg"}


@pytest.mark.parametrize("fail", [{"/w342/", "/w780/"}, {"/w185/", "/w342/", "/w780/"}])
def test_new_art_that_cannot_be_downloaded_keeps_the_old_art_and_path(env, fail):
    title_id = add(DARK_KNIGHT)
    env.art, env.fail = "new", fail
    refresh(title_id)
    assert art("p342")[1] == "old-155.jpg" and art("p780")[1] == "old-155.jpg"
    assert art("p185") is None or art("p185")[1] == "old-155.jpg"
    row = one("SELECT poster_path, poster_file FROM titles WHERE id=?", title_id)
    assert row == {"poster_path": "/old-155.jpg", "poster_file": "155-p342.jpg"}


def test_a_failed_download_of_the_same_art_keeps_the_file(env):
    title_id = add(DARK_KNIGHT)
    env.fail = {"/w185/", "/w342/"}
    refresh(title_id)
    assert art("p185")[1] == art("p342")[1] == "old-155.jpg"
    assert cards()[title_id]["poster_small_url"]
