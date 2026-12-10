"""Fund trading history: what the funds actually bought, held and sold.

Source: the AIM Trading History Explorer (another AIM 4330 group's course Project 5). It compares month-end FactSet
holdings exports for each portfolio and infers a net buy or sell whenever the share count changes. An editor
uploads its master workbook (Master_Trading_History.xlsx, sheet "Adjusted trades", or the same table as a CSV) and
the latest FactSet "Weights" exports (one per portfolio) for what is held today.

What is kept (FactSet data is licensed, so only plain facts are stored): portfolio, month, ticker, company name and
the kind of trade (new position, add, trim, exit, split). Share counts, weights and prices are read to work out the
kind of trade and then dropped. Money market sweeps and corporate-action leftovers (CVRs, "CONTRA" lines) are skipped.

Monthly snapshots can't show the trade day, the trade price, or a buy and sell inside one month: a trade dated
2021-03-31 happened sometime after the previous month-end.

Uses:
- vote suggestions: a pitch with an Unknown or blank vote is suggested Added when the fund opened a position within
  VOTE_WINDOW_DAYS of the pitch, Not added when it didn't (once that window is covered by the data). Votes already
  set are never changed; disagreements are listed as conflicts for an editor.
- the held list for Review flags and the KPI report (report.holdings()), from the latest holdings files.
- a trading timeline on the stock page.
Fixed Income is kept on its own: its trades are fund rebalances, not pitched names.
"""
from __future__ import annotations

import datetime as dt
import io
import re

import pandas as pd

from . import db

VOTE_WINDOW_DAYS = 120       # a new position opened within this many days after the pitch counts as "added"
STALE_DAYS = 45              # holdings older than this get a warning
FIXED_INCOME = "Fixed Income"
ACTIONS = {"new": "Bought (new position)", "add": "Added shares", "trim": "Trimmed", "exit": "Sold (exited)",
           "split": "Split only", "minor": "Small change (reinvested distribution or fraction)"}
MINOR_PCT = 2.0              # a change under this % of an open position is reinvestment or rounding, not a decision

_ok = [False]


def ensure(c=None) -> None:
    """Create the trading tables in a library that predates them (added Dec 2026). Lazy, like the other new tables."""
    if _ok[0] and c is None:
        return
    if c is None:
        with db.connect() as c2:
            ensure(c2)
        return
    c.executescript("""
CREATE TABLE IF NOT EXISTS fund_trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    portfolio TEXT NOT NULL,
    prev_date TEXT,              -- previous month-end snapshot
    date TEXT NOT NULL,          -- month-end snapshot where the change shows
    raw_ticker TEXT,             -- as FactSet wrote it (SUPN.1, B1XH82...)
    security TEXT,
    action TEXT NOT NULL,        -- new | add | trim | exit | split | minor (under MINOR_PCT of the position)
    held_before INTEGER DEFAULT 0,  -- 1 if the position existed at the previous snapshot
    note TEXT,
    ticker TEXT                  -- library / Yahoo ticker it is matched to
);
CREATE INDEX IF NOT EXISTS fund_trades_ticker ON fund_trades(ticker);
CREATE TABLE IF NOT EXISTS fund_holdings (
    portfolio TEXT NOT NULL,
    as_of TEXT NOT NULL,
    security TEXT NOT NULL,
    ticker TEXT,
    raw_ticker TEXT,             -- the export's own ticker column, if it had one
    PRIMARY KEY (portfolio, security)
);
CREATE TABLE IF NOT EXISTS trade_names (     -- editor's matches: 'tk:RAW' or 'nm:normalized name' -> ticker
    key TEXT PRIMARY KEY,
    ticker TEXT
);
""")
    if "raw_ticker" not in {r[1] for r in c.execute("PRAGMA table_info(fund_holdings)")}:
        c.execute("ALTER TABLE fund_holdings ADD COLUMN raw_ticker TEXT")
    _ok[0] = True


# ---------------------------------------------------------------- matching
_CODE = re.compile(r"^[0-9A-Z]{6,9}$")
_EXTRA_FILLER = {"sponsored", "adr", "ads", "ordinary", "shares", "registered", "unsponsored", "spon", "reg", "shs"}


def clean_ticker(raw: str | None) -> str:
    """FactSet's ticker without its old-identifier suffix (SUPN.1 -> SUPN, BEAT.2 -> BEAT) and any '-US' tail."""
    t = (raw or "").strip().upper()
    t = re.sub(r"-US$", "", t)
    return re.sub(r"\.\d+$", "", t)


