#!/usr/bin/env python3
"""Nightly eBay price check for the wish list (spec 2026-11-27-wishlist-price-watch-design §6).

Checks every want that has a physical format and a target price, the oldest check first, through app.check_want:
the same code as the check on save. One token per run and a short pause between searches. The log is counts only:
one line per run, plus one line per title eBay could not answer (its id, the HTTP status and eBay's errorId). A
refused key ends the run with one line; a used-up quota or a refused token ends it early. Exits 0 whenever the
database exists, so the nightly job never reports a failure because of eBay.

Usage:
  python3 ops/check_prices.py [--delay 1.0]
"""
import argparse, datetime as dt, sys, time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
import app as matinee


def stamp():
    return dt.datetime.now().isoformat(timespec="seconds")


def main():
    parser = argparse.ArgumentParser(description="Check eBay prices for wanted movies that have a target price.")
    parser.add_argument("--delay", type=float, default=1.0, help="Seconds to sleep between eBay searches (default: 1.0)")
    args = parser.parse_args()

    if not matinee.ebay_configured():
        print(f"[{stamp()}] eBay is not configured; skipping the price check.")
        return 0
    if not Path(matinee.DB_PATH).exists():
        print(f"[{stamp()}] Database not found at {matinee.DB_PATH}; exiting.", file=sys.stderr)
        return 1

    con = matinee.connect()
    con.execute("PRAGMA busy_timeout=5000")
    try:
        ids = matinee.watched_title_ids(con)
        if not ids:
            print(f"[{stamp()}] No wanted movie has a target price; nothing to check.")
            return 0
        try:
            token = matinee.ebay_token()
        except matinee.PriceError as e:
            print(f"[{stamp()}] eBay price check stopped: {e.message}.")
            return 0

        found = empty = errors = 0
        stopped = None
        for i, title_id in enumerate(ids):
            try:
                offer = matinee.check_want(con, title_id, token)
                if offer and offer["found"]:
                    found += 1
                else:
                    empty += 1
            except matinee.PriceError as e:
                con.rollback()
                errors += 1
                print(f"  [ERROR] title {title_id}: {e.message}", file=sys.stderr)
                if e.reason in ("auth", "rate_limited"):     # every later search would fail the same way
                    stopped = e.reason
                    break
            except Exception as e:  # noqa: BLE001 — one bad title must not end the run
                con.rollback()
                errors += 1
                print(f"  [ERROR] title {title_id}: {type(e).__name__}", file=sys.stderr)
            if args.delay > 0 and i < len(ids) - 1:
                time.sleep(args.delay)
    finally:
        con.close()

    tail = f"; stopped early ({stopped})" if stopped else ""
    print(f"[{stamp()}] eBay price check: {found + empty} checked, {found} with a listing, {empty} with none, "
          f"{errors} errors{tail}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
