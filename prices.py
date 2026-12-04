"""The eBay price check for the wish list (spec 2026-11-27-wishlist-price-watch-design §4, §6): an application token,
one Browse search per watched want, the filter that keeps real copies of the film, and the cheapest total with
shipping. Route-free like the other split modules; app.py's save path and ops/check_prices.py both call check_want().

check_want() also tells Home Assistant, once per deal (spec §5), through HA_PRICE_WEBHOOK_URL: a secret, so it is never
logged (a failure names the host and the kind of failure), never returned and never put in a payload.

Only public listing details are read and stored (item id, title, link, price, shipping, condition, where it ships
from). The seller is never read, stored, logged or returned. Errors carry the HTTP status and eBay's errorId, never
eBay's own text (it can echo a request header), the ZIP, the secret or the token.
"""
import base64, json, logging, re, time, urllib.error, urllib.parse, urllib.request
from decimal import Decimal, InvalidOperation

from settings import EBAY_CLIENT_ID, EBAY_CLIENT_SECRET, EBAY_SHIP_ZIP, HA_PRICE_WEBHOOK_URL, UA
from common import fold, now_iso


EBAY_TOKEN_URL = "https://api.ebay.com/identity/v1/oauth2/token"
EBAY_SEARCH_URL = "https://api.ebay.com/buy/browse/v1/item_summary/search"
EBAY_SCOPE = "https://api.ebay.com/oauth/api_scope"
EBAY_TIMEOUT = 10                     # seconds per request
EBAY_TOKEN_CACHE = {}                 # {"value", "expires"}: one application token, reused until a minute before it ends
EBAY_LISTING_URL = "https://www.ebay.com/itm/"
# Format keyword in the query, and the category searched: 617 is DVDs & Blu-ray Discs; VHS tapes sit beside it under
# 11232, Movies & TV (recorded 2026-12-03, VHS not recorded).
EBAY_QUERY_WORD = {"4K UHD": "4K", "Blu-ray": "Blu-ray", "3D Blu-ray": "3D Blu-ray", "DVD": "DVD", "VHS": "VHS"}
EBAY_CATEGORY = {"VHS": "11232"}
EBAY_DEFAULT_CATEGORY = "617"
EBAY_PARTS_CONDITION = "7000"         # For parts or not working
HA_PRICE_TIMEOUT = 5                  # seconds to wait for Home Assistant's answer to a price drop
log = logging.getLogger("matinee.prices")

# The listing title must name the wanted format: single words, or word pairs ("ultra hd", "blu ray").
FORMAT_WORDS = {
    "4K UHD": ({"4k", "uhd", "ultrahd"}, [("ultra", "hd")]),
    "Blu-ray": ({"bluray"}, [("blu", "ray"), ("blue", "ray")]),
    "DVD": ({"dvd"}, []),
    "VHS": ({"vhs"}, []),
}
ARTICLES = {"the", "a", "an"}
# A word that may stand right before the film's title without punctuation between ("NEW Mad Max: Fury Road").
LEAD_WORDS = {"new", "sealed", "brand", "used", "rare", "oop", "4k", "uhd", "bluray", "dvd", "vhs", "3d"}
# A word that may follow it ("Heat Feature 4K UHD", "The Dark Knight Blu-ray"); anything else ("Rises", "Trilogy")
# means the title is part of another one. A number or punctuation after it is always fine.
TRAIL_WORDS = {"uhd", "ultra", "ultrahd", "hd", "blu", "bluray", "blue", "dvd", "vhs", "bd", "new", "sealed", "used",
               "brand", "steelbook", "steel", "criterion", "collector", "collectors", "limited", "special", "edition",
               "directors", "director", "definitive", "feature", "digital", "disc", "discs", "w", "with", "slipcover",
               "region", "like", "mint", "oop", "rare", "factory", "complete", "widescreen", "theatrical", "extended",
               "unrated", "remastered", "anniversary", "hdr", "dolby", "imax", "kino", "arrow"}
# Non-disc listings (spec §4; extended from the recorded searches). Matched on whole folded words.
BLOCKLIST = ("digital code", "code only", "slipcover only", "slip cover only", "sleeve only", "case only",
             "packaging only", "artwork only", "empty case", "no disc", "no discs", "no movie", "no 4k", "poster")
