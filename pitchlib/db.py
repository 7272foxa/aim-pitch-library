"""SQLite storage for stocks, pitches, documents, drivers/risks, KPIs and comps."""
from __future__ import annotations

import json
import re
import unicodedata
import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from . import cloud

DATA_DIR = Path(os.environ.get("PITCHLIB_DATA_DIR", Path(__file__).resolve().parent.parent / "data"))
DB_PATH = DATA_DIR / "pitchlib.db"
FILES_DIR = DATA_DIR / "files"

DEFAULT_PORTFOLIOS = [("International", "ACWX"), ("Small Cap", "IWM")]
# Pitches made for a stock-pitch competition instead of a fund are filed under a competition, which lives in the
# portfolios table with type 'competition' (so it has a benchmark for performance). Competitions have no fund vote.
DEFAULT_COMPETITIONS = [("Competition", "SPY")]
ALL_COMPETITIONS = "All competitions"   # filter value: any competition
ALL_FUNDS = "All fund portfolios"       # filter value: anything that isn't a competition

SCHEMA = """
CREATE TABLE IF NOT EXISTS portfolios (
    name TEXT PRIMARY KEY,
    benchmark TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS stocks (
    ticker TEXT PRIMARY KEY,
    name TEXT,
    sector TEXT,
    industry TEXT,
    industry_key TEXT,
    country TEXT,
    currency TEXT,
    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS pitches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker TEXT NOT NULL REFERENCES stocks(ticker),
    kind TEXT NOT NULL DEFAULT 'pitch',          -- 'pitch' or 'revisit'
    portfolio TEXT,
    pitch_date TEXT,                             -- YYYY-MM-DD
    analysts TEXT,                               -- comma separated
    recommendation TEXT,
    price_target REAL,
    price_target_currency TEXT,
    price_at_pitch REAL,
    added TEXT,                                  -- vote outcome: 'Yes' (added to portfolio) or 'No'
    exec_summary TEXT,
    catalysts TEXT,                              -- JSON list of {text, source_file, location}
    extraction_status TEXT DEFAULT 'pending',    -- pending | done | failed | skipped
    extraction_error TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pitch_id INTEGER NOT NULL REFERENCES pitches(id) ON DELETE CASCADE,
    filename TEXT NOT NULL,
    path TEXT NOT NULL,
    doc_role TEXT,                               -- write-up | model | deck | revisit | other
    text TEXT,
    readable INTEGER DEFAULT 1,
    note TEXT
);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pitch_id INTEGER NOT NULL REFERENCES pitches(id) ON DELETE CASCADE,
    ticker TEXT NOT NULL,
    type TEXT NOT NULL,                          -- driver | risk
    title TEXT,
    detail TEXT,
    quote TEXT,
    source_file TEXT,
    location TEXT,
    quote_verified INTEGER                       -- 1 if the quote was found word-for-word in the source text
);
CREATE TABLE IF NOT EXISTS kpis (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id INTEGER NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    ticker TEXT NOT NULL,
    name TEXT NOT NULL,
    description TEXT,
    data_source TEXT,
    good_direction TEXT,                         -- up | down | stable
    yahoo_metric TEXT,                           -- key in market.METRICS or 'none'
    check_note TEXT,
    created_by TEXT DEFAULT 'ai'
);
CREATE TABLE IF NOT EXISTS comps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pitch_id INTEGER NOT NULL REFERENCES pitches(id) ON DELETE CASCADE,
    ticker TEXT NOT NULL,
    peer_ticker TEXT,
    peer_name TEXT
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT DEFAULT CURRENT_TIMESTAMP,
    who TEXT,
    action TEXT,
    ticker TEXT,
    detail TEXT
);
CREATE TABLE IF NOT EXISTS reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    week_of TEXT,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    created_by TEXT,
    path TEXT,                                   -- PDF location (local path or sb://reports/...)
    pack_json TEXT,                              -- the news pack the summary was written from
    summary_json TEXT,
    emailed_to TEXT
);
CREATE TABLE IF NOT EXISTS sector_etfs (           -- sector -> sector ETF, per portfolio ('' = default for all)
    portfolio TEXT NOT NULL DEFAULT '',
    sector TEXT NOT NULL,
    etf TEXT NOT NULL,
    PRIMARY KEY (portfolio, sector)
);
CREATE TABLE IF NOT EXISTS stock_sector_etf (       -- per-stock override of the sector ETF
    ticker TEXT PRIMARY KEY,
    etf TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS search_index USING fts5(
    pitch_id UNINDEXED, ticker, name, sector, industry, summary, items, doctext,
    tokenize = 'porter unicode61'
);
"""


_init_lock = threading.Lock()
_ready = False
_state = threading.local()   # per-thread (= per Streamlit session run) deferral of uploads


@contextmanager
def deferred_push():
    """Upload the database once at the end of a block (e.g. one page run or a bulk import), not after every write."""
    depth = getattr(_state, "depth", 0)
    _state.depth = depth + 1
    try:
        yield
    finally:
        _state.depth = depth
        if depth == 0 and getattr(_state, "dirty", False):
            _state.dirty = False
            if cloud.enabled():
                cloud.push_db(DB_PATH)


