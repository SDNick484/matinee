# Matinee

> Configuration: every setting is listed with a one-line explanation in [`.env.example`](.env.example).
> In production the settings live in `/etc/conf.d/matinee`. For local development the app also reads a `.env` next to `app.py` (copy `.env.example`); variables already in the environment win.

A self-hosted movie collection web app for physical discs and digital libraries.

Built as a lightweight, phone-first Flask + SQLite single-page web app for Alpine Linux (LXC container or VM on Proxmox).

---

## How It's Organized

Matinee separates the *movie* from the *copies owned*:

- **Title (`titles`)**: One record per movie, uniquely keyed by TMDB id (`tmdb_id`). Holds cached TMDB metadata: title, original release year, runtime, overview, US certification (theatrical preferred), genres, collection/franchise name, vote scores, and local poster/backdrop image cache paths.
- **Copy (`copies`)**: One owned instance of a movie. A title can have multiple copies (e.g. *The Dark Knight* on 4K UHD disc and in Digital HD on Movies Anywhere).
  - `kind`: `physical` or `digital`.
  - `format`: `4K UHD`, `Blu-ray`, `3D Blu-ray`, `DVD`, `VHS` (for physical) or `Digital 4K`, `Digital HD`, `Digital SD` (for digital).
  - `service`: `Movies Anywhere`, `Apple TV`, `Fandango at Home`, `Amazon`, `Google Play`, `Plex/Jellyfin`, `Other` (digital only; physical copies have no service).
  - `edition`: optional free text up to 60 characters (`Steelbook`, `Criterion Collection`, `Extended Edition`), shown next to the format.
  - `code_status`: for a disc with a digital code, `none` (the default), `unredeemed`, `redeemed` or `expired`. Digital copies are always `none`. Editor-only.
  - `purchased_on` and `price_cents`: an optional purchase date and price, entered and shown as dollars (`24.99` is stored as `2499`). Editor-only.

  - `youtube_id`: for a digital copy, the 11-character id of its YouTube page (films owned through Movies Anywhere play there), set by pasting the address into the **YouTube link** field of the copy form (`youtu.be/…`, `youtube.com/watch?v=…` or the bare id; the form shows it back as a full address) or as `youtube_link` on `POST /admin/api/copies` and `PUT /admin/api/copies/<id>`. One id belongs to one copy (a second is a 409 that names the film). Editor-only: the public `/api` never carries it, `GET /admin/api/export.csv` ends with a `youtube_link` column (the full address), and the MCP tools leave it out.
  - `fandango_id`: for a digital copy, the number at the end of its Fandango at Home page (`https://athome.fandango.com/content/browse/details/The-Addams-Family/15429` is `15429`, 1 to 12 digits), set by pasting the address (or the old `www.vudu.com` one, or the bare number) into the **Fandango at Home link** field of the copy form, which sits above **YouTube link** and shows the id back as `https://athome.fandango.com/content/browse/details/title/<id>`, or as `fandango_link` on `POST /admin/api/copies` and `PUT /admin/api/copies/<id>` (it behaves exactly as `youtube_link`). A copy can hold both ids; they are independent. One id belongs to one copy (a second is a 409 that names the film). Editor-only: the public `/api` never carries it, the copy export ends with a `fandango_link` column, and the MCP tools leave it out. A whole list loads in one request: [docs/fandango-links.md](docs/fandango-links.md).

  On the Add and Edit copy forms these four sit under a **More** disclosure, closed on a new copy so the form stays one screen on a phone. Editors also see **Unredeemed digital codes: N** on the Stats page, linking to the grid filtered with `#/?code=unredeemed`.