def is_code(t: str) -> bool:
    """A SEDOL or CUSIP rather than a ticker (B1XH82, 652CVR994)."""
    return bool(_CODE.match(t)) and any(ch.isdigit() for ch in t)


def name_key(name: str | None) -> str:
    return " ".join(w for w in db.norm_name(name or "").split() if w not in _EXTRA_FILLER)


def _overrides() -> dict[str, str]:
    ensure()
    return {r["key"]: r["ticker"] for r in db.rows("SELECT * FROM trade_names")}


def _library_index() -> tuple[set[str], dict[str, str]]:
    stocks = db.rows("SELECT ticker, name FROM stocks")
    by_name = {}
    for s in stocks:
        k = name_key(s["name"])
        if len(k) >= 3:
            by_name.setdefault(k, s["ticker"])
    return {s["ticker"] for s in stocks}, by_name


def match(raw: str | None, security: str | None, ov=None, lib=None) -> tuple[str | None, str]:
    """(ticker, how) for a FactSet ticker and name. how: 'set by editor', 'library', 'library by name',
    'ticker', or 'no match'."""
    ov = _overrides() if ov is None else ov
    tickers, by_name = _library_index() if lib is None else lib
    r = (raw or "").strip().upper()
    if f"tk:{r}" in ov and r:
        return ov[f"tk:{r}"] or None, "set by editor"
    nk = name_key(security)
    if f"nm:{nk}" in ov and nk:
        return ov[f"nm:{nk}"] or None, "set by editor"
    t = clean_ticker(r)
    if t and t in tickers:
        return t, "library"
    if nk and nk in by_name:
        return by_name[nk], "library by name"
    if t and not is_code(t):
        return t, "ticker"
    return None, "no match"


def set_match(key: str, ticker: str | None) -> None:
    """Remember an editor's match ('tk:RAW' or 'nm:<name key>') and apply it to stored trades and holdings."""
    ensure()
    t = (ticker or "").strip().upper() or None
    with db.connect() as c:
        c.execute("INSERT OR REPLACE INTO trade_names(key, ticker) VALUES (?, ?)", (key, t))
        if key.startswith("tk:"):
            c.execute("UPDATE fund_trades SET ticker=? WHERE UPPER(raw_ticker)=?", (t, key[3:]))
        else:
            for r in c.execute("SELECT id, security FROM fund_trades").fetchall():
                if name_key(r[1]) == key[3:]:
                    c.execute("UPDATE fund_trades SET ticker=? WHERE id=?", (t, r[0]))
            for r in c.execute("SELECT portfolio, security FROM fund_holdings").fetchall():
                if name_key(r[1]) == key[3:]:
                    c.execute("UPDATE fund_holdings SET ticker=? WHERE portfolio=? AND security=?", (t, r[0], r[1]))


def rematch() -> int:
    """Match every stored trade and holding again (after new pitches or ticker changes). Returns rows changed."""
    ensure()
    ov, lib = _overrides(), _library_index()
    n = 0
    with db.connect() as c:
        for r in c.execute("SELECT id, raw_ticker, security, ticker FROM fund_trades").fetchall():
            t, _ = match(r[1], r[2], ov, lib)
            if t != r[3]:
                c.execute("UPDATE fund_trades SET ticker=? WHERE id=?", (t, r[0]))
                n += 1
        names = _trade_name_index(c)
        for r in c.execute("SELECT portfolio, security, ticker, raw_ticker FROM fund_holdings").fetchall():
            t = _holding_ticker(r[0], r[1], names, ov, lib, r[3])
            if t != r[2]:
                c.execute("UPDATE fund_holdings SET ticker=? WHERE portfolio=? AND security=?", (t, r[0], r[1]))
                n += 1
    return n


def rename(old: str, new: str) -> None:
    """Follow a library ticker change (db.rename_ticker)."""
    ensure()
    with db.connect() as c:
        c.execute("UPDATE fund_trades SET ticker=? WHERE ticker=?", (new, old))
        c.execute("UPDATE fund_holdings SET ticker=? WHERE ticker=?", (new, old))
        c.execute("UPDATE trade_names SET ticker=? WHERE ticker=?", (new, old))