def init() -> None:
    """Create the data folder and tables. With Supabase set up, first download the saved library (once per run)."""
    global _ready
    with _init_lock:
        if _ready:
            return
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        FILES_DIR.mkdir(parents=True, exist_ok=True)
        if cloud.enabled():
            cloud.pull_db(DB_PATH)  # raises if Supabase can't be read, so an empty library never overwrites the real one
        _ready = True
    with connect() as c:
        c.executescript(SCHEMA)
        cols = {r[1] for r in c.execute("PRAGMA table_info(stocks)")}
        if "website" not in cols:  # added Dec 2026 for company logos
            c.execute("ALTER TABLE stocks ADD COLUMN website TEXT")
        _ensure_listing_cols(c)
        pcols = {r[1] for r in c.execute("PRAGMA table_info(pitches)")}
        if "notes" not in pcols:  # added Dec 2026: free notes, e.g. for an earlier pitch recorded without files
            c.execute("ALTER TABLE pitches ADD COLUMN notes TEXT")
        icols = {r[1] for r in c.execute("PRAGMA table_info(items)")}
        if "themes" not in icols:  # added Dec 2026: driver types ("; "-joined names from pitchlib.themes)
            c.execute("ALTER TABLE items ADD COLUMN themes TEXT")
        from . import themes as _themes
        for r in c.execute("SELECT id, title, detail, type FROM items WHERE themes IS NULL").fetchall():
            c.execute("UPDATE items SET themes=? WHERE id=?", (_themes.join(_themes.classify(r[1], r[2], kind=r[3])), r[0]))
        fcols = {r[1] for r in c.execute("PRAGMA table_info(portfolios)")}
        if "type" not in fcols:  # added Dec 2026: 'fund' or 'competition'
            c.execute("ALTER TABLE portfolios ADD COLUMN type TEXT NOT NULL DEFAULT 'fund'")
        for name, bench in DEFAULT_PORTFOLIOS:
            c.execute("INSERT OR IGNORE INTO portfolios(name, benchmark) VALUES (?, ?)", (name, bench))
        for name, bench in DEFAULT_COMPETITIONS:
            c.execute("INSERT OR IGNORE INTO portfolios(name, benchmark, type) VALUES (?, ?, 'competition')", (name, bench))
        _ensure_sector_tables(c)
        _ensure_settings(c)


@contextmanager
def connect():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
        changed = conn.total_changes > 0
    finally:
        conn.close()
    if changed and cloud.enabled():
        if getattr(_state, "depth", 0):
            _state.dirty = True
        else:
            cloud.push_db(DB_PATH)


def rows(sql: str, params=()) -> list[dict]:
    with connect() as c:
        return [dict(r) for r in c.execute(sql, params).fetchall()]


def one(sql: str, params=()) -> dict | None:
    r = rows(sql, params)
    return r[0] if r else None


def execute(sql: str, params=()) -> int:
    with connect() as c:
        cur = c.execute(sql, params)
        return cur.lastrowid


# ---------- portfolios ----------
def portfolios() -> dict[str, str]:
    """Every portfolio and competition a pitch can be filed under, name -> benchmark. Funds first, then competitions."""
    return {r["name"]: r["benchmark"] for r in rows(
        "SELECT * FROM portfolios ORDER BY CASE WHEN type = 'competition' THEN 1 ELSE 0 END, name")}


def funds() -> dict[str, str]:
    return {r["name"]: r["benchmark"] for r in rows("SELECT * FROM portfolios WHERE type != 'competition' ORDER BY name")}


def competitions() -> dict[str, str]:
    return {r["name"]: r["benchmark"] for r in rows("SELECT * FROM portfolios WHERE type = 'competition' ORDER BY name")}


def is_competition(name: str | None) -> bool:
    return bool(name) and one("SELECT 1 AS x FROM portfolios WHERE name = ? AND type = 'competition'", (name,)) is not None


def add_portfolio(name: str, benchmark: str, kind: str = "fund") -> None:
    execute("INSERT OR REPLACE INTO portfolios(name, benchmark, type) VALUES (?, ?, ?)",
            (name.strip(), benchmark.strip().upper(), "competition" if kind == "competition" else "fund"))


# ---------- sector ETFs ----------
# Each pitch is also compared with an ETF for its stock's sector (Yahoo's 11 sectors). The map is per portfolio, so a
# small-cap stock is compared with small-cap sector peers and an international one with global sector peers; any
# portfolio or competition without its own entry uses the default (SPDR Select Sector ETFs, US large cap).
# A blank cell falls back to the default. Editable in Settings; a stock can also have its own ETF (stock page).
SECTORS = ["Technology", "Healthcare", "Financial Services", "Industrials", "Consumer Cyclical", "Consumer Defensive",
           "Energy", "Basic Materials", "Utilities", "Communication Services", "Real Estate"]
DEFAULT_SECTOR_ETFS = {
    "": {"Technology": "XLK", "Healthcare": "XLV", "Financial Services": "XLF", "Industrials": "XLI",
         "Consumer Cyclical": "XLY", "Consumer Defensive": "XLP", "Energy": "XLE", "Basic Materials": "XLB",
         "Utilities": "XLU", "Communication Services": "XLC", "Real Estate": "XLRE"},
    # Invesco S&P SmallCap 600 sector ETFs (no small-cap real estate fund: falls back to the default)
    "Small Cap": {"Technology": "PSCT", "Healthcare": "PSCH", "Financial Services": "PSCF", "Industrials": "PSCI",
                  "Consumer Cyclical": "PSCD", "Consumer Defensive": "PSCC", "Energy": "PSCE",
                  "Basic Materials": "PSCM", "Utilities": "PSCU", "Communication Services": "PSCU"},
    # iShares Global sector ETFs (global incl. the US; there is no free, liquid ex-US sector set)
    "International": {"Technology": "IXN", "Healthcare": "IXJ", "Financial Services": "IXG", "Industrials": "EXI",
                      "Consumer Cyclical": "RXI", "Consumer Defensive": "KXI", "Energy": "IXC", "Basic Materials": "MXI",
                      "Utilities": "JXI", "Communication Services": "IXP", "Real Estate": "REET"},
}
# Sector names typed by hand or taken from a write-up (GICS wording) -> Yahoo's sector names
SECTOR_ALIASES = {"information technology": "Technology", "tech": "Technology", "health care": "Healthcare",
                  "financials": "Financial Services", "financial": "Financial Services", "finance": "Financial Services",
                  "consumer discretionary": "Consumer Cyclical", "consumer staples": "Consumer Defensive",
                  "materials": "Basic Materials", "telecommunication services": "Communication Services",
                  "telecommunications": "Communication Services", "communication": "Communication Services",
                  "industrial": "Industrials", "utility": "Utilities", "realestate": "Real Estate"}