- **List (`lists`, `list_titles`)**: A named list of titles, such as the built-in Watch Soon or a seasonal Christmas list with a `11-25` to `01-01` window (see [Lists](#lists-watch-soon-and-seasonal-lists)). A list may hold a title with no copies.

Titles without owned copies are retained in the database but do not appear in the public poster grid.

On the Stats page, the Family Ratings card lists each score the family has given (★ 10.0, ★ 9.5, …) with how many titles have it; tapping one opens the grid filtered to exactly that score (`#/?score=10`). Like the ratings themselves, it is public when `PUBLIC_VIEW=1`.

---

## Look & Feel

- **Dark Home-Theater Palette**: Near-black surfaces (`#0b0b0e`, `#16161c`, `#202029`), warm ivory ink (`#f3ead8`, `#b8b0a1`, `#938d80`), cinema-red accent (`#c8272d`), and marquee amber (`#f2b544`).
- **Accessible Contrast**: All text and chip pairings strictly satisfy WCAG AA contrast ($\ge 4.5:1$).
- **Consistent Format Chips**:
  - 4K UHD & Digital 4K: Gold (`#e3b54d`)
  - Blu-ray & 3D Blu-ray: Blue (`#5b9cf0`)
  - DVD & VHS: Slate Gray (`#a3a3ad`)
  - Digital HD & Digital SD: Teal (`#3fc0ad`)
- **Typography**: Bundled variable Figtree typeface (weights 300–900).
- **Phone-First Layout**: The collection is a list that says, for every copy, its format and the shelf or service it is on; a switch turns it into a poster wall. On a phone the filters are sheets and the main button of a page is docked where a thumb reaches; from 1100 px there is a rail with every location, and from 1240 px a title opens beside the list. Nothing scrolls sideways at 360 px or wider.

---

## Install & Upgrade on Alpine Linux (LXC or VM)

Matinee packages into a single self-extracting installer script:

```bash
# 1. Build the installer package
sh installer/build.sh

# 2. Push to container (example with Proxmox pct)
pct push <CT_ID> dist/setup-matinee.sh /root/setup-matinee.sh

# 3. Execute setup
pct exec <CT_ID> -- sh /root/setup-matinee.sh
```

The installer is idempotent and safe to re-run:
- Installs Alpine dependencies (`python3`, `py3-flask`, `py3-gunicorn`, `py3-jwt`, `py3-cryptography`, `sqlite`, `logrotate`).
- Upgrades the app files in `/opt/matinee`.
- Preserves existing database and images in `/var/lib/matinee`.
- Automatically preserves existing configuration in `/etc/conf.d/matinee`.
- Serves text responses gzip-compressed to clients that accept it, and caches the hash-versioned `/static` files for a year, so a returning phone fetches nothing it already has.

**An upgrade can be undone, and the service is down only for the swap.** The installer unpacks the new version beside
the old one and refreshes the `matinee-mcp` venv first, while the old version keeps serving. It then runs
`matinee-backup pre-upgrade` (the new copy of the script, from the package, so a host with an older script is covered
too; if the backup fails the installer stops with nothing changed), stops the services, swaps the directories, starts
Matinee and waits for `/healthz`. If any step after the stop fails, or the new version does not answer, the installer
puts `/opt/matinee.old` back, starts the services again and exits non-zero. The previous version stays in
`/opt/matinee.old` until the next upgrade. A fresh install has no previous version and takes the usual first backup.

To roll back by hand after a good-looking upgrade (the installer prints these with the real backup file name):
```sh
rc-service matinee-mcp stop; rc-service matinee stop
mv /opt/matinee /opt/matinee.swap && mv /opt/matinee.old /opt/matinee && mv /opt/matinee.swap /opt/matinee.old
# only if the data looks wrong too: put the pre-upgrade copy back (docs/restore.md, "Restore a pre-upgrade copy")
rc-service matinee restart; rc-service matinee-mcp restart
```
The `matinee-mcp` venv is refreshed in place (`pip install --upgrade`), so a rollback restores the previous app code
but not the previous MCP libraries.

### Continuous deployment (ha-deploy)

The installer is how Matinee gets onto a host. After that, [ha-deploy](https://github.com/SDNick484/ha-deploy)'s
release mode can deploy every green merge to `main` by itself: `deploy/app.toml` is the manifest it reads,
`deploy/build.sh` builds a release without root, and `deploy/matinee.initd` is the init script. A release lives in
`/opt/matinee/releases/<commit>`, `/opt/matinee/current` points at the running one, and the deployer snapshots
`/var/lib/matinee` (without `images/`) before each deploy, checks `/healthz` for the commit it deployed, and puts
the previous release and the snapshot back if the new one does not answer.

- Once `/opt/matinee/current` exists the installer no longer upgrades the app: a re-run leaves `/opt/matinee`,
  `/etc/init.d/matinee`, and the running service alone, and only adds missing settings, the three root cron jobs
  (backup, refresh, and restore test), log rotation, and the `matinee-mcp` service. The upgrade and rollback
  steps above are for a host without ha-deploy.
- The init scripts and `ops/matinee-refresh` run the code in `/opt/matinee/current` when it exists, and in
  `/opt/matinee` otherwise.
- `matinee-mcp` is not deployed by ha-deploy: the installer builds its venv and writes its init script. It runs
  `mcp_http.py` from the current release, and because it needs `matinee`, OpenRC restarts it with the app on every
  deploy. A deploy does not refresh its venv (re-run the installer when `requirements-mcp.txt` changes), and
  after a deploy that was rolled back it can be stopped or still running the failed release: run
  `rc-service matinee-mcp restart`.
- `deploy/rehearse.sh` runs all of it with the real deployer in an Alpine container (the CI `release` job):
  `docker run --rm -v "$PWD:/src:ro" alpine:3.24 sh /src/deploy/rehearse.sh`.

To uninstall while keeping data and backups (it removes the app, services, the `matinee` and `matinee-mcp` users, the
log-rotation file and the health-check entries the installer added):
```bash
pct exec <CT_ID> -- sh /root/setup-matinee.sh --uninstall
```

---

## Configuration & TMDB Setup

Settings are stored in `/etc/conf.d/matinee`:

```sh
PORT=8771
DATA_DIR=/var/lib/matinee
CF_TEAM_DOMAIN=<your-team>.cloudflareaccess.com
CF_AUD=<cloudflare-access-application-audience-tag>
ADMIN_EMAILS=admin@example.com,editor@example.com
LAN_EDIT=1
LAN_HOSTS=
PUBLIC_VIEW=1
TMDB_READ_TOKEN=<tmdb-v3-api-read-access-token>
```

After modifying settings, restart the OpenRC service:
```bash
rc-service matinee restart
```

**Home Assistant.** Set `HA_WEBHOOK_URL` (a secret; empty = off) and Matinee POSTs a small JSON event to Home Assistant when someone taps **+ Watched Today**, so an automation can log the film, dim the lights or announce it. Log Date, MCP and back-filled watches never fire, and watch notes and people are never sent. See [docs/home-assistant.md](docs/home-assistant.md).

**Play on the Family Room TV.** Set `HA_PLAY_WEBHOOK_URL` (a secret; empty = off, the default) and an editor can ask Home Assistant to start an owned film on the TV: on Fandango at Home for a digital copy with a Fandango at Home link (the primary way), on YouTube for a digital copy with a YouTube link, or the disc activity for a disc. Matinee waits up to 5 seconds for Home Assistant to take the request and only then adds the film to watch history for today (once a day per film; everyone for G, PG and PG-13, the adults otherwise). The route is `POST /admin/api/titles/<id>/play` with `{"mode": "fandango"}`, `{"mode": "youtube"}` or `{"mode": "disc"}`; editors get a ▶ on each playable poster in the grid, a button per way at the top of a title's page (**Play on Fandango at Home**, **Play on YouTube**, **Start the disc**, with the shelf each disc is on), and buttons under the Movie Night pick, which logs the pick's audience as the people watching when it is anything but Everyone. The ▶ and the Movie Night button start a film with a Fandango at Home link there at once, whatever else it has; the title's page is where the YouTube fallback is. Without a Fandango at Home link, a title with one way to play starts at once, and one with YouTube and a disc opens a small chooser (Movie Night shows both buttons). A disc's message stays until you dismiss it. With the setting empty, or signed out, none of it shows, and the editors' title and recommendation answers carry `play` (`null` while the setting is empty); the public `/api` never does. The Home Assistant script and automation are in [docs/home-assistant.md](docs/home-assistant.md#7-play-on-the-family-room-tv).

---

## LAN Editing

With `LAN_EDIT=1` (the default), a browser on your home network can edit at `http://<server-ip>:8771/admin`
without signing in. Two checks keep that from being usable by other websites:

- **Host check.** A request only counts as a LAN editor when its `Host` header is an IP address
  (`192.168.1.100:8771`), `localhost`, or a name listed in `LAN_HOSTS`. This blocks DNS
  rebinding: a page on `evil.example.com` that re-points its own name at your server still sends
  `Host: evil.example.com` and is treated as "not an editor" (401).
- **Cross-site check.** Every editor route (`/admin/api/...`) refuses a browser request whose `Origin` is a
  different host, or that says `Sec-Fetch-Site: cross-site`, with
  `403 {"error": "Cross-site request refused"}`. This applies to LAN and Cloudflare Access editors alike;
  requests authenticated with `MATINEE_API_KEY` or `MATINEE_READ_KEY` (scripts, the MCP server) are exempt.
- **Barcode lookups.** `GET /admin/api/upc/<upc>` spends UPCitemdb's 100-a-day trial quota and caches the answer,
  so it is narrower: a browser must mark the request `Sec-Fetch-Site: same-origin` (Matinee's own page does; an
  older browser, `curl` on the LAN or another app on the same domain gets
  `403 {"error": "Barcode lookups must come from the Matinee page."}`), and `MATINEE_READ_KEY` is refused.
  `MATINEE_API_KEY` scripts may still call it.

If you reach Matinee on the LAN by a name instead of an IP (a router DNS entry, `/etc/hosts`, mDNS), list it,
without a port, and restart:

```sh
# /etc/conf.d/matinee
LAN_HOSTS=matinee.lan,movies.home.arpa
```
```bash
rc-service matinee restart
```

Requests through the Cloudflare tunnel are unaffected: they carry `Cf-Ray` and never get the LAN identity;
editors there sign in with Access.

Every response also carries `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin` and
`Content-Security-Policy: frame-ancestors 'self'` (no framing by other sites). The HTML pages (`/` and `/admin`)
carry a full policy: scripts run only from this origin, plus the inline import map, which holds a fresh nonce on
every response; images load from this origin, `image.tmdb.org` (Add search thumbnails), `data:` and `blob:`;
nothing connects anywhere but here; no plugins, no `<base>`, forms post only here. Inline `style` attributes are
still allowed. So a missed `esc()` on TMDB or user text can no longer run script in an editor's session.

---

## Cloudflare Setup

1. **Tunnel**: Route `movies.example.com` to your container's internal IP at port `8771`.
2. **Access Application**:
   - Protect path `/admin*` with Cloudflare Access.
   - Authentication policy: One-Time PIN (OTP) restricted to emails listed in `ADMIN_EMAILS`.
   - The public path `/` and `/api/*` remain accessible without signing in.

**What the public sees.** With `PUBLIC_VIEW=1`, `/` and `/api` show titles, copies, shelves, the family's ratings,
and when each title was watched and how often. Watch notes ("kids loved it") are editor-only: they appear at
`/admin` and `/admin/api`, never on `/api`. A copy's `edition` is public; its `added_by`, `code_status`, `purchased_on`, `price_cents`, `youtube_id` and `fandango_id` are editor-only as well, and so is the `code=unredeemed` grid filter (a public request that names it gets a 400). `PUBLIC_VIEW=0` hides
everything behind `/admin`.

---

## Install on your phone

Matinee can sit on a phone's home screen with its own icon, open full-screen, and answer "do I own this?" in a shop
with no signal, from the last collection it saw.

Install it from the HTTPS address (`https://movies.example.com/`, the Cloudflare tunnel). Browsers run the offline
part (a service worker) only over HTTPS or on `localhost`, so `http://192.168.1.100:8771` works as before but not
offline.

- **Android (Chrome):** open `https://movies.example.com/`, tap the **⋮** menu, then **Add to Home screen** (or
  **Install app**), and confirm.
- **iPhone and iPad (Safari, iOS 16.4 or later):** open `https://movies.example.com/`, tap **Share**, then **Add to
  Home Screen**, and tap **Add**.

The icon opens `/`, the collection. Open the app online once after installing (and after each upgrade) so it can
save what it needs.

**What works offline**

- The app opens from the copy of the page, stylesheet, scripts and fonts saved at the last visit.
- The grid shows the collection as it was last loaded online, under the line
  "Offline, showing the collection as of Nov 27, 2026, 6:42 PM". Searching by title works on that copy; a filter or
  sort that was used online is kept too, and another one needs a connection.
- A title opened online before opens again, with the posters already seen. One never opened says it isn't saved
  on this device.
- Nothing can be changed offline, and nothing is queued to send later. The editor's pages (`/admin`) need the
  connection: they do not open offline, and if the signal drops while one is open, its buttons and fields are
  disabled until it is back.
- With poor signal the app waits 3 seconds for the server, then shows the saved copy and keeps it up to date once
  the answer arrives.

**What the phone keeps.** Only what the public `/api` already serves to anyone: `/api/titles`, a title's
`/api/titles/<id>`, `/api/facets`, `/api/locations` and the posters. Never anything under `/admin` (page or API),
watch notes, people or who watched, an answer to a request that carried `MATINEE_API_KEY`, `MATINEE_READ_KEY` or a
Cloudflare Access sign-in (the server marks those `Cache-Control: no-store`), or any answer marked `no-store`. With
`PUBLIC_VIEW=0` it keeps only the app's own files and no collection at all, so a private collection does not open
offline; switching `PUBLIC_VIEW` off deletes the saved collection from each phone the next time it opens Matinee
online.

**Updates.** Online, the page always comes from the server. Each upgrade changes `/sw.js`, so the next online visit
saves the new files and deletes the old ones. To remove the app, delete its icon; to remove the saved copy, clear
the site's data in the browser's settings.

---

## Adding a Movie

1. Navigate to `https://movies.example.com/admin` (or `http://<server-ip>:8771/admin` on local LAN).
2. Tap **Add Movie** in the top navigation.
3. Search by title (optionally include a 4-digit release year, e.g. "Dune 1984").
4. Select the matching movie card from the search results.
5. If copies are already owned, an informational summary and duplicate warning are displayed.
6. Choose format and service, then tap **Save Copy** (or **Save & Add Another**).

---

## Backups & Health Checks

- **Daily Backup**: Configured via `ops/matinee-backup` in `/etc/periodic/daily`. Creates atomic SQLite backups with gzip compression to `/var/backups/matinee/<date>/matinee-matinee.db.gz` and copies cached images to the backup target.
- **Weekly Restore Test**: `ops/matinee-restore-test` in `/etc/periodic/weekly` unpacks the newest backup into a temp file, runs `PRAGMA integrity_check`, counts titles and copies, and logs the result to `/var/log/ops.log`. A missing, stale, corrupt or empty backup also calls `ops-notify`. How to restore for real: [docs/restore.md](docs/restore.md).
- **TMDB Refresh**: the nightly `ops/matinee-refresh` also runs `ops/refresh_titles.py`, which re-fetches up to 25 titles a night whose cached TMDB data is over 180 days old (oldest first). Uploaded covers and certification overrides are kept; a TMDB 404 or 429 changes nothing and ends cleanly. The same run fills in the small (w185) poster the collection list loads, for titles cached before it was kept: 100 a night, one second apart, so 300 titles take 3 nights. A title without one shows the larger poster until then.
- **Log Rotation**: if `logrotate` is already installed and no config names them, the installer adds `/etc/logrotate.d/matinee` for `/var/log/matinee.log` and `/var/log/matinee-mcp.log` (weekly, keep 8, `copytruncate`). It is never installed as a dependency.
- **Health Check Endpoint**: `/healthz` returns `{"ok": true, "titles": N, "copies": N, "commit": "<full 40 character SHA>"}`, with no login. `commit` is line 1 of the `COMMIT` file beside `app.py` (written by the installer's build, or by ha-deploy into each release), read on every request; it is `null` outside a build from git. It is public: a commit hash of the public repository, nothing else. The About page shows its first seven characters to editors.
- Can be monitored by any periodic ops health monitor.

---

## Export (CSV)

Take the collection out as a spreadsheet: one row per owned copy, so *The Dark Knight* with a 4K UHD disc and a Digital HD copy on Movies Anywhere gives two rows.

- **In the app**: filter the grid (Format, Service, a Location, or Medium set to Disc or Streaming), then tap **Export these** and choose **One row per copy** or **One row per title**; the download is exactly that view (for example the 4K UHD discs, or Family Room › Media Cabinet › Shelf 2), as `matinee-YYYY-MM-DD.csv` or `matinee-YYYY-MM-DD-titles.csv`. The control is for editors and appears only while one of those filters is on. The export cannot filter by search, genre, watched state, rating, the Quality menu or unredeemed codes, so when one of those is also on, a line under the control says it is ignored. On `https://movies.example.com/admin#/stats`, **Export CSV** still downloads everything, one row per copy, and **One row per title** sits beside it.
- **From a script**: `GET /admin/api/export.csv`. It needs an editor session, `MATINEE_API_KEY` or `MATINEE_READ_KEY` (a read-only key may use it, since it only reads); anonymous requests get 401. Four optional filters apply to the copy and combine with AND: `kind` (`physical` or `digital`), `format` (one of `4K UHD`, `Blu-ray`, `3D Blu-ray`, `DVD`, `VHS`, `Digital 4K`, `Digital HD`, `Digital SD`), `service` (for example `Movies Anywhere`) and `location` (an id or a path such as `Family Room › Media Cabinet`, which includes the locations below it). A value that is not one of those is a 400 that lists the valid ones. `shape=copy` (the default, and the same bytes as before) is a row per copy; `shape=title` is a row per title with the columns `title, year, tmdb_id, imdb_id, certification, runtime, copies, formats, services, locations, where, user_rating, watch_count, last_watched, added_on` and a file name ending `-titles.csv`. `formats`, `services` and `locations` are the distinct values joined with `; `, and `where` has one `format @ place` entry per copy, so *The Dark Knight* reads `4K UHD Steelbook @ Family Room › Media Cabinet › Shelf 1; Digital HD @ Movies Anywhere` (a physical copy with no shelf says `Unassigned shelf`, a digital one with no service says `Digital`). The title shape leaves out the per-copy `edition`, `code_status`, `purchased_on` and `price`, and with a filter on, a title row summarizes only the copies that match it: `service=Movies Anywhere` gives *The Dark Knight* `copies` 1 and `where` `Digital HD @ Movies Anywhere`, and `added_on` is the earliest matching copy's date. For example, one row per title for every disc in the Media Cabinet: `curl -H "Authorization: Bearer $MATINEE_READ_KEY" -o cabinet.csv 'https://movies.example.com/admin/api/export.csv?shape=title&kind=physical&location=Family%20Room%20%E2%80%BA%20Media%20Cabinet'`. The same filters, plus `limit` (1 to 1000) and `offset`, return JSON from `GET /api/copies` (public, like `/api/titles`) and `GET /admin/api/copies`; only the editor route adds `code_status`, `purchased_on` and `price_cents`.
- **From cron**: `python3 /opt/matinee/current/ops/export_csv.py -o /var/backups/matinee/` (after a plain install that ha-deploy has not adopted, the path is `/opt/matinee/ops/` without `current`) writes the same dated file there (atomically, mode 0600, reading the database read-only); with no `-o` it prints to stdout. It takes the same filters and shape as options: `--shape title`, `--kind`, `--format`, `--service` and `--location` (a bad value prints the valid ones and exits 2). The installer does not schedule it. For a weekly copy, add this line with `crontab -e` as root: `0 3 * * 0 python3 /opt/matinee/ops/export_csv.py -o /var/backups/matinee/`.
- **Columns**: `title, year, tmdb_id, imdb_id, certification, runtime, kind, format, service, location_path, user_rating, watch_count, last_watched, added_on, edition, code_status, purchased_on, price, youtube_link, fandango_link`. `certification` is the editor override when there is one; `added_on` is the date that copy was added; the rating and watch columns repeat on each of a title's rows. The last four describe the copy: `code_status` is `none`, `unredeemed`, `redeemed` or `expired`, and `price` is dollars with two decimals (`24.99`). `youtube_link` is the full `https://www.youtube.com/watch?v=<id>` address of a digital copy's YouTube page, empty when there is none (an address rather than the bare id, because an id can start with `-`). `fandango_link` is the copy's Fandango at Home page, `https://athome.fandango.com/content/browse/details/title/<id>` (the film's name in the address is not stored; Fandango at Home ignores it), empty when there is none.
- **File format**: UTF-8 with a byte-order mark (Excel then shows accents such as "Amélie" correctly), RFC 4180 quoting and CRLF line endings. A text cell that starts with `=`, `+`, `-` or `@` gets a leading `'` so a spreadsheet never runs it as a formula.
- **Not exported**: watch notes (editor-only data) and titles with no copies.

---

## Load a list of owned YouTube films

If you own films on YouTube, one editor-only request links them to your digital copies: `POST /admin/api/youtube-links` with a JSON array or a CSV of `title, year, video_id, play_link` (add `?dry_run=1` to change nothing, `?format=csv` to get the rows that did not load as a spreadsheet). A row links only when it matches exactly one digital copy by title and the same year and that copy has no id yet; everything else comes back with a reason, and an id already on a copy is never replaced. For example: `curl -sS -X POST -H "Authorization: Bearer $MATINEE_API_KEY" -H 'Content-Type: text/csv' --data-binary @my-youtube-films.csv 'https://movies.example.com/admin/api/youtube-links?dry_run=1&format=csv' -o not-loaded.csv`. [docs/youtube-links.md](docs/youtube-links.md) shows the file, the dry run and the real load, and what to do about each reason. Your list is personal: keep it out of any repository.

A list of Fandango at Home films loads the same way: `POST /admin/api/fandango-links` with `title, year, fandango_id, play_link`, the same options, rules and answer, writing only the Fandango at Home id (the two loads are independent). Check a list gathered by a script or an assistant before loading it; [docs/fandango-links.md](docs/fandango-links.md) says how.

---

## Model Context Protocol (MCP) & Headless API

Matinee includes an official Python **Model Context Protocol (MCP)** server (`mcp_server.py`) and headless API token authentication for AI assistants like Claude Desktop and Antigravity:

- **Headless Auth**: Configure `MATINEE_API_KEY` to grant write permissions to external scripts, assistants, and automations. `MATINEE_READ_KEY` (generated by the installer) may only `GET` `/admin/api`, watch notes included, except the barcode lookup (`/admin/api/upc/<upc>`, which spends a daily quota); any other method answers 403. The remote `matinee-mcp` service uses it while read-only and never holds the write key. See [docs/mcp-setup.md](docs/mcp-setup.md) §1.1.
- **Body Limit and Caching**: a request body over 16 MB is refused with a JSON 413 (the poster upload's own cap is 8 MB), and every `/admin/api` answer carries `Cache-Control: no-store`.
- **Recommendation Engine**: Discovers "Forgotten Gems" ($\ge 8.0$ rating, unviewed in $> 12$ months), unwatched backlog titles, and quick weeknight picks. Two franchise modes cover series: `mode=next_in_franchise` (the next unwatched owned film in a series someone has started) and `mode=start_franchise` (the first film of an owned series of 2+ films that nobody has started).
- **Kids' Cap**: Any mode accepts `max_cert` (G, PG, PG-13, R, NC-17). The MCP assistant maps "kids' night" to `max_cert="PG-13"` unless a rating is named. Unrated titles are hidden whenever a cap is set. The Movie Night picker on the phone UI defaults to "Any" and remembers the last cap chosen on that device.
- **Certification Override**: Editors can set a title's US rating (G, PG, PG-13, R, NC-17, or NR) from the title view when TMDB's rating is wrong or missing. The override survives TMDB refreshes, and clearing it restores TMDB's value. It is written with `PUT /admin/api/titles/<id>/certification`, which requires an editor session and returns 401 for anonymous requests.
- **Read & Write MCP Tools**: Search collection, fetch full title details, query recommendations, read the family's lists, log watches with notes, set personal 0.0–10.0 ratings, put titles on lists, and import movies from TMDB.

`MATINEE_MCP_WRITES=none|log|all` chooses which write tools the remote service offers: `log` adds `rate_movie`, `log_watch` and `set_list_membership` (log a movie night, or put a title on Watch Soon, from the phone), `all` also adds `add_movie`, `want_movie` and `play_on_tv` (starts a film on the TV; see [docs/mcp-setup.md](docs/mcp-setup.md) §4.4).

See [docs/mcp-setup.md](docs/mcp-setup.md) for full configuration blocks and prompt workflows. To use the tools from the Claude app on your phone, see "Remote access from the Claude app" in the same file (a `matinee-mcp` service behind Cloudflare Access, read-only by default).

---

## Lists: Watch Soon and seasonal lists

Every collection has one built-in list, **Watch Soon**: the movies the family wants to get to next. Editors can add their own lists too, usually seasonal ones with a window that comes round each year: Halloween `10-01` to `10-31`, Thanksgiving `11-20` to `11-30`, Christmas `11-25` to `01-01` (a window may wrap the year). Watch Soon can be neither renamed nor deleted, and two lists cannot share a name in any case.

- **Title page.** A chip for each list the title is on, for everyone (tap one to see the whole list). Editors get a **Lists** button after the chips that opens a sheet of toggles, one per list. **Lists** in **Settings** (at the end of the editor menu) manages them: name, window, order, delete.
- **Nowhere else.** Lists are not on the grid, the stats or the Movie Night picker.
- **Watching clears Watch Soon.** Logging a watch with a real date (**+ Watched Today**, **Log Date**, or MCP `log_watch`) takes the title off Watch Soon in the same save. A watch logged as a bucket (**10+ Years**, **Date Unknown**, ...) leaves it, and seasonal lists never change on a watch: *Elf* stays on Christmas.
- **Recommendations.** `mode=watch_soon` picks owned titles on Watch Soon, unseen first, then the oldest added. With no `mode`, `/api/recommendations` (and the MCP `get_recommendations` tool) start with Watch Soon and fall back to Forgotten Gems when it has nothing; the answer's `mode` says which ran. `list=Christmas` restricts any mode to one list, and `in_season=true` to the lists in season today (the date in America/Los_Angeles).
- **Public.** `GET /api/lists` and `GET /api/lists/<id>` (and a `lists` key on `GET /api/titles/<id>`) answer anonymous visitors while `PUBLIC_VIEW=1`; only the editor read adds who has seen each title. Writes are under `/admin/api/lists` and need an editor: `POST /admin/api/lists`, `PUT` or `DELETE /admin/api/lists/<id>`, and `PUT` or `DELETE /admin/api/lists/<id>/titles/<title_id>`.

```sh
curl -s -H "Authorization: Bearer $MATINEE_API_KEY" -H 'content-type: application/json' \
  -d '{"name": "Christmas", "season_start": "11-25", "season_end": "01-01"}' https://movies.example.com/admin/api/lists
curl -s https://movies.example.com/api/recommendations?in_season=true
```

The CSV export is unchanged.

---

## Calendar

**Calendar** in the menu (and the footer) opens one month at a time, with the movie poster on each night the family watched something. Use the arrows to step between months, or open `#/calendar/2026-11` for a month directly. A day with several movies shows the first one logged and a "+N" badge; tap a day for the list, and tap a movie in it to open its page. Today has a ring. It is read-only: log a watch from the movie page as usual.

- **Only real nights.** A watch is placed on its date only when it was logged with an exact date. A watch logged by time bucket ("1-2 Years", "10+ Years") or with no date is stored with an estimated date and never appears on the Calendar. Watching a movie again puts it on each of those days.
- **Public.** `GET /api/calendar?month=2026-11` answers anonymous visitors while `PUBLIC_VIEW=1` (editors use `/admin/api/calendar`), because watch dates are already public. It carries titles, years and posters only: never notes, who watched or watch ids. A `month` that is not `YYYY-MM` is a 400.
- **Assistants.** The MCP `watch_calendar(month)` tool answers "what did we watch in November?".

---

## Settings

The gear at the end of the editor's top bar opens **Settings** (`#/settings`), one page with three sections: **People** (name, adult or kid, color, order, active), **Locations** (the shelves and rooms copies are filed under) and **Lists** (Watch Soon and the seasonal lists, with their windows). They do what the old **People**, **Locations** and **Lists** pop-ups did, and those buttons are gone from the bar. Settings is editor-only: a visitor who is not signed in sees the "Editor Sign-in Required" panel. A movie's own **Lists** button, in the rating row on its page, is unchanged.

---

## People and who watched

Editors can keep a short list of people (for example Nick, Sam, Jordan, Alex and Riley) under **People** in **Settings** (the gear at the end of the editor header). Each person is an adult or a kid, has one of five colors (green, blue, red, pink, purple), and at most 8 can be active at once. Every watch then records who was there: logging a watch defaults to everyone, except a watch more than ten years ago (the "10+ Years" bucket, or a date that far back) and a movie rated R, PG-13 or NC-17 (the title's certification, with your override if you set one), which default to the adults (switch any kids back on before tapping **Watched Today**, **Log Date** or **Log 10+ Years**; with no active adult the default stays everyone). Through Claude (`log_watch`) PG-13 counts as everyone, so a kids' night pick is logged for the kids too; R and NC-17 still default to the adults. Naming the attendees always wins. The title view shows a colored dot per attendee. Nothing changes until the first person is added.

**Editor-only.** People and attendance are never public. The public `/api` has no people route, shows watch dates only, and answers 400 `Sign in to pick for specific people.` to any request carrying `audience`, `unseen_by` or `attendance`. The read key may read them, as it can already read watch notes.

**Older watches.** A watch with no attendance recorded is treated as "assumed everyone". If it is in the "10+ Years" bucket, or its date is more than ten years back, it is "assumed adults" instead, because the kids were too young to have seen it. Open the grid, choose Watched, then the "Who watched: unknown" filter to list the watches still to resolve, and fix each one with the row editor.

**Audiences.** Movie Night, the MCP `get_recommendations` and `search_collection` tools, and Ask pick for an audience:

| Value | Meaning |
|---|---|
| `everyone` | All active people |
| `adults` | Active adults |
| `kids` | Active kids |
| `Alex,Riley` or `4,5` | The named people or ids, case-insensitive; these may include inactive people |

A title counts as unwatched for an audience only if nobody in it has seen it, so Movie Night with Kids and Never Watched offers films none of the kids has seen. The grid has a matching "Unseen by" filter. A person's name cannot be `everyone`, `adults` or `kids`, contain a comma, or be all digits. See [docs/mcp-setup.md](docs/mcp-setup.md) for the MCP side.

---

## Family wish list (optional)

Editors can mark a movie **Want to buy**, optionally for one format (`4K UHD`, `Blu-ray`, `Digital 4K` …) with a note of up to 140 characters. A want is its own record, not a copy status, because the family often owns one format and wants another: *The Dark Knight* owned as Digital HD on Movies Anywhere can be wanted on 4K UHD. A want with no format means "any copy".

- **Where.** On a title page, **Want…** (a format or Any, plus a note). In **Add Movie**, a title Matinee doesn't have yet gets **Want to buy…** beside **Save Copy**; it creates the title with no copies plus the want. A title with no copies and a want reads **Want to buy**; an owned one reads **Wanted: 4K UHD**. The editor-only **Wanted** view in the menu lists every want as poster rows with its format chip and who it was pushed to. It is not on the dashboard.
- **Clearing.** Adding a copy of the format wanted (or any copy, for a want with no format) removes the want in the same step; the response says `"want_cleared": true`. A Blu-ray leaves a 4K UHD want alone.
- **Editors only.** Wants and wish list history are never in the public `/api`: no `want`, `wanted_format` or `wishes` key, and a title with no copies stays out of the public grid.
- **Wish Lists app.** If the family Wish Lists app runs on the same server, a title with a want gets **Add to a wish list…**. It adds the movie to the chosen person's list with a shopping link built from the title, year and wanted format (for example `Spirited Away 2001 4K UHD`, set by `WISHLIST_MOVIE_URL`, whose `{q}` is replaced) and the notes `Movie · 4K UHD · TMDB 129`. It does this through the Wish Lists app's own API on localhost (`WISHLIST_URL`, default `http://127.0.0.1:8766`), so the wish list itself is unchanged, and the button shows only while that app answers. People come from the Wish Lists app, not from Matinee's People. Purchase status is never read here, so there are no spoilers.
- **MCP.** `get_wishlist` lists the wants (every write level, key required); `want_movie` adds one (write level `all`). See [docs/mcp-setup.md](docs/mcp-setup.md).

Not built yet: an "owned on DVD or VHS only" upgrade report, per-person wants inside Matinee, and a CSV export of wants.

---

## AI search (Ask)

**Ask** lets signed-in editors question the collection in plain language ("Which 4K discs do we own that nobody has watched?") at `https://movies.example.com/admin#/ask`. It is editor-only and stays off until an API key is set. Headless callers using `MATINEE_API_KEY` or `MATINEE_READ_KEY` are refused.

**What Ask sends to Anthropic.** Ask sends watch dates, who attended and your watch notes to the Anthropic API along with the question, because it answers from them. It does not send copy prices, purchase dates or code status. The model's answer is limited to titles the tools returned for that question. Example attendance questions: "Who watched Spirited Away with us?", "What haven't the kids seen yet?", "What did we watch in October?". A watch logged only as a rough time ("1-2 Years ago") carries an estimated date, not a real one.

**Setup**

1. In the Anthropic Console, create an API key, ideally in its own workspace with a monthly spend limit.
2. Add `ANTHROPIC_SEARCH_KEY=<your key>` to `/etc/conf.d/matinee`.
3. Run `rc-service matinee restart`.

| Variable | Default | Meaning |
|---|---|---|
| `ANTHROPIC_SEARCH_KEY` | empty (Ask is off) | API key for Ask |
| `ANTHROPIC_SEARCH_MODEL` | `claude-haiku-5-5` | Model used to answer |
| `ASK_DAILY_LIMIT` | `200` | Questions per day across all editors; a non-integer value logs a warning and uses 200 |

**Limits**: a thread holds at most 5 questions. The daily cap counts questions since local midnight in the server's timezone; once it is reached Ask answers "Daily AI search limit reached" until the next day. `ASK_DAILY_LIMIT=0` (or a negative number) makes every question answer "daily limit reached", so the key alone turns Ask on or off. Requests refused by the cap (429) are logged but do not count toward the limit. gunicorn has 8 request threads (2 workers x 4), so many simultaneous Asks (up to 60 s each) can slow the rest of the app; that is fine for a family install.

**Cost** (Haiku 5.5 at $0.10 / $0.50 per MTok input/output for prompts under 100k tokens, checked 2026-11-06 at platform.claude.com/docs/en/about-claude/pricing):

- Typical question: about $0.0013.
- Worst case: one question can reach roughly 100-150k input tokens (several tool calls per round, each result up to 12k characters), about $0.02-0.04. It is still bounded by 5 rounds, the daily cap and an Anthropic Console spend limit.
- At the default cap of 200 a day: about $0.26 a day typically, and at most about $8 a day if every question hit the worst case.

**Data sent to Anthropic**: each question and the results of the collection lookups the model makes, which can include personal ratings and watch notes. When a tool result carries them, people's first names and who watched what are sent too. No images are sent. Question text is not stored locally; token counts are logged per question in the `ask_log` table.

---

## Development

Run locally:
```bash
# Run server
python3 app.py

# Run test suite
python3 -m pytest -q tests
```

Code layout: `app.py` holds the Flask app, auth, pages and every route. Route-free code lives beside it:
`settings.py` (environment), `common.py` (shared helpers), `db.py` (schema, `migrate()`, connections),
`clients.py` (TMDB, OMDb, UPC titles), `images.py` (image cache), `people.py` (people and attendance),
`browse.py` (the read handlers served under `/api` and `/admin/api`), `export.py` (CSV) and `wishlist.py` (wants and the Wish Lists app link). `ask.py`,
`recommend.py` and the MCP server (`mcp_server.py`, `mcp_http.py`, `mcp_remote.py`) sit beside them too.

---

## Credits & Attribution

- **Typeface**: Figtree (SIL Open Font License 1.1).
- **Metadata & Posters**:
  <br>
  <img src="static/tmdb.svg" alt="TMDB Logo" width="120" style="margin-top:8px">
  <br>
  *This product uses the TMDB API but is not endorsed or certified by TMDB.*
