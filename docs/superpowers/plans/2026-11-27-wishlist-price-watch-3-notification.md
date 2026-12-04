# Wish list price watch, PR 3 of 3: notification

**Spec:** `docs/superpowers/specs/2026-11-27-wishlist-price-watch-design.md` (§3.4, §5, §6, §7, §9 item 3).
**Goal:** when the cheapest listing for a watched want is at or under its target, Home Assistant is told once per
deal, through a webhook of its own.
**Data:** editor-only. `want_notified` is never returned by any route, and no seller data is stored, sent or logged.

## Decisions for this PR

- Schema v17: `want_notified (title_id REFERENCES wants ON DELETE CASCADE, item_id, total_cents, notified_at)`,
  primary key `(title_id, item_id)`: one row per listing notified for a want, holding the lowest total sent.
- The rule lives in `prices.check_want`, the entry point the save and the nightly job both call, so it needs no
  second code path. After the listing is stored, a found listing whose total is at or under the target notifies
  unless `want_notified` already holds that item id at this total or lower (§5, decisions 20 and 21).
- The POST is made in `check_want` itself, synchronously with a short timeout (`prices.post_price_drop`), from the
  nightly script and from the save alike: the row is written only after Home Assistant answers 2xx, so a failed
  POST is retried by the next check, and a daemon thread (which the nightly script would outlive) is not needed.
- `HA_PRICE_WEBHOOK_URL` is a secret: empty means no event and no `want_notified` row; failures log the host and
  the kind of failure (a status or an exception class) only, never the URL or `str(exc)`.
- The event carries listing details only (title, year, format, target, prices, condition, ships-from, listing
  title, link): no seller, and no eBay item id.
- `check_want` keeps its signature (`check_want(con, title_id, token=None)`), so #103's callers and tests stand.

## Tasks (TDD: a failing test first, each step)

1. **Plan** (this file).
2. **Schema.** `db.py` (`SCHEMA_VERSION` "17", `want_notified` in `migrate()`). Tests in `tests/test_prices.py`:
   fresh database, migration from v1 and from v16, cascade with the want, the row survives a target or format
   change.
3. **Settings.** `settings.py`, `.env.example`, `installer/setup-head.sh` (`add_setting` and the Flask `export`
   line, not matinee-mcp), `tests/conftest.py` blanks it, `tests/test_installer_static.py`.
4. **The rule and the POST.** `prices.py`, re-exported in `app.py`. Tests in `tests/test_prices.py` and
   `tests/test_ha_events.py`: the first deal notifies; the same listing the next night does not; the same listing
   dropping further does; a new listing does; a listing back in the cheapest spot after losing it does not; a
   raised target notifies a listing never sent; a listing above target does not; nothing sent and nothing
   recorded with no webhook; a failed POST (exception, 500) is not recorded and the next check sends it; the
   webhook URL, the ZIP and the seller are absent from logs and the payload; the save path notifies too; the
   nightly script waits for the POST and its output stays counts only.
5. **Docs.** `docs/home-assistant.md` (the event and an example automation producing the §3.4 notification),
   `docs/price-watch.md` (the setting, once per deal). Then the gate.