NOT_JUNK = ("no digital code",)       # "4K + Blu-ray, no digital code" is a disc
ZIP_RE = re.compile(r"\d{5}")


class PriceError(Exception):
    """A check that could not be made. `reason`: not_configured, auth, rate_limited or unavailable. `message` is safe
    to log: a status and an eBay errorId at most."""

    def __init__(self, reason, message):
        super().__init__(message)
        self.reason, self.message = reason, message


def ebay_configured():
    return bool(EBAY_CLIENT_ID and EBAY_CLIENT_SECRET)


# ----------------------------------------------------------------------------- talking to eBay
def _error_id(body):
    try:
        errors = json.loads(body).get("errors") or []
        return int(errors[0]["errorId"])
    except Exception:  # noqa: BLE001 — no readable errorId is fine
        return None


def _ebay_json(req, what):
    """Send `req` and return its JSON body; any failure is a PriceError that names `what`, the status and the
    errorId only."""
    try:
        with urllib.request.urlopen(req, timeout=EBAY_TIMEOUT) as r:
            body = r.read(4 * 1024 * 1024)
    except urllib.error.HTTPError as e:
        try:
            eid = _error_id(e.read(64 * 1024))
        except Exception:  # noqa: BLE001
            eid = None
        finally:
            e.close()
        detail = f"HTTP {e.code}" + (f", errorId {eid}" if eid is not None else "")
        if e.code == 401 or (what == "token" and e.code in (400, 403)):
            raise PriceError("auth", f"eBay refused the {what} request ({detail})") from None
        if e.code == 429:
            raise PriceError("rate_limited", f"eBay's {what} quota is used up for now ({detail})") from None
        raise PriceError("unavailable", f"eBay had a problem with the {what} request ({detail})") from None
    except Exception as e:  # noqa: BLE001 — URLError, timeouts, resets: the class name only
        raise PriceError("unavailable", f"eBay didn't answer the {what} request ({type(e).__name__})") from None
    try:
        data = json.loads(body)
    except ValueError:
        raise PriceError("unavailable", f"eBay's {what} answer was not JSON") from None
    if not isinstance(data, dict):
        raise PriceError("unavailable", f"eBay's {what} answer was not a JSON object")
    return data


def ebay_token():
    """An application access token (client credentials), cached until a minute before it expires."""
    if not ebay_configured():
        raise PriceError("not_configured", "eBay is not set up: add EBAY_CLIENT_ID and EBAY_CLIENT_SECRET.")
    now = time.time()
    if EBAY_TOKEN_CACHE.get("value") and EBAY_TOKEN_CACHE.get("expires", 0) > now:
        return EBAY_TOKEN_CACHE["value"]
    EBAY_TOKEN_CACHE.clear()
    basic = base64.b64encode(f"{EBAY_CLIENT_ID}:{EBAY_CLIENT_SECRET}".encode()).decode()
    body = urllib.parse.urlencode({"grant_type": "client_credentials", "scope": EBAY_SCOPE}).encode()
    req = urllib.request.Request(EBAY_TOKEN_URL, data=body, method="POST", headers={
        "Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded",
        "Accept": "application/json", "User-Agent": UA})
    data = _ebay_json(req, "token")
    token = data.get("access_token")
    if not isinstance(token, str) or not token:
        raise PriceError("unavailable", "eBay's token answer had no access token")
    try:
        lifetime = max(int(data.get("expires_in") or 0) - 60, 0)
    except (TypeError, ValueError):
        lifetime = 0
    EBAY_TOKEN_CACHE.update(value=token, expires=now + lifetime)
    return token


def ebay_search(token, title, wanted_format):
    """The first 100 fixed-price US listings for "<title> <format word>", cheapest total first (with the ZIP, eBay's
    sort=price includes shipping). A 401 drops the cached token so the next check asks for a new one."""
    params = {"q": f"{title} {EBAY_QUERY_WORD[wanted_format]}",
              "category_ids": EBAY_CATEGORY.get(wanted_format, EBAY_DEFAULT_CATEGORY),
              "filter": "buyingOptions:{FIXED_PRICE},itemLocationCountry:US", "sort": "price", "limit": "100"}
    headers = {"Authorization": f"Bearer {token}", "X-EBAY-C-MARKETPLACE-ID": "EBAY_US",
               "Accept": "application/json", "User-Agent": UA}
    if ZIP_RE.fullmatch(EBAY_SHIP_ZIP or ""):
        headers["X-EBAY-C-ENDUSERCTX"] = "contextualLocation=" + urllib.parse.quote(
            f"country=US,zip={EBAY_SHIP_ZIP}", safe="")
    req = urllib.request.Request(EBAY_SEARCH_URL + "?" + urllib.parse.urlencode(params), headers=headers)
    try:
        data = _ebay_json(req, "search")
    except PriceError as e:
        if e.reason == "auth":
            EBAY_TOKEN_CACHE.clear()
        raise
    items = data.get("itemSummaries") or []
    return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []


