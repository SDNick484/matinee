# Model Context Protocol (MCP) Server Setup Guide

Matinee includes a full-featured **Model Context Protocol (MCP)** server (`mcp_server.py`) that connects AI assistants—such as **Claude Desktop** and **Antigravity**—directly to your family movie collection with secure read and write capabilities.

---

## 1. Prerequisites & Authentication

### 1.1 Enable Headless API Authentication in Matinee
Matinee has two keys for headless clients (`Authorization: Bearer <key>` or `X-API-Key: <key>`):

| Key | Can | Use it for |
|-----|-----|------------|
| `MATINEE_API_KEY` | read and write everything under `/admin/api` | write tools (`rate_movie`, `log_watch`, `set_list_membership`, `add_movie`, `want_movie`, `play_on_tv`), scripts that change data; the remote `matinee-mcp` service at write level `log` or `all` |
| `MATINEE_READ_KEY` | `GET` under `/admin/api` only; any other method answers `403 {"error": "The read key can only read"}`. Not the barcode lookup `GET /admin/api/upc/<upc>` (UPCitemdb's 100-a-day quota): `403 {"error": "The read key can't look up barcodes."}`. `search_tmdb` works. | assistants that only read; the remote `matinee-mcp` service while it is read-only |

What each kind of caller sees:

| Caller | Ratings, watch dates and counts | Copies' `edition` | Watch notes | Copies' `added_by`, `code_status`, `purchased_on`, `price_cents` | Writes |
|--------|------|------|------|------|------|
| Anonymous (`/api`, with `PUBLIC_VIEW=1`) | yes | yes | **no** | **no** | no |
| `MATINEE_READ_KEY` (`/admin/api`) | yes | yes | yes | yes | no |
| `MATINEE_API_KEY` or a signed-in editor (`/admin/api`) | yes | yes | yes | yes | yes |

The installer generates `MATINEE_READ_KEY` (keep it different from `MATINEE_API_KEY`; if both are equal Matinee
ignores the read key). To allow write operations from your AI assistant, also configure a secret `MATINEE_API_KEY`.
With only `MATINEE_READ_KEY` set, `mcp_server.py` reads through `/admin/api` (notes included) and its write tools
are refused by Matinee. With neither key it reads the public `/api`, which has no watch notes.

- **On the Matinee host (Alpine LXC)**:
  Add to `/etc/conf.d/matinee`:
  ```sh
  MATINEE_API_KEY="your-secret-api-token-here"
  ```
  Restart Matinee:
  ```sh
  rc-service matinee restart
  ```

- **In Local Development (`.env`)**:
  ```sh
  MATINEE_API_KEY="your-secret-api-token-here"
  ```

---

## 2. Running Modes

The Matinee MCP server supports two operating modes:

### Mode A: Remote REST Mode (Recommended for Desktop AI)
The MCP server runs locally on your workstation and communicates with Matinee over HTTP/HTTPS using `MATINEE_URL` and `MATINEE_API_KEY`. All operations (reads, TMDB imports, image handling) run via Matinee's secure API.

### Mode B: Direct SQLite Read Acceleration (Co-located / Local Host)
When the MCP server runs on the same machine/container as Matinee, setting `MATINEE_DB_PATH` accelerates catalog queries and statistics by reading directly from SQLite in read-only mode, while routing writes through `MATINEE_URL`.

Direct SQLite mode now matches REST behaviour in three places: `search_collection` matches every word of the query independently, accent-insensitively and with LIKE wildcards escaped ("knight dark" and "amelie" both find their films); `get_movie` copies carry `location_id` and a `location_path` breadcrumb such as `Family Room › Shelf 1`; and `where_is` returns the matched title's `id` when `found` is true, in both modes. Copies also carry `edition` (for example `Steelbook`; `null` when none) in both modes, and on a database older than schema v10 it is `null` rather than an error. Direct SQLite mode never reads a copy's editor-only `code_status`, `purchased_on` or `price_cents`: the Ask feature runs on it and sends tool results to Anthropic's API, so those three come only through the keyed `/admin/api` path (REST mode with `MATINEE_READ_KEY` or `MATINEE_API_KEY`).

---

## 3. Client Configuration

### 3.1 Claude Desktop

Open your Claude Desktop configuration file:
- **macOS**: `~/Library/Application Support/Claude/claude_desktop_config.json`
- **Windows**: `%APPDATA%\Claude\claude_desktop_config.json`
- **Linux**: `~/.config/Claude/claude_desktop_config.json`

Add the `matinee` server definition:

```json
{
  "mcpServers": {
    "matinee": {
      "command": "uv",
      "args": [
        "run",
        "--with",
        "mcp",
        "/path/to/movie-tracker/mcp_server.py"
      ],
      "env": {
        "MATINEE_URL": "http://192.168.1.100:8771",
        "MATINEE_API_KEY": "your-secret-api-token-here"
      }
    }
  }
}
```

*Tip: If using virtual environment Python directly without `uv`:*
```json
{
  "mcpServers": {
    "matinee": {
      "command": "/path/to/movie-tracker/.venv/bin/python",
      "args": ["/path/to/movie-tracker/mcp_server.py"],
      "env": {
        "MATINEE_URL": "http://192.168.1.100:8771",
        "MATINEE_API_KEY": "your-secret-api-token-here"
      }
    }
  }
}
```

---

### 3.2 Antigravity

In Antigravity, add the Matinee MCP configuration to your workspace or global settings (e.g. in `.gemini/antigravity/mcp/matinee.json` or through the MCP server panel):

```json
{
  "name": "matinee",
  "command": "python",
  "args": ["mcp_server.py"],
  "env": {
    "MATINEE_URL": "http://127.0.0.1:8771",
    "MATINEE_API_KEY": "your-secret-api-token-here"
  }
}
```

---

## 4. Remote access from the Claude app

The sections above run the server on a workstation over stdio. To use the tools from the Claude app on a phone, from anywhere, Matinee also ships `mcp_http.py`, an always-on service (`matinee-mcp`) on the Matinee host that speaks MCP over Streamable HTTP behind Cloudflare Access.

```
Claude app (Pixel 9) -> Anthropic cloud -> https://mcp.example.com/matinee/mcp
  -> Cloudflare Access (sign-in, OAuth)  -> tunnel route ^/matinee/ -> http://192.168.1.100:8719  (matinee-mcp)
  -> checks the Access JWT again         -> http://127.0.0.1:8771/admin/api/...  (Matinee, with MATINEE_READ_KEY;
                                                                                   MATINEE_API_KEY if writes are on)
```

`stdio` is unchanged: `mcp_server.py` still works exactly as in section 3.

### 4.1 Settings (`/etc/conf.d/matinee`)

The installer adds any missing key and never overwrites one you edited. The file is `chmod 600 root:root`.

| Setting | Default | Meaning |
|---------|---------|---------|
| `MATINEE_MCP_READONLY` | `1` | The master switch. Any value but `0`, `false`, `no` or `off` keeps the service read-only and `MATINEE_MCP_WRITES` is ignored; the service logs a warning when that hides a `log` or `all`. `0` hands the decision to `MATINEE_MCP_WRITES`. Unset or empty: `MATINEE_MCP_WRITES` decides too (`none` when it is also unset), so deleting this line from a host with `WRITES=log` turns writes on. |
| `MATINEE_MCP_WRITES` | `none` (`all` on a host that already had `MATINEE_MCP_READONLY=0`) | Write level, used only while `MATINEE_MCP_READONLY` is `0` (or unset or empty). `none`: the twelve read tools. `log`: also `rate_movie`, `log_watch` and `set_list_membership` (fifteen). `all`: also `add_movie`, `want_movie` and `play_on_tv` (eighteen). An unknown value means `none` (and is logged); unset with `READONLY=0` means `all`, as before. Case and surrounding spaces do not matter. |
| `MCP_HTTP_BIND` | the host's LAN IP | Where `matinee-mcp` listens. It must be the address the tunnel route points at, because `cloudflared` runs in Docker (`127.0.0.1` gives HTTP 502). |
| `MCP_HTTP_PORT` | `8719` | Port. |
| `MCP_HTTP_PATH` | `/matinee/mcp` | Endpoint path. The tunnel does not strip the prefix. |
| `MCP_PUBLIC_HOSTS` | *(required)* | `mcp.example.com`. Without it requests through the tunnel get HTTP 421. |
| `CF_TEAM_DOMAIN` | *(already set for `/admin`)* | Access team domain, shared with the web app. `matinee-mcp` copies it into `CF_ACCESS_TEAM_DOMAIN`, the name the shared `mcp_remote.py` reads; set that only to override. |
| `CF_ACCESS_AUD` | *(required)* | AUD tag of the Access application for `mcp.example.com`. This is **not** `CF_AUD` (the `/admin` app). |
| `MCP_ALLOWED_EMAILS` | *(empty)* | Second gate: only these Access emails may call tools. It applies to people only: a service token has no email claim, and is admitted by `MCP_ALLOWED_SERVICE_TOKENS` instead. |
| `MCP_ALLOWED_SERVICE_TOKENS` | *(empty)* | Access service-token client IDs (the token's Client ID, which ends in `.access`) that may call the MCP endpoint, comma separated. Empty admits none: a service token Access lets through is still refused with HTTP 403. A listed token is an automated caller and may use only the read tools, never `rate_movie`, `log_watch`, `set_list_membership`, `add_movie`, `want_movie` or `play_on_tv`, whatever the write level. Add the token to the Access policy for `mcp.example.com` first (action *Service Auth*). |
| `MATINEE_READ_KEY` | *(generated by the installer)* | Used at write level `none` (the default). The service reads Matinee through `/admin/api` with it, so the read tools see what an editor reads and the public `/api` does not: watch notes, `search_tmdb`, and copies' `added_by` (the editor's Access email), `code_status`, `purchased_on` and `price_cents`, all returned by `get_movie`. It cannot write. The service refuses to start when it is empty. |
| `MATINEE_API_KEY` | *(empty)* | Used at write level `log` and `all` (so only while `MATINEE_MCP_READONLY=0`); the service then refuses to start without it. At `none` the init script keeps it out of the service's environment, and the service refuses to start if it is there anyway, because this key can write. |

`GET /healthz` and `GET /matinee/mcp/healthz` answer before any auth check (200, or 503 while Matinee itself is down), so a monitor behind Access can probe the second one through the tunnel without a token: it only reaches the `/matinee/` route.

The service starts only when `CF_ACCESS_AUD`, `MCP_PUBLIC_HOSTS` and the key for its write level (`MATINEE_READ_KEY` at `none`, `MATINEE_API_KEY` at `log` and `all`) are set. It also refuses to start on a non-loopback address without the Access settings. `MATINEE_DB_PATH` is ignored there: it never opens the database.

The `mcp` Python package is not an Alpine `py3-*` package, so this one service has a pip venv (`/opt/matinee-mcp/venv`, pins in `requirements-mcp.txt`). Flask and the rest of the app stay apk-only. If `pip` cannot reach PyPI the installer prints a warning, skips `matinee-mcp`, and installs Matinee as usual.

### 4.2 Tunnel and Cloudflare

In the tunnel's published application routes add:

| Field | Value |
|-------|-------|
| Hostname | `mcp.example.com` |
| Path | `^/matinee/` |
| Service | `http://192.168.1.100:8719` |
| HTTP Host header override | unset |

The Access application for `mcp.example.com` is the one the other MCP servers already use (Managed OAuth on, path empty). Check that no other Access app or Bypass policy covers a path under `/matinee`, and copy its AUD tag into `CF_ACCESS_AUD`.

### 4.3 Connect the Claude app

In Claude, open **Customize > Connectors > Add custom connector**, enter `https://mcp.example.com/matinee/mcp`, choose **Sign in now**, and sign in through Cloudflare Access. *Unverified until the first deployment: whether the Android app can add the connector itself or it must be added on claude.ai or Desktop first (it then appears on the phone).* For Claude Code: `claude mcp add --transport http matinee https://mcp.example.com/matinee/mcp`.

Ask "Where is Paddington 2?" and the answer is `Paddington 2 (2017): Blu-ray at Family Room › Media Cabinet › Shelf 2`.

Check that the endpoint refuses anonymous calls (from any machine):

```sh
curl -si -X POST https://mcp.example.com/matinee/mcp \
  -H 'content-type: application/json' -H 'accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}' | head -5
# expect: HTTP 401 with a www-authenticate header from Access. Any 200 is a failure.
```

Straight to the origin (no Access header) the service answers `403 {"error": "forbidden"}`, and `GET /healthz` answers `{"status": "ok"}` only while Matinee itself is healthy. When there is a COMMIT file beside the venv (`/opt/matinee-mcp/COMMIT`), the body also carries `commit` and `repo` (what is running). The installer writes it after a plain install; on a host where ha-deploy deploys the app, the init script copies it from the release in `/opt/matinee/current` at each start.

### 4.4 Turning on write tools

By default the phone can search, look up shelves, read watch notes, get recommendations and search TMDB, but not change anything (`rate_movie`, `log_watch`, `set_list_membership`, `add_movie`, `want_movie` and `play_on_tv` are not even listed, and the service only holds the read key). `MATINEE_MCP_WRITES` picks how much more:

| Level | Tools added | Key the service holds |
|-------|-------------|-----------------------|
| `none` (default) | none: twelve read tools (including `get_wishlist`, `list_copies` and `watch_calendar`) | `MATINEE_READ_KEY` |
| `log` | `rate_movie`, `log_watch`, `set_list_membership` (fifteen tools) | `MATINEE_API_KEY` |
| `all` | `rate_movie`, `log_watch`, `set_list_membership`, `add_movie`, `want_movie`, `play_on_tv` (eighteen tools) | `MATINEE_API_KEY` |

To log movie nights from the phone without letting the model import titles, use `log`:

```sh
vim /etc/conf.d/matinee          # MATINEE_MCP_READONLY=0, MATINEE_MCP_WRITES=log, and a non-empty MATINEE_API_KEY
rc-service matinee-mcp restart
```

Then tell the Claude app "Log that we watched Paddington 2 tonight, 8.5". It finds the title with `where_is` (id 214 in these examples), calls `log_watch` (Matinee receives `POST /admin/api/titles/214/watches` with `{"watched_date": "2026-11-10"}`) and `rate_movie` (`PUT /admin/api/titles/214/rating` with `{"rating": 8.5}`). If it tries `add_movie` it gets `Unknown tool: add_movie` and nothing reaches Matinee. Use `all` when you also want it to import titles (`add_movie` spends TMDB quota and adds a copy) or to add to the wish list (`want_movie` can create a title from TMDB too). `play_on_tv` is at `all` only as well: it turns the TV on.

`MATINEE_MCP_READONLY=1` always wins: with `READONLY=1` and `WRITES=log` the service stays read-only and writes `MATINEE_MCP_WRITES=log ignored: MATINEE_MCP_READONLY=1 keeps the service read-only` to `/var/log/matinee-mcp.log`. The installer writes `READONLY=1` on every host, so unlocking `log` takes both lines above.

At `log` and `all` the service holds `MATINEE_API_KEY`, which can do everything under `/admin/api`, including deleting titles. The tool list limits what the model can ask for, not what a compromised process could do. A restart drops MCP sessions; the Claude app starts a new one on its next request.

### 4.5 Rollback

| Goal | Action |
|------|--------|
| Stop remote access now | `rc-service matinee-mcp stop` (and `rc-update del matinee-mcp`). The web app is unaffected. |
| Remove public exposure | Delete the `^/matinee/` tunnel route and the connector in Claude. |
| Writes off | `MATINEE_MCP_READONLY=1`, `rc-service matinee-mcp restart`. |
| Keep logging, stop imports | `MATINEE_MCP_WRITES=log`, `rc-service matinee-mcp restart`. |
| API key leaked | New `MATINEE_API_KEY` in `/etc/conf.d/matinee`, then `rc-service matinee restart && rc-service matinee-mcp restart`. |
| Read key leaked | New value: `sed -i "s/^MATINEE_READ_KEY=.*/MATINEE_READ_KEY=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')/" /etc/conf.d/matinee`, then `rc-service matinee restart && rc-service matinee-mcp restart`. |

---

## 5. Available MCP Capabilities

### 5.1 Read Tools
- **`search_collection`**: Search movies by title text, genre, physical/digital medium, format (e.g. `4K UHD`, `Blu-ray`), watch status (`watched`/`unwatched`), minimum user rating, or `unseen_by` (same grammar as `audience`: only titles none of those people has seen, such as `unseen_by="kids"`).
- **`get_movie`**: Retrieve complete metadata for a title, including physical copies (each with its `edition`, and with `code_status`, `purchased_on` and `price_cents` when the server is read through `/admin/api`), digital storefronts, family user rating, full watch log history, and `custom_poster` (true when an editor uploaded their own cover in place of the TMDB poster). Each watch also carries `attendance` (`recorded`, `assumed_everyone` or `assumed_adults`) and `attendees` (names), and the movie carries `seen_by` and `not_seen_by` (names; `not_seen_by` covers active people only). With nobody set up, those lists are empty. On the public `/api` (no key) none of these keys exist. Certification comes back three ways: `certification` is the effective US rating the family sees, `certification_tmdb` is what TMDB reports, and `certification_override` is the editor's value (or null). `lists` names the lists the title is on (`[{"id", "name", "kind", "in_season"}]`).
- **`get_recommendations`**: Pick movies from the family's own collection. Parameters: `mode`, `genre`, `medium` (`physical`/`digital`), `max_runtime`, `min_rating`, `max_cert` (`G`, `PG`, `PG-13`, `R`, `NC-17`), `audience` (see below), `list`, `in_season`, `limit`, and `random`. **With no `mode`** Matinee tries `watch_soon` with every other filter and, when that finds nothing, runs `forgotten_gems` (or `genre_mood` when `list` or `in_season` is given); the answer's `mode` says which ran. Older Matinee servers default to `forgotten_gems`. Modes:
  - `watch_soon`: Owned titles on the Watch Soon list, unseen ones (by the audience, when one is given) first, then the oldest added. *Paddington 2* added on Nov 1 comes before *Spirited Away* added on Nov 2, and a title someone already watched drops below both.
  - `forgotten_gems`: Rated $\ge 8.0$ and unviewed for $> 12$ months.
  - `never_watched`: Unwatched movies ranked by TMDB rating.
  - `quick_picks`: Short movies under a given runtime limit (default $\le 95$m).
  - `genre_mood`: Mood matching with optional genre, medium, and rating constraints.
  - `next_in_franchise`: The next unwatched owned film in each series someone has started (one per series).
  - `start_franchise`: The first film of an owned series (2+ films) that nobody has started.

  Filtering rules that matter for a kids' night:
  - **Unrated films are excluded whenever `max_cert` is set.** That covers NULL, `NR` and `Unrated`, and titles with no US rating (such as *Kantara*) never appear under any cap.
  - **Franchise modes pick first, then filter.** If the next *Harry Potter* is PG-13 and you ask for `max_cert="PG"`, that series yields nothing rather than skipping ahead to a G-rated entry.
  - **`max_cert` uses the effective rating.** An editor's override wins over the TMDB rating.
  - **`max_cert` is strict.** Any value outside the five above returns a 400 from the API. The MCP schema rejects it before it gets there.
  - **Empty results carry a `hint`.** Follow it (for example, "Try mode=start_franchise") instead of telling the user nothing matched.
  - **`list` restricts any mode to one list** (a name such as `Christmas`, any case, or an id). An unknown name returns an error that names the lists that exist. The answer echoes `"list": {"id", "name"}`.
  - **`in_season=true` restricts to lists in season today** (the date in America/Los_Angeles): on 2026-12-05 a Christmas list (`11-25` to `01-01`) is in season, on 2026-10-15 a Halloween list (`10-01` to `10-31`) is. The answer echoes `"in_season": {"date", "lists"}`; with nothing in season the result is empty and the `hint` lists the seasons. A REST server that ignores `list` or `in_season` (older than lists) is refused with "This Matinee server is too old for lists. Update Matinee." rather than returning an unfiltered pick.
  - **`audience` picks for who is watching.** It takes `everyone`, `adults`, `kids` (the active people of that kind) or a comma list of names, such as `audience="Alice,Paige"`. A title counts as unwatched only if nobody in the audience has seen it; the franchise modes return the next film nobody in the audience has seen. The result carries an `audience` echo (`label` and `people`) and a `seen_by` list of names on every pick, so "Midge has seen it" is visible. An unknown name, or an audience with nobody in it, returns an error that lists who exists.
- **`list_people`**: The family members Matinee knows, as `[{"id", "name", "kind", "color", "active"}]` with `kind` `adult` or `kid`. It is registered at every write level and is read-only. Use it to resolve a name before passing `audience`, `unseen_by` or `attendees`. The read key is enough: it can already read watch notes, and it also sees people and who attended each watch. A database older than schema v9, or one with nobody set up, returns `[]`.
- **`get_lists`**: The family's lists as `{"today": "2026-12-05", "lists": [{"id", "name", "kind", "season_start", "season_end", "in_season", "count"}]}`. `kind` is `watch_soon` (the one built-in list), `seasonal` or `custom`; a window is `MM-DD` to `MM-DD` and may wrap the year. Registered at every write level. A database older than schema v12 (direct mode) returns no lists.
- **`get_list`**: One list by name or id, with its titles oldest added first: `id`, `title`, `year`, `formats`, `owned` (a list may hold a title with no copies; recommendations never pick those) and `added_at`. With a key, or in direct mode, each title also has `seen_by` (names) once people are set up; the public `/api` never has it. Registered at every write level.
- **`watch_calendar`**: What the family watched, day by day, for one month, so "what did we watch in November?" is one call. Parameter: `month` as `YYYY-MM` (omit it for the current month by America/Los_Angeles). It answers `{"month": "2026-11", "today": "2026-11-19", "days": {"2026-11-14": [{"title_id": 41, "title": "The 40-Year-Old Virgin", "year": 2005}, {"title_id": 7, "title": "Elf", "year": 2003}]}}`: days with no watch are absent, a title watched twice on one day appears once, and the first one logged is first. **Only watches with an exact date are listed.** A watch logged by time bucket ("1-2 Years") is stored with an estimated date and never appears, and neither does a watch with no date. Titles, years and dates only: no notes, no who-watched and no watch ids, in every mode and with every key (the same data as the public `GET /api/calendar`). A month that is not `YYYY-MM` is refused with `month must look like 2026-11`. Registered at every write level and read-only. It needs Matinee with `GET /api/calendar`; an older server answers `This Matinee server is too old for watch_calendar. Update Matinee.` After deploying, `rc-service matinee-mcp restart`; the Claude app may need the connector refreshed before it lists the new tool.
- **`list_copies`**: Every copy in the collection with its service, format and shelf, a page at a time, so "list everything I own on Movies Anywhere", "what is on Shelf 2" and "give me my whole collection as a CSV" are one call instead of a search plus a `get_movie` per title. Parameters: `kind` (`physical`/`digital`), `format`, `service`, `location` (a location id or a path such as `Family Room › Media Cabinet`, which includes everything shelved below it), `shape` (`copy`, the default, or `title`), `output` (`rows`, the default, or `csv`), `limit` (1 to 1000, default 300) and `offset`. Filters combine with AND and an unknown value returns the sentence of `GET /api/copies` naming the valid ones. Registered at every write level and read-only. `list_copies(service="Movies Anywhere", limit=2)` answers:

  ```json
  {"total": 118, "offset": 0, "returned": 2, "next_offset": 2, "shape": "copy",
   "rows": [{"title_id": 120, "title": "Paddington 2", "year": 2017, "kind": "digital", "format": "Digital HD",
             "service": "Movies Anywhere", "edition": null, "location_path": null},
            {"title_id": 14, "title": "The Dark Knight", "year": 2008, "kind": "digital", "format": "Digital HD",
             "service": "Movies Anywhere", "edition": null, "location_path": null}]}
  ```

  `total` and `next_offset` are always there: call again with `offset=2` until `next_offset` is `null` before calling the list complete (the server instructions say so). With `shape="title"` each row is one title (`title_id`, `title`, `year`, `copies`, `formats`, `services`, `locations`, `where`) and `total` counts titles; *The Dark Knight* is `{"copies": 2, "formats": "4K UHD; Digital HD", "where": "4K UHD Steelbook @ Family Room › Media Cabinet › Shelf 1; Digital HD @ Movies Anywhere", ...}`. A title row covers only the copies that match the filters, and a title is never split across pages. `output="csv"` returns the same page as `{"total", "offset", "returned", "next_offset", "shape", "csv"}`: the columns are the row keys above, the header row appears only at `offset=0` so pages join by concatenation, there is no BOM, and any text cell that starts with `=`, `+`, `-`, `@`, a tab or a carriage return gets a leading quote. An empty page carries a `hint` listing the valid kinds, formats, services and locations. **Public fields only, in every mode and with every key:** it never returns `code_status`, `purchased_on` or `price_cents`, even when the service holds a key and reads `/admin/api/copies` (the response is cut down to the public keys), because this is a bulk read and Ask sends tool results to Anthropic's API; use `get_movie` for one title's price. It needs Matinee with `GET /api/copies`; an older server answers `This Matinee server is too old for list_copies. Update Matinee.` The CSV leaves out the title columns of the app's own export (`tmdb_id`, `imdb_id`, `certification`, `runtime`, `user_rating`, `watch_count`, `last_watched`, `added_on`) because `/api/copies` does not carry them. After deploying, `rc-service matinee-mcp restart`; the Claude app may need the connector refreshed before it lists the new tool.
- **`get_wishlist`**: The movies the family wants to buy, newest first, as `[{"id", "title", "year", "wanted_format", "owned_formats", "note", "pushed_to", "target_price", "offer"}]`: `wanted_format` is `null` for "any copy", `owned_formats` lists what is already owned (a movie can be wanted on 4K UHD while owned on Digital HD), `pushed_to` names whose Wish Lists app list it was put on and `target_price` is the most the family will pay, in dollars with shipping included (`15.0`; `null` when no target is set, which is always the case for "any copy" and digital formats). `offer` is the cheapest matching eBay listing from the last price check ([price-watch.md](price-watch.md)): `{"found", "listing_title", "url", "item_price", "shipping_price", "total_price", "condition", "ships_from", "checked_at", "meets_target"}`, for example `{"found": true, "listing_title": "The Dark Knight (Ultra HD, Blu-ray, 2008) 4K UHD Art Work Got Wet", "item_price": 9.99, "shipping_price": 4.99, "total_price": 14.98, "condition": "Good", "ships_from": "ZIP 333**", "meets_target": true, …}`. It is `null` until a want with a target has been checked, and `found` is `false` (listing fields `null`) when nothing matched. Prices are US dollars and include shipping; nothing about the seller is carried. It is registered at every write level and is read-only, but a want is private to the family, so it reads `GET /admin/api/wants` with a key (the read key is enough) and never direct SQLite mode; with no key it answers `The wish list is only available with a Matinee key (MATINEE_API_KEY or MATINEE_READ_KEY).` The Wish Lists app's own purchase status is never read.
- **`get_collection_stats`**: Summary counts of physical discs, digital licenses, watch coverage %, family rating averages, and how many titles have each score (`rating_stats.distribution`, highest first).
- **`search_tmdb`**: Search TMDB for movies not yet in the collection.
- **`where_is`**: Where the disc is shelved or which service has it. Each copy carries its `edition`, and the `summary` names it: `The Dark Knight (2008): 4K UHD Steelbook at Family Room › Media Cabinet › Shelf 1`. It never returns a copy's code status, purchase date or price, even to a keyed client; use `get_movie` for those.

### 5.2 Write Tools
The remote service offers these only while `MATINEE_MCP_READONLY=0` and `MATINEE_MCP_WRITES` allows them: `rate_movie`, `log_watch` and `set_list_membership` at `log` and `all`, `add_movie`, `want_movie` and `play_on_tv` at `all` (section 4.4). Over stdio all six are always available.
- **`rate_movie`**: Set, update, or clear personal 0.0–10.0 ratings in 0.5 increments.
- **`set_list_membership`**: Put a title on a list or take it off: `set_list_membership(list="Watch Soon", title_id=214, on=true)` sends `PUT /admin/api/lists/1/titles/214` (`on=false` sends `DELETE`). Both are idempotent. Registered at `log` and `all`, because adding to Watch Soon is a phone task.
- **`log_watch`**: Log a movie watch event with an ISO date (`YYYY-MM-DD`; with no date the watch is recorded as dateless, so pass today's date for a film that was just watched), optional notes, optional `attendees` (a list of names), and an optional `date_bucket` for a watch with no exact date (`past_year`, `1_2_years`, `2_5_years`, `5_10_years`, `over_10_years`, `unknown`). Leave `attendees` out when everyone watched; an empty list is refused by Matinee with a 400. For a watch more than ten years ago (`date_bucket="over_10_years"`, or a `watched_date` more than ten years back) with no `attendees`, Matinee records the adults only ("we saw The Princess Bride ages ago" → Nick and Lauren). With no `attendees`, an R or NC-17 movie also records the adults only (pass the kids' names if they watched); PG-13 and anything lower record everyone (the movie page records PG-13 as adults only, but Claude's kids' night picks go up to PG-13). The tool tells Matinee it was called through Claude with `"source": "mcp"` in the request, and Matinee applies the rule using the movie's certification, your override included.
  A watch with a real `watched_date` (no `date_bucket`) also takes the title off Watch Soon, and the answer says so: `"removed_from": ["Watch Soon"]` (`[]` when it was not there). Seasonal and custom lists never change on a watch.
  `log_watch` never pings Home Assistant, even with today's date: only the web UI's **+ Watched Today** button does (see [home-assistant.md](home-assistant.md)).
- **`add_movie`**: Add a movie from TMDB into the library with physical/digital copy details.
- **`want_movie`**: Put a movie on the wish list: `want_movie(tmdb_id=129, format="4K UHD", note="the Studio Ghibli box")` sends `POST /admin/api/wants` with `{"tmdb_id": 129, "format": "4K UHD", "note": "the Studio Ghibli box"}` and creates *Spirited Away* with no copies if Matinee doesn't have it. Pass exactly one of `title_id` or `tmdb_id`; leave `format` out for "any copy" (a `format` outside Matinee's eight is refused with a 400, as is a note over 140 characters). An optional `target_price` (`want_movie(title_id=12, format="4K UHD", target_price=15)`) is the most the family will pay in dollars, shipping included: more than 0, at most 999.99, at most two decimals, and only with a physical format (4K UHD, Blu-ray, 3D Blu-ray, DVD or VHS), otherwise a 400. Leaving it out keeps the target already stored; the tool cannot clear one, but saving the want in the app with the field blank does, and so does changing the format to Any or a digital one. A title has one want: calling again replaces it. Adding a copy of that format later ends the want. Pushing it to a person's list in the family Wish Lists app stays in the Matinee app. It is registered at `all` only, because it can create titles like `add_movie`.
- **`play_on_tv`**: Start an owned film on the Family Room TV: `play_on_tv(title_id=214, mode="disc")` sends `POST /admin/api/titles/214/play` with `{"mode": "disc"}`, the same route as the play buttons on the movie page, so the TV is turned on and today's watch is logged (once per film per day, with the movie-log event for Home Assistant that **+ Watched Today** sends; who was there follows the film's rating, and the tool sends no `attendees`). **It needs `MATINEE_MCP_WRITES=all`**, a service key that can write (`MATINEE_API_KEY`) and Play on TV set up on the Matinee host (`HA_PLAY_WEBHOOK_URL`, see [home-assistant.md](home-assistant.md)). That webhook stays in Matinee's own environment: the service never holds it and never calls Home Assistant, only Matinee's route. Not read-only and not idempotent (each call starts the TV again), and an automated Access service token cannot call it. `mode` is `fandango`, `youtube` or `disc`. Leave it out and Matinee chooses: a film with a Fandango at Home link plays there at once, whatever else it has (Fandango at Home is the primary way); otherwise a film with one way plays that way, and one with a YouTube link and a disc plays nothing and answers `{"played": false, "choices": ["youtube", "disc"], ...}` so the assistant can ask which. An explicit `mode` plays that way. No answer carries the YouTube or Fandango at Home id, and `get_movie` and `list_copies` leave both out.
  Leave `mode` out when the film plays one way: it plays that way (`"youtube"` for a digital copy with a YouTube link, `"disc"` for a physical copy). When it can play both ways and no `mode` is given, nothing plays and the answer is `{"played": false, "choices": ["youtube", "disc"], "message": "Heat can play on YouTube or from the disc. Which one?", "disc": [...]}`: ask, then call again with the `mode` chosen. A play answers `{"played": true, "mode", "message", "disc", "watch_added"}`; for a disc, `disc` lists each copy's `line` (`4K UHD · Family Room › Media Cabinet › Shelf 2`) so the assistant can say where to find it. The YouTube id is never in an answer. A film that can't play, Play being off (`Play on TV isn't set up.`) and Home Assistant not taking the request (`Couldn't reach the TV. Heat wasn't started.`) come back as Matinee's own sentence; with a read key or no key the tool says it can't play.