# ---------------------------------------------------------------- import: trades
_NEED = {"Portfolio", "Date", "Ticker", "Security", "Direction", "Previous_shares", "Ending_shares"}


def read_trades(name: str, data: bytes) -> pd.DataFrame:
    """The trade table from Master_Trading_History.xlsx (sheet 'Adjusted trades') or its CSV download."""
    if name.lower().endswith(".csv"):
        df = pd.read_csv(io.BytesIO(data))
    else:
        xl = pd.ExcelFile(io.BytesIO(data))
        sheet = next((s for s in xl.sheet_names if s.strip().lower() == "adjusted trades"), None)
        if sheet is None:
            sheet = next((s for s in xl.sheet_names if "trade" in s.lower()), xl.sheet_names[0])
        df = xl.parse(sheet)
    df.columns = [str(c).strip() for c in df.columns]
    missing = _NEED - set(df.columns)
    if missing:
        raise ValueError("This doesn't look like the trading history table (missing columns: "
                         + ", ".join(sorted(missing)) + "). Upload Master_Trading_History.xlsx or its trades CSV.")
    return df


def _num(v) -> float:
    try:
        f = float(v)
        return 0.0 if pd.isna(f) else f
    except (TypeError, ValueError):
        return 0.0


def _date(v) -> str | None:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    try:
        return pd.Timestamp(v).date().isoformat()
    except (ValueError, TypeError):
        return None


MONEY_MARKET = r"^cash\b|money market|treas(ury)? portfolio|\bfin sq\b|\bgov(ernment)? (fund|mm)\b|#\d+\s*$"


def _skip(row) -> str | None:
    cat = str(row.get("Category") or "").lower()
    sec = str(row.get("Security") or "")
    if "money market" in cat or re.search(MONEY_MARKET, sec, re.I):
        return "money market"
    if re.search(r"\bcontra\b|\bcvr\b", sec, re.I):
        return "corporate-action leftover"
    if str(row.get("Ticker") or "").strip().upper() in ("", "CASH", "NAN"):
        return "no ticker"
    return None


def import_trades(df: pd.DataFrame) -> dict:
    """Replace the stored trades of every portfolio in the table. Returns a summary."""
    ensure()
    ov, lib = _overrides(), _library_index()
    keep, skipped = [], {}
    for _, row in df.iterrows():
        why = _skip(row)
        if why:
            skipped[why] = skipped.get(why, 0) + 1
            continue
        port = str(row["Portfolio"]).strip()
        prev, end = _num(row["Previous_shares"]), _num(row["Ending_shares"])
        direction = str(row["Direction"] or "").lower()
        if "split" in direction:
            action = "split"
        elif prev <= 0 < end:
            action = "new"
        elif end <= 0 < prev:
            action = "exit"
        elif abs(end - prev) / prev * 100 < MINOR_PCT:
            action = "minor"  # monthly reinvested distributions (VWEHX) or a fractional share sold (TSCDY 1184.211 -> 1184)
        elif end > prev:
            action = "add"
        elif end < prev:
            action = "trim"
        else:
            action = "split" if "split" in str(row.get("Review") or "").lower() else "add"
        review_note = str(row.get("Review") or "")
        note = "" if review_note in ("", "nan", "Inferred net change") else review_note
        raw = str(row["Ticker"]).strip()
        t, _ = match(raw, row["Security"], ov, lib)
        keep.append((port, _date(row.get("Previous_date")), _date(row["Date"]), raw, str(row["Security"]).strip(),
                     action, 1 if prev > 0 else 0, note, t))
    ports = sorted({k[0] for k in keep})
    with db.connect() as c:
        c.executemany("DELETE FROM fund_trades WHERE portfolio=?", [(p,) for p in ports])
        c.executemany("INSERT INTO fund_trades(portfolio, prev_date, date, raw_ticker, security, action, held_before,"
                      " note, ticker) VALUES (?,?,?,?,?,?,?,?,?)", keep)
    dates = [k[2] for k in keep if k[2]] + [k[1] for k in keep if k[1]]
    if dates:
        s = db.get_settings("trading_")
        db.set_settings({"trading_start": min([min(dates)] + ([s["trading_start"]] if s.get("trading_start") else [])),
                         "trading_through": max([max(dates)] + ([s["trading_through"]] if s.get("trading_through") else []))})
    return {"trades": len(keep), "portfolios": ports, "skipped": skipped,
            "unmatched": sum(1 for k in keep if not k[8])}