# ----------------------------------------------------------------------------- the filter and the pick
def _tokens(text):
    """[(word, raw text before it)] of the folded text, and whatever trails the last word."""
    s = fold(text)
    out, last = [], 0
    for m in re.finditer(r"\w+", s):
        out.append((m.group(0), s[last:m.start()]))
        last = m.end()
    return out


def _punct(gap):
    return bool(re.search(r"[^\w\s]", gap))


def _names_film(toks, title, year):
    """True when `title` stands alone in the listing (see LEAD_WORDS, TRAIL_WORDS) and the listing names no year
    before the film's."""
    words = [w for w, _ in toks]
    film = [w for w, _ in _tokens(title)]
    core = film[1:] if len(film) > 1 and film[0] in ARTICLES else film
    n = len(core)
    if not n:
        return False
    hit = None
    for i in range(len(words) - n + 1):
        if words[i:i + n] != core:
            continue
        start = i - 1 if i > 0 and words[i - 1] in ARTICLES else i
        end = i + n
        before = start == 0 or _punct(toks[start][1]) or words[start - 1] in LEAD_WORDS
        after = end == len(words) or _punct(toks[end][1]) or words[end][0].isdigit() or words[end] in TRAIL_WORDS
        if before and after:
            hit = (start, end)
            break
    if hit is None:
        return False
    if year:
        for k, w in enumerate(words):
            if not hit[0] <= k < hit[1] and re.fullmatch(r"(19|20)\d\d", w) and int(w) < year - 1:
                return False
    return True


def _names_format(words, wanted_format):
    if wanted_format == "3D Blu-ray":
        return "3d" in words and _names_format(words, "Blu-ray")
    singles, pairs = FORMAT_WORDS[wanted_format]
    return bool(singles & set(words)) or any(words[k:k + len(p)] == list(p) for p in pairs for k in range(len(words)))


def _is_junk(words):
    text = " " + " ".join(words) + " "
    for ok in NOT_JUNK:
        text = text.replace(f" {ok} ", " ")
    return any(f" {b} " in text for b in BLOCKLIST)


def listing_matches(item, title, year, wanted_format):
    """Whether an eBay result is a copy of the film in the wanted format (spec §4 Filter). Price and shipping are
    listing_offer()'s part."""
    if item.get("itemGroupType") or not isinstance(item.get("title"), str):
        return False                  # a "you pick" lot: its price is some other variant's
    if str(item.get("conditionId")) == EBAY_PARTS_CONDITION or fold(item.get("condition")) == "for parts or not working":
        return False
    toks = _tokens(item["title"])
    words = [w for w, _ in toks]
    return _names_format(words, wanted_format) and not _is_junk(words) and _names_film(toks, title, year)


def _cents(money):
    """USD cents from {"value": "9.99", "currency": "USD"}; None for anything else."""
    if not isinstance(money, dict) or money.get("currency") != "USD":
        return None
    try:
        d = Decimal(str(money.get("value")))
    except (InvalidOperation, ValueError):
        return None
    if not d.is_finite() or d < 0 or d != d.quantize(Decimal("0.01")) or d > 1_000_000:
        return None
    return int(d * 100)


def listing_offer(item):
    """The fields stored for a listing, or None when its total cannot be worked out (no USD price, no known USD
    shipping cost: decision 18) or its link is not an eBay listing page."""
    price = _cents(item.get("price"))
    shipping = [_cents(o.get("shippingCost")) for o in item.get("shippingOptions") or [] if isinstance(o, dict)]
    shipping = [c for c in shipping if c is not None]
    url, item_id = item.get("itemWebUrl"), item.get("itemId")
    if price is None or not shipping or not isinstance(url, str) or not url.startswith(EBAY_LISTING_URL) \
            or not isinstance(item_id, str) or not item_id:
        return None
    postal = (item.get("itemLocation") or {}).get("postalCode")
    m = re.match(r"\d{3}", postal) if isinstance(postal, str) else None
    condition = item.get("condition")
    return {"item_id": item_id[:100], "listing_title": str(item.get("title"))[:200], "url": url[:500],
            "item_cents": price, "shipping_cents": min(shipping), "total_cents": price + min(shipping),
            "condition": condition[:60] if isinstance(condition, str) and condition else None,
            "ships_from": f"ZIP {m.group(0)}**" if m else None}