def norm_sector(sector: str | None) -> str | None:
    """A sector name in Yahoo's wording, or None if it isn't one of the 11."""
    x = (sector or "").strip()
    if not x:
        return None
    for s in SECTORS:
        if s.lower() == x.lower():
            return s
    return SECTOR_ALIASES.get(x.lower())


SECTOR_TABLES = """
CREATE TABLE IF NOT EXISTS sector_etfs (portfolio TEXT NOT NULL DEFAULT '', sector TEXT NOT NULL, etf TEXT NOT NULL,
                                        PRIMARY KEY (portfolio, sector));
CREATE TABLE IF NOT EXISTS stock_sector_etf (ticker TEXT PRIMARY KEY, etf TEXT NOT NULL);
"""
_sector_ok = [False]


def _ensure_sector_tables(c=None) -> None:
    """Create and seed the sector ETF tables in a library that predates them (added Dec 2026). The app process can
    outlive an update (init() then doesn't run again), so the sector functions call this too. Seeding inserts rows,
    so the upgraded library is saved to Supabase as well."""
    if _sector_ok[0] and c is None:
        return
    if c is None:
        with connect() as c2:
            _ensure_sector_tables(c2)
        return
    c.executescript(SECTOR_TABLES)
    if not c.execute("SELECT 1 FROM sector_etfs LIMIT 1").fetchone():  # seeded once, then editable
        c.executemany("INSERT INTO sector_etfs(portfolio, sector, etf) VALUES (?, ?, ?)",
                      [(pf, sec, etf) for pf, m in DEFAULT_SECTOR_ETFS.items() for sec, etf in m.items()])
    _sector_ok[0] = True


_settings_ok = [False]


def _ensure_settings(c=None) -> None:
    """Key/value table for editable app settings (added Dec 2026, e.g. the IPS review thresholds). Created lazily,
    because the running app may predate it."""
    if _settings_ok[0] and c is None:
        return
    if c is None:
        with connect() as c2:
            _ensure_settings(c2)
        return
    c.execute("CREATE TABLE IF NOT EXISTS app_settings (key TEXT PRIMARY KEY, value TEXT)")
    _settings_ok[0] = True


def get_settings(prefix: str = "") -> dict[str, str]:
    _ensure_settings()
    return {r["key"]: r["value"] for r in rows("SELECT * FROM app_settings WHERE key LIKE ?", (prefix + "%",))}


def set_settings(values: dict[str, object]) -> None:
    """Writing a row also saves an upgraded library (with the new table) to Supabase."""
    _ensure_settings()
    with connect() as c:
        c.executemany("INSERT OR REPLACE INTO app_settings(key, value) VALUES (?, ?)",
                      [(k, str(v)) for k, v in values.items()])


def sector_etf_map() -> dict[str, dict[str, str]]:
    """Portfolio ('' = default) -> sector -> ETF."""
    _ensure_sector_tables()
    out: dict[str, dict[str, str]] = {}
    for r in rows("SELECT * FROM sector_etfs"):
        out.setdefault(r["portfolio"], {})[r["sector"]] = r["etf"]
    return out


def set_sector_etf_map(m: dict[str, dict[str, str]]) -> None:
    """Replace the whole map (blank cells are left out, so they fall back to the default)."""
    _ensure_sector_tables()
    with connect() as c:
        c.execute("DELETE FROM sector_etfs")
        c.executemany("INSERT INTO sector_etfs(portfolio, sector, etf) VALUES (?, ?, ?)",
                      [(pf, sec, etf.strip().upper()) for pf, d in m.items() for sec, etf in d.items()
                       if etf and etf.strip()])


def stock_sector_etfs() -> dict[str, str]:
    _ensure_sector_tables()
    return {r["ticker"]: r["etf"] for r in rows("SELECT * FROM stock_sector_etf")}


def set_stock_sector_etf(ticker: str, etf: str | None) -> None:
    """Give one stock its own sector ETF, or (etf blank) go back to the sector map."""
    _ensure_sector_tables()
    if etf and etf.strip():
        execute("INSERT OR REPLACE INTO stock_sector_etf(ticker, etf) VALUES (?, ?)", (ticker.upper(), etf.strip().upper()))
    else:
        execute("DELETE FROM stock_sector_etf WHERE ticker=?", (ticker.upper(),))


