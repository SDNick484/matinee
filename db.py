"""The SQLite schema, migrate() from every earlier version, connections (one per request, or one standalone
connection outside a request) and init_db(). Also the copy-format and storefront catalogs, which the app checks
(not the schema), so a new format or service needs no table rebuild. Split out of app.py."""
import sqlite3

from flask import g, has_app_context

from settings import DATA_DIR, IMAGE_DIR, DB_PATH


# =============================================================================== db
SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS titles (
  id INTEGER PRIMARY KEY,
  tmdb_id INTEGER NOT NULL UNIQUE,
  imdb_id TEXT,
  title TEXT NOT NULL,
  sort_title TEXT NOT NULL,
  search_text TEXT NOT NULL,
  year INTEGER, release_date TEXT, runtime INTEGER, overview TEXT,
  certification TEXT,
  collection_tmdb_id INTEGER, collection_name TEXT,
  tmdb_vote REAL, tmdb_votes INTEGER,
  poster_path TEXT, backdrop_path TEXT,
  poster_file TEXT, backdrop_file TEXT,
  custom_poster_file TEXT,
  certification_override TEXT,
  fetched_at TEXT NOT NULL,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS titles_collection ON titles(collection_tmdb_id);
CREATE TABLE IF NOT EXISTS genres (id INTEGER PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS title_genres (
  title_id INTEGER NOT NULL REFERENCES titles(id) ON DELETE CASCADE,
  genre_id INTEGER NOT NULL REFERENCES genres(id),
  PRIMARY KEY (title_id, genre_id)
);
CREATE TABLE IF NOT EXISTS locations (
  id INTEGER PRIMARY KEY,
  parent_id INTEGER REFERENCES locations(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  sort_order INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS locations_parent ON locations(parent_id);

CREATE TABLE IF NOT EXISTS copies (
  id INTEGER PRIMARY KEY,
  title_id INTEGER NOT NULL REFERENCES titles(id) ON DELETE CASCADE,
  kind TEXT NOT NULL CHECK (kind IN ('physical','digital')),
  format TEXT NOT NULL,
  service TEXT,
  location_id INTEGER REFERENCES locations(id) ON DELETE SET NULL,
  added_by TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
  -- v10 copy details, last so a migrated table has the same columns in the same order (COPY_DETAIL_COLUMNS)
  edition TEXT CHECK (edition IS NULL OR length(edition) <= 60),
  code_status TEXT NOT NULL DEFAULT 'none' CHECK (code_status IN ('none', 'unredeemed', 'redeemed', 'expired')),
  purchased_on TEXT,
  price_cents INTEGER CHECK (price_cents IS NULL OR price_cents >= 0),
  -- v13: a digital copy's YouTube video id (editor-only; the unique index is made by migrate())
  youtube_id TEXT,
  -- v14, last: a digital copy's Fandango at Home id (editor-only; the unique index is made by migrate())
  fandango_id TEXT
);
CREATE INDEX IF NOT EXISTS copies_title ON copies(title_id);
CREATE TABLE IF NOT EXISTS upc_cache (
  upc TEXT PRIMARY KEY,
  raw_title TEXT,
  brand TEXT,
  data TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS upc_cache_created ON upc_cache(created_at);

CREATE TABLE IF NOT EXISTS user_ratings (
  id INTEGER PRIMARY KEY,
  title_id INTEGER NOT NULL UNIQUE REFERENCES titles(id) ON DELETE CASCADE,
  rating REAL NOT NULL CHECK (rating >= 0.0 AND rating <= 10.0),
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS user_ratings_title ON user_ratings(title_id);
CREATE INDEX IF NOT EXISTS user_ratings_score ON user_ratings(rating);

CREATE TABLE IF NOT EXISTS watches (
  id INTEGER PRIMARY KEY,
  title_id INTEGER NOT NULL REFERENCES titles(id) ON DELETE CASCADE,
  watched_date TEXT,
  notes TEXT,
  date_bucket TEXT,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS watches_title_date ON watches(title_id, watched_date DESC);
CREATE INDEX IF NOT EXISTS watches_date ON watches(watched_date DESC);

CREATE TABLE IF NOT EXISTS omdb_ratings (
  title_id INTEGER PRIMARY KEY REFERENCES titles(id) ON DELETE CASCADE,
  imdb_id TEXT NOT NULL,
  imdb_rating REAL,
  imdb_votes INTEGER,
  rotten_tomatoes_score INTEGER,
  metacritic_score INTEGER,
  fetched_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS omdb_ratings_fetched ON omdb_ratings(fetched_at);
"""
SCHEMA_VERSION = "17"

# v10 copy details. The limits mirror the CHECKs on `copies`; the app validates first and answers 400 with a sentence.
CODE_STATUSES = ("none", "unredeemed", "redeemed", "expired")   # a physical copy's digital code; digital copies stay "none"
EDITION_MAX = 60                                                # characters
NOTE_MAX = 140                                                  # v11: characters in a want's note; mirrors the CHECK on `wants`
PRICE_MAX_CENTS = 10_000_000                                    # $100,000.00; stops a huge integer reaching SQLite
COPY_DETAIL_COLUMNS = (
    ("edition", "TEXT CHECK (edition IS NULL OR length(edition) <= 60)"),
    ("code_status", "TEXT NOT NULL DEFAULT 'none' CHECK (code_status IN ('none', 'unredeemed', 'redeemed', 'expired'))"),
    ("purchased_on", "TEXT"),
    ("price_cents", "INTEGER CHECK (price_cents IS NULL OR price_cents >= 0)"),
)

# v12 lists (spec 2026-11-12-lists-design §3). Created by migrate() only, so a new and a migrated database match.
LISTS_DDL = """
CREATE TABLE IF NOT EXISTS lists (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL COLLATE NOCASE UNIQUE CHECK (length(name) BETWEEN 1 AND 40),
  kind TEXT NOT NULL CHECK (kind IN ('watch_soon', 'seasonal', 'custom')),
  season_start TEXT CHECK (season_start IS NULL OR season_start GLOB '[01][0-9]-[0-3][0-9]'),
  season_end   TEXT CHECK (season_end   IS NULL OR season_end   GLOB '[01][0-9]-[0-3][0-9]'),
  sort_order INTEGER NOT NULL DEFAULT 0,
  created_at TEXT DEFAULT CURRENT_TIMESTAMP,
  CHECK ((season_start IS NULL) = (season_end IS NULL)),
  CHECK (kind != 'watch_soon' OR season_start IS NULL)
);
CREATE UNIQUE INDEX IF NOT EXISTS lists_one_watch_soon ON lists(kind) WHERE kind = 'watch_soon';
CREATE TABLE IF NOT EXISTS list_titles (
  list_id  INTEGER NOT NULL REFERENCES lists(id)  ON DELETE CASCADE,
  title_id INTEGER NOT NULL REFERENCES titles(id) ON DELETE CASCADE,
  added_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (list_id, title_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS list_titles_title ON list_titles(title_id);
INSERT INTO lists (name, kind, sort_order)
  SELECT 'Watch Soon', 'watch_soon', 0 WHERE NOT EXISTS (SELECT 1 FROM lists WHERE kind = 'watch_soon');
"""

# Checked in the app (not the schema) so a new format or service needs no table rebuild.
FORMATS = {"physical": ["4K UHD", "Blu-ray", "3D Blu-ray", "DVD", "VHS"],
           "digital": ["Digital 4K", "Digital HD", "Digital SD"]}
SERVICES = ["Movies Anywhere", "Apple TV", "Fandango at Home", "Amazon", "Google Play", "Plex/Jellyfin", "Other"]
SERVICE_ALIASES = {
    "vudu": "Fandango at Home",
    "fandango": "Fandango at Home",
    "itunes": "Apple TV",
    "prime": "Amazon",
    "prime video": "Amazon",
}


def connect():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA journal_mode=WAL")
    return con


_standalone_db = None


def db():
    if has_app_context():
        if "db" not in g:
            g.db = connect()
        return g.db
    global _standalone_db
    if _standalone_db is None:
        _standalone_db = connect()
    return _standalone_db


def migrate(con):
    """Add tables and columns that newer versions expect to an older database."""
    con.executescript("""
    CREATE TABLE IF NOT EXISTS locations (
      id INTEGER PRIMARY KEY,
      parent_id INTEGER REFERENCES locations(id) ON DELETE CASCADE,
      name TEXT NOT NULL,
      sort_order INTEGER DEFAULT 0
    );
    CREATE INDEX IF NOT EXISTS locations_parent ON locations(parent_id);

    CREATE TABLE IF NOT EXISTS user_ratings (
      id INTEGER PRIMARY KEY,
      title_id INTEGER NOT NULL UNIQUE REFERENCES titles(id) ON DELETE CASCADE,
      rating REAL NOT NULL CHECK (rating >= 0.0 AND rating <= 10.0),
      created_at TEXT DEFAULT CURRENT_TIMESTAMP,
      updated_at TEXT DEFAULT CURRENT_TIMESTAMP
    );
    CREATE INDEX IF NOT EXISTS user_ratings_title ON user_ratings(title_id);
    CREATE INDEX IF NOT EXISTS user_ratings_score ON user_ratings(rating);

    CREATE TABLE IF NOT EXISTS watches (
      id INTEGER PRIMARY KEY,
      title_id INTEGER NOT NULL REFERENCES titles(id) ON DELETE CASCADE,
      watched_date TEXT,
      notes TEXT,
      date_bucket TEXT,
      created_at TEXT DEFAULT CURRENT_TIMESTAMP
    );
    CREATE INDEX IF NOT EXISTS watches_title_date ON watches(title_id, watched_date DESC);
    CREATE INDEX IF NOT EXISTS watches_date ON watches(watched_date DESC);

    CREATE TABLE IF NOT EXISTS omdb_ratings (
      title_id INTEGER PRIMARY KEY REFERENCES titles(id) ON DELETE CASCADE,
      imdb_id TEXT NOT NULL,
      imdb_rating REAL,
      imdb_votes INTEGER,
      rotten_tomatoes_score INTEGER,
      metacritic_score INTEGER,
      fetched_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS omdb_ratings_fetched ON omdb_ratings(fetched_at);
    """)

    # Check copies table for location_id
    has_copies = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='copies'").fetchone()
    if has_copies:
        copy_cols = [r[1] for r in con.execute("PRAGMA table_info(copies)").fetchall()]
        if "location_id" not in copy_cols:
            con.execute("PRAGMA foreign_keys=OFF")
            con.executescript("""
            CREATE TABLE copies_new (
              id INTEGER PRIMARY KEY,
              title_id INTEGER NOT NULL REFERENCES titles(id) ON DELETE CASCADE,
              kind TEXT NOT NULL CHECK (kind IN ('physical','digital')),
              format TEXT NOT NULL,
              service TEXT,
              location_id INTEGER REFERENCES locations(id) ON DELETE SET NULL,
              added_by TEXT,
              created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            INSERT INTO copies_new (id, title_id, kind, format, service, added_by, created_at, updated_at)
              SELECT id, title_id, kind, format, service, added_by, created_at, updated_at FROM copies;
            DROP TABLE copies;
            ALTER TABLE copies_new RENAME TO copies;
            CREATE INDEX IF NOT EXISTS copies_title ON copies(title_id);
            CREATE INDEX IF NOT EXISTS copies_location ON copies(location_id);
            """)
            con.execute("PRAGMA foreign_keys=ON")
        else:
            con.execute("CREATE INDEX IF NOT EXISTS copies_location ON copies(location_id)")

    has_watches = con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='watches'").fetchone()
    if has_watches:
        cols = [r[1] for r in con.execute("PRAGMA table_info(watches)").fetchall()]
        if "notes" not in cols:
            con.execute("ALTER TABLE watches ADD COLUMN notes TEXT")
        if "date_bucket" not in cols:
            con.execute("ALTER TABLE watches ADD COLUMN date_bucket TEXT")

        # If watched_date is NOT NULL, recreate table to allow NULL
        watches_info = con.execute("PRAGMA table_info(watches)").fetchall()
        needs_recreation = False
        for col in watches_info:
            if col[1] == "watched_date" and col[3] == 1:
                needs_recreation = True
                break
        if needs_recreation:
            con.execute("PRAGMA foreign_keys=OFF")
            con.executescript("""
            CREATE TABLE watches_new (
              id INTEGER PRIMARY KEY,
              title_id INTEGER NOT NULL REFERENCES titles(id) ON DELETE CASCADE,
              watched_date TEXT,
              notes TEXT,
              date_bucket TEXT,
              created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            INSERT INTO watches_new (id, title_id, watched_date, notes, date_bucket, created_at)
              SELECT id, title_id, watched_date, notes, date_bucket, created_at FROM watches;
            DROP TABLE watches;
            ALTER TABLE watches_new RENAME TO watches;
            CREATE INDEX IF NOT EXISTS watches_title_date ON watches(title_id, watched_date DESC);
            CREATE INDEX IF NOT EXISTS watches_date ON watches(watched_date DESC);
            """)
            con.execute("PRAGMA foreign_keys=ON")

    # v6: an editor-uploaded cover that overrides the TMDB poster
    title_cols = [r[1] for r in con.execute("PRAGMA table_info(titles)").fetchall()]
    if "custom_poster_file" not in title_cols:
        con.execute("ALTER TABLE titles ADD COLUMN custom_poster_file TEXT")

    # v7: editor override for the US certification (survives TMDB refresh; not in TITLE_COLS)
    if "certification_override" not in title_cols:
        con.execute("ALTER TABLE titles ADD COLUMN certification_override TEXT")

    # v8: Ask usage log (no question text)
    con.executescript("""
    CREATE TABLE IF NOT EXISTS ask_log (
      id INTEGER PRIMARY KEY,
      ts REAL NOT NULL,                 -- unix time
      editor TEXT,                      -- g.editor: Access email or 'lan'
      rounds INTEGER NOT NULL,
      input_tokens INTEGER NOT NULL DEFAULT 0,
      output_tokens INTEGER NOT NULL DEFAULT 0,
      status TEXT NOT NULL              -- pending | ok | capped | api_error | timeout | error | max_tokens | refused
    );
    CREATE INDEX IF NOT EXISTS ask_log_ts ON ask_log(ts);
    """)

    # v9: people and watch attendance (no rows written)
    con.executescript("""
    CREATE TABLE IF NOT EXISTS people (
      id INTEGER PRIMARY KEY,
      name TEXT NOT NULL COLLATE NOCASE UNIQUE,
      kind TEXT NOT NULL CHECK (kind IN ('adult', 'kid')),
      color TEXT NOT NULL,                       -- palette key: green | blue | red | pink | purple
      sort_order INTEGER NOT NULL DEFAULT 0,
      active INTEGER NOT NULL DEFAULT 1,
      created_at TEXT DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS watch_people (
      watch_id  INTEGER NOT NULL REFERENCES watches(id) ON DELETE CASCADE,
      person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE RESTRICT,
      PRIMARY KEY (watch_id, person_id)
    ) WITHOUT ROWID;
    CREATE INDEX IF NOT EXISTS watch_people_person ON watch_people(person_id);
    """)

    # v10: copy details. After the copies rebuild above, so every earlier version ends with the same table.
    copy_cols = {r[1] for r in con.execute("PRAGMA table_info(copies)")}
    for col, ddl in COPY_DETAIL_COLUMNS:
        if copy_cols and col not in copy_cols:
            con.execute(f"ALTER TABLE copies ADD COLUMN {col} {ddl}")

    # v11: the wish list. A want is one row per title, independent of copies (a title can be wanted on 4K UHD while
    # owned on Digital HD). wanted_format is NULL ("any copy") or one of FORMATS, checked in the app like copies.format.
    # wish_items remembers what was pushed to the family Wish Lists app and survives the want being cleared.
    con.executescript("""
    CREATE TABLE IF NOT EXISTS wants (
      title_id      INTEGER PRIMARY KEY REFERENCES titles(id) ON DELETE CASCADE,
      wanted_format TEXT,
      note          TEXT CHECK (note IS NULL OR length(note) <= 140),
      created_at    TEXT DEFAULT CURRENT_TIMESTAMP
    );
    CREATE TABLE IF NOT EXISTS wish_items (
      id            INTEGER PRIMARY KEY,
      title_id      INTEGER NOT NULL REFERENCES titles(id) ON DELETE CASCADE,
      person_id     INTEGER,
      person_name   TEXT,
      item_id       INTEGER,
      wanted_format TEXT,
      created_at    TEXT DEFAULT CURRENT_TIMESTAMP
    );
    CREATE INDEX IF NOT EXISTS wish_items_title ON wish_items(title_id);
    """)

    # v12: lists. Watch Soon is created once on every database (the partial unique index makes a second one
    # impossible); it can be neither renamed nor deleted (lists.py and the /admin/api/lists routes refuse).
    con.executescript(LISTS_DDL)

    # v13: a YouTube video id on a copy, last, so a migrated table and a new one have the same columns in the same
    # order (after the v10 details, so the old copies rebuild above ends with it too). One id belongs to one copy.
    copy_cols = {r[1] for r in con.execute("PRAGMA table_info(copies)")}
    if copy_cols and "youtube_id" not in copy_cols:
        con.execute("ALTER TABLE copies ADD COLUMN youtube_id TEXT")
    if copy_cols:
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS copies_youtube_id ON copies(youtube_id) "
                    "WHERE youtube_id IS NOT NULL")

    # v14: a Fandango at Home id on a copy, after the YouTube id, last (spec 2026-11-27-fandango-play-design §3). It is
    # independent of the YouTube id: one copy may hold both. One id belongs to one copy.
    copy_cols = {r[1] for r in con.execute("PRAGMA table_info(copies)")}
    if copy_cols and "fandango_id" not in copy_cols:
        con.execute("ALTER TABLE copies ADD COLUMN fandango_id TEXT")
    if copy_cols:
        con.execute("CREATE UNIQUE INDEX IF NOT EXISTS copies_fandango_id ON copies(fandango_id) "
                    "WHERE fandango_id IS NOT NULL")

    # v15: a target price on a want, in cents, shipping included (spec 2026-11-27-wishlist-price-watch-design §6).
    # NULL means the want is not watched. Editor-only like the want. The CHECK mirrors the app's 0.01 to 999.99.
    want_cols = {r[1] for r in con.execute("PRAGMA table_info(wants)")}
    if "target_cents" not in want_cols:
        con.execute("ALTER TABLE wants ADD COLUMN target_cents INTEGER "
                    "CHECK (target_cents IS NULL OR (target_cents >= 1 AND target_cents <= 99999))")

    # v16: the cheapest matching eBay listing for a watched want (spec 2026-11-27-wishlist-price-watch-design §6), one
    # row per want and gone with it. A check that found nothing keeps the row with empty listing fields, so checked_at
    # survives. Public listing details only: nothing about the seller is stored (the eBay exemption from account
    # deletion notifications depends on it). Editor-only like the want.
    con.executescript("""
    CREATE TABLE IF NOT EXISTS want_offers (
      title_id       INTEGER PRIMARY KEY REFERENCES wants(title_id) ON DELETE CASCADE,
      item_id        TEXT,
      listing_title  TEXT,
      url            TEXT,
      item_cents     INTEGER CHECK (item_cents IS NULL OR item_cents >= 0),
      shipping_cents INTEGER CHECK (shipping_cents IS NULL OR shipping_cents >= 0),
      total_cents    INTEGER CHECK (total_cents IS NULL OR total_cents >= 0),
      condition      TEXT,
      ships_from     TEXT,
      checked_at     TEXT NOT NULL,
      CHECK ((item_id IS NULL) = (total_cents IS NULL))
    );
    """)

    # v17: every eBay listing a want's price drop was sent to Home Assistant for, with the lowest total sent (spec
    # 2026-11-27-wishlist-price-watch-design §5, §6), so a listing is announced once per deal, and not again when it
    # returns to the cheapest spot. One row per want and listing, gone with the want; a changed target or format
    # keeps it. Listing details only: no seller, no title, no link. Editor-only like the want.
    con.executescript("""
    CREATE TABLE IF NOT EXISTS want_notified (
      title_id     INTEGER NOT NULL REFERENCES wants(title_id) ON DELETE CASCADE,
      item_id      TEXT NOT NULL,
      total_cents  INTEGER NOT NULL CHECK (total_cents >= 0),
      notified_at  TEXT NOT NULL,
      PRIMARY KEY (title_id, item_id)
    );
    """)


def init_db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    con = connect()
    con.executescript(SCHEMA)
    migrate(con)
    con.execute("INSERT OR REPLACE INTO meta VALUES ('schema', ?)", (SCHEMA_VERSION,))
    con.commit()
    con.close()
    for p in IMAGE_DIR.glob("*.part"):  # downloads interrupted by a restart
        p.unlink(missing_ok=True)