def best_offer(items, title, year, wanted_format):
    """The matching listing with the lowest total; ties go to the first returned. None when nothing matches."""
    best = None
    for item in items:
        if not listing_matches(item, title, year, wanted_format):
            continue
        offer = listing_offer(item)
        if offer and (best is None or offer["total_cents"] < best["total_cents"]):
            best = offer
    return best


# ----------------------------------------------------------------------------- stored listings
OFFER_FIELDS = ("item_id", "listing_title", "url", "item_cents", "shipping_cents", "total_cents", "condition",
                "ships_from")
PHYSICAL_FORMATS = tuple(EBAY_QUERY_WORD)


def _dollars(cents):
    return None if cents is None else round(cents / 100, 2)


def offer_out(row, target_cents):
    """The API's `offer` for a stored row: null when never checked; else the listing (or nulls when nothing was
    found), when it was checked, and whether the total is at or under the target."""
    if row is None or target_cents is None:
        return None
    found = row["item_id"] is not None
    return {"found": found, "listing_title": row["listing_title"], "url": row["url"],
            "item_price": _dollars(row["item_cents"]), "shipping_price": _dollars(row["shipping_cents"]),
            "total_price": _dollars(row["total_cents"]), "condition": row["condition"],
            "ships_from": row["ships_from"], "checked_at": row["checked_at"],
            "meets_target": found and row["total_cents"] <= target_cents}


def get_offer(con, title_id, target_cents):
    row = con.execute("SELECT * FROM want_offers WHERE title_id=?", (title_id,)).fetchone()
    return offer_out(row, target_cents)


def discard_offer(con, title_id):
    """Forget the stored listing (the target was cleared or the format changed, decision 23). The caller commits."""
    con.execute("DELETE FROM want_offers WHERE title_id=?", (title_id,))


def prices_status(con):
    """The Wanted page's "Prices from eBay, checked …" line: whether eBay is set up and the newest check."""
    newest = con.execute("SELECT max(checked_at) FROM want_offers").fetchone()[0]
    return {"configured": ebay_configured(), "checked_at": newest}


def watched_title_ids(con):
    """Every want that is watched: a physical format and a target price, oldest check first."""
    qs = ",".join("?" * len(PHYSICAL_FORMATS))
    return [r[0] for r in con.execute(
        f"SELECT w.title_id FROM wants w LEFT JOIN want_offers o ON o.title_id = w.title_id "
        f"WHERE w.target_cents IS NOT NULL AND w.wanted_format IN ({qs}) "
        f"ORDER BY COALESCE(o.checked_at, '') ASC, w.title_id ASC", PHYSICAL_FORMATS)]


# ----------------------------------------------------------------------------- the notification
def _host(url):
    try:
        return urllib.parse.urlsplit(url).hostname or "?"
    except ValueError:
        return "?"


def post_price_drop(payload, log):
    """POST `payload` as JSON to HA_PRICE_WEBHOOK_URL and wait up to HA_PRICE_TIMEOUT seconds. True on a 2xx answer;
    False, after exactly one `log.warning` that names the host and the kind of failure (a status or an exception
    class, never the URL or str(exc), both of which can echo the webhook id), on any other outcome. False and silent
    when the setting is empty. Never raises."""
    url = HA_PRICE_WEBHOOK_URL
    if not url:
        return False
    host = _host(url)
    try:
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": UA})
        with urllib.request.urlopen(req, timeout=HA_PRICE_TIMEOUT) as resp:
            status = getattr(resp, "status", 200)
    except urllib.error.HTTPError as e:
        status = e.code
        try:
            e.close()
        except Exception:  # noqa: BLE001 - closing is best effort
            pass
    except Exception as e:  # noqa: BLE001 - unreachable, timeout, a bad URL: all one answer
        log.warning("Price watch: Home Assistant (host %s) failed: %s", host, type(e).__name__)
        return False
    if not 200 <= status < 300:
        log.warning("Price watch: Home Assistant (host %s) answered HTTP %s", host, status)
        return False
    return True


