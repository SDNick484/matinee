"""Matinee settings, read once at import from the environment; /etc/conf.d/matinee (or a local .env next to
app.py) fills in anything the environment leaves unset. Split out of app.py, which re-exports every name here:
patch app.<NAME>, which also rebinds it in this module (see _AppModule in app.py)."""
import os, re, sys
from pathlib import Path


APP_NAME = "Matinee"
APP_DIR = Path(__file__).resolve().parent

# Auto-load config from /etc/conf.d/matinee or local .env if not already set in environment
def _load_env():
    for conf_file in [Path("/etc/conf.d/matinee"), APP_DIR / ".env"]:
        if conf_file.is_file():
            try:
                with open(conf_file, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line or line.startswith("#") or "=" not in line:
                            continue
                        if line.startswith("export "):
                            line = line[7:].strip()
                        k, v = line.split("=", 1)
                        k = k.strip()
                        v = v.strip()
                        if len(v) >= 2 and ((v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'"))):
                            v = v[1:-1]
                        if k and k not in os.environ:
                            os.environ[k] = v
            except PermissionError as exc:
                # The installed layout: the file is root-only, OpenRC reads it as root and exports every setting, and
                # the app runs as its own user. The init script says it did so; the environment is then complete.
                if os.environ.get("MATINEE_CONF_EXPORTED") == "1":
                    continue
                raise SystemExit(f"Matinee won't start: cannot read config file {conf_file} "
                                 f"({exc.strerror or exc}). Fix its owner and mode, or remove it.")
            except (OSError, ValueError) as exc:
                # A config that exists but cannot be read must not start the app on the open defaults (LAN_EDIT=1,
                # PUBLIC_VIEW=1): every LAN client would be an editor. A missing file is still fine (development).
                raise SystemExit(f"Matinee won't start: cannot read config file {conf_file} "
                                 f"({getattr(exc, 'strerror', None) or exc}). Fix its owner and mode, or remove it.")

_load_env()

DATA_DIR = Path(os.environ.get("DATA_DIR", APP_DIR / "data"))
IMAGE_DIR = DATA_DIR / "images"
DB_PATH = DATA_DIR / "matinee.db"
# bare host: tolerate a pasted "https://team.cloudflareaccess.com/" (same as Cookbook)
CF_TEAM_DOMAIN = re.sub(r"^https?://", "", os.environ.get("CF_TEAM_DOMAIN", "").strip().strip("'\"")).split("/")[0]
CF_AUD = os.environ.get("CF_AUD", "").strip()
ADMIN_EMAILS = {e.strip().lower() for e in os.environ.get("ADMIN_EMAILS", "").split(",") if e.strip()}
LAN_EDIT = os.environ.get("LAN_EDIT", "1") == "1"


def parse_hosts(raw):
    """'Matinee.LAN, movies.home.arpa' -> {'matinee.lan', 'movies.home.arpa'}"""
    return {h.strip().lower().rstrip(".") for h in (raw or "").split(",") if h.strip()}


# host names (besides IP literals and localhost) that a LAN_EDIT request may use; see lan_host()
LAN_HOSTS = parse_hosts(os.environ.get("LAN_HOSTS", ""))
_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def bad_lan_hosts(hosts):
    """The LAN_HOSTS entries that cannot be a host name (an IP address, or a stray value such as 1): they allow nothing."""
    return sorted(h for h in hosts if not (all(_HOST_LABEL.fullmatch(p) for p in h.split(".")) and re.search("[a-z]", h)))


for _bad in bad_lan_hosts(LAN_HOSTS):
    print(f"Matinee: LAN_HOSTS entry {_bad!r} is not a host name, so it allows nothing "
          f"(IP addresses and localhost need no entry); see .env.example", file=sys.stderr)
PUBLIC_VIEW = os.environ.get("PUBLIC_VIEW", "1") == "1"
MATINEE_API_KEY = os.environ.get("MATINEE_API_KEY", "").strip()


OMDB_API_KEY = os.environ.get("OMDB_API_KEY", "").strip()
# Home Assistant webhook, POSTed when a watch is logged for today; empty = off. A SECRET: the webhook id in the URL
# is its only credential, so it is never logged (the host only), never returned by a route, never put in a payload.
HA_WEBHOOK_URL = os.environ.get("HA_WEBHOOK_URL", "").strip()
HA_WEBHOOK_TIMEOUT = 3  # seconds per socket operation; the request runs on a daemon thread
# Home Assistant webhook that starts a film on the Family Room TV (play.py); empty = Play is off. A SECRET like
# HA_WEBHOOK_URL: never logged (the host only), never returned by a route, never put in a payload.
HA_PLAY_WEBHOOK_URL = os.environ.get("HA_PLAY_WEBHOOK_URL", "").strip()
# eBay price check for the wish list (prices.py, ops/check_prices.py). Empty EBAY_CLIENT_ID or EBAY_CLIENT_SECRET = off.
# The secret is never logged, returned or put in an error. EBAY_SHIP_ZIP is personal (the buyer ZIP eBay quotes
# shipping to): it goes to eBay in a request header only, never into a log line or a response.
EBAY_CLIENT_ID = os.environ.get("EBAY_CLIENT_ID", "").strip()
EBAY_CLIENT_SECRET = os.environ.get("EBAY_CLIENT_SECRET", "").strip()
EBAY_SHIP_ZIP = os.environ.get("EBAY_SHIP_ZIP", "").strip()
# Home Assistant webhook for the price watch (prices.py): POSTed once per deal when the cheapest eBay listing is at or
# under a want's target price; empty = no notifications. Separate from HA_WEBHOOK_URL, so an automation that logs
# watches never fires on a price. A SECRET like it: never logged (the host only), never returned by a route, never
# put in a payload, never exported to matinee-mcp.
HA_PRICE_WEBHOOK_URL = os.environ.get("HA_PRICE_WEBHOOK_URL", "").strip()
TMDB_READ_TOKEN = os.environ.get("TMDB_READ_TOKEN", "").strip()
TMDB_API = "https://api.themoviedb.org/3"
TMDB_IMG = "https://image.tmdb.org/t/p"
UA = "matinee/1.0 (movie collection tracker; https://github.com/SDNick484/matinee)"

# The family Wish Lists app, on the same host (wishlist.py). The URL is set even when the app is not installed;
# wishlist_available() checks that something answers. WISHLIST_MOVIE_URL is a shopping-search template: {q} becomes
# "Spirited Away 2001 4K UHD".
DEFAULT_WISHLIST_URL = "http://127.0.0.1:8766"
DEFAULT_WISHLIST_MOVIE_URL = "https://www.amazon.com/s?k={q}"
WISHLIST_URL = os.environ.get("WISHLIST_URL", DEFAULT_WISHLIST_URL).strip().rstrip("/")
WISHLIST_MOVIE_URL = os.environ.get("WISHLIST_MOVIE_URL", DEFAULT_WISHLIST_MOVIE_URL).strip() or DEFAULT_WISHLIST_MOVIE_URL