def sector_etf(ticker: str, sector: str | None, portfolio: str | None,
               emap: dict | None = None, overrides: dict | None = None) -> tuple[str | None, str]:
    """(ETF, where it came from) for a pitch: the stock's own ETF, else its portfolio's map, else the default map.
    Where-from is 'stock', 'portfolio', 'default', or why there is none ('no sector', 'sector not mapped')."""
    overrides = stock_sector_etfs() if overrides is None else overrides
    if overrides.get((ticker or "").upper()):
        return overrides[ticker.upper()], "stock"
    sec = norm_sector(sector)
    if not sec:
        return None, ("no sector" if not (sector or "").strip() else f"sector '{sector}' not mapped")
    emap = sector_etf_map() if emap is None else emap
    if (emap.get(portfolio or "") or {}).get(sec) and portfolio:
        return emap[portfolio][sec], "portfolio"
    if (emap.get("") or {}).get(sec):
        return emap[""][sec], "default"
    return None, f"no ETF set for {sec}"


# ---------- stocks ----------
def upsert_stock(ticker: str, name=None, sector=None, industry=None, industry_key=None, country=None, currency=None) -> None:
    ticker = ticker.strip().upper()
    existing = one("SELECT * FROM stocks WHERE ticker=?", (ticker,))
    if existing:
        execute(
            """UPDATE stocks SET name=COALESCE(?, name), sector=COALESCE(?, sector), industry=COALESCE(?, industry),
               industry_key=COALESCE(?, industry_key), country=COALESCE(?, country), currency=COALESCE(?, currency),
               updated_at=CURRENT_TIMESTAMP WHERE ticker=?""",
            (name, sector, industry, industry_key, country, currency, ticker),
        )
    else:
        execute(
            "INSERT INTO stocks(ticker, name, sector, industry, industry_key, country, currency) VALUES (?,?,?,?,?,?,?)",
            (ticker, name, sector, industry, industry_key, country, currency),
        )


_NAME_FILLER = {"inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited", "plc", "llc", "lp",
                "sa", "ag", "nv", "se", "spa", "ab", "asa", "as", "oyj", "kk", "bhd", "tbk", "the", "holdings", "holding",
                "group", "class", "cl", "ordinary", "shares", "share", "adr", "ads", "sponsored", "new", "de", "a", "b"}


def norm_ticker(ticker: str) -> str:
    """Ticker in one spelling: upper case, '-' and '/' read as '.', spaces dropped (BRK-B, brk.b -> BRK.B)."""
    return re.sub(r"\s+", "", (ticker or "").upper()).replace("-", ".").replace("/", ".")


def base_ticker(ticker: str) -> str:
    """Ticker without its exchange suffix (NESN.SW -> NESN, 7203.T -> 7203). A one-letter suffix after letters is
    read as a share class and kept (BRK.B)."""
    t = norm_ticker(ticker)
    head, _, tail = t.rpartition(".")
    if not head:
        return t
    if len(tail) >= 2 or head.isdigit():
        return head
    return t


def norm_name(name: str) -> str:
    """Company name without punctuation and filler words (Apple Inc. -> apple, The Coca-Cola Company -> coca cola)."""
    plain = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    words = re.sub(r"[^a-z0-9]+", " ", plain.replace(".", "").replace("&", " and ")).split()
    return " ".join(w for w in words if w not in _NAME_FILLER)


def lookalike_stocks(ticker: str, name: str | None = None) -> list[tuple[dict, str]]:
    """Stocks already in the library that look like the same company under another ticker:
    the same ticker spelled differently (BRK-B / BRK.B), the same ticker on another exchange (NESN / NESN.SW),
    or the same company name. The exact ticker itself is left out. Returns [(stock, why)]."""
    t = (ticker or "").strip().upper()
    nt, bt, nn = norm_ticker(t), base_ticker(t), norm_name(name or "")
    out = []
    for s in rows("SELECT * FROM stocks"):
        if s["ticker"] == t:
            continue
        why = None
        if t and norm_ticker(s["ticker"]) == nt:
            why = "same ticker, written differently"
        elif t and base_ticker(s["ticker"]) == bt:
            why = "same ticker on another exchange"
        elif nn and len(nn) >= 3 and norm_name(s.get("name") or "") == nn:
            why = "same company name"
        if why:
            out.append((s, why))
    return out


def duplicate_stocks() -> list[tuple[dict, dict, str]]:
    """Pairs of stocks in the library that look like the same company: [(a, b, why)], each pair once."""
    seen, out = set(), []
    for s in rows("SELECT * FROM stocks ORDER BY ticker"):
        for other, why in lookalike_stocks(s["ticker"], s.get("name")):
            key = tuple(sorted((s["ticker"], other["ticker"])))
            if key not in seen:
                seen.add(key)
                out.append((s, other, why))
    return out


def duplicate_pitches() -> list[list[dict]]:
    """Groups of two or more pitches (or revisits) of the same stock, type and date."""
    groups = rows("""SELECT ticker, kind, pitch_date FROM pitches WHERE pitch_date IS NOT NULL AND pitch_date <> ''
                     GROUP BY ticker, kind, pitch_date HAVING COUNT(*) > 1 ORDER BY ticker, pitch_date""")
    return [rows("""SELECT p.*, (SELECT COUNT(*) FROM documents d WHERE d.pitch_id = p.id) AS n_docs
                    FROM pitches p WHERE ticker=? AND kind=? AND pitch_date=? ORDER BY id""",
                 (g["ticker"], g["kind"], g["pitch_date"])) for g in groups]


def set_website(ticker: str, website: str) -> None:
    execute("UPDATE stocks SET website=? WHERE ticker=? AND (website IS NULL OR website='')", (website, ticker.upper()))