# ---------------------------------------------------------------- import: holdings
def _portfolio_from_title(title: str) -> str | None:
    t = (title or "").lower()
    if "fixed" in t or "income" in t or "bond" in t:
        return FIXED_INCOME
    if "small" in t or "micro" in t:
        return "Small Cap"
    if "international" in t or "intl" in t:
        return "International"
    m = re.match(r"\s*(.+?)\s+portfolio\b", title or "", re.I)
    return m.group(1).strip() if m else None


def read_holdings(name: str, data: bytes) -> dict:
    """A FactSet Weights export: {'portfolio', 'as_of', 'held': [security names with a portfolio weight above 0]}.
    Benchmark-only rows (portfolio weight 0) are left out; weights themselves are not kept."""
    raw = pd.read_excel(io.BytesIO(data), header=None, dtype=object)
    cells = raw.values.tolist()
    title = next((str(r[0]) for r in cells if isinstance(r[0], str) and "portfolio" in r[0].lower()), "")
    port = _portfolio_from_title(title) or _portfolio_from_title(name)
    as_of, footer = None, None
    for r in cells:
        if isinstance(r[0], str) and r[0].lower().startswith("portfolio holdings as of"):
            m = re.search(r"(\d{1,2}-[A-Z]{3}-\d{4})", str(r[1] or ""), re.I)
            if m:
                footer = dt.datetime.strptime(m.group(1).title(), "%d-%b-%Y").date().isoformat()
    head = None
    for i, r in enumerate(cells):
        if any(isinstance(x, str) and x.strip().lower().startswith("port") and "weight" in x.lower() for x in r):
            head = i
            break
        if as_of is None and isinstance(r[0], str) and re.fullmatch(r"\d{1,2}-[A-Z]{3}-\d{4}", r[0].strip(), re.I):
            as_of = dt.datetime.strptime(r[0].strip().title(), "%d-%b-%Y").date().isoformat()
    if head is None or not port:
        raise ValueError(f"{name}: not a FactSet Weights export (no 'Port. Weight' column or portfolio name).")
    hdr = [str(x).strip().lower() if isinstance(x, str) else "" for x in cells[head]]
    wcol = next(j for j, x in enumerate(hdr) if x.startswith("port"))
    tcol = next((j for j, x in enumerate(hdr) if "ticker" in x or "symbol" in x), None)  # an export with tickers
    # the name column: one headed "name", else the first column left of the weights that isn't the ticker
    ncol = next((j for j, x in enumerate(hdr) if "name" in x and j != tcol),
                next((j for j in range(wcol) if j != tcol), 0))
    held, tick = [], {}
    for r in cells[head + 1:]:
        nm, w = r[ncol], r[wcol] if wcol < len(r) else None
        if not isinstance(nm, str) or nm.strip().lower() in ("total", "") or nm.strip().endswith(":"):
            continue
        if isinstance(w, (int, float)) and not pd.isna(w) and w > 0:
            if re.search(MONEY_MARKET, nm, re.I):
                continue
            held.append(nm.strip())
            tv = r[tcol] if tcol is not None and tcol < len(r) else None
            if isinstance(tv, str) and tv.strip() and tv.strip() != "--":
                tick[nm.strip()] = tv.strip().upper()
    # The report date (top of the sheet) is the as-of date. FactSet's footer "Portfolio Holdings As Of Date" can show
    # an older date (International 01-DEC-2023 on a 07-DEC-2026 report); Allan confirmed the export is current, so
    # the footer is only a fallback.
    as_of = as_of or footer or dt.date.today().isoformat()
    warn = None
    return {"portfolio": port, "as_of": as_of, "held": held, "tickers": tick, "warning": warn}


def _trade_name_index(c) -> dict[tuple[str, str], str]:
    out = {}
    for r in c.execute("SELECT portfolio, security, ticker FROM fund_trades WHERE ticker IS NOT NULL ORDER BY date"):
        out[(r[0], name_key(r[1]))] = r[2]
        out[("", name_key(r[1]))] = r[2]
    return out


def _holding_ticker(port, security, names, ov, lib, raw: str | None = None) -> str | None:
    """Ticker for a held name: the editor's match, the export's own ticker column (if it has one), the trades'
    ticker for that name, then a library company with that name."""
    nk = name_key(security)
    if f"nm:{nk}" in ov:
        return ov[f"nm:{nk}"] or None
    if raw:
        t, _ = match(raw, security, ov, lib)
        if t:
            return t
    if (port, nk) in names:
        return names[(port, nk)]
    if ("", nk) in names:
        return names[("", nk)]
    return lib[1].get(nk)


