#!/usr/bin/env python3
"""Matinee Model Context Protocol (MCP) Server.
Exposes read and write tools, resources, and prompts for the Matinee movie collection.

Can operate in:
1. REST Mode: Connects to a running Matinee instance via MATINEE_URL and MATINEE_API_KEY (or, for reads only,
   MATINEE_READ_KEY; with neither it reads the public /api, which has no watch notes).
2. Direct SQLite Mode: Accelerates read operations directly against MATINEE_DB_PATH.
"""
import builtins
import csv
import inspect
import io
import json
import logging
import os
import re
import sqlite3
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Tuple

try:
    from mcp.server.mcpserver import MCPServer as FastMCP
    _TIERED = True
except ImportError:
    _TIERED = False
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError:
        FastMCP = None

try:
    import mcp_remote  # the shared auth module: @tier and request_state_security (needs MCPServer and PyJWT)
except ImportError:
    mcp_remote = None
    _TIERED = False


def _fold(s: str) -> str:
    """Copy of app.fold: strip accents, lower-case, trim."""
    return "".join(c for c in unicodedata.normalize("NFKD", s or "") if not unicodedata.combining(c)).lower().strip()


def _words(s: str) -> List[str]:
    """Copy of app.words ('WALL·E' -> ['wall', 'e']); kept local so this module never imports app."""
    return re.sub(r"[^\w]+", " ", _fold(s)).split()


def _like_escape(s: str) -> str:
    """Copy of app.like_escape; use with ESCAPE '\\'."""
    return s.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _format_edition(fmt, edition) -> str:
    """'4K UHD' + 'Steelbook' -> '4K UHD Steelbook'; the format alone when the copy has no edition."""
    return f"{fmt} {edition}" if edition else f"{fmt}"


def _location_paths(con) -> Dict[int, str]:
    """Map location id -> 'Parent › Child' breadcrumb (cycle-safe)."""
    by_id = {r["id"]: dict(r) for r in con.execute("SELECT id, parent_id, name FROM locations").fetchall()}

    def build_path(loc_id, visited=None):
        if visited is None:
            visited = set()
        if loc_id in visited or loc_id not in by_id:
            return by_id.get(loc_id, {}).get("name", "")
        visited.add(loc_id)
        loc = by_id[loc_id]
        pid = loc["parent_id"]
        if pid and pid in by_id and pid not in visited:
            parent_path = build_path(pid, visited)
            return f"{parent_path} › {loc['name']}" if parent_path else loc["name"]
        return loc["name"]

    return {i: build_path(i) for i in by_id}


# (readOnlyHint, destructiveHint, idempotentHint, openWorldHint) per tool; the reasons are in
# docs/superpowers/specs/2026-11-11-mcp-tiered-writes-design.md §5.
TOOL_HINTS: Dict[str, Tuple[bool, bool, bool, bool]] = {
    "search_collection": (True, False, True, False),
    "get_movie": (True, False, True, False),
    "where_is": (True, False, True, False),
    "get_recommendations": (True, False, True, False),
    "get_collection_stats": (True, False, True, False),
    "list_people": (True, False, True, False),
    "get_lists": (True, False, True, False),
    "get_list": (True, False, True, False),
    "list_copies": (True, False, True, False),
    "search_tmdb": (True, False, True, True),   # reads TMDB
    "rate_movie": (False, True, True, False),   # overwrites or clears the previous rating
    "log_watch": (False, False, False, False),  # appends a watch row each call
    "add_movie": (False, False, False, True),   # inserts a copy each call, may fetch TMDB
    "get_wishlist": (True, False, True, False),  # editor-only data: the keyed path only
    "want_movie": (False, True, True, True),    # replaces the title's earlier want; may create the title from TMDB
    "set_list_membership": (False, True, True, False),  # on=false takes a title off a list; same call, same state
    "watch_calendar": (True, False, True, False),
    "play_on_tv": (False, False, False, True),  # a call starts the TV again; it reaches the TV through Home Assistant
}


def _annotation_kwargs(server_cls, name: str) -> Dict[str, Any]:
    """Tool annotations for `name`, only when this mcp release supports them on tool()."""
    if server_cls is None or name not in TOOL_HINTS:
        return {}
    try:
        from mcp.types import ToolAnnotations
        if "annotations" not in inspect.signature(server_cls.tool).parameters:
            return {}
    except (ImportError, TypeError, ValueError):
        return {}
    read_only, destructive, idempotent, open_world = TOOL_HINTS[name]
    return {"annotations": ToolAnnotations(readOnlyHint=read_only, destructiveHint=destructive,
                                           idempotentHint=idempotent, openWorldHint=open_world)}


def _readonly_kwargs(server_cls) -> Dict[str, Any]:
    """Read-only tool annotations (kept for callers that predate TOOL_HINTS; same as get_recommendations')."""
    return _annotation_kwargs(server_cls, "get_recommendations")


try:
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:
    try:
        from mcp.server.fastmcp.exceptions import ToolError
    except ImportError:
        ToolError = Exception

log = logging.getLogger("matinee.mcp")