def stock(ticker: str) -> dict | None:
    return one("SELECT * FROM stocks WHERE ticker=?", (ticker.upper(),))


def all_stocks() -> list[dict]:
    return rows(
        """SELECT s.*, COUNT(p.id) AS n_pitches, SUM(p.kind = 'pitch') AS n_original, MAX(p.pitch_date) AS last_date,
                  GROUP_CONCAT(DISTINCT p.portfolio) AS portfolios
           FROM stocks s LEFT JOIN pitches p ON p.ticker = s.ticker
           GROUP BY s.ticker ORDER BY s.ticker"""
    )


# ---------- stocks no longer public ----------
# A stock that stopped trading (acquired, taken private, delisted...) keeps its pitches but gets a listing status,
# the date it stopped trading and, when known, the final price (deal price per share or last trade). The app then
# stops asking Yahoo for live numbers and measures performance up to that date instead of showing blanks.
LISTING_REASONS = ["Acquired", "Taken private", "Merged", "Delisted", "Bankrupt", "Other"]


def listing(ticker: str) -> dict | None:
    """The stock's 'no longer public' record, or None while it still trades."""
    s = stock(ticker)
    return s if s and s.get("listing_status") else None


def not_public() -> dict[str, dict]:
    """Ticker -> stock row, for every stock marked as no longer public."""
    return {r["ticker"]: r for r in rows("SELECT * FROM stocks") if r.get("listing_status")}


LISTING_COLS = (("listing_status", "TEXT"), ("listing_date", "TEXT"), ("final_price", "REAL"), ("listing_note", "TEXT"))


def _ensure_listing_cols(c) -> bool:
    """Add the no-longer-public columns to an older library (added Dec 2026). True if any were added."""
    have = {r[1] for r in c.execute("PRAGMA table_info(stocks)")}
    added = False
    for col, typ in LISTING_COLS:
        if col not in have:
            c.execute(f"ALTER TABLE stocks ADD COLUMN {col} {typ}")
            # ALTER doesn't count as a changed row, so touch the table: the upgraded library is then saved to
            # Supabase too, and a fresh download elsewhere already has the columns.
            c.execute("UPDATE stocks SET listing_status = NULL WHERE rowid = (SELECT MIN(rowid) FROM stocks)")
            added = True
    return added


def set_listing(ticker: str, status: str | None, date: str | None = None, final_price: float | None = None,
                note: str | None = None) -> None:
    """Mark a stock as no longer public (status = one of LISTING_REASONS), or public again (status None)."""
    with connect() as c:  # make sure the columns exist even if this copy of the library predates them
        _ensure_listing_cols(c)
    if status:
        execute("UPDATE stocks SET listing_status=?, listing_date=?, final_price=?, listing_note=? WHERE ticker=?",
                (status, date or None, final_price, note or None, ticker.upper()))
    else:
        execute("UPDATE stocks SET listing_status=NULL, listing_date=NULL, final_price=NULL, listing_note=NULL "
                "WHERE ticker=?", (ticker.upper(),))


def listing_label(s: dict | None) -> str:
    """Short label such as 'Acquired 2024-03-01', or '' for a stock that still trades."""
    if not s or not s.get("listing_status"):
        return ""
    return " ".join(filter(None, [s["listing_status"], s.get("listing_date") or ""]))


# ---------- pitches ----------
def create_pitch(ticker: str, kind: str, portfolio: str, pitch_date: str | None, added: str | None) -> int:
    if is_competition(portfolio):
        added = None  # no fund vote on a competition pitch
    return execute(
        "INSERT INTO pitches(ticker, kind, portfolio, pitch_date, added) VALUES (?,?,?,?,?)",
        (ticker.upper(), kind, portfolio, pitch_date, added),
    )


def pitch(pitch_id: int) -> dict | None:
    p = one("SELECT * FROM pitches WHERE id=?", (pitch_id,))
    if p:
        p["catalysts"] = json.loads(p["catalysts"]) if p["catalysts"] else []
    return p


def pitches_for(ticker: str, kind: str | None = None) -> list[dict]:
    sql = "SELECT * FROM pitches WHERE ticker=?"
    params: list = [ticker.upper()]
    if kind:
        sql += " AND kind=?"
        params.append(kind)
    sql += " ORDER BY COALESCE(pitch_date, created_at) DESC"
    out = rows(sql, params)
    for p in out:
        p["catalysts"] = json.loads(p["catalysts"]) if p["catalysts"] else []
    return out


def update_pitch(pitch_id: int, **fields) -> None:
    if not fields:
        return
    if "catalysts" in fields and not isinstance(fields["catalysts"], str):
        fields["catalysts"] = json.dumps(fields["catalysts"])
    pf = fields["portfolio"] if "portfolio" in fields else (pitch_row := one(
        "SELECT portfolio FROM pitches WHERE id=?", (pitch_id,))) and pitch_row["portfolio"]
    if is_competition(pf) and ("added" in fields or "portfolio" in fields):
        fields["added"] = None  # no fund vote on a competition pitch
    cols = ", ".join(f"{k}=?" for k in fields)
    execute(f"UPDATE pitches SET {cols} WHERE id=?", (*fields.values(), pitch_id))
    if "portfolio" in fields:
        reindex(pitch_id)  # the portfolio / competition name is searchable


