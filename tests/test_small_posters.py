"""The w185 poster the collection list loads: cached beside w342 and w780, offered in /api/titles only when its file is
there, replaced together with the others, and filled in for existing titles by ops/refresh_titles.py.
No image is downloaded from the network."""
import json
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

import pytest

os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="matinee-test-"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app as matinee  # noqa: E402
import ops.refresh_titles as cli  # noqa: E402
from conftest import FIXTURES_TMDB, seed_title  # noqa: E402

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
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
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


def run(monkeypatch, *extra):
    monkeypatch.setattr("sys.argv", ["refresh_titles.py", "--db-path", str(matinee.DB_PATH), "--delay", "0", *extra])
    return cli.main()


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


# ----------------------------------------------------------------------------------------------- the nightly fill
@pytest.fixture
def library(env):
    """Two titles cached before there was a small poster."""
    ids = [add(DARK_KNIGHT), add(INSIDE_OUT)]
    small(DARK_KNIGHT).unlink()
    small(INSIDE_OUT).unlink()
    env.got.clear()
    return ids


def rows():
    con = sqlite3.connect(matinee.DB_PATH)
    try:
        return con.execute("SELECT * FROM titles ORDER BY id").fetchall()
    finally:
        con.close()


def test_the_nightly_job_fills_in_small_posters_and_changes_no_data(env, library, monkeypatch, capsys):
    before = rows()
    assert run(monkeypatch) == 0
    assert small(DARK_KNIGHT).exists() and small(INSIDE_OUT).exists()
    assert sorted(env.got) == [f"{matinee.TMDB_IMG}/w185/old-150540.jpg", f"{matinee.TMDB_IMG}/w185/old-155.jpg"]
    assert rows() == before
    assert "2 saved, 0 failed, 0 still to do" in capsys.readouterr().out
    env.got.clear()
    assert run(monkeypatch) == 0 and env.got == []      # nothing left to do


def test_the_fill_is_limited_per_run_and_resumes(env, library, monkeypatch, capsys):
    run(monkeypatch, "--posters", "1")
    assert len(env.got) == 1 and "1 saved, 0 failed, 1 still to do" in capsys.readouterr().out
    run(monkeypatch, "--posters", "1")
    assert small(DARK_KNIGHT).exists() and small(INSIDE_OUT).exists()


def test_the_fill_pauses_between_downloads(env, library, monkeypatch):
    slept = []
    monkeypatch.setattr(cli.time, "sleep", slept.append)
    monkeypatch.setattr("sys.argv", ["refresh_titles.py", "--db-path", str(matinee.DB_PATH), "--delay", "2.5"])
    cli.main()
    assert slept == [2.5]


def test_one_missing_poster_does_not_stop_the_rest(env, library, monkeypatch, capsys):
    env.fail = {"old-155.jpg"}
    assert run(monkeypatch) == 0
    assert small(INSIDE_OUT).exists() and not small(DARK_KNIGHT).exists()
    assert len([u for u in env.got if "old-155" in u]) == 1      # once a night, not retried
    assert "1 saved, 1 failed, 1 still to do" in capsys.readouterr().out


def test_an_outage_ends_the_fill_early(env, monkeypatch, capsys):
    """Each download may wait 15 seconds, and the price check runs after this: five failures in a row are enough."""
    con = matinee.connect()
    for n in range(12):
        con.execute("INSERT INTO titles (tmdb_id, title, sort_title, search_text, poster_path, poster_file, fetched_at) "
                    "VALUES (?, ?, ?, ?, '/x.jpg', ?, '2099-01-01T00:00:00Z')",
                    (900 + n, f"Film {n}", f"Film {n}", f"film {n}", f"{900 + n}-p342.jpg"))
    con.commit()
    asked = []
    monkeypatch.setattr(matinee, "save_image", lambda url, name, wanted=None: asked.append(name) and False)
    assert run(monkeypatch) == 0
    assert len(asked) == 5
    assert "0 saved, 5 failed, 12 still to do; stopped early (5 failures in a row)" in capsys.readouterr().out


def test_without_a_token_the_fill_does_nothing(env, library, monkeypatch):
    monkeypatch.setattr(matinee, "TMDB_READ_TOKEN", "")
    assert run(monkeypatch) == 0 and env.got == []


def test_art_that_changed_during_the_download_is_discarded(env, library, monkeypatch):
    def changed_meanwhile(url, timeout=15):
        con = sqlite3.connect(matinee.DB_PATH)
        con.execute("UPDATE titles SET poster_path='/newer.jpg'")
        con.commit()
        con.close()
        return b"old art"
    monkeypatch.setattr(matinee, "http_bytes", changed_meanwhile)
    assert run(monkeypatch) == 0
    assert not list(matinee.IMAGE_DIR.glob("*-p185*"))


def test_titles_without_the_342_poster_are_not_filled(env, monkeypatch):
    seed_title(matinee.connect(), DARK_KNIGHT)          # no cached files at all
    env.got.clear()
    assert run(monkeypatch) == 0 and env.got == []
