"""The movie wish list: wants (one per title) and the link to the family Wish Lists app. Route-free, like the other
split modules: the /admin/api routes are in app.py. Ported from Cookbook-Collection's wishlist.py, whose version
registers its own routes; here the routes stay in app.py and this module never imports it.

A want is independent of copies: a title can be wanted on 4K UHD while owned on Digital HD. It is editor-only data.
Adding a copy that satisfies it ends it (want_satisfied_by). What was pushed to the Wish Lists app is kept in
wish_items even after that. The Wish Lists app's own purchase status is never read, so there are no spoilers.
"""
import json, math, re, urllib.error, urllib.parse, urllib.request
from decimal import Decimal

from flask import abort

from settings import WISHLIST_URL, WISHLIST_MOVIE_URL
from common import clean, fold, make_err
from db import FORMATS, NOTE_MAX
from prices import get_offer


ALL_FORMATS = [f for kind in FORMATS.values() for f in kind]
TARGET_MAX_CENTS = 99999            # $999.99; mirrors the CHECK on wants.target_cents
KEEP_TARGET = object()              # what want_target_arg stands for when the body has no target_price key


# ----------------------------------------------------------------------------- validation
def want_format_arg(v):
    """None for no format ("any copy"), else the canonical name from FORMATS; anything else is a 400."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    folded = fold(v) if isinstance(v, str) else None
    fmt = next((f for f in ALL_FORMATS if fold(f) == folded), None) if folded else None
    if fmt is None:
        abort(make_err(400, f"Format must be one of {', '.join(ALL_FORMATS)}."))
    return fmt


def want_note_arg(v):
    """The trimmed note (None when blank); a non-string or one over NOTE_MAX characters is a 400."""
    if v is None:
        return None
    if not isinstance(v, str):
        abort(make_err(400, f"A note can be up to {NOTE_MAX} characters."))
    note = clean(v)
    if note and len(note) > NOTE_MAX:
        abort(make_err(400, f"A note can be up to {NOTE_MAX} characters."))
    return note


def want_target_arg(v, fmt):
    """The target price in whole cents, or None to clear it. `v` is a number or numeric string in dollars (an
    optional leading $ is fine): more than 0, at most 999.99, at most two decimals. Only a physical `fmt` can carry
    one (spec decision 14), though null and blank are always allowed. Anything else is a 400 with a sentence."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None
    shape = "Target price must be an amount in dollars like 15 or 12.50, with at most two decimals."
    if isinstance(v, bool) or not isinstance(v, (int, float, str)) or (isinstance(v, float) and not math.isfinite(v)):
        abort(make_err(400, shape))
    if isinstance(v, str):
        text = v.strip()
        text = text[1:] if text.startswith("$") else text
        if not re.fullmatch(r"\d+(\.\d{1,2})?|\.\d{1,2}", text):
            abort(make_err(400, shape))
        v = text
    dollars = Decimal(str(v))
    if not 0 < dollars <= Decimal(TARGET_MAX_CENTS) / 100:      # before quantize, which fails on a huge number
        abort(make_err(400, "Target price must be more than $0 and at most $999.99."))
    if dollars != dollars.quantize(Decimal("0.01")):
        abort(make_err(400, shape))
    cents = int(dollars * 100)
    if fmt not in FORMATS["physical"]:
        abort(make_err(400, "Target price needs a physical format: 4K UHD, Blu-ray, 3D Blu-ray, DVD or VHS. "
                            "Pick one, or leave the price blank."))
    return cents


def target_dollars(cents):
    """The API's number for a stored target: dollars (15.0, 12.5), or None when the want is not watched."""
    return None if cents is None else round(cents / 100, 2)


def want_satisfied_by(wanted_format, copy_format):
    """A copy ends a want when it is the format wanted, or when the want names no format."""
    return wanted_format is None or wanted_format == copy_format


# ----------------------------------------------------------------------------- reading wants
def get_want(con, title_id):
    r = con.execute("SELECT wanted_format, note, created_at, target_cents FROM wants WHERE title_id=?",
                    (title_id,)).fetchone()
    return {"wanted_format": r["wanted_format"], "note": r["note"], "created_at": r["created_at"],
            "target_price": target_dollars(r["target_cents"]),
            "offer": get_offer(con, title_id, r["target_cents"])} if r else None