def delete_pitch(pitch_id: int) -> None:
    for d in documents(pitch_id):
        # Identical uploads share one stored file (see storage.py), so only remove it when nothing else uses it.
        if not one("SELECT 1 FROM documents WHERE path=? AND pitch_id<>? LIMIT 1", (d["path"], pitch_id)):
            delete_file(d["path"])
    p = one("SELECT ticker FROM pitches WHERE id=?", (pitch_id,))
    if p and cloud.enabled():  # the saved AI pitch file isn't a document row, so it used to be left behind
        delete_file(cloud.to_path(cloud.file_key(p["ticker"], pitch_id, "ai_pitch_file.json")))
    with connect() as c:
        c.execute("DELETE FROM search_index WHERE pitch_id=?", (pitch_id,))
        c.execute("DELETE FROM kpis WHERE item_id IN (SELECT id FROM items WHERE pitch_id=?)", (pitch_id,))
        c.execute("DELETE FROM items WHERE pitch_id=?", (pitch_id,))
        c.execute("DELETE FROM comps WHERE pitch_id=?", (pitch_id,))
        c.execute("DELETE FROM documents WHERE pitch_id=?", (pitch_id,))
        c.execute("DELETE FROM pitches WHERE id=?", (pitch_id,))


def merge_pitches(keep_id: int, other_ids: list[int]) -> None:
    """Fold duplicate pitches into one: their files move to the kept pitch, blank fields of the kept pitch are filled
    from them, and their drivers, risks, KPIs and comps move over only if the kept pitch has none. Then they are deleted."""
    keep = one("SELECT * FROM pitches WHERE id=?", (keep_id,))
    fill_cols = ["portfolio", "pitch_date", "analysts", "recommendation", "price_target", "price_target_currency",
                 "price_at_pitch", "exec_summary", "catalysts", "notes"]
    with connect() as c:
        for oid in other_ids:
            o = dict(c.execute("SELECT * FROM pitches WHERE id=?", (oid,)).fetchone() or {})
            if not o or oid == keep_id:
                continue
            c.execute("UPDATE documents SET pitch_id=? WHERE pitch_id=?", (keep_id, oid))
            if not c.execute("SELECT 1 FROM items WHERE pitch_id=? LIMIT 1", (keep_id,)).fetchone():
                c.execute("UPDATE items SET pitch_id=? WHERE pitch_id=?", (keep_id, oid))
                if o.get("extraction_status") == "done":
                    c.execute("UPDATE pitches SET extraction_status='done' WHERE id=?", (keep_id,))
            if not c.execute("SELECT 1 FROM comps WHERE pitch_id=? LIMIT 1", (keep_id,)).fetchone():
                c.execute("UPDATE comps SET pitch_id=? WHERE pitch_id=?", (keep_id, oid))
            upd = {k: o[k] for k in fill_cols if k in o and k in keep and (keep[k] is None or keep[k] == "")
                   and o[k] not in (None, "")}
            if keep.get("added") not in ("Yes", "No") and o.get("added") in ("Yes", "No"):
                upd["added"] = o["added"]
            if upd:
                c.execute(f"UPDATE pitches SET {', '.join(k + '=?' for k in upd)} WHERE id=?", (*upd.values(), keep_id))
                keep.update(upd)
    for oid in other_ids:
        if oid != keep_id:
            delete_pitch(int(oid))  # its files already moved, so only the leftovers go
    reindex(keep_id)


def delete_pitches(pitch_ids: list[int], drop_empty_stocks: bool = True) -> list[str]:
    """Delete many pitches/revisits at once (files, drivers, risks, KPIs, comps). With drop_empty_stocks, a stock
    left with no pitches at all is removed from the library too. Returns the tickers removed that way."""
    tickers = {r["ticker"] for r in rows(f"SELECT DISTINCT ticker FROM pitches WHERE id IN ({','.join('?' * len(pitch_ids))})",
                                          tuple(pitch_ids))} if pitch_ids else set()
    for pid in pitch_ids:
        delete_pitch(int(pid))
    gone = []
    if drop_empty_stocks:
        with connect() as c:
            for t in sorted(tickers):
                if not c.execute("SELECT 1 FROM pitches WHERE ticker=? LIMIT 1", (t,)).fetchone():
                    c.execute("DELETE FROM stock_sector_etf WHERE ticker=?", (t,))
                    c.execute("DELETE FROM stocks WHERE ticker=?", (t,))
                    gone.append(t)
    return gone


# ---------- stored files (local folder, or the Supabase bucket when set up) ----------
def save_file(ticker: str, pitch_id, name: str, data: bytes) -> str:
    """Store a file and return the path to keep in the database."""
    if cloud.enabled():
        key = cloud.file_key(ticker, pitch_id, name)
        cloud.put(key, data, "application/pdf" if name.lower().endswith(".pdf") else "application/octet-stream")
        return cloud.to_path(key)
    folder = FILES_DIR / ticker / str(pitch_id)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(data)
    return str(path)


def same_stored_file(filename: str, text: str | None) -> str | None:
    """The stored path of an earlier upload of the same file (same name and the same extracted text), so a re-upload
    reuses it instead of storing a second copy. Only for readable files with real text."""
    if not text or len(text) < 200:
        return None
    r = one("SELECT path FROM documents WHERE filename=? AND text=? LIMIT 1", (filename, text))
    return r["path"] if r else None


def read_file(path: str) -> bytes | None:
    if cloud.is_cloud_path(path):
        return cloud.get(cloud.key_of(path))
    p = Path(path)
    return p.read_bytes() if p.exists() else None