def import_holdings(h: dict) -> dict:
    """Replace the stored holdings of one portfolio with this export."""
    ensure()
    ov, lib = _overrides(), _library_index()
    with db.connect() as c:
        names = _trade_name_index(c)
        c.execute("DELETE FROM fund_holdings WHERE portfolio=?", (h["portfolio"],))
        tk = h.get("tickers") or {}
        rowsin = [(h["portfolio"], h["as_of"], s,
                   _holding_ticker(h["portfolio"], s, names, ov, lib, tk.get(s))) for s in h["held"]]
        c.executemany("INSERT OR REPLACE INTO fund_holdings(portfolio, as_of, security, ticker, raw_ticker) "
                      "VALUES (?,?,?,?,?)", [r + (tk.get(r[2]),) for r in rowsin])
    return {"portfolio": h["portfolio"], "as_of": h["as_of"], "held": len(rowsin),
            "unmatched": [r[2] for r in rowsin if not r[3]], "warning": h.get("warning")}


# ---------------------------------------------------------------- reading
def has_data() -> bool:
    ensure()
    return bool(db.one("SELECT 1 AS x FROM fund_trades LIMIT 1") or db.one("SELECT 1 AS x FROM fund_holdings LIMIT 1"))


def status() -> dict:
    ensure()
    s = db.get_settings("trading_")
    hold = db.rows("SELECT portfolio, MAX(as_of) AS as_of, COUNT(*) AS n FROM fund_holdings GROUP BY portfolio")
    n = db.one("SELECT COUNT(*) AS n FROM fund_trades") or {"n": 0}
    asof = max((h["as_of"] for h in hold), default=None)
    stale = bool(asof) and (dt.date.today() - dt.date.fromisoformat(asof)).days > STALE_DAYS
    return {"start": s.get("trading_start"), "through": s.get("trading_through"), "trades": n["n"],
            "holdings": hold, "holdings_as_of": asof, "stale": stale}


def trades(ticker: str | None = None, portfolio: str | None = None) -> list[dict]:
    ensure()
    q, p = "SELECT * FROM fund_trades WHERE 1=1", []
    if ticker:
        q += " AND ticker=?"
        p.append(ticker)
    if portfolio:
        q += " AND portfolio=?"
        p.append(portfolio)
    return db.rows(q + " ORDER BY date, portfolio, security", tuple(p))


def held_now(include_fixed_income: bool = False) -> list[dict]:
    """[{ticker, security, portfolio, as_of}] from the latest holdings files."""
    ensure()
    q = "SELECT * FROM fund_holdings" + ("" if include_fixed_income else " WHERE portfolio <> ?")
    return db.rows(q + " ORDER BY portfolio, security", () if include_fixed_income else (FIXED_INCOME,))


def held_tickers() -> dict[str, str]:
    """Library tickers held now -> portfolio (equity funds only)."""
    return {h["ticker"]: h["portfolio"] for h in held_now() if h["ticker"]}


def use_for_holdings() -> bool:
    """Whether the held list (Review flags, KPI report) comes from the holdings files rather than pitch votes."""
    ensure()
    if db.get_settings("held_source").get("held_source", "trading") == "votes":
        return False
    return bool(db.one("SELECT 1 AS x FROM fund_holdings WHERE portfolio <> ? LIMIT 1", (FIXED_INCOME,)))


def unmatched() -> list[dict]:
    """Trades and holdings with no ticker, and trades whose ticker isn't in the library (for the matching screen)."""
    ensure()
    out = []
    for r in db.rows("SELECT raw_ticker, security, portfolio, COUNT(*) AS n FROM fund_trades WHERE ticker IS NULL "
                     "GROUP BY raw_ticker, security, portfolio"):
        out.append({"where": "trades", "key": f"tk:{(r['raw_ticker'] or '').upper()}", "factset": r["raw_ticker"],
                    "security": r["security"], "portfolio": r["portfolio"], "rows": r["n"]})
    for r in db.rows("SELECT security, portfolio FROM fund_holdings WHERE ticker IS NULL"):
        out.append({"where": "holdings", "key": f"nm:{name_key(r['security'])}", "factset": "",
                    "security": r["security"], "portfolio": r["portfolio"], "rows": 1})
    return out