def _notify_price_drop(con, title_id, want, best, log):
    """Tell Home Assistant about `best` (the stored listing) once per deal (spec §5): when its total is at or under
    the target and this listing has not been sent at this total or lower. Recorded in want_notified only after a 2xx
    answer, so a failed POST is tried again by the next check (decision 21). Empty webhook: nothing sent, nothing
    recorded. Never raises: whatever goes wrong is one warning with a status or an exception class. Commits."""
    if not HA_PRICE_WEBHOOK_URL or best["item_id"] is None or best["total_cents"] > want["target_cents"]:
        return
    try:
        sent = con.execute("SELECT total_cents FROM want_notified WHERE title_id=? AND item_id=?",
                           (title_id, best["item_id"])).fetchone()
        if sent is not None and sent[0] <= best["total_cents"]:
            return
        payload = {"event": "matinee_price_drop", "title": want["title"], "year": want["year"], "title_id": title_id,
                   "wanted_format": want["wanted_format"], "target_price": _dollars(want["target_cents"]),
                   "total_price": _dollars(best["total_cents"]), "item_price": _dollars(best["item_cents"]),
                   "shipping_price": _dollars(best["shipping_cents"]), "condition": best["condition"],
                   "ships_from": best["ships_from"], "listing_title": best["listing_title"], "url": best["url"]}
        if not post_price_drop(payload, log):
            return
        # INSERT ... SELECT ... WHERE EXISTS: a want removed while Home Assistant was asked leaves nothing behind
        con.execute("INSERT INTO want_notified (title_id, item_id, total_cents, notified_at) "
                    "SELECT ?, ?, ?, ? WHERE EXISTS (SELECT 1 FROM wants WHERE title_id=?) "
                    "ON CONFLICT(title_id, item_id) DO UPDATE SET "
                    "total_cents=min(want_notified.total_cents, excluded.total_cents), notified_at=excluded.notified_at",
                    (title_id, best["item_id"], best["total_cents"], now_iso(), title_id))
        con.commit()
    except Exception as e:  # noqa: BLE001 - the listing is stored; a notification problem must not undo or fail the check
        con.rollback()
        log.warning("Price watch: the notification for title %s was not sent: %s", title_id, type(e).__name__)


def check_want(con, title_id, token=None):
    """Check one watched want on eBay and store the cheapest match (or that there was none). The single entry point
    for the check on save and the nightly run. Returns the API `offer`, or None when the want is not watched (any
    stored listing is then dropped). A PriceError leaves the stored row as it was. A listing at or under the target
    is announced to Home Assistant once per deal, waiting for the answer (_notify_price_drop). Commits."""
    w = con.execute("SELECT w.wanted_format, w.target_cents, t.title, t.year FROM wants w "
                    "JOIN titles t ON t.id = w.title_id WHERE w.title_id=?", (title_id,)).fetchone()
    if w is None or w["target_cents"] is None or w["wanted_format"] not in PHYSICAL_FORMATS:
        discard_offer(con, title_id)
        con.commit()
        return None
    items = ebay_search(token or ebay_token(), w["title"], w["wanted_format"])
    best = best_offer(items, w["title"], w["year"], w["wanted_format"]) or dict.fromkeys(OFFER_FIELDS)
    cols = ", ".join(OFFER_FIELDS)
    # INSERT ... SELECT ... WHERE EXISTS: a want removed while eBay was asked leaves nothing behind
    con.execute(f"INSERT INTO want_offers (title_id, {cols}, checked_at) "
                f"SELECT ?, {', '.join('?' * len(OFFER_FIELDS))}, ? WHERE EXISTS (SELECT 1 FROM wants WHERE title_id=?) "
                f"ON CONFLICT(title_id) DO UPDATE SET {', '.join(f'{c}=excluded.{c}' for c in OFFER_FIELDS)}, "
                f"checked_at=excluded.checked_at",
                (title_id, *(best[c] for c in OFFER_FIELDS), now_iso(), title_id))
    con.commit()
    _notify_price_drop(con, title_id, w, best, log)
    return get_offer(con, title_id, w["target_cents"])