def delete_file(path: str) -> None:
    try:
        if cloud.is_cloud_path(path):
            cloud.delete([cloud.key_of(path)])
        else:
            Path(path).unlink(missing_ok=True)
    except (OSError, cloud.CloudError):
        pass


# ---------- audit ----------
def log(who: str | None, action: str, ticker: str | None = None, detail: str = "") -> None:
    execute("INSERT INTO audit(who, action, ticker, detail) VALUES (?,?,?,?)", (who or "unknown", action, ticker, detail))


# ---------- documents ----------
def add_document(pitch_id: int, filename: str, path: str, doc_role: str, text: str, readable: bool, note: str = "") -> int:
    return execute(
        "INSERT INTO documents(pitch_id, filename, path, doc_role, text, readable, note) VALUES (?,?,?,?,?,?,?)",
        (pitch_id, filename, path, doc_role, text, int(readable), note),
    )


def documents(pitch_id: int) -> list[dict]:
    return rows("SELECT * FROM documents WHERE pitch_id=? ORDER BY id", (pitch_id,))


# ---------- items, KPIs, comps ----------
def replace_extraction(pitch_id: int, ticker: str, items: list[dict], comps: list[dict]) -> None:
    from . import themes as _themes
    """items: [{type, title, detail, quote, source_file, location, kpis:[...]}]"""
    with connect() as c:
        c.execute("DELETE FROM kpis WHERE item_id IN (SELECT id FROM items WHERE pitch_id=?)", (pitch_id,))
        c.execute("DELETE FROM items WHERE pitch_id=?", (pitch_id,))
        c.execute("DELETE FROM comps WHERE pitch_id=?", (pitch_id,))
        for it in items:
            cur = c.execute(
                "INSERT INTO items(pitch_id, ticker, type, title, detail, quote, source_file, location, quote_verified, themes) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (pitch_id, ticker, it["type"], it.get("title"), it.get("detail"), it.get("quote"), it.get("source_file"),
                 it.get("location"), it.get("quote_verified"),
                 _themes.join(it.get("themes") or _themes.classify(it.get("title"), it.get("detail"), kind=it["type"]))),
            )
            for k in it.get("kpis", []):
                c.execute(
                    """INSERT INTO kpis(item_id, ticker, name, description, data_source, good_direction, yahoo_metric, check_note, created_by)
                       VALUES (?,?,?,?,?,?,?,?, 'ai')""",
                    (cur.lastrowid, ticker, k.get("name"), k.get("description"), k.get("data_source"),
                     k.get("good_direction"), k.get("yahoo_metric") or "none", k.get("check_note")),
                )
        for cp in comps:
            c.execute(
                "INSERT INTO comps(pitch_id, ticker, peer_ticker, peer_name) VALUES (?,?,?,?)",
                (pitch_id, ticker, (cp.get("ticker") or "").upper() or None, cp.get("name")),
            )


def items_for(pitch_id: int) -> list[dict]:
    its = rows("SELECT * FROM items WHERE pitch_id=? ORDER BY type, id", (pitch_id,))
    for it in its:
        it["kpis"] = rows("SELECT * FROM kpis WHERE item_id=? ORDER BY id", (it["id"],))
    return its


def add_kpi(item_id: int, ticker: str, name, description, data_source, good_direction, yahoo_metric, check_note) -> int:
    return execute(
        """INSERT INTO kpis(item_id, ticker, name, description, data_source, good_direction, yahoo_metric, check_note, created_by)
           VALUES (?,?,?,?,?,?,?,?, 'user')""",
        (item_id, ticker, name, description, data_source, good_direction, yahoo_metric, check_note),
    )


def update_kpi(kpi_id: int, **fields) -> None:
    cols = ", ".join(f"{k}=?" for k in fields)
    execute(f"UPDATE kpis SET {cols}, created_by='user' WHERE id=?", (*fields.values(), kpi_id))


def delete_kpi(kpi_id: int) -> None:
    execute("DELETE FROM kpis WHERE id=?", (kpi_id,))


def comps_for(ticker: str) -> list[dict]:
    return rows("SELECT DISTINCT peer_ticker, peer_name FROM comps WHERE ticker=?", (ticker.upper(),))


# ---------- search index ----------
def reindex(pitch_id: int) -> None:
    p = pitch(pitch_id)
    if not p:
        return
    s = stock(p["ticker"]) or {}
    its = items_for(pitch_id)
    items_text = "\n".join(
        f"{i['type']}: {i['title'] or ''}. {i['detail'] or ''} {i['quote'] or ''} "
        + " ".join(k["name"] or "" for k in i["kpis"])
        for i in its
    )
    summary = " ".join(filter(None, [
        p.get("exec_summary"), p.get("recommendation"), p.get("analysts"), p.get("portfolio"),
        "competition" if is_competition(p.get("portfolio")) else None,
        " ".join(c.get("text", "") for c in p["catalysts"]),
    ]))
    doctext = "\n".join(d["text"] or "" for d in documents(pitch_id))
    with connect() as c:
        c.execute("DELETE FROM search_index WHERE pitch_id=?", (pitch_id,))
        c.execute(
            "INSERT INTO search_index(pitch_id, ticker, name, sector, industry, summary, items, doctext) VALUES (?,?,?,?,?,?,?,?)",
            (pitch_id, p["ticker"], s.get("name") or "", s.get("sector") or "", s.get("industry") or "", summary, items_text, doctext),
        )


def reindex_ticker(ticker: str) -> None:
    for p in pitches_for(ticker):
        reindex(p["id"])