# ---------------------------------------------------------------- positions and votes
def _runs(rows: list[dict]) -> list[dict]:
    """Holding periods for one portfolio/ticker from its trades, oldest first:
    [{'opened': month-end or None if held at the start of the data, 'opened_after': previous month-end,
      'closed': month-end or None if still held}]."""
    runs, cur = [], None
    for r in rows:
        if cur is None:
            if r["action"] == "new" or not r["held_before"]:
                cur = {"opened": r["date"], "opened_after": r["prev_date"], "closed": None}
            else:  # first record already had shares: held since before this trade
                cur = {"opened": None, "opened_after": None, "closed": None}
        if r["action"] == "exit":
            cur["closed"] = r["date"]
            runs.append(cur)
            cur = None
    if cur is not None:
        runs.append(cur)
    return runs


def positions(ticker: str) -> dict[str, list[dict]]:
    """Portfolio -> holding periods for a library ticker. A stock in today's holdings with no trades at all has been
    held since before the data starts."""
    out: dict[str, list[dict]] = {}
    by_port: dict[str, list[dict]] = {}
    for r in trades(ticker):
        by_port.setdefault(r["portfolio"], []).append(r)
    for port, rs in by_port.items():
        out[port] = _runs(rs)
    for h in held_now():
        if h["ticker"] == ticker and h["portfolio"] not in out:
            out[h["portfolio"]] = [{"opened": None, "opened_after": None, "closed": None}]
    return out


def _held_on(runs: list[dict], day: str, start: str) -> bool:
    for r in runs:
        opened = r["opened"] or start
        if opened <= day and (r["closed"] is None or r["closed"] > day):
            return True
    return False


def _bought_within(runs: list[dict], day: str, days: int) -> dict | None:
    end = (dt.date.fromisoformat(day) + dt.timedelta(days=days)).isoformat()
    for r in runs:
        # the buy happened between opened_after and opened; it counts if that span overlaps (pitch, pitch + window]
        if r["opened"] and r["opened"] >= day and (r["opened_after"] or r["opened"]) <= end:
            return r
    return None


def _exit_within(runs: list[dict], day: str, days: int) -> str | None:
    end = (dt.date.fromisoformat(day) + dt.timedelta(days=days)).isoformat()
    for r in runs:
        if r["closed"] and day <= r["closed"] and r["closed"] <= (dt.date.fromisoformat(end) + dt.timedelta(days=31)).isoformat():
            return r["closed"]
    return None


def _month(d: str | None) -> str:
    return dt.date.fromisoformat(d).strftime("%b %Y") if d else "?"


def evidence(p: dict, st: dict | None = None, pos: dict | None = None) -> dict:
    """What the trading data says about one pitch or revisit:
    {'suggest': 'Yes' | 'No' | None, 'why': text, 'covered': bool}."""
    st = st or status()
    start, through = st.get("start"), st.get("through")
    day = p.get("pitch_date")
    port = p.get("portfolio") or ""
    if not (start and through):
        return {"suggest": None, "why": "No trading data loaded.", "covered": False}
    if not day:
        return {"suggest": None, "why": "Pitch date unknown.", "covered": False}
    if port in ("", FIXED_INCOME) or db.is_competition(port):
        return {"suggest": None, "why": "Not a fund pitch.", "covered": False}
    pos = positions(p["ticker"]) if pos is None else pos
    runs = pos.get(port, [])
    if p.get("kind") == "revisit":
        if day < start:
            return {"suggest": None, "why": f"Before the trading data starts ({_month(start)}).", "covered": False}
        if not _held_on(runs, day, start):
            return {"suggest": None, "why": "Not held when revisited.", "covered": True}
        ex = _exit_within(runs, day, VOTE_WINDOW_DAYS)
        if ex:
            return {"suggest": "No", "why": f"Sold out in the month ending {ex}, after the revisit.", "covered": True}
        if (dt.date.fromisoformat(day) + dt.timedelta(days=VOTE_WINDOW_DAYS)).isoformat() <= through:
            return {"suggest": "Yes", "why": f"Still held {VOTE_WINDOW_DAYS // 30} months after the revisit.",
                    "covered": True}
        return {"suggest": None, "why": "Too recent to tell.", "covered": False}
    if day < start:
        if _held_on(runs, start, start) and any(r["opened"] is None for r in runs):
            return {"suggest": "Yes", "why": f"Pitched before the data starts and already held in {_month(start)}.",
                    "covered": False}
        return {"suggest": None, "why": f"Pitched before the trading data starts ({_month(start)}) and not held then.",
                "covered": False}
    b = _bought_within(runs, day, VOTE_WINDOW_DAYS)
    if b:
        return {"suggest": "Yes", "why": f"New position in {port}, month ending {b['opened']}.", "covered": True}
    if _held_on(runs, day, start):
        return {"suggest": None, "why": f"Already held in {port} when pitched (a re-pitch).", "covered": True}
    if (dt.date.fromisoformat(day) + dt.timedelta(days=VOTE_WINDOW_DAYS)).isoformat() <= through:
        return {"suggest": "No", "why": f"No new {port} position within {VOTE_WINDOW_DAYS // 30} months of the pitch.",
                "covered": True}
    return {"suggest": None, "why": "Too recent to tell.", "covered": False}