class MatineeError(RuntimeError, ToolError):
    """Every Matinee failure. ToolError text reaches the model; RuntimeError keeps old callers working."""

    def __init__(self, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.status = status


MATINEE_URL = os.environ.get("MATINEE_URL", "http://127.0.0.1:8771").rstrip("/")
MATINEE_API_KEY = os.environ.get("MATINEE_API_KEY", "").strip()
MATINEE_READ_KEY = os.environ.get("MATINEE_READ_KEY", "").strip()
MATINEE_DB_PATH = os.environ.get("MATINEE_DB_PATH", "").strip()


TOO_OLD_FOR_PEOPLE = "This Matinee server is too old to pick for specific people. Update Matinee."
TOO_OLD_FOR_LISTS = "This Matinee server is too old for lists. Update Matinee."
_LIST_KEYS = ("id", "name", "kind", "season_start", "season_end", "in_season", "count")
TOO_OLD_FOR_CALENDAR = "This Matinee server is too old for watch_calendar. Update Matinee."
TOO_OLD_FOR_PLAY = "This Matinee server is too old for play_on_tv. Update Matinee."
CANT_PLAY = "This connection can't play: it has no Matinee key that can write (MATINEE_API_KEY)."
PLAY_MODES = ("fandango", "youtube", "disc")
_API_ERROR_PREFIX = re.compile(r"^Matinee API error \(\d+\): ")
TOO_OLD_FOR_COPIES = "This Matinee server is too old for list_copies. Update Matinee."
# list_copies: the values a filter accepts, copied from db.py (tests/test_mcp_server.py keeps them equal), and the
# public keys of a row. The editor-only code_status, purchased_on and price_cents are never in either shape.
COPY_KINDS = ["physical", "digital"]
COPY_FORMATS = ["4K UHD", "Blu-ray", "3D Blu-ray", "DVD", "VHS", "Digital 4K", "Digital HD", "Digital SD"]
COPY_SERVICES = ["Movies Anywhere", "Apple TV", "Fandango at Home", "Amazon", "Google Play", "Plex/Jellyfin", "Other"]
COPY_ROW_KEYS = ("title_id", "title", "year", "kind", "format", "service", "edition", "location_path")
TITLE_ROW_KEYS = ("title_id", "title", "year", "copies", "formats", "services", "locations", "where")
FORMULA_LEAD = ("=", "+", "-", "@", "\t", "\r")   # copy of export.FORMULA_LEAD


def _csv_cell(v):
    """Copy of export.csv_cell: None is blank and text a spreadsheet could run as a formula gets a leading quote."""
    if v is None:
        return ""
    if isinstance(v, str) and v.startswith(FORMULA_LEAD):
        return "'" + v
    return v


def _path_key(path) -> str:
    """Copy of export._path_key: a breadcrumb case-folded and split on a real or typed separator ('›' or '>')."""
    return " › ".join(p.strip() for p in str(path).replace(">", "›").split("›")).casefold()


def _distinct(values) -> str:
    return "; ".join(dict.fromkeys(v for v in values if v))


def _copy_where(c: Dict[str, Any]) -> str:
    """Copy of export._where: '4K UHD Steelbook @ Family Room › Media Cabinet › Shelf 1'."""
    place = c["location_path"] or c["service"] or ("Unassigned shelf" if c["kind"] == "physical" else "Digital")
    return f"{_format_edition(c['format'], c['edition'])} @ {place}"


def _pick(label: str, value: Any, valid: List[str]) -> str:
    """`value` when it is one of `valid`; otherwise the sentence the Matinee server answers with (export._pick)."""
    if value not in valid:
        raise MatineeError(f'Unknown {label} "{value}". Use one of: {", ".join(valid)}.', status=400)
    return value


def _title_rows(copies: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One row per title, in the order titles first appear, summarizing only the copies given (export.title_rows)."""
    by_title: Dict[Any, List[Dict[str, Any]]] = {}
    for c in copies:
        by_title.setdefault(c["title_id"], []).append(c)
    return [{"title_id": cs[0]["title_id"], "title": cs[0]["title"], "year": cs[0]["year"], "copies": len(cs),
             "formats": _distinct(c["format"] for c in cs), "services": _distinct(c["service"] for c in cs),
             "locations": _distinct(c["location_path"] for c in cs), "where": "; ".join(_copy_where(c) for c in cs)}
            for cs in by_title.values()]


def _copies_csv(rows: List[Dict[str, Any]], keys: Tuple[str, ...], header: bool) -> str:
    """The rows as RFC 4180 text (CRLF, no BOM) with the formula guard on every cell; the header row only if asked."""
    out = io.StringIO(newline="")
    w = csv.writer(out)
    if header:
        w.writerow(keys)
    for r in rows:
        w.writerow([_csv_cell(r[k]) for k in keys])
    return out.getvalue()


_MEMBER_KEYS = ("id", "title", "year", "formats", "owned", "added_at", "seen_by")
# recommend.py's wording, written out here because the REST path does not import recommend.py
# (tests/test_mcp_server.py::test_rest_people_messages_match_the_server keeps them equal).
NO_PEOPLE = "No people are set up yet. Add them under People in Settings."
_AUDIENCE_KEYWORDS = ("everyone", "adults", "kids")
_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")


def _unknown_person(people: List[Dict[str, Any]], token: str) -> str:
    """recommend.unknown_person_message for the REST client: `people` in the server's (sort_order, id) order."""
    return f"Unknown person: {token}. People: {', '.join(p['name'] for p in people)}."


def _people_ids(raw: str, people: List[Dict[str, Any]]) -> str:
    """REST: an `audience` / `unseen_by` value with every name swapped for its id, so a person's name never goes
    in a query string (and so never in the server's access log). A lone keyword and numeric ids pass as given;
    the server still validates them. Names match as the server's COLLATE NOCASE column does (ASCII case only)."""
    tokens = [t.strip() for t in str(raw).split(",")]
    tokens = [t for t in tokens if t]
    if not tokens or (len(tokens) == 1 and tokens[0].lower() in _AUDIENCE_KEYWORDS):
        return raw
    by_name = {str(p.get("name", "")).translate(_ASCII_LOWER): p["id"] for p in people}
    out = []
    for token in tokens:
        if token.isascii() and token.isdigit():
            out.append(token)
            continue
        if not people:
            raise MatineeError(NO_PEOPLE, status=400)
        pid = by_name.get(token.translate(_ASCII_LOWER))
        if pid is None:
            raise MatineeError(_unknown_person(people, token), status=400)
        out.append(str(pid))
    return ",".join(out)


class MatineeClient:
    """Client for Matinee supporting direct SQLite reads and REST API mutations."""

    def __init__(
        self,
        api_url: Optional[str] = None,
        api_key: Optional[str] = None,
        db_path: Optional[str] = None,
        key_name: Optional[str] = None,
    ):
        self.api_url = (api_url or MATINEE_URL).rstrip("/")
        if api_key is not None:
            self.api_key, default_name = api_key, "MATINEE_API_KEY"
        elif MATINEE_API_KEY or not MATINEE_READ_KEY:
            self.api_key, default_name = MATINEE_API_KEY, "MATINEE_API_KEY"
        else:  # reads only: /admin/api with notes; the write tools get Matinee's 403
            self.api_key, default_name = MATINEE_READ_KEY, "MATINEE_READ_KEY"
        self.key_name = key_name or default_name  # named in the 401/403 message, never the key itself
        self.db_path = db_path if db_path is not None else MATINEE_DB_PATH

    def _get_db(self) -> Optional[sqlite3.Connection]:
        if not self.db_path:
            return None
        p = Path(self.db_path)
        if not p.is_file():
            return None
        try:
            uri = f"{p.resolve().as_uri()}?mode=ro"
            con = sqlite3.connect(uri, uri=True)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("PRAGMA busy_timeout = 5000")
            return con
        except Exception:
            return None

    @staticmethod
    def _edition_col(con) -> str:
        """`edition` for the copies SELECT, or `NULL AS edition` on a database older than schema v10: this server
        opens the file read-only and may start before the app has migrated it.

        What direct-SQLite mode exposes (Ask runs on it and sends every tool result to Anthropic's API): the public
        edition, plus the editor-only watch history that attendance questions ("who watched Spirited Away with us",
        "what did we watch in October") need: `get_movie` returns each watch's date, its attendee names and its notes.
        That is deliberate, because Ask is editor-only and the owner wants those answers (tests/test_ask.py pins it).
        The copy's code status, purchase date and price are the editor-only fields that stay out: they come only
        through the keyed /admin/api path."""
        has = any(r[1] == "edition" for r in con.execute("PRAGMA table_info(copies)"))
        return "edition" if has else "NULL AS edition"

    @property
    def _read_prefix(self) -> str:
        return "/admin/api" if self.api_key else "/api"

    def _api_request(
        self, method: str, path: str, data: Optional[Dict[str, Any]] = None
    ) -> Any:
        url = f"{self.api_url}{path}"
        headers = {
            "Accept": "application/json",
            "User-Agent": "matinee-mcp/1.0",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        body = None
        if data is not None:
            body = json.dumps(data).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=body, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                raw = resp.read()
                return json.loads(raw) if raw else {"ok": True}
        except urllib.error.HTTPError as e:
            err_body = e.read().decode("utf-8", errors="replace")[:2000]
            log.warning("Matinee %s %s -> HTTP %s", method, path.split("?")[0], e.code)
            if e.code in (401, 403):
                raise MatineeError(
                    f"Matinee rejected the service's key (HTTP {e.code}). Check {self.key_name} on the Matinee host."
                ) from None
            detail = ""
            try:
                err_json = json.loads(err_body)
                if isinstance(err_json, dict):
                    detail = str(err_json.get("error") or err_json.get("message") or "")[:200]
            except ValueError:
                pass
            raise MatineeError(
                f"Matinee API error ({e.code})" + (f": {detail}" if detail else ""), status=e.code
            ) from None
        except Exception as e:
            log.warning("Matinee %s %s failed: %s", method, path.split("?")[0], type(e).__name__)
            raise MatineeError("Matinee is unreachable right now. Try again in a minute.") from None

    # ------------------------------------------------------------------------ People
    def _people_rows(self) -> List[Dict[str, Any]]:
        """REST: the people list as the server returns it. A 404 means the server predates people."""
        try:
            res = self._api_request("GET", f"{self._read_prefix}/people")
        except MatineeError as e:
            if e.status == 404:
                raise MatineeError(TOO_OLD_FOR_PEOPLE, status=404) from None
            raise
        return res.get("people", []) if isinstance(res, dict) else []

    def _people_param(self, raw: str) -> str:
        """REST: the `audience` / `unseen_by` value to send. Refuses before sending when the server predates
        people, since it would ignore the argument and return an unfiltered list, and sends person ids rather
        than names (_people_ids). Public mode (no key) is not probed and sends the value as given: /api/people
        does not exist, and the server's own 400 ("Sign in to pick for specific people.") is the answer there."""
        if not self.api_key:
            return raw
        return _people_ids(raw, self._people_rows())

    def list_people(self) -> List[Dict[str, Any]]:
        """The family members Matinee knows: id, name, kind (adult/kid), color, active."""
        keys = ("id", "name", "kind", "color", "active")
        con = self._get_db()
        if con is not None:
            try:
                import recommend
                if not recommend.has_people(con):
                    return []  # a database older than schema v9, or nobody set up
                return [{"id": r["id"], "name": r["name"], "kind": r["kind"], "color": r["color"],
                         "active": bool(r["active"])}
                        for r in con.execute("SELECT id, name, kind, color, active FROM people ORDER BY sort_order, id")]
            finally:
                con.close()
        if not self.api_key:
            raise MatineeError("People are only available with a Matinee key (MATINEE_API_KEY or MATINEE_READ_KEY).")
        return [{k: p.get(k) for k in keys} for p in self._people_rows()]

    def _name_people(self, movie: Dict[str, Any]) -> Dict[str, Any]:
        """REST get_movie: turn the server's person ids into names and add `not_seen_by`. A response without
        `seen_by` (public /api, or a server that predates people) is returned as it came; nothing is invented."""
        if not isinstance(movie, dict) or "seen_by" not in movie:
            return movie
        people = self._people_rows()
        names = {p["id"]: p["name"] for p in people}
        seen_ids = set(movie.get("seen_by") or [])
        out = dict(movie)
        out["seen_by"] = [names[i] for i in movie.get("seen_by") or [] if i in names]
        out["not_seen_by"] = [p["name"] for p in people if p.get("active") and p["id"] not in seen_ids]
        out["watches"] = [
            {**w, "attendees": [names[i] for i in w.get("attendees") or [] if i in names]}
            if "attendees" in w else w
            for w in movie.get("watches") or []
        ]
        return out

    # ------------------------------------------------------------------------ Reads
    def search_collection(
        self,
        query: str = "",
        genre: Optional[str] = None,
        medium: Optional[str] = None,
        format: Optional[str] = None,
        watched: Optional[str] = None,
        min_rating: Optional[float] = None,
        limit: int = 20,
        unseen_by: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Search collection by keyword, genre, medium, format, watched status, rating, or who has not seen it."""
        con = self._get_db()
        if con is not None:
            try:
                where = ["EXISTS (SELECT 1 FROM copies c WHERE c.title_id=t.id)"]
                args = []
                cte = ""
                if unseen_by is not None:
                    import recommend
                    if not unseen_by.strip():
                        raise MatineeError("unseen_by is empty.")
                    who = recommend.resolve_audience(con, unseen_by)["people"]
                    where.append("NOT EXISTS (SELECT 1 FROM seen s WHERE s.title_id=t.id AND s.person_id IN (%s))"
                                 % ",".join("?" * len(who)))
                    args += [x["id"] for x in who]
                    cte = f"WITH {recommend.SEEN_CTE} "

                for w in _words(query or ""):
                    where.append("t.search_text LIKE ? ESCAPE '\\'")
                    args.append(f"%{_like_escape(w)}%")

                if genre:
                    where.append(
                        "EXISTS (SELECT 1 FROM title_genres tg JOIN genres g ON g.id=tg.genre_id "
                        "WHERE tg.title_id=t.id AND g.name = ? COLLATE NOCASE)"
                    )
                    args.append(genre)

                if medium:
                    where.append("EXISTS (SELECT 1 FROM copies c WHERE c.title_id=t.id AND c.kind = ?)")
                    args.append(medium)

                if format:
                    where.append("EXISTS (SELECT 1 FROM copies c WHERE c.title_id=t.id AND c.format = ?)")
                    args.append(format)

                if watched == "watched":
                    where.append("EXISTS (SELECT 1 FROM watches w WHERE w.title_id=t.id)")
                elif watched == "unwatched":
                    where.append("NOT EXISTS (SELECT 1 FROM watches w WHERE w.title_id=t.id)")

                if min_rating is not None:
                    where.append("(SELECT rating FROM user_ratings r WHERE r.title_id=t.id) >= ?")
                    args.append(min_rating)

                sql = f"""
                    {cte}SELECT t.id, t.title, t.year, t.runtime, COALESCE(t.custom_poster_file, t.poster_file) AS poster_file, t.tmdb_vote,
                           (SELECT rating FROM user_ratings r WHERE r.title_id=t.id) AS user_rating,
                           (SELECT MAX(watched_date) FROM watches w WHERE w.title_id=t.id) AS last_watched,
                           (SELECT count(*) FROM watches w WHERE w.title_id=t.id) AS watch_count,
                           (SELECT group_concat(DISTINCT c.format) FROM copies c WHERE c.title_id=t.id) AS formats
                    FROM titles t
                    WHERE {' AND '.join(where)}
                    ORDER BY t.sort_title ASC
                    LIMIT ?
                """
                args.append(limit)
                rows = con.execute(sql, args).fetchall()
                results = []
                for r in rows:
                    results.append({
                        "id": r["id"],
                        "title": r["title"],
                        "year": r["year"],
                        "runtime": r["runtime"],
                        "user_rating": r["user_rating"],
                        "tmdb_vote": r["tmdb_vote"],
                        "last_watched": r["last_watched"],
                        "watch_count": r["watch_count"],
                        "formats": (r["formats"] or "").split(",") if r["formats"] else [],
                    })
                return results
            finally:
                con.close()

        # Fallback to REST API
        if unseen_by is not None:
            unseen_by = self._people_param(unseen_by)
        params = {"limit": limit}
        if query:
            params["q"] = query
        if genre:
            params["genre"] = genre
        if medium:
            params["medium"] = medium
        if format:
            params["format"] = format
        if watched:
            params["watched"] = watched
        if min_rating is not None:
            params["rating"] = str(min_rating)
        if unseen_by is not None:
            params["unseen_by"] = unseen_by

        qs = urllib.parse.urlencode(params)
        res = self._api_request("GET", f"{self._read_prefix}/titles?{qs}")
        return res.get("titles", [])[:limit]

    def get_movie(self, title_id: int) -> Dict[str, Any]:
        """Fetch detailed information for a specific movie in the collection. Watches carry `attendance` and
        `attendees` (names); the movie carries `seen_by` and `not_seen_by` (names of active people). With no people
        set up, or on a database older than schema v9, the name lists are empty. Public REST mode has none of them."""
        return self._get_movie(title_id, names=True)

    def _get_movie(self, title_id: int, names: bool) -> Dict[str, Any]:
        """get_movie; `names=False` skips the REST people lookup (where_is only needs the copies)."""
        con = self._get_db()
        if con is not None:
            try:
                t = con.execute("SELECT * FROM titles WHERE id=?", (title_id,)).fetchone()
                if not t:
                    raise MatineeError(f"Movie with id {title_id} not found.")
                copies = con.execute(
                    f"SELECT id, kind, format, service, location_id, created_at, {self._edition_col(con)} "
                    "FROM copies WHERE title_id=? ORDER BY created_at, id",
                    (title_id,),
                ).fetchall()
                rating_row = con.execute("SELECT rating FROM user_ratings WHERE title_id=?", (title_id,)).fetchone()
                watches = con.execute(
                    "SELECT id, watched_date, date_bucket, notes, created_at FROM watches WHERE title_id=? ORDER BY watched_date DESC, id DESC",
                    (title_id,),
                ).fetchall()
                genres = [
                    r["name"]
                    for r in con.execute(
                        "SELECT g.name FROM genres g JOIN title_genres tg ON tg.genre_id=g.id WHERE tg.title_id=?",
                        (title_id,),
                    ).fetchall()
                ]

                d = dict(t)
                paths = _location_paths(con)
                d["copies"] = [
                    {**dict(c), "location_path": paths.get(c["location_id"]) if c["location_id"] else None}
                    for c in copies
                ]
                d["user_rating"] = rating_row["rating"] if rating_row else None
                d["watches"], d["seen_by"], d["not_seen_by"] = self._db_attendance(con, title_id, watches)
                d["last_watched"] = watches[0]["watched_date"] if watches else None
                d["watch_count"] = len(watches)
                d["genres"] = genres
                d["custom_poster"] = bool(d.get("custom_poster_file"))  # same key as GET /api/titles/<id>
                import lists
                d["lists"] = lists.title_lists(con, title_id, lists.pacific_today()) if lists.has_lists(con) else []
                # effective certification, same shape as GET /api/titles/<id>
                d["certification_tmdb"] = t["certification"]
                d["certification_override"] = t["certification_override"]
                d["certification"] = t["certification_override"] or t["certification"]
                return d
            finally:
                con.close()

        try:
            movie = self._api_request("GET", f"{self._read_prefix}/titles/{title_id}")
        except MatineeError as e:
            if e.status == 404:
                raise MatineeError(f"Movie with id {title_id} not found.") from None
            raise
        if isinstance(movie, dict):   # a keyed read carries the editor-only YouTube and Fandango ids; no tool passes them on
            movie["copies"] = [{k: v for k, v in c.items() if k not in ("youtube_id", "fandango_id")}
                               if isinstance(c, dict) else c
                               for c in movie.get("copies") or []]
        return self._name_people(movie) if names else movie

    @staticmethod
    def _db_attendance(con, title_id: int, watches) -> Tuple[List[Dict[str, Any]], List[str], List[str]]:
        """(watches with attendance and attendee names, seen_by names, not_seen_by names). The logic is the app's:
        recommend.watch_attendance and recommend.title_seen_by (attendance_of and SEEN_CTE)."""
        import recommend
        if not recommend.has_people(con):  # also a database older than schema v9, which has no people tables
            att = {w["id"]: {"attendance": recommend.attendance_of(w, False), "attendees": []} for w in watches}
            people, seen_ids = [], []
        else:
            att = recommend.watch_attendance(con, watches)
            people = con.execute("SELECT id, name, active FROM people ORDER BY sort_order, id").fetchall()
            seen_ids = recommend.title_seen_by(con, title_id)
        names = {p["id"]: p["name"] for p in people}
        out = []
        for w in watches:
            d = {k: w[k] for k in w.keys() if k != "date_bucket"}
            d["attendance"] = att[w["id"]]["attendance"]
            d["attendees"] = [names[i] for i in att[w["id"]]["attendees"]]
            out.append(d)
        seen = set(seen_ids)
        return (out, [names[i] for i in seen_ids],
                [p["name"] for p in people if p["active"] and p["id"] not in seen])

    def where_is(self, title: str) -> Dict[str, Any]:
        """Find where physical copies of a movie are stored or which digital services host it."""
        con = self._get_db()
        if con is not None:
            try:
                q_clean = title.strip().lower()
                row = con.execute(
                    "SELECT id, title, year FROM titles WHERE lower(title) = ? AND EXISTS (SELECT 1 FROM copies c WHERE c.title_id=titles.id)",
                    (q_clean,),
                ).fetchone()
                if not row:
                    # Fold and split like the grid's list_titles, so 'Wall-E' finds 'WALL·E' in both modes.
                    ws = _words(title)
                    clauses = "".join(" AND search_text LIKE ? ESCAPE '\\'" for _ in ws)
                    row = con.execute(
                        "SELECT id, title, year FROM titles WHERE EXISTS (SELECT 1 FROM copies c WHERE c.title_id=titles.id)"
                        f"{clauses} ORDER BY length(title) ASC LIMIT 1",
                        [f"%{_like_escape(w)}%" for w in ws],
                    ).fetchone()
                if not row:
                    return {
                        "found": False,
                        "title": title,
                        "message": f"'{title}' is not currently in the collection.",
                        "copies": [],
                        "summary": f"'{title}' is not currently in the collection.",
                    }

                title_id = row["id"]
                title_name = row["title"]
                year = row["year"]

                paths = _location_paths(con)

                copies_rows = con.execute(
                    f"SELECT id, kind, format, service, location_id, {self._edition_col(con)} "
                    "FROM copies WHERE title_id=? ORDER BY created_at, id",
                    (title_id,),
                ).fetchall()

                copies_list = []
                summary_parts = []
                for c in copies_rows:
                    loc_path = paths.get(c["location_id"]) if c["location_id"] else None
                    cp_dict = {
                        "id": c["id"],
                        "kind": c["kind"],
                        "format": c["format"],
                        "edition": c["edition"],
                        "service": c["service"],
                        "location_id": c["location_id"],
                        "location_path": loc_path,
                    }
                    copies_list.append(cp_dict)
                    label = _format_edition(c["format"], c["edition"])
                    if c["kind"] == "physical":
                        loc_str = loc_path or "Unassigned shelf"
                        summary_parts.append(f"{label} at {loc_str}")
                    else:
                        srv_str = c["service"] or "Digital"
                        summary_parts.append(f"{label} on {srv_str}")

                summary_str = f"{title_name} ({year}): " + "; ".join(summary_parts) if summary_parts else f"{title_name}: No copies recorded."
                return {
                    "found": True,
                    "id": title_id,
                    "title": title_name,
                    "year": year,
                    "copies": copies_list,
                    "summary": summary_str,
                }
            finally:
                con.close()

        # REST mode
        # Matinee ignores `limit` and returns every match in title order; take them all so a short
        # exact title that sorts late is not cut off.
        qs = urllib.parse.urlencode({"q": title})
        results = self._api_request("GET", f"{self._read_prefix}/titles?{qs}").get("titles", [])
        if not results:
            return {
                "found": False,
                "title": title,
                "message": f"'{title}' is not currently in the collection.",
                "copies": [],
                "summary": f"'{title}' is not currently in the collection.",
            }
        # Mirror the SQLite branch: exact title first, else the shortest title.
        wanted = title.strip().lower()
        pick = next((r for r in results if (r.get("title") or "").strip().lower() == wanted), None)
        if pick is None:
            pick = min(results, key=lambda r: len(r.get("title") or ""))
        movie = self._get_movie(pick["id"], names=False)
        copies = movie.get("copies", [])
        copies_list = []
        summary_parts = []
        for c in copies:
            cp_dict = {
                "id": c.get("id"),
                "kind": c.get("kind"),
                "format": c.get("format"),
                "edition": c.get("edition"),
                "service": c.get("service"),
                "location_id": c.get("location_id"),
                "location_path": c.get("location_path"),
            }
            copies_list.append(cp_dict)
            label = _format_edition(c.get("format"), c.get("edition"))
            if c.get("kind") == "physical":
                loc_str = c.get("location_path") or "Unassigned shelf"
                summary_parts.append(f"{label} at {loc_str}")
            else:
                srv_str = c.get("service") or "Digital"
                summary_parts.append(f"{label} on {srv_str}")

        year_str = f" ({movie.get('year')})" if movie.get("year") else ""
        summary_str = f"{movie.get('title')}{year_str}: " + "; ".join(summary_parts) if summary_parts else f"{movie.get('title')}: No copies recorded."
        return {
            "found": True,
            "id": movie.get("id"),
            "title": movie.get("title"),
            "year": movie.get("year"),
            "copies": copies_list,
            "summary": summary_str,
        }

    # ------------------------------------------------------------------------ Copy inventory
    @staticmethod
    def _location_ids(paths: Dict[int, str], children: Dict[Any, List[int]], value: Any) -> List[int]:
        """The ids a `location` filter means: an id or a breadcrumb path, plus every location below it (a path may
        name more than one location). The same rule and sentence as export._location_ids."""
        text = str(value).strip()
        if text.isascii() and text.isdigit() and int(text) in paths:
            roots = [int(text)]
        else:
            roots = [i for i, p in paths.items() if _path_key(p) == _path_key(text)]
        if not roots:
            shown = sorted(paths.values())[:8]
            hint = f"Use a location id or a path such as: {', '.join(shown)}." if shown else "No locations are set up yet."
            raise MatineeError(f'Unknown location "{value}". {hint}', status=400)
        found: set = set()
        queue = list(roots)
        while queue:
            cur = queue.pop()
            if cur not in found:
                found.add(cur)
                queue.extend(children.get(cur, []))
        return sorted(found)

    def _copies_db(self, con, filters: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Direct SQLite: every copy that matches `filters`, as the public COPY_ROW_KEYS, in the export's order
        (title sort name, year, date added, copy id). export.py needs Flask and this venv has none, so this is its
        own SQL; tests/test_mcp_server.py keeps it equal to GET /api/copies."""
        where, args = [], []
        for col in ("kind", "format", "service"):
            if col in filters:
                where.append(f"c.{col}=?")
                args.append(filters[col])
        paths = _location_paths(con)
        if "location" in filters:
            children: Dict[Any, List[int]] = {}
            for r in con.execute("SELECT id, parent_id FROM locations"):
                children.setdefault(r["parent_id"], []).append(r["id"])
            ids = self._location_ids(paths, children, filters["location"])
            where.append(f"c.location_id IN ({','.join('?' * len(ids))})")
            args += ids
        rows = con.execute(
            f"SELECT t.id AS title_id, t.title, t.year, c.kind, c.format, c.service, c.{self._edition_col(con)}, "
            "c.location_id FROM copies c JOIN titles t ON t.id=c.title_id "
            f"{'WHERE ' + ' AND '.join(where) if where else ''} "
            "ORDER BY t.sort_title, t.year, c.created_at, c.id", args).fetchall()
        return [{**{k: r[k] for k in COPY_ROW_KEYS if k != "location_path"},
                 "location_path": paths.get(r["location_id"]) if r["location_id"] else None} for r in rows]

    def _copies_rest(self, filters: Dict[str, Any], limit: int, offset: int) -> Tuple[int, List[Dict[str, Any]]]:
        """REST: one page of GET {read prefix}/copies as (total, copies projected to the public keys). With a key
        that route also sends code_status, purchased_on and price_cents; they are dropped here, never passed on."""
        qs = urllib.parse.urlencode({**filters, "limit": limit, "offset": offset})
        try:
            res = self._api_request("GET", f"{self._read_prefix}/copies?{qs}")
        except MatineeError as e:
            if e.status == 404:
                raise MatineeError(TOO_OLD_FOR_COPIES, status=404) from None
            if e.status == 400:   # the server's own sentence (an unknown location), without the wrapper
                raise MatineeError(re.sub(r"^Matinee API error \(400\): ", "", str(e)), status=400) from None
            raise
        copies = res.get("copies") if isinstance(res, dict) else None
        if not isinstance(copies, list):
            raise MatineeError("Matinee answered list_copies in a form this server does not understand. Update Matinee.")
        return int(res.get("total", len(copies))), [{k: c.get(k) for k in COPY_ROW_KEYS} for c in copies]

    def _copies_hint(self, total: int, offset: int, shape: str, location_paths) -> str:
        """The `hint` of an empty page. `location_paths` is a callable, so the lookup only happens when it is used."""
        if total:
            return (f"offset {offset} is past the end: {total} {'titles' if shape == 'title' else 'copies'} match. "
                    f"Use an offset from 0 to {total - 1}.")
        paths = sorted(location_paths())
        shown = ", ".join(paths[:40]) + (", ..." if len(paths) > 40 else "") if paths else "none set up"
        return ("No copies match. Valid values: kind: " + ", ".join(COPY_KINDS) + "; format: " + ", ".join(COPY_FORMATS) +
                "; service: " + ", ".join(COPY_SERVICES) + "; location: " + shown + ".")

    def list_copies(
        self,
        kind: Optional[str] = None,
        format: Optional[str] = None,
        service: Optional[str] = None,
        location: Optional[Any] = None,
        shape: str = "copy",
        output: str = "rows",
        limit: int = 300,
        offset: int = 0,
    ) -> Dict[str, Any]:
        """The whole inventory a page at a time: a row per copy (shape="copy") or per title (shape="title"), as rows
        or CSV text. Public fields only, in every mode and with every key (see the list_copies tool)."""
        if shape not in ("copy", "title"):
            raise MatineeError("shape must be copy or title.")
        if output not in ("rows", "csv"):
            raise MatineeError("output must be rows or csv.")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 1000:
            raise MatineeError("limit must be a whole number from 1 to 1000.")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise MatineeError("offset must be a whole number, 0 or more.")
        filters: Dict[str, Any] = {}
        for name, value, valid in (("kind", kind, COPY_KINDS), ("format", format, COPY_FORMATS),
                                   ("service", service, COPY_SERVICES)):
            if value not in (None, ""):
                filters[name] = _pick(name, value, valid)
        if location not in (None, ""):
            filters["location"] = str(location)

        hint = None
        con = self._get_db()
        if con is not None:
            try:
                copies = self._copies_db(con, filters)
                everything = copies if shape == "copy" else _title_rows(copies)
                total, page = len(everything), everything[offset:offset + limit]
                if not page:
                    hint = self._copies_hint(total, offset, shape, lambda: _location_paths(con).values())
            finally:
                con.close()
        else:
            if shape == "copy":
                total, page = self._copies_rest(filters, limit, offset)
            else:   # a title's copies are not split across pages: read them all, group, then page over titles
                total, everything = self._copies_rest(filters, 1000, 0)
                while len(everything) < total:
                    more = self._copies_rest(filters, 1000, len(everything))[1]
                    if not more:
                        break
                    everything += more
                everything = _title_rows(everything)
                total, page = len(everything), everything[offset:offset + limit]
            if not page:
                hint = self._copies_hint(total, offset, shape, self._location_paths_rest)

        out: Dict[str, Any] = {"total": total, "offset": offset, "returned": len(page),
                               "next_offset": offset + limit if offset + limit < total else None, "shape": shape}
        if output == "csv":
            out["csv"] = _copies_csv(page, COPY_ROW_KEYS if shape == "copy" else TITLE_ROW_KEYS, header=offset == 0)
        else:
            out["rows"] = page
        if hint:
            out["hint"] = hint
        return out

    def _location_paths_rest(self) -> List[str]:
        """REST: the location breadcrumbs, for an empty page's hint; none if the server will not say."""
        try:
            res = self._api_request("GET", f"{self._read_prefix}/locations")
        except MatineeError:
            return []
        locs = res.get("locations") if isinstance(res, dict) else None
        return [l["path"] for l in locs if isinstance(l, dict) and l.get("path")] if isinstance(locs, list) else []

    def get_recommendations(
        self,
        mode: Optional[str] = None,
        genre: Optional[str] = None,
        medium: Optional[str] = None,
        max_runtime: Optional[int] = None,
        min_rating: Optional[float] = None,
        limit: int = 5,
        random: bool = False,
        max_cert: Optional[str] = None,
        audience: Optional[str] = None,
        list: Optional[str] = None,
        in_season: bool = False,
    ) -> Dict[str, Any]:
        """Query recommendation heuristics (see the get_recommendations tool for modes and filters)."""
        con = self._get_db()
        if con is not None:
            try:
                import recommend
                if audience is not None and not audience.strip():
                    raise MatineeError("audience is empty.")
                out = recommend.recommend(con, recommend.parse_params({
                    "mode": mode, "genre": genre, "medium": medium, "max_runtime": max_runtime,
                    "min_rating": min_rating, "limit": limit, "random": random,
                    "max_cert": max_cert, "audience": audience, "list": list, "in_season": in_season,
                }))
                for r in out["results"]:
                    r.pop("poster_file", None)
                    r.pop("fetched_at", None)
                return out
            finally:
                con.close()

        sent_audience = self._people_param(audience) if audience is not None else None
        params: Dict[str, Any] = {"mode": mode} if mode else {}   # no mode: the server picks (Watch Soon first)
        params["limit"] = limit
        if list:
            params["list"] = list
        if in_season:
            params["in_season"] = "1"
        if sent_audience is not None:
            params["audience"] = sent_audience
        if genre:
            params["genre"] = genre
        if medium:
            params["medium"] = medium
        if max_runtime is not None:
            params["max_runtime"] = max_runtime
        if min_rating is not None:
            params["min_rating"] = min_rating
        if max_cert:
            params["max_cert"] = max_cert
        if random:
            params["random"] = "1"

        qs = urllib.parse.urlencode(params)
        out = self._api_request("GET", f"{self._read_prefix}/recommendations?{qs}")
        if audience is not None and isinstance(out, dict) and "audience" not in out:
            # The server ignored it (it echoes `audience` whenever it applies one); never return an unfiltered list.
            raise MatineeError(TOO_OLD_FOR_PEOPLE)
        if isinstance(out, dict) and ((list and "list" not in out) or (in_season and "in_season" not in out)):
            raise MatineeError(TOO_OLD_FOR_LISTS)   # it ignored the restriction; never return an unfiltered list
        if max_cert and isinstance(out, dict) and isinstance(out.get("results"), builtins.list):  # `list` is a parameter
            # Older Matinee servers ignore max_cert; never trust them with a kids-safety filter.
            # Written out locally: this REST path must not import recommend.py.
            order = ("G", "PG", "PG-13", "R", "NC-17")
            allowed = order[:order.index(max_cert) + 1] if max_cert in order else ()
            kept = [r for r in out["results"] if r.get("certification") in allowed]
            if len(kept) != len(out["results"]):
                out = {**out, "results": kept, "count": len(kept),
                       "hint": "Server did not apply max_cert; update Matinee."}
        return out

    def get_collection_stats(self) -> Dict[str, Any]:
        """Fetch overall collection metrics, formats, ratings, and watch statistics."""
        con = self._get_db()
        if con is not None:
            try:
                titles_count = con.execute(
                    "SELECT count(DISTINCT t.id) FROM titles t WHERE EXISTS (SELECT 1 FROM copies c WHERE c.title_id=t.id)"
                ).fetchone()[0]
                physical_count = con.execute("SELECT count(*) FROM copies WHERE kind='physical'").fetchone()[0]
                digital_count = con.execute("SELECT count(*) FROM copies WHERE kind='digital'").fetchone()[0]
                dual_count = con.execute(
                    """SELECT count(DISTINCT t.id) FROM titles t
                       WHERE EXISTS (SELECT 1 FROM copies c WHERE c.title_id=t.id AND c.kind='physical')
                         AND EXISTS (SELECT 1 FROM copies c WHERE c.title_id=t.id AND c.kind='digital')"""
                ).fetchone()[0]
                total_watched = con.execute("SELECT count(DISTINCT title_id) FROM watches").fetchone()[0]
                rated_count = con.execute("SELECT count(*) FROM user_ratings").fetchone()[0]
                avg_rating = con.execute("SELECT avg(rating) FROM user_ratings").fetchone()[0]
                distribution = [  # titles with a copy, as /api/stats counts them
                    {"rating": r[0], "count": r[1]}
                    for r in con.execute(
                        """SELECT r.rating, count(*) FROM user_ratings r
                           WHERE EXISTS (SELECT 1 FROM copies c WHERE c.title_id=r.title_id)
                           GROUP BY r.rating ORDER BY r.rating DESC"""
                    )
                ]

                return {
                    "overview": {
                        "titles_count": titles_count,
                        "physical_count": physical_count,
                        "digital_count": digital_count,
                        "dual_count": dual_count,
                    },
                    "watched_stats": {
                        "total_watched_titles": total_watched,
                        "watched_percent": round((total_watched / titles_count * 100), 1) if titles_count else 0.0,
                    },
                    "rating_stats": {
                        "rated_titles_count": rated_count,
                        "average_user_rating": round(avg_rating, 2) if avg_rating else None,
                        "distribution": distribution,
                    },
                }
            finally:
                con.close()

        return self._api_request("GET", f"{self._read_prefix}/stats")

    # ------------------------------------------------------------------------ Lists
    def _lists_rows(self) -> Dict[str, Any]:
        """REST: GET /lists as the server returns it. A 404 means the server predates lists."""
        try:
            res = self._api_request("GET", f"{self._read_prefix}/lists")
        except MatineeError as e:
            if e.status == 404:
                raise MatineeError(TOO_OLD_FOR_LISTS, status=404) from None
            raise
        return res if isinstance(res, dict) else {}

    @staticmethod
    def _find_list_rest(rows: List[Dict[str, Any]], token: Any) -> Dict[str, Any]:
        """The list a token names among the server's lists: an id, or a name (ASCII case ignored, as the server's
        COLLATE NOCASE column does). MatineeError naming the lists when there is none."""
        t = str(token if token is not None else "").strip()
        for row in rows:
            if t.isascii() and t.isdigit() and str(row.get("id")) == t:
                return row
        for row in rows:
            if str(row.get("name", "")).translate(_ASCII_LOWER) == t.translate(_ASCII_LOWER):
                return row
        raise MatineeError(f"Unknown list: {token}. Lists: {', '.join(str(r.get('name')) for r in rows)}.",
                           status=400)

    def get_lists(self) -> Dict[str, Any]:
        """Every list (Watch Soon first) with its season window, whether it is in season today and its size."""
        con = self._get_db()
        if con is not None:
            try:
                import lists
                today = lists.pacific_today()
                return {"today": today.isoformat(),
                        "lists": [{k: x[k] for k in _LIST_KEYS} for x in lists.all_lists(con, today)]}
            finally:
                con.close()
        res = self._lists_rows()
        return {"today": res.get("today"), "lists": [{k: x.get(k) for k in _LIST_KEYS} for x in res.get("lists", [])]}

    def get_list(self, list: Any) -> Dict[str, Any]:
        """One list by name or id, with its titles (oldest added first). `seen_by` names who has seen each title,
        in direct-SQLite mode and with a key, once people are set up."""
        con = self._get_db()
        if con is not None:
            try:
                import lists
                if not lists.has_lists(con):
                    raise MatineeError(lists.NO_LISTS)
                row = lists.find_list(con, list)
                if row is None:
                    raise MatineeError(lists.unknown_list_message(con, list))
                out = {k: v for k, v in lists.list_out(row, lists.pacific_today()).items() if k in _LIST_KEYS}
                out["titles"] = [{k: m[k] for k in _MEMBER_KEYS if k in m}
                                 for m in lists.list_members(con, row["id"], private=True)]
                return out
            finally:
                con.close()
        row = self._find_list_rest(self._lists_rows().get("lists", []), list)
        res = self._api_request("GET", f"{self._read_prefix}/lists/{row['id']}")
        out = {k: res.get(k) for k in _LIST_KEYS}
        out["titles"] = [{k: m[k] for k in _MEMBER_KEYS if k in m} for m in res.get("titles", [])]
        return out

    def watch_calendar(self, month: Optional[str] = None) -> Dict[str, Any]:
        """The movies watched on each day of one month ("YYYY-MM", default this month), compactly: `days` maps each
        date that has a watch to [{title_id, title, year}]. A watch logged by time bucket ("1-2 Years") has only an
        estimated date and is never listed; notes and who watched are never returned."""
        con = self._get_db()
        if con is not None:
            try:
                import lists
                import watched_days
                today = lists.pacific_today()
                try:
                    year, mon = watched_days.parse_month(month, today)
                except ValueError as e:
                    raise MatineeError(str(e), status=400) from None
                return {"month": f"{year:04d}-{mon:02d}", "today": today.isoformat(),
                        "days": watched_days.month_view(con, year, mon)}
            finally:
                con.close()
        path = f"{self._read_prefix}/calendar" + ("" if month is None else f"?month={urllib.parse.quote(month)}")
        try:
            res = self._api_request("GET", path)
        except MatineeError as e:
            if e.status == 404:
                raise MatineeError(TOO_OLD_FOR_CALENDAR, status=404) from None
            raise
        keep = ("title_id", "title", "year")
        return {"month": res.get("month"), "today": res.get("today"),
                "days": {d: [{k: e.get(k) for k in keep} for e in entries] for d, entries in res.get("days", {}).items()}}

    def set_list_membership(self, list: Any, title_id: int, on: bool = True) -> Dict[str, Any]:
        """Put a title on a list (on=True) or take it off (on=False). Both are idempotent. Writes go through the
        REST API, as every write does."""
        row = self._find_list_rest(self._lists_rows().get("lists", []), list)
        try:
            return self._api_request("PUT" if on else "DELETE", f"/admin/api/lists/{row['id']}/titles/{int(title_id)}")
        except MatineeError as e:
            if e.status == 404:
                raise MatineeError(f"Movie with id {title_id} not found.", status=404) from None
            raise

    # ------------------------------------------------------------------------ Writes
    def rate_movie(self, title_id: int, rating: Optional[float]) -> Dict[str, Any]:
        """Set or clear a movie's personal rating (0.0 to 10.0 in 0.5 steps, or None to clear)."""
        return self._api_request("PUT", f"/admin/api/titles/{title_id}/rating", {"rating": rating})

    def log_watch(
        self,
        title_id: int,
        watched_date: Optional[str] = None,
        notes: Optional[str] = None,
        watched_at: Optional[str] = None,
        attendees: Optional[List[str]] = None,
        date_bucket: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Record a watch event for a title with date, optional notes, optional attendees (names) and an optional
        date bucket for an undated watch. No `attendees` key is sent when None: the server then records everyone,
        or only the adults for an R or NC-17 movie or a watch over ten years old (date_bucket "over_10_years" or an
        older date). An empty list is sent as is. `"source": "mcp"` is always sent: it makes the server treat PG-13
        as everyone (the movie page records PG-13 as adults only)."""
        date_val = watched_date if watched_date is not None else watched_at
        payload: Dict[str, Any] = {"watched_date": date_val, "source": "mcp"}
        if notes:
            payload["notes"] = notes
        if date_bucket:
            payload["date_bucket"] = date_bucket
        if attendees is not None:
            payload["attendees"] = list(attendees)
        res = self._api_request("POST", f"/admin/api/titles/{title_id}/watches", payload)
        watch = res.get("watch") if isinstance(res, dict) else None
        if attendees is not None and isinstance(watch, dict) and "attendance" not in watch:
            # A server that predates people ignored `attendees` and logged the watch anyway; say both.
            raise MatineeError(f"{TOO_OLD_FOR_PEOPLE} The watch was logged for everyone.")
        return res

    def play_on_tv(self, title_id: int, mode: Optional[str] = None) -> Dict[str, Any]:
        """Start an owned film on the TV: POST /admin/api/titles/<id>/play, which checks the copy, waits for Home
        Assistant, then logs today's watch. With no `mode` the title's `play` (editors' title detail) says what it
        can do: a Fandango at Home link plays there, whatever else the title has (Fandango is the primary way);
        otherwise one way plays that way, and YouTube plus a disc plays nothing and answers with the two choices. An
        explicit mode plays that mode. No attendees are sent. The answer never carries the title detail, so it never
        carries the YouTube or Fandango id. This only calls Matinee's own
        route: the Home Assistant webhook stays in the app's environment."""
        if not self.api_key:
            raise MatineeError(CANT_PLAY)
        if mode is not None and mode not in PLAY_MODES:
            raise MatineeError("mode must be fandango, youtube or disc.")
        title_id = int(title_id)
        if mode is None:
            try:
                detail = self._api_request("GET", f"/admin/api/titles/{title_id}")
            except MatineeError as e:
                if e.status == 404:
                    raise MatineeError(f"Movie with id {title_id} not found.", status=404) from None
                raise
            play = detail.get("play") if isinstance(detail, dict) else None
            if not isinstance(play, dict):  # Play off (the setting is empty), a read key, or a server that predates it
                raise MatineeError("Play on TV isn't set up on this Matinee server, or this connection's key can't "
                                   "play (it needs MATINEE_API_KEY).")
            name = detail.get("title") or f"Movie {title_id}"
            fandango, youtube, disc = play.get("fandango"), play.get("youtube"), play.get("disc")
            if fandango:
                mode = "fandango"
            elif youtube and disc:
                return {"played": False, "choices": ["youtube", "disc"],
                        "message": f"{name} can play on YouTube or from the disc. Which one?", "disc": disc}
            elif not (youtube or disc):
                raise MatineeError(f"{name} can't play: it has no disc and no Fandango at Home or YouTube link.",
                                   status=409)
            else:
                mode = "youtube" if youtube else "disc"
        try:
            res = self._api_request("POST", f"/admin/api/titles/{title_id}/play", {"mode": mode})
        except MatineeError as e:
            sentence = _API_ERROR_PREFIX.sub("", str(e))
            if e.status == 404:
                if sentence == "No such title":
                    raise MatineeError(f"Movie with id {title_id} not found.", status=404) from None
                raise MatineeError(TOO_OLD_FOR_PLAY, status=404) from None
            if e.status in (400, 409, 502, 503) and sentence:   # the route's own sentence, as it wrote it
                raise MatineeError(sentence, status=e.status) from None
            raise
        return {"played": True, "mode": res.get("mode", mode), "message": res.get("message"),
                "disc": res.get("disc"), "watch_added": res.get("watch_added")}

    def search_tmdb(self, query: str) -> List[Dict[str, Any]]:
        """Search TMDB for movies to add to the collection."""
        qs = urllib.parse.urlencode({"q": query})
        res = self._api_request("GET", f"/admin/api/tmdb/search?{qs}")
        return res.get("results", [])

    def add_movie(
        self,
        tmdb_id: int,
        kind: str = "physical",
        format: str = "Blu-ray",
        service: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Import a movie from TMDB into the collection with copy details."""
        payload = {
            "tmdb_id": tmdb_id,
            "kind": kind,
            "format": format,
            "service": service,
        }
        return self._api_request("POST", "/admin/api/copies", payload)

    def get_wishlist(self) -> List[Dict[str, Any]]:
        """The movies the family wants to buy, newest first. Wants are editor-only, so this reads GET
        /admin/api/wants with a key and never direct SQLite (Ask runs on SQLite and sends results to Anthropic)."""
        if not self.api_key:
            raise MatineeError("The wish list is only available with a Matinee key (MATINEE_API_KEY or MATINEE_READ_KEY).")
        wants = self._api_request("GET", "/admin/api/wants").get("wants", [])
        return [{"id": w.get("title_id"), "title": w.get("title"), "year": w.get("year"),
                 "wanted_format": w.get("wanted_format"), "owned_formats": w.get("owned_formats") or [],
                 "note": w.get("note"), "pushed_to": w.get("pushed_to") or [],
                 "target_price": w.get("target_price"), "offer": self._offer(w.get("offer"))} for w in wants]

    # The eBay listing fields of a want's offer (public listing details only); anything else the API carries stays.
    OFFER_KEYS = ("found", "listing_title", "url", "item_price", "shipping_price", "total_price", "condition",
                  "ships_from", "checked_at", "meets_target")

    @classmethod
    def _offer(cls, offer):
        return {k: offer.get(k) for k in cls.OFFER_KEYS} if isinstance(offer, dict) else None

    def want_movie(
        self,
        title_id: Optional[int] = None,
        tmdb_id: Optional[int] = None,
        format: Optional[str] = None,
        note: Optional[str] = None,
        target_price: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Put a movie on the wish list (a title not in Matinee is created with no copies). target_price is left out
        of the request when None, so the server keeps whatever target is stored."""
        if (title_id is None) == (tmdb_id is None):
            raise MatineeError("Pass exactly one of title_id or tmdb_id.")
        payload: Dict[str, Any] = {"title_id": title_id} if title_id is not None else {"tmdb_id": tmdb_id}
        if format:
            payload["format"] = format
        if note:
            payload["note"] = note
        if target_price is not None:
            payload["target_price"] = target_price
        d = self._api_request("POST", "/admin/api/wants", payload)
        want = d.get("want") or {}
        year = f" ({d.get('year')})" if d.get("year") else ""
        wanted = want.get("wanted_format")
        target = want.get("target_price")
        watching = f", with a target price of ${target:,.2f} shipping included" if target is not None else ""
        return {"id": d.get("id"), "title": d.get("title"), "year": d.get("year"), "owned": d.get("owned"),
                "wanted_format": wanted, "note": want.get("note"), "target_price": target,
                "summary": f"{d.get('title')}{year} is on the wish list for {wanted or 'any format'}{watching}."}


# The one line that names play_on_tv: only the `all` level registers it, so the other levels drop it.
_PLAY_LINE = ('- "Put on Brooklyn", "play Heat on the TV": find the id with search_collection, then call '
              'play_on_tv(title_id=...). It turns the TV on and logs a watch. A film with a Fandango at Home link plays '
              'there. Otherwise a film that can play on YouTube and from a disc answers with the two choices and plays '
              'nothing: ask which, then call again with mode="youtube" or mode="disc". For a disc, say where it is '
              'shelved from the answer.\n')
SERVER_INSTRUCTIONS = """\
Matinee is the family's own collection of physical discs and digital copies.
- Recommend only what get_recommendations or search_collection return. Use search_tmdb only when the user asks about movies they do not own.
- "Kids' night" or "something the kids can watch": call get_recommendations(max_cert="PG-13") unless the user names a rating. Unrated films are left out whenever max_cert is set.
- "What's next in the series we're watching": mode="next_in_franchise". "Let's start a new series": mode="start_franchise".
- Any word for the children, such as "the kids": audience="kids". "Us two", "date night": audience="adults". A named person: audience="Alex". After watching, pass attendees to log_watch only when someone was missing. \
If a tool answers that no people are set up, repeat the call without audience.
- After a pick, "where is it?": call where_is(title). After watching: call log_watch, then rate_movie if the user gives a rating.
- log_watch with no attendees records only the adults for an R or NC-17 movie (and for a watch over ten years ago): pass attendees to name the kids if they watched. PG-13 and anything lower records everyone.
- "What do we want to buy" or "what is on the wish list": call get_wishlist. A movie can be wanted in a format the family does not own yet even when another format is owned.
- "Pick something" with nothing else to go on: call get_recommendations with no mode; it uses the family's Watch Soon list first. \
Near a holiday, call get_lists and pass in_season=true when a list is in season; list="Christmas" picks from one list.
- "Add it to Watch Soon" or "save it for later": set_list_membership(list="Watch Soon", title_id=..., on=true).
- "Everything I own on Movies Anywhere", "what is on Shelf 2", "list my 4K discs", "my whole collection as a CSV": \
call list_copies(service=, location=, format=, kind=), not repeated search_collection or get_movie calls. \
Keep calling with next_offset until it is null before saying the list is complete.
- "What did we watch in November?", "when did we last watch Elf?", "which nights did we have a movie": call watch_calendar(month="2026-11"). \
It lists only watches with an exact date; one logged as "1-2 Years ago" has no day and is not there.
""" + _PLAY_LINE
# For build_server(writes=False): the remote read-only service has no log_watch or rate_movie to point at.
READONLY_INSTRUCTIONS = SERVER_INSTRUCTIONS.replace(
    " After watching: call log_watch, then rate_movie if the user gives a rating.", "").replace(
    " After watching, pass attendees to log_watch only when someone was missing.", "").replace(
    "- log_watch with no attendees records only the adults for an R or NC-17 movie (and for a watch over ten years "
    "ago): pass attendees to name the kids if they watched. PG-13 and anything lower records everyone.\n", "").replace(
    '- "Add it to Watch Soon" or "save it for later": set_list_membership(list="Watch Soon", title_id=..., on=true).\n',
    "").replace(_PLAY_LINE, "")
# Said at the levels that lack tools, in words that name none of them.
_NO_WRITES_NOTE = ("- This connection is read-only: it cannot log watches, rate movies, change lists or add titles. "
                   "For those, tell the user to use the Matinee app.\n")
_LOG_ONLY_NOTE = ("- This connection can log watches and ratings and change lists but cannot add movies or copies; "
                  "a title they do not own has to be added in the Matinee app.\n")


def instructions_for(writes) -> str:
    """Server instructions that only mention tools registered at this write level."""
    level = _level(writes)
    if level == "all":
        return SERVER_INSTRUCTIONS
    if level == "log":
        return SERVER_INSTRUCTIONS.replace(_PLAY_LINE, "") + _LOG_ONLY_NOTE
    return READONLY_INSTRUCTIONS + _NO_WRITES_NOTE


def _make_server(instructions: str = SERVER_INSTRUCTIONS):
    """Build the FastMCP server; older mcp releases may not accept instructions=."""
    if not FastMCP:
        return None
    extra = {"request_state_security": mcp_remote.request_state_security()} if _TIERED else {}
    try:
        return FastMCP("matinee", instructions=instructions, **extra)
    except TypeError:
        return FastMCP("matinee")


_default_client = MatineeClient()

WRITE_TOOLS = ("rate_movie", "log_watch", "add_movie", "want_movie", "set_list_membership", "play_on_tv")
# What each tool is, for mcp_remote's @tier: "read" changes nothing; "everyday" writes to the collection. An
# automated caller (an Access service token) gets only MCP_AUTOMATION_TIERS (default read,power-off), so it can
# read but never write, whatever the write level. Matinee has no "power-off" or "costly" tool.
TOOL_TIERS: Dict[str, str] = {
    **{name: "read" for name in ("search_collection", "get_movie", "where_is", "get_recommendations",
                                 "get_collection_stats", "list_people", "get_lists", "get_list", "list_copies",
                                 "search_tmdb", "get_wishlist", "watch_calendar")},
    **{name: "everyday" for name in WRITE_TOOLS},
}
# Which write tools each level registers. "log" is what the phone needs to log a movie night: it can record a
# watch and a rating and put a title on Watch Soon, but cannot import titles (add_movie spends TMDB quota and adds
# copies; want_movie can create a title too, so it is at "all" only).
WRITE_LEVELS: Dict[str, Tuple[str, ...]] = {
    "none": (),
    "log": ("rate_movie", "log_watch", "set_list_membership"),
    "all": WRITE_TOOLS,
}


def _level(writes) -> str:
    """Normalize build_server's `writes`: True is "all", False is "none", or one of WRITE_LEVELS."""
    if writes is True:
        return "all"
    if writes is False:
        return "none"
    if isinstance(writes, str) and writes in WRITE_LEVELS:
        return writes
    raise ValueError(f"writes must be True, False or one of {sorted(WRITE_LEVELS)}, not {writes!r}")


def search_collection(
    query: str = "",
    genre: Optional[str] = None,
    medium: Optional[str] = None,
    format: Optional[str] = None,
    watched: Optional[str] = None,
    min_rating: Optional[float] = None,
    limit: int = 20,
    unseen_by: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Search the movie collection by title, genre, medium (physical/digital), format, watched status, or rating.
    unseen_by: only titles none of these people has seen; same grammar as get_recommendations' audience
    ("kids", "adults", "everyone", or names such as "Alex,Riley")."""
    return _default_client.search_collection(
        query=query,
        genre=genre,
        medium=medium,
        format=format,
        watched=watched,
        min_rating=min_rating,
        limit=limit,
        unseen_by=unseen_by,
    )


def get_movie(title_id: int) -> Dict[str, Any]:
    """Get full details for a movie in the collection including physical/digital copies, user rating, and watch history.
    Each watch lists who was there (attendance, attendees); seen_by and not_seen_by name the family members who
    have and have not seen it (empty when no people are set up)."""
    return _default_client.get_movie(title_id)


def where_is(title: str) -> Dict[str, Any]:
    """Find where physical copies of a movie are stored (shelf/cabinet/room) or which digital services host it.
    Each copy has an edition (such as Steelbook) when it has one, and the summary says it."""
    return _default_client.where_is(title)


def get_recommendations(
    mode: Optional[Literal["forgotten_gems", "never_watched", "quick_picks", "genre_mood",
                           "next_in_franchise", "start_franchise", "watch_soon"]] = None,
    genre: Optional[str] = None,
    medium: Optional[Literal["physical", "digital"]] = None,
    max_runtime: Optional[int] = None,
    min_rating: Optional[float] = None,
    max_cert: Optional[Literal["G", "PG", "PG-13", "R", "NC-17"]] = None,
    limit: int = 5,
    random: bool = False,
    audience: Optional[str] = None,
    list: Optional[str] = None,
    in_season: bool = False,
) -> Dict[str, Any]:
    """Pick movies to watch from the family's own collection (movie night, "what should we watch",
    kids' night, family-friendly, sequel, next in the series, start a franchise, quick short movie).
    <use_case>
    - No mode: Matinee picks from the family's Watch Soon list first and falls back to forgotten_gems; the
      answer's `mode` says which ran. mode=watch_soon: only Watch Soon (unseen first, then oldest added).
    - list="Christmas" (a name or id from get_lists): only titles on that list, with any mode.
    - in_season=true: only titles on lists in season today (Christmas from Nov 25, Halloween in October...).
    - mode=next_in_franchise: next unwatched owned film in each series someone has started (one per series)
    - mode=start_franchise: first film of an owned series (2+ films) nobody has started
    - max_cert=G|PG|PG-13|R|NC-17: rating cap; works with any mode. For "kids" with no rating named, use PG-13.
    - audience=kids|adults|everyone or names ("Alex,Riley"): pick for who is watching. Titles anyone in the audience
      has seen are left out (franchise modes: the next film nobody in it has seen). Results carry seen_by. Call
      list_people to see who is set up.
    - forgotten_gems, never_watched, quick_picks (≤95 min default), genre_mood as before
    </use_case>
    <important_notes>
    - Films with no US rating (NR/unrated/unknown) are EXCLUDED whenever max_cert is set.
    - Franchise modes choose the next film first, then apply filters: if the next Harry Potter is
      PG-13 and max_cert=PG, that series yields nothing rather than skipping ahead.
    - An empty result includes a `hint` with what to try next; follow it instead of telling the
      user nothing matched.
    - Each result has `id`; pass it to get_movie or where_is for the shelf location.
    </important_notes>
    """
    return _default_client.get_recommendations(
        mode=mode,
        genre=genre,
        medium=medium,
        max_runtime=max_runtime,
        min_rating=min_rating,
        max_cert=max_cert,
        limit=limit,
        random=random,
        audience=audience,
        list=list,
        in_season=in_season,
    )


def get_lists() -> Dict[str, Any]:
    """The family's lists: Watch Soon (what they plan to watch next) and seasonal or custom lists such as
    Christmas or Halloween, each with its season window (MM-DD, may wrap the year), whether it is in season today
    (America/Los_Angeles) and how many titles it holds. Use a list's name with get_list or get_recommendations."""
    return _default_client.get_lists()


def watch_calendar(month: Optional[str] = None) -> Dict[str, Any]:
    """What the family watched, day by day, for one month: month is "YYYY-MM" (omit it for this month). Returns
    {"month", "today", "days": {"2026-11-14": [{"title_id", "title", "year"}]}}; days with no watch are absent.
    Only watches with an exact date are listed (one logged as "1-2 Years ago" has no real day). Notes and who
    watched are not included."""
    return _default_client.watch_calendar(month)


def get_list(list: str) -> Dict[str, Any]:
    """One list's titles (by list name or id), oldest added first, with year, formats, whether they are owned and,
    when available, seen_by (who has seen each)."""
    return _default_client.get_list(list)


def list_copies(
    kind: Optional[Literal["physical", "digital"]] = None,
    format: Optional[str] = None,
    service: Optional[str] = None,
    location: Optional[str] = None,
    shape: Literal["copy", "title"] = "copy",
    output: Literal["rows", "csv"] = "rows",
    limit: int = 300,
    offset: int = 0,
) -> Dict[str, Any]:
    """List what the family owns, with the service, format and shelf of every copy, in one call: "everything on
    Movies Anywhere", "what is on Shelf 2", "all my 4K discs", "my whole collection as a CSV". Use this instead of
    searching and calling get_movie once per title.
    <use_case>
    - Filters combine with AND; leave one out for no filter. kind: physical or digital. format: 4K UHD, Blu-ray,
      3D Blu-ray, DVD, VHS, Digital 4K, Digital HD or Digital SD. service: Movies Anywhere, Apple TV, Fandango at Home,
      Amazon, Google Play, Plex/Jellyfin or Other. location: a shelf id or a path such as "Family Room › Media
      Cabinet"; it includes everything shelved below it.
    - shape="copy" (default): a row per copy: title_id, title, year, kind, format, service, edition, location_path.
      shape="title": a row per title: title_id, title, year, copies, formats, services, locations and where
      ("4K UHD Steelbook @ Family Room › Media Cabinet › Shelf 1; Digital HD @ Movies Anywhere"). A title row
      covers only the copies that match the filters.
    - output="rows" (default) returns rows; output="csv" returns the same page as CSV text in `csv`, with the header
      row on the first page (offset 0) only, so pages join by concatenation. Hand the text to the user as it is.
    </use_case>
    <important_notes>
    - The answer is one page: total counts every match, returned is this page, next_offset is where the next page
      starts. Call again with offset=next_offset until next_offset is null before saying the list is complete.
      limit is 1 to 1000 (default 300).
    - An empty page carries a `hint` with the valid kinds, formats, services and locations; follow it.
    - Never returns a copy's code status, purchase date or price, even to a keyed client; get_movie has those.
    </important_notes>
    """
    return _default_client.list_copies(kind=kind, format=format, service=service, location=location, shape=shape,
                                       output=output, limit=limit, offset=offset)


def set_list_membership(list: str, title_id: int, on: bool = True) -> Dict[str, Any]:
    """Put a movie on a list (on=true) or take it off (on=false), for example list="Watch Soon". Watching a movie
    with a date takes it off Watch Soon by itself; seasonal lists keep their movies."""
    return _default_client.set_list_membership(list, title_id, on=on)


def list_people() -> List[Dict[str, Any]]:
    """List the family members Matinee knows (id, name, kind adult/kid, color, active). Use it to resolve a name
    before passing audience, unseen_by or attendees."""
    return _default_client.list_people()


def get_collection_stats() -> Dict[str, Any]:
    """Get summary statistics for the collection: total movies, formats, watch coverage, and ratings
    (rating_stats.distribution: how many movies have each family score, for example how many are rated 10)."""
    return _default_client.get_collection_stats()


def rate_movie(title_id: int, rating: Optional[float]) -> Dict[str, Any]:
    """Set, update, or clear a movie's personal rating (0.0 to 10.0 in 0.5 steps, or null/None to clear)."""
    return _default_client.rate_movie(title_id, rating)


def log_watch(
    title_id: int,
    watched_date: Optional[str] = None,
    notes: Optional[str] = None,
    watched_at: Optional[str] = None,
    attendees: Optional[List[str]] = None,
    date_bucket: Optional[Literal["past_year", "1_2_years", "2_5_years", "5_10_years", "over_10_years",
                                  "unknown"]] = None,
) -> Dict[str, Any]:
    """Record a watch event with an optional ISO date (YYYY-MM-DD; omit or pass null for dateless/historical watch) and optional notes.
    date_bucket: for a watch with no exact date, roughly how long ago ("over_10_years" = more than ten years ago).
    attendees: names of who watched; omit it when the default is right. With no attendees, an R or NC-17 movie records
    only the adults (pass attendees to name the kids if they watched), and so does a watch over ten years ago
    (date_bucket="over_10_years", or a watched_date more than ten years back); a PG-13 movie and anything rated lower
    records everyone."""
    return _default_client.log_watch(title_id, watched_date=watched_date, notes=notes, watched_at=watched_at,
                                     attendees=attendees, date_bucket=date_bucket)


def play_on_tv(title_id: int, mode: Optional[Literal["fandango", "youtube", "disc"]] = None) -> Dict[str, Any]:
    """Put an owned film on the Family Room TV (it turns the TV on) and log today's watch. title_id comes from
    search_collection or where_is. mode: "fandango", "youtube" or "disc"; leave it out to let Matinee choose. With no
    mode, a film with a Fandango at Home link plays there; otherwise a film that can play only one way plays that
    way, and one that can play on YouTube and from a disc plays nothing and answers
    {"played": false, "choices": ["youtube", "disc"], "message", "disc"}: ask which, then call again with that mode.
    Pass mode="youtube" or "disc" only when the user asks for that way.
    A disc answer lists where the disc is shelved (disc[].line). Who watched is decided by Matinee from the film's
    rating (everyone for PG-13 and below, the adults for R); there is nothing to pass. Needs a Matinee key that can
    write, and Play on TV set up on the Matinee host; otherwise the answer is the reason."""
    return _default_client.play_on_tv(title_id, mode=mode)


def search_tmdb(query: str) -> List[Dict[str, Any]]:
    """Search TMDB for movies not yet in the collection (or to add additional copies)."""
    return _default_client.search_tmdb(query)


def add_movie(
    tmdb_id: int,
    kind: str = "physical",
    format: str = "Blu-ray",
    service: Optional[str] = None,
) -> Dict[str, Any]:
    """Import a movie from TMDB into the collection with copy details (kind='physical'|'digital')."""
    return _default_client.add_movie(tmdb_id, kind=kind, format=format, service=service)


def get_wishlist() -> List[Dict[str, Any]]:
    """List the movies the family wants to buy (the wish list), newest first: title, year, the format wanted
    (null = any copy), the formats already owned, a note, the names of whose Wish Lists app list it was
    pushed to, and the target price in dollars with shipping included (null = no target set). `offer` is the
    cheapest matching eBay listing from the last price check (null = not checked yet; found false = nothing
    matched): its title, link, price, shipping, total, condition, where it ships from, when it was checked, and
    meets_target. Needs a Matinee key; a want is private to the family."""
    return _default_client.get_wishlist()


def want_movie(
    title_id: Optional[int] = None,
    tmdb_id: Optional[int] = None,
    format: Optional[Literal["4K UHD", "Blu-ray", "3D Blu-ray", "DVD", "VHS", "Digital 4K", "Digital HD",
                              "Digital SD"]] = None,
    note: Optional[str] = None,
    target_price: Optional[float] = None,
) -> Dict[str, Any]:
    """Put a movie on the wish list. Pass exactly one of title_id (a movie Matinee already has) or tmdb_id (from
    search_tmdb; the title is created with no copies). format is the format wanted; leave it out for any copy.
    note is up to 140 characters. target_price is the most the family will pay, in dollars with shipping included
    (more than 0, at most 999.99, two decimals); it needs a physical format (not Digital, not leaving format out),
    and leaving it out keeps the target already stored. A title has one want: calling again replaces it. Adding a
    copy of that format later ends the want. Pushing it to a person's list in the Wish Lists app is done in the
    Matinee app."""
    return _default_client.want_movie(title_id=title_id, tmdb_id=tmdb_id, format=format, note=note,
                                      target_price=target_price)


def resource_stats() -> str:
    """Collection statistics summary."""
    stats = _default_client.get_collection_stats()
    return json.dumps(stats, indent=2)


def resource_recommendations() -> str:
    """Current top recommended movies from the collection."""
    recs = _default_client.get_recommendations(limit=5)   # Matinee's default: Watch Soon, then forgotten gems
    return json.dumps(recs, indent=2)


def prompt_what_to_watch(mood: str = "", max_runtime: int = 0, kids: bool = False) -> str:
    """Suggest a curated movie night lineup based on mood, genre, or time constraints."""
    instructions = [
        "You are helping the family choose a movie to watch tonight from their personal collection.",
        "1. Use `get_recommendations` or `search_collection` to check available movies.",
    ]
    if mood:
        instructions.append(f"{len(instructions)}. Prioritize movies matching the mood or genre '{mood}'.")
    if max_runtime > 0:
        instructions.append(f"{len(instructions)}. Ensure suggested movies do not exceed {max_runtime} minutes.")
    instructions.append(f"{len(instructions)}. Present 2-3 distinct choices with format (e.g. 4K UHD vs Blu-ray) and reason why they fit.")
    if kids:
        instructions.append(
            f'{len(instructions)}. This is a kids\' night: call `get_recommendations` with max_cert="PG-13" and tell the '
            "family that unrated films were left out."
        )
    return "\n".join(instructions)


def prompt_log_movie_night(movie_title: str = "") -> str:
    """Prompt to help log and rate a movie that was just watched."""
    return (
        f"Let's log the movie that was just watched: '{movie_title or 'movie'}'.\n"
        "1. Use `search_collection` to find the exact movie ID.\n"
        "2. Ask the user for their rating (0.0 to 10.0 in 0.5 steps) and any notes/impressions.\n"
        "3. Use `rate_movie` and `log_watch` to update Matinee."
    )


def build_server(*, writes=True):
    """Build a MCP server. `writes` is True (all eighteen tools), False (the twelve read tools) or a level from
    WRITE_LEVELS: "none", "log" (adds rate_movie, log_watch and set_list_membership: fifteen tools) or "all" (adds
    add_movie, want_movie and play_on_tv: eighteen).
    Anything else raises ValueError.

    Tool functions are module-level and read _default_client at call time.
    """
    level = _level(writes)
    server = _make_server(instructions_for(level))
    if not server:
        return None

    def register(fn):
        # The tier is what a service token (an automated caller) may do: see mcp_remote's docstring. Local
        # (stdio) callers and people may use every tier. Wrapped here, not on the function, so tests and
        # other Python callers still call the plain function.
        tool_fn = mcp_remote.tier(TOOL_TIERS[fn.__name__])(fn) if _TIERED else fn
        server.tool(**_annotation_kwargs(FastMCP, fn.__name__))(tool_fn)

    for fn in (search_collection, get_movie, where_is, get_recommendations, get_collection_stats, list_people,
               get_lists, get_list, list_copies, search_tmdb, get_wishlist, watch_calendar):
        register(fn)
    for fn in (rate_movie, log_watch, add_movie, want_movie, set_list_membership, play_on_tv):
        if fn.__name__ in WRITE_LEVELS[level]:
            register(fn)
    server.resource("matinee://stats")(resource_stats)
    server.resource("matinee://recommendations")(resource_recommendations)
    server.prompt("what_to_watch")(prompt_what_to_watch)
    if level != "none":  # log_movie_night names rate_movie and log_watch
        server.prompt("log_movie_night")(prompt_log_movie_night)
    return server


# FastMCP Server Instance
mcp = build_server()


def main():
    if not mcp:
        print("MCP SDK not installed. Please install with: pip install mcp", file=sys.stderr)
        sys.exit(1)
    mcp.run()


if __name__ == "__main__":
    main()