def set_item_themes(item_id: int, names: list[str], kind: str = "driver") -> None:
    from . import themes as _themes
    execute("UPDATE items SET themes=? WHERE id=?", (_themes.join(_themes.norm(names, kind)), item_id))


def theme_counts() -> dict[str, int]:
    """How many stocks have at least one driver of each type."""
    from . import themes as _themes
    out: dict[str, set] = {}
    for r in rows("SELECT ticker, themes FROM items WHERE type='driver' AND themes IS NOT NULL AND themes != ''"):
        for n in _themes.split(r["themes"]):
            out.setdefault(n, set()).add(r["ticker"])
    return {n: len(v) for n, v in out.items()}


def similar_stocks(ticker: str, limit: int = 12) -> list[dict]:
    """Other stocks pitched with the same driver types, most types in common first.
    [{ticker, name, added, shared:[types], drivers:[their driver titles of those types]}]"""
    from . import themes as _themes
    t = ticker.upper()
    mine = set()
    for r in rows("SELECT themes FROM items WHERE ticker=? AND type='driver'", (t,)):
        mine.update(_themes.split(r["themes"]))
    if not mine:
        return []
    by: dict[str, dict] = {}
    for r in rows("""SELECT i.ticker, i.title, i.themes, s.name, s.website FROM items i JOIN stocks s ON s.ticker=i.ticker
                     WHERE i.type='driver' AND i.ticker != ? AND i.themes IS NOT NULL AND i.themes != ''""", (t,)):
        shared = mine.intersection(_themes.split(r["themes"]))
        if not shared:
            continue
        d = by.setdefault(r["ticker"], {"ticker": r["ticker"], "name": r["name"], "website": r["website"],
                                         "shared": set(), "drivers": []})
        d["shared"].update(shared)
        if r["title"] and r["title"] not in d["drivers"]:
            d["drivers"].append(r["title"])
    for d in by.values():
        last = one("""SELECT added FROM pitches WHERE ticker=? AND kind='pitch'
                      ORDER BY COALESCE(pitch_date, created_at) DESC LIMIT 1""", (d["ticker"],))
        d["added"] = last["added"] if last else None
        d["shared"] = sorted(d["shared"], key=_themes.NAMES.index)
    return sorted(by.values(), key=lambda d: (-len(d["shared"]), d["ticker"]))[:limit]


def rename_ticker(old: str, new: str) -> str:
    """Move a stock to a new ticker (the company's ticker changed), with all its pitches, revisits, drivers, risks,
    KPIs, comps and history. If the new ticker is already in the library, the two are merged under it.
    Stored files keep their paths, so documents stay where they are. Returns 'renamed' or 'merged'."""
    old, new = old.strip().upper(), new.strip().upper()
    if not new or old == new:
        raise ValueError("Enter a different ticker.")
    if not stock(old):
        raise ValueError(f"{old} is not in the library.")
    merged = stock(new) is not None
    with connect() as c:
        if not merged:  # copy the stock row under the new ticker first (pitches point to it)
            cols = [r[1] for r in c.execute("PRAGMA table_info(stocks)") if r[1] != "ticker"]
            c.execute(f"INSERT INTO stocks(ticker, {', '.join(cols)}) SELECT ?, {', '.join(cols)} FROM stocks WHERE ticker=?",
                      (new, old))
        for table in ("pitches", "items", "kpis", "comps", "audit"):
            c.execute(f"UPDATE {table} SET ticker=? WHERE ticker=?", (new, old))
        c.execute("UPDATE comps SET peer_ticker=? WHERE peer_ticker=?", (new, old))
        c.execute("UPDATE OR IGNORE stock_sector_etf SET ticker=? WHERE ticker=?", (new, old))
        c.execute("DELETE FROM stock_sector_etf WHERE ticker=?", (old,))
        c.execute("DELETE FROM stocks WHERE ticker=?", (old,))
    reindex_ticker(new)
    from . import trading
    trading.rename(old, new)
    return "merged" if merged else "renamed"


STOCK_FIELDS = {"name": "company name", "sector": "sector", "industry": "industry"}
PITCH_FIELDS = {"pitch_date": "pitch date", "portfolio": "portfolio", "price_target": "price target",
                "recommendation": "recommendation", "analysts": "analysts", "exec_summary": "thesis summary"}


def gaps() -> dict[str, list[str]]:
    """Ticker -> what is blank: company fields, fields of its latest original pitch, documents, and the
    AI pitch file (drivers, risks, KPIs). Tickers with nothing missing are left out. A vote of Unknown is a valid
    answer (old pitches often have no recorded outcome), so it is not counted as missing."""
    out: dict[str, list[str]] = {}
    for s in rows("SELECT * FROM stocks"):
        miss = [lab for col, lab in STOCK_FIELDS.items() if not (s.get(col) or "").strip()]
        p = one("""SELECT * FROM pitches WHERE ticker=? AND kind='pitch'
                   ORDER BY COALESCE(pitch_date, created_at) DESC LIMIT 1""", (s["ticker"],))
        if not p:
            miss.append("original pitch")
        else:
            miss += [lab for col, lab in PITCH_FIELDS.items() if p.get(col) is None or str(p.get(col)).strip() == ""]
            if not one("SELECT 1 FROM documents WHERE pitch_id=? LIMIT 1", (p["id"],)):
                miss.append("documents")
            if not one("SELECT 1 FROM items WHERE pitch_id=? LIMIT 1", (p["id"],)):
                miss.append("drivers & risks (AI pitch file)")
        if miss:
            out[s["ticker"]] = miss
    return out