def wishes_for_title(con, title_id):
    """What was pushed to the Wish Lists app for this title, oldest first (history: kept after a want is cleared)."""
    return [dict(r) for r in con.execute(
        "SELECT person_name, wanted_format, created_at FROM wish_items WHERE title_id=? ORDER BY id", (title_id,))]


def list_wants(con, image_url, poster_file_of):
    """Every want, newest first, for the Wanted view and the MCP get_wishlist tool."""
    out = []
    for r in con.execute("""SELECT w.title_id, w.wanted_format, w.note, w.created_at, w.target_cents, t.tmdb_id, t.title, t.year,
                                   t.poster_file, t.custom_poster_file, t.fetched_at
                            FROM wants w JOIN titles t ON t.id = w.title_id
                            ORDER BY w.created_at DESC, w.title_id DESC"""):
        owned = [x[0] for x in con.execute("SELECT DISTINCT format FROM copies WHERE title_id=?", (r["title_id"],))]
        pushed = []
        for x in con.execute("SELECT person_name FROM wish_items WHERE title_id=? ORDER BY id", (r["title_id"],)):
            if x[0] and x[0] not in pushed:
                pushed.append(x[0])
        out.append({"title_id": r["title_id"], "tmdb_id": r["tmdb_id"], "title": r["title"], "year": r["year"],
                    "poster_url": image_url(poster_file_of(r), r["fetched_at"]),
                    "wanted_format": r["wanted_format"], "note": r["note"], "owned_formats": owned,
                    "pushed_to": pushed, "created_at": r["created_at"],
                    "target_price": target_dollars(r["target_cents"]),
                    "offer": get_offer(con, r["title_id"], r["target_cents"])})
    return out


# ----------------------------------------------------------------------------- the Wish Lists app
def want_query(title, year, wanted_format):
    """The shopping search: 'Spirited Away 2001 4K UHD' (each part only when there is one)."""
    return " ".join(str(p) for p in (title, year, wanted_format) if p)


def wish_item(title, want, extra_note=None, priority=None, price=None):
    """The item to add to a person's list. `title` is a titles row, `want` the dict from get_want."""
    name = f"{title['title']} ({title['year']})" if title["year"] else title["title"]
    q = want_query(title["title"], title["year"], want["wanted_format"])
    notes = ["Movie", want["wanted_format"] or "Any format", f"TMDB {title['tmdb_id']}"]
    for n in (want["note"], extra_note):
        if n:
            notes.append(str(n)[:300])
    item = {"name": name[:200], "kind": "online",
            "url": WISHLIST_MOVIE_URL.replace("{q}", urllib.parse.quote_plus(q)),
            "notes": " · ".join(notes), "priority": priority if priority in (1, 2, 3) else 2}
    if price not in (None, ""):
        item["price"] = price
    return item


def wishlist_call(method, path, body=None, timeout=5):
    """Talk to the Wish Lists app over localhost (it treats loopback requests as LAN editors). RuntimeError carries
    a sentence for the editor: the app's own message when it answered with one, else where it could not be reached."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(WISHLIST_URL + path, data=data, method=method, headers={
        "X-Wishlist": "1", "Content-Type": "application/json", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            msg = json.load(e).get("error")
        except Exception:  # noqa: BLE001 — any unreadable body just means no message
            msg = None
        raise RuntimeError(msg or f"wish list answered {e.code}") from None
    except (OSError, ValueError) as e:
        raise RuntimeError(f"wish list isn't reachable at {WISHLIST_URL} ({e})") from None


def wishlist_available():
    """True only when the Wish Lists app answers on WISHLIST_URL. The URL is set by default even when the app isn't
    installed, so checking the URL alone would show a button that always fails. A refused loopback connection
    returns at once, so asking on every /admin/api/me is cheap."""
    if not WISHLIST_URL:
        return False
    try:
        wishlist_call("GET", "/api/people", timeout=1)
        return True
    except RuntimeError:
        return False
