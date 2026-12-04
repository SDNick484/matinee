# Wish list price watch, PR 2 of 3: eBay check

**Spec:** `docs/superpowers/specs/2026-11-27-wishlist-price-watch-design.md` (§3.2, §3.3, §4, §6, §7, §9 item 2).
**Goal:** every want with a physical format and a target price is checked on eBay once a day, and when its target is
saved, and the cheapest matching listing (total with shipping) is shown on the Wanted list and the title page.
**Not here (PR 3):** the Home Assistant notification, `HA_PRICE_WEBHOOK_URL`, `want_notified`.
**Data:** editor-only. `offer` and `prices` live under `/admin/api/` only; no seller data is stored, logged or returned.

## Decisions for this PR

- Fixtures first: one token request and searches for three 4K titles with the production key, scrubbed, and §4
  corrected from them. Tests never touch the network.
- Schema v16: `want_offers`, one row per want, `REFERENCES wants(title_id) ON DELETE CASCADE`, so a want that
  ends takes its listing with it. A check that finds nothing keeps the row with empty listing fields. No seller
  column (the eBay exemption for account-deletion notifications depends on it).
- `prices.py` holds the single entry point `check_want(con, title_id, token=None)`: the save path and
  `ops/check_prices.py` both call it, and PR 3 adds the notification there.
- A failed check (token, 429, 500, network) leaves the stored row as it was and never fails a save. Log lines name
  the HTTP status and eBay's `errorId` only, never eBay's message text, the ZIP or a credential.
- The check on save runs when the target is new or changed, or the physical format changed while a target is set
  (decision 23: the old listing is deleted first). Clearing the target or moving to Any/digital deletes the row.

## Tasks (TDD: a failing test first, each step)

1. **Plan** (this file), then **fixtures** in `tests/fixtures/ebay/` with a README, then the §4 corrections.
2. **Schema.** `db.py` (`SCHEMA_VERSION` "16", `want_offers` in `migrate()`). Tests in `tests/test_prices.py`:
   fresh database, migration from v1 and from v15, cascade with the want.
3. **Settings.** `settings.py`, `.env.example`, `installer/setup-head.sh` (`add_setting` and the `export` line, not
   matinee-mcp), `tests/test_installer_static.py`.
4. **`prices.py`.** Token, search, match, pick, store; `_SPLIT_MODULES`, `installer/build.sh`. Tests from the
   fixtures: matches and the pick, the junk the filter rejects, no shipping cost, no results, 429, 500, token
   success and failure, secrets and ZIP absent from the request log and errors.
5. **API.** `app.py` (`set_want` check on save, `offer` in the title payload's `want` and `/admin/api/wants`, the
   top-level `prices`). Tests: save succeeds when the check fails, format-change rule, public payload has no
   `offer`, responses never carry the ZIP or the secret.
6. **Nightly.** `ops/check_prices.py`, `ops/matinee-refresh`. Tests: one token per run, a failing title does not
   stop the run, token failure is one line, counts-only log.
7. **MCP.** `mcp_server.py` (`offer` in `get_wishlist`), `tests/test_mcp_server.py`, `docs/mcp-setup.md`.
8. **UI.** `static/js/wishlist.js` (found, at target, nothing found, not checked yet; the "Prices from eBay,
   checked …" line), `static/style.css`, `tests/test_wishlist_ui.py` at 412 px: "View on eBay" opens a new tab
   and does not follow the row link, no sideways scroll, 44 px tap targets.
9. **Docs.** `docs/price-watch.md` (developer account, settings, OpenRC commands, what is stored). Then the gate.
