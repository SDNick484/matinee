#!/usr/bin/env python3
"""Background TMDB refresh CLI for Matinee.
Re-fetches cached TMDB metadata (details, certification, collection, posters) for titles whose
`fetched_at` is older than --stale-days (default 180), oldest first, at most --limit per run, with a
pause between calls. It reuses the app's own refresh code (app.refresh_from_tmdb), so uploaded covers
and certification overrides survive exactly as they do for the Refresh button.

It then fills in the small (w185) list poster for titles cached before there was one: at most --posters per run,
--delay seconds apart, and no data is changed. A failed download is tried again on a later night.

A TMDB 404 skips that title and leaves its row untouched. A 429 (or TMDB being unreachable) ends the run
early, also leaving rows untouched. Both exit 0, so the nightly job never reports a failure for them.

Usage:
  python3 ops/refresh_titles.py [--limit 25] [--stale-days 180] [--posters 100] [--delay 1.0] [--db-path PATH]
"""
import argparse, datetime as dt, random, sqlite3, sys, time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
import app as matinee


def stamp():
    return dt.datetime.now().isoformat(timespec="seconds")


MAX_FAILED_IN_A_ROW = 5   # an outage: each try may wait 15 seconds, and other nightly jobs run after this one


def fill_small_posters(con, limit, delay):
    """Download the w185 poster for up to `limit` titles whose list poster is the w342 file and that have none yet.
    Which are left is read from the files, so a stopped run just resumes. Picked at random, so posters that always
    fail cannot use up every night's limit. Several failures in a row end the run."""
    size, tag = next((size, tag) for _col, size, tag in matinee.IMAGES if tag == "p185")
    todo = [r for r in con.execute("SELECT id, tmdb_id, title, poster_path FROM titles "
                                   "WHERE poster_path IS NOT NULL AND poster_file = tmdb_id || '-p342.jpg'")
            if not (matinee.IMAGE_DIR / matinee.image_name(r["tmdb_id"], tag)).exists()]
    picked = random.sample(todo, min(max(limit, 0), len(todo)))
    if not picked:
        return
    saved = failed = in_a_row = 0
    for i, r in enumerate(picked):
        ok = False
        def same_art(r=r):
            now = con.execute("SELECT poster_path FROM titles WHERE id=?", (r["id"],)).fetchone()
            return now is not None and now["poster_path"] == r["poster_path"]
        try:
            ok = matinee.save_image(f"{matinee.TMDB_IMG}/{size}{r['poster_path']}",
                                    matinee.image_name(r["tmdb_id"], tag), wanted=same_art)
        except Exception as e:  # noqa: BLE001 - one bad title must not end the run
            print(f"  [ERROR] small poster for {r['title']} (tmdb {r['tmdb_id']}): {e}", file=sys.stderr)
        if ok:
            saved, in_a_row = saved + 1, 0
        else:
            failed, in_a_row = failed + 1, in_a_row + 1
            if in_a_row == MAX_FAILED_IN_A_ROW:
                break
        if delay > 0 and i < len(picked) - 1:
            time.sleep(delay)
    tail = f"; stopped early ({in_a_row} failures in a row)" if in_a_row == MAX_FAILED_IN_A_ROW else ""
    print(f"[{stamp()}] Small posters: {saved} saved, {failed} failed, {len(todo) - saved} still to do{tail}.")


def main():
    parser = argparse.ArgumentParser(description="Refresh stale cached TMDB metadata.")
    parser.add_argument("--limit", type=int, default=25, help="Maximum number of titles to refresh (default: 25)")
    parser.add_argument("--stale-days", type=int, default=180, help="Refresh titles fetched more than N days ago (default: 180)")
    parser.add_argument("--posters", type=int, default=100, help="Maximum small list posters to fill in (default: 100)")
    parser.add_argument("--delay", type=float, default=1.0, help="Seconds to sleep between TMDB calls (default: 1.0)")
    parser.add_argument("--db-path", type=str, default=None, help="Path to matinee.db (default: from config)")
    args = parser.parse_args()

    if not matinee.TMDB_READ_TOKEN:
        print(f"[{stamp()}] TMDB is not configured; skipping title refresh.")
        return 0

    db_path = Path(args.db_path) if args.db_path else matinee.DB_PATH
    if not db_path.exists():
        print(f"[{stamp()}] Database not found at {db_path}; exiting.", file=sys.stderr)
        return 1

    con = sqlite3.connect(db_path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=5000")

    refresh_stale(con, args)
    fill_small_posters(con, args.posters, args.delay)
    con.close()
    return 0


def refresh_stale(con, args):
    # fetched_at is written by app.now_iso() as %Y-%m-%dT%H:%M:%SZ, so a string compare is a time compare
    threshold = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=args.stale_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = con.execute("SELECT id, tmdb_id, title, year FROM titles WHERE fetched_at < ? ORDER BY fetched_at ASC, id ASC LIMIT ?",
                       (threshold, max(args.limit, 0))).fetchall()
    if not rows:
        print(f"[{stamp()}] No titles need a TMDB refresh.")
        return

    print(f"[{stamp()}] Refreshing up to {len(rows)} titles last fetched before {threshold}...")
    refreshed = missing = errors = 0
    stopped = None
    for i, r in enumerate(rows):
        label = f"{r['title']} ({r['year'] or '?'}, tmdb {r['tmdb_id']})"
        try:
            matinee.refresh_from_tmdb(con, r["id"], r["tmdb_id"])
            con.commit()
            refreshed += 1
            print(f"  [OK] {label}")
        except matinee.TmdbError as e:
            con.rollback()
            if e.reason == "not_found":
                missing += 1
                print(f"  [SKIP] {label}: TMDB no longer has this movie; saved details kept")
            else:  # rate_limited / unavailable: later calls would fail the same way
                errors += 1
                stopped = e.reason
                print(f"  [STOP] {label}: {e.message}", file=sys.stderr)
                break
        except Exception as e:  # noqa: BLE001 - one bad title must not end the run
            con.rollback()
            errors += 1
            print(f"  [ERROR] {label}: {e}", file=sys.stderr)
        if args.delay > 0 and i < len(rows) - 1:
            time.sleep(args.delay)

    tail = f"; stopped early ({stopped})" if stopped else ""
    print(f"[{stamp()}] TMDB refresh complete: {refreshed} updated, {missing} not on TMDB, {errors} errors{tail}.")


if __name__ == "__main__":
    sys.exit(main())