### 5.3 Resources
- `matinee://stats`: Live collection overview and metrics in JSON format.
- `matinee://recommendations`: Current top recommended movies from the collection in JSON format (Matinee's default: Watch Soon first, then forgotten gems).

### 5.4 Prompts
- **`what_to_watch`**: Interactive prompt guiding the AI to suggest a tailored movie night lineup based on mood, family preferences, or runtime limits. With `kids=True`, it tells the assistant to call `get_recommendations(max_cert="PG-13")` and to mention that unrated films were left out.
- **`log_movie_night`**: Quick assistant workflow to look up a movie just watched, log personal ratings, and record notes.

### 5.5 People: older servers and public mode

`audience` and `unseen_by` only work against a server that knows about people. An older Matinee ignores them and would return an unfiltered list, so over REST (a key is set) the client first asks `GET /admin/api/people`. If that is a 404, or a recommendations response comes back without the `audience` echo (checked in every REST mode, public included), the tool fails with `This Matinee server is too old to pick for specific people. Update Matinee.` instead of returning a list that looks filtered. Over stdio with `MATINEE_DB_PATH` the same code that the app uses runs against the database directly, so nothing is probed. With no key at all (public `/api`) the client does not probe; Matinee answers 400 `Sign in to pick for specific people.` and that message is the tool error. For example, a service at `https://mcp.example.com` backed by `https://movies.example.com` needs `MATINEE_READ_KEY` for `audience="kids"` to work. In public mode against an older server, `unseen_by` on `search_collection` cannot be detected as ignored, because `/titles` has no echo.

Over REST with a key, the client uses that same `/people` answer to send person ids, not names: `audience="Alice,Paige"` goes out as `audience=4,5`, so names stay out of the Matinee host's access log. `everyone`, `adults`, `kids` and numeric ids go out as given. An unknown name fails before anything is sent, with the server's own wording (`Unknown person: Grandma. People: Nick, Lauren, Midge, Alice, Paige.`), and with nobody set up it fails with `No people are set up yet. Add them under People in Settings.`; the server instructions tell the assistant to repeat the call without `audience` then. `log_watch` with `attendees` against an older server cannot be refused in advance (it has no echo until the watch is saved): when the saved watch comes back without `attendance`, the tool fails with `This Matinee server is too old to pick for specific people. Update Matinee. The watch was logged for everyone.`

### 5.6 Recommendation Recipes

The server instructions map common requests to calls, so most phrasings work without spelling out parameters:

| What the family says | What the assistant calls |
|----------------------|--------------------------|
| "Kids' night" / "something the kids can watch" | `get_recommendations(max_cert="PG-13")` |
| "Kids' night, nothing above PG" | `get_recommendations(max_cert="PG")` |
| "Date night" / "just us two" | `get_recommendations(audience="adults")` |
| "What's next in Harry Potter for Alice and Paige?" | `get_recommendations(mode="next_in_franchise", audience="Alice,Paige")` |
| "Which of our movies have the girls not seen?" | `search_collection(unseen_by="kids")` |
| "What's next in Harry Potter?" | `get_recommendations(mode="next_in_franchise")`, then keep the result whose `collection_name` is the Harry Potter collection |
| "Let's start a new series" | `get_recommendations(mode="start_franchise")` |
| "Something quick, and it has to be a disc" | `get_recommendations(mode="quick_picks", medium="physical")` |
| "Something else" | the same call with `random=true` |

The franchise modes return one pick per series, and there is no collection filter. To answer "what's next in Harry Potter?", the assistant filters the results by `collection_name`.

A typical `next_in_franchise` response, with *Toy Story* watched on 2026-10-31 and *Toy Story 3* owned but unwatched:

```json
{"mode": "next_in_franchise", "count": 1, "results": [{
  "id": 2, "title": "Toy Story 3", "year": 2010, "runtime": 103,
  "certification": "G", "collection_tmdb_id": 10194, "collection_name": "Toy Story Collection",
  "user_rating": null, "tmdb_vote": 7.8, "last_watched": null, "watch_count": 0,
  "formats": ["4K UHD", "Blu-ray"], "genres": ["Animation", "Family", "Comedy"],
  "poster_url": "/images/10193-p342.jpg?v=2026-11-06T08%3A40%3A00Z",
  "poster_file": "10193-p342.jpg",
  "reason": "Toy Story Collection · Next after Toy Story",
  "recommendation_reason": "Toy Story Collection · Next after Toy Story"}]}
```

Pass the `id` to `get_movie` or `where_is` to find the shelf. For `start_franchise` with nothing eligible, the response is `{"mode": "start_franchise", "count": 0, "results": [], "hint": "No unstarted series with 2+ owned films. Try mode=never_watched."}`.