def review_votes() -> tuple[list[dict], list[dict]]:
    """(suggestions for Unknown or blank votes, conflicts where a recorded vote disagrees with the trades)."""
    st = status()
    sugg, conf = [], []
    cache: dict[str, dict] = {}
    ps = db.rows("SELECT p.id, p.ticker, p.kind, p.portfolio, p.pitch_date, p.added, s.name FROM pitches p "
                 "LEFT JOIN stocks s ON s.ticker = p.ticker ORDER BY p.pitch_date DESC")
    for p in ps:
        if p["ticker"] not in cache:
            cache[p["ticker"]] = positions(p["ticker"])
        ev = evidence(p, st, cache[p["ticker"]])
        if not ev["suggest"]:
            continue
        vote = p["added"] if p["added"] in ("Yes", "No") else None
        row = {"pitch_id": p["id"], "ticker": p["ticker"], "name": p["name"] or "", "kind": p["kind"],
               "portfolio": p["portfolio"], "pitch_date": p["pitch_date"], "vote": p["added"] or "blank",
               "suggest": ev["suggest"], "why": ev["why"]}
        if vote is None:
            sugg.append(row)
        elif vote != ev["suggest"]:
            conf.append(row)
    # held today, but the library says the latest pitch was not added
    for t, port in held_tickers().items():
        latest = next((p for p in ps if p["ticker"] == t and p["kind"] == "pitch"), None)
        if latest and latest["added"] == "No":
            conf.append({"pitch_id": latest["id"], "ticker": t, "name": latest["name"] or "", "kind": "pitch",
                         "portfolio": latest["portfolio"], "pitch_date": latest["pitch_date"], "vote": "No",
                         "suggest": "Yes", "why": f"In today's {port} holdings, but the latest pitch is Not added."})
    return sugg, conf


def apply_votes(pitch_ids: list[int], suggestions: list[dict], who: str) -> int:
    """Save the suggested vote for these pitches, only where the vote is still Unknown or blank."""
    want = {s["pitch_id"]: s for s in suggestions if s["pitch_id"] in set(pitch_ids)}
    n = 0
    with db.deferred_push():
        for pid, s in want.items():
            p = db.pitch(pid)
            if not p or p.get("added") in ("Yes", "No"):
                continue
            db.update_pitch(pid, added=s["suggest"])
            db.log(who, "vote from trading history", s["ticker"], f"{s['pitch_date']}: {s['suggest']} ({s['why']})")
            n += 1
    return n


ETF_NAME = r"\bETF\b|\biShares\b|\bVanguard\b|\bSPDR\b|\bInvesco\b|\bFund\b|\bTrust\b.*\bIndex\b"


def is_etf(name: str | None) -> bool:
    return bool(re.search(ETF_NAME, name or "", re.I))


def fund_status_all() -> dict[str, dict]:
    """Library ticker -> {'status': 'Held now' | 'Sold' | 'Not held', 'detail'} from the trades and today's holdings
    (equity funds only). Separate from the vote: a stock voted Added and later sold stays Added and shows Sold here.
    Empty when no trading data is loaded."""
    if not has_data():
        return {}
    st_ = status()
    start = _month(st_.get("start")) if st_.get("start") else "the data starts"
    held = held_tickers()
    last: dict[str, dict] = {}
    for r in db.rows("SELECT ticker, portfolio, date, action FROM fund_trades WHERE ticker IS NOT NULL AND portfolio <> ? "
                     "ORDER BY date", (FIXED_INCOME,)):
        last[r["ticker"]] = r
    out = {}
    for t in [r["ticker"] for r in db.rows("SELECT ticker FROM stocks")]:
        if t in held:
            out[t] = {"status": "Held now", "detail": f"in {held[t]}"}
        elif t in last:
            r = last[t]
            out[t] = {"status": "Sold", "detail": f"{r['portfolio']}, sold out by the month ending {r['date']}"
                      if r["action"] == "exit" else f"{r['portfolio']}, last trade {r['date']}"}
        else:
            out[t] = {"status": "Not held", "detail": f"never held since {start}"}
    return out


def fund_status(ticker: str) -> dict | None:
    return fund_status_all().get(ticker)


def missing_from_library() -> list[dict]:
    """Stocks the equity funds hold today, or bought and sold since the trading data starts, that have no pitch in
    the library. Everything the fund owned was pitched at some point (Allan), so these can be added as an Added pitch
    with the details left blank. [{ticker, security, portfolio, as_of, etf, first_bought, status}]"""
    lib = {s["ticker"] for s in db.rows("SELECT DISTINCT ticker FROM pitches")}
    out, seen = [], set()
    for h in held_now():
        if not h["ticker"] or h["ticker"] in lib or h["ticker"] in seen:
            continue
        seen.add(h["ticker"])
        runs = positions(h["ticker"]).get(h["portfolio"], [])
        cur = runs[-1] if runs else None
        out.append({"ticker": h["ticker"], "security": h["security"], "portfolio": h["portfolio"], "as_of": h["as_of"],
                    "etf": is_etf(h["security"]), "first_bought": (cur or {}).get("opened"), "status": "Held now",
                    "sold": None})
    for r in db.rows("SELECT ticker, portfolio, MAX(security) AS security, MIN(date) AS first, MAX(date) AS last "
                     "FROM fund_trades WHERE ticker IS NOT NULL AND portfolio <> ? GROUP BY ticker, portfolio",
                     (FIXED_INCOME,)):
        if r["ticker"] in lib or r["ticker"] in seen:
            continue
        seen.add(r["ticker"])
        runs = positions(r["ticker"]).get(r["portfolio"], [])
        out.append({"ticker": r["ticker"], "security": r["security"], "portfolio": r["portfolio"], "as_of": None,
                    "etf": is_etf(r["security"]), "first_bought": runs[0]["opened"] if runs else r["first"],
                    "status": "Sold", "sold": r["last"]})
    return out


def add_missing(items: list[dict], who: str, lookup: bool = True) -> list[str]:
    """Add each owned stock as an original pitch voted Added, with no date or files. With `lookup`, the company
    name, sector and industry come from Yahoo (FactSet's name if Yahoo has none). Returns tickers added."""
    from . import ingest
    st_ = status()
    added = []
    with db.deferred_push():
        for it in items:
            t = it["ticker"]
            if db.one("SELECT 1 AS x FROM pitches WHERE ticker=?", (t,)):
                continue
            if lookup:
                try:
                    ingest.ensure_stock(t)
                except Exception:  # Yahoo down: keep FactSet's name
                    pass
            s = db.stock(t)
            if not s or not (s.get("name") or "").strip():
                db.upsert_stock(t, name=it["security"])
            pid = db.create_pitch(t, "pitch", it["portfolio"], None, "Yes")
            since = (f"position opened in the month ending {it['first_bought']}" if it.get("first_bought")
                     else f"held since before {st_.get('start') or 'the trading data starts'}")
            if it.get("status") == "Sold":
                note = (f"Added from the trading history: owned in {it['portfolio']}, {since}, sold out by the month "
                        f"ending {it.get('sold')}.")
            else:
                note = f"Added from the FactSet holdings of {it['as_of']}: held in {it['portfolio']}, {since}."
            db.update_pitch(pid, extraction_status="skipped", notes=note + " Pitch details and files not on file yet.")
            db.reindex(pid)
            db.log(who, "added held stock from holdings", t, f"{it['portfolio']} ({it['security']})")
            added.append(t)
    return added


def timeline(ticker: str) -> list[dict]:
    """Trades for the stock page: month, portfolio, what happened."""
    return [{"Month ending": r["date"], "Portfolio": r["portfolio"], "Trade": ACTIONS.get(r["action"], r["action"]),
             "Note": r["note"] or ""} for r in trades(ticker)]
