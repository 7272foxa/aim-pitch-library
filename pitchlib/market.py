"""Free market data from Yahoo Finance (via yfinance).

Every function fails soft: it returns None / empty data and an error string instead of
raising, so the app keeps working when Yahoo is slow, rate-limited or missing a ticker.
"""
from __future__ import annotations

import datetime as dt
import math

import pandas as pd


def _yf():
    import yfinance as yf  # imported lazily so the app starts even if yfinance is slow to import
    return yf


# ---------------------------------------------------------------- Yahoo's detailed-data endpoint
# Yahoo often refuses its detailed-data endpoint (quoteSummary: company profile, ratios) from shared cloud servers
# ("401 Invalid Crumb" / "Unauthorized" / "429"). After a refusal, skip it for a while instead of retrying on every
# page view; the lighter chart endpoint (prices, fast_info) usually keeps working.
_PAUSE_SECONDS = 15 * 60
_paused_until = [0.0]
GONE: set[str] = set()   # tickers Yahoo says it no longer has (delisted, acquired or renamed)


def _refused(msg: str) -> bool:
    m = msg.lower()
    return any(x in m for x in ("invalid crumb", "unauthorized", "unable to access", "429", "too many requests",
                                "rate limit"))


def detail_paused() -> bool:
    import time
    return time.time() < _paused_until[0]


def _detail(ticker: str) -> tuple[dict, str | None]:
    """Yahoo's detailed data for a ticker, or ({}, reason)."""
    import time
    t = ticker.upper()
    if t in GONE:
        return {}, f"Yahoo no longer lists {t} (delisted, acquired or renamed)."
    if detail_paused():
        return {}, "Yahoo is refusing detailed data from this server right now; trying again in a few minutes."
    try:
        data = _yf().Ticker(t).info or {}
    except Exception as e:  # noqa: BLE001
        msg = str(e)
        if "quote not found" in msg.lower() or "404" in msg:
            GONE.add(t)
            return {}, f"Yahoo no longer lists {t} (delisted, acquired or renamed)."
        if _refused(msg):
            _paused_until[0] = time.time() + _PAUSE_SECONDS
            return {}, "Yahoo is refusing detailed data from this server right now; trying again in a few minutes."
        return {}, f"Yahoo Finance lookup failed: {msg[:150]}"
    if len(data) <= 5:  # a refused reply sometimes comes back nearly empty instead of as an error
        return {}, "no data returned"
    return data, None


# ---------------------------------------------------------------- company profile
def lookup(ticker: str) -> tuple[dict | None, str | None]:
    """Company name, sector, industry etc. for a Yahoo ticker (e.g. AAPL, 7203.T, NESN.SW). When Yahoo refuses,
    falls back to the company name the SEC has on file (sector and industry then come from the AI pitch file)."""
    info, err = _detail(ticker)
    name = info.get("longName") or info.get("shortName")
    if not name:
        try:
            from . import sec
            alt = sec.company_name(ticker)
        except Exception:  # noqa: BLE001
            alt = None
        if alt:
            return {"name": alt, "sector": None, "industry": None, "industry_key": None, "country": None,
                    "currency": None, "website": None}, None
        return None, (err if err and err != "no data returned" else
                      f"Yahoo Finance has no company for '{ticker}'. Check the ticker (non-US names need a suffix, "
                      "e.g. 7203.T, SAP.DE).")
    return {
        "name": name,
        "sector": info.get("sector") or info.get("sectorDisp"),
        "industry": info.get("industry") or info.get("industryDisp"),
        "industry_key": info.get("industryKey"),
        "country": info.get("country"),
        "currency": info.get("currency"),
        "website": info.get("website"),
    }, None


# ---------------------------------------------------------------- KPI metrics Yahoo can measure
def _pct(v):
    return None if v is None else f"{v * 100:.1f}%"


def _num(v):
    if v is None:
        return None
    a = abs(v)
    if a >= 1e9:
        return f"{v / 1e9:,.2f}B"
    if a >= 1e6:
        return f"{v / 1e6:,.1f}M"
    return f"{v:,.2f}"


def _x(v):
    return None if v is None else f"{v:,.1f}x"


# key: (label, source, info field or callable, formatter)
METRICS: dict[str, tuple[str, str, object, object]] = {
    "share_price": ("Share price", "Yahoo Finance quote", "currentPrice", _num),
    "revenue_ttm": ("Revenue (TTM)", "Yahoo Finance financials", "totalRevenue", _num),
    "revenue_growth_yoy": ("Revenue growth (YoY, latest quarter)", "Yahoo Finance financials", "revenueGrowth", _pct),
    "earnings_growth_yoy": ("Earnings growth (YoY, latest quarter)", "Yahoo Finance financials", "earningsGrowth", _pct),
    "gross_margin": ("Gross margin (TTM)", "Yahoo Finance financials", "grossMargins", _pct),
    "operating_margin": ("Operating margin", "Yahoo Finance financials", "operatingMargins", _pct),
    "ebitda_margin": ("EBITDA margin", "Yahoo Finance financials", "ebitdaMargins", _pct),
    "net_margin": ("Net margin", "Yahoo Finance financials", "profitMargins", _pct),
    "roe": ("Return on equity", "Yahoo Finance financials", "returnOnEquity", _pct),
    "eps_ttm": ("EPS (TTM)", "Yahoo Finance financials", "trailingEps", _num),
    "forward_eps": ("Forward EPS (consensus)", "Yahoo Finance analyst estimates", "forwardEps", _num),
    "free_cash_flow": ("Free cash flow (TTM)", "Yahoo Finance cash flow", "freeCashflow", _num),
    "total_debt": ("Total debt", "Yahoo Finance balance sheet", "totalDebt", _num),
    "debt_to_equity": ("Debt / equity", "Yahoo Finance balance sheet", "debtToEquity", _num),
    "trailing_pe": ("P/E (trailing)", "Yahoo Finance valuation", "trailingPE", _x),
    "forward_pe": ("P/E (forward)", "Yahoo Finance valuation", "forwardPE", _x),
    "ev_to_ebitda": ("EV / EBITDA", "Yahoo Finance valuation", "enterpriseToEbitda", _x),
    "dividend_yield": ("Dividend yield", "Yahoo Finance quote", "dividendYield", lambda v: None if v is None else f"{v:.2f}%"),
    "analyst_target": ("Analyst mean price target", "Yahoo Finance analyst estimates", "targetMeanPrice", _num),
    "short_interest": ("Short interest (% of float)", "Yahoo Finance quote", "shortPercentOfFloat", _pct),
    "quarterly_revenue": ("Quarterly revenue (latest vs. year ago)", "Yahoo Finance quarterly income statement", "q:Total Revenue", _num),
    "quarterly_capex": ("Quarterly capex (latest vs. year ago)", "Yahoo Finance quarterly cash flow", "c:Capital Expenditure", _num),
    "quarterly_inventory": ("Inventory (latest vs. year ago)", "Yahoo Finance quarterly balance sheet", "b:Inventory", _num),
}
METRIC_CHOICES = ["none"] + list(METRICS)


def metric_label(key: str | None) -> str:
    if not key or key == "none":
        return "Not on Yahoo (news / filings)"
    return METRICS.get(key, (key,))[0]


def _clean(v):
    try:
        if v is None or (isinstance(v, float) and math.isnan(v)):
            return None
        return float(v)
    except (TypeError, ValueError):
        return None


def measure(ticker: str, key: str, info: dict | None = None, tk=None) -> tuple[str | None, str | None]:
    """Return (display value, error). A KPI is 'measurable on Yahoo' if this returns a value."""
    if key not in METRICS:
        return None, f"Unknown metric {key}"
    label, _src, field, fmt = METRICS[key]
    try:
        tk = tk or _yf().Ticker(ticker)
        if isinstance(field, str) and field[:2] in {"q:", "c:", "b:"}:
            frame = {"q:": "quarterly_income_stmt", "c:": "quarterly_cashflow", "b:": "quarterly_balance_sheet"}[field[:2]]
            df = getattr(tk, frame)
            row = field[2:]
            if df is None or df.empty or row not in df.index:
                return None, f"Yahoo has no '{row}' line for {ticker}"
            s = df.loc[row].dropna()
            if s.empty:
                return None, f"Yahoo has no '{row}' values for {ticker}"
            latest = _clean(s.iloc[0])
            prior = _clean(s.iloc[4]) if len(s) > 4 else None
            txt = f"{fmt(latest)} ({s.index[0]:%b %Y})"
            if prior:
                txt += f", {((latest / prior) - 1) * 100:+.1f}% YoY"
            return txt, None
        if info is None:
            info, why = _detail(ticker)
            if not info:
                return None, why
        v = _clean(info.get(field))
        if v is None:
            return None, f"Yahoo has no value for {label} on {ticker}"
        return fmt(v), None
    except Exception as e:  # noqa: BLE001
        return None, f"Yahoo request failed: {e}"


def info(ticker: str) -> tuple[dict, str | None]:
    """Yahoo's detailed quote data. Retried, because Yahoo often throttles shared cloud servers for a moment."""
    import time
    last = "no data returned"
    for attempt in range(2):
        data, last = _detail(ticker)
        if data:
            return data, None
        if last != "no data returned":  # refused, paused or delisted: retrying now won't help
            break
        if attempt == 0:
            time.sleep(1.5)
    return {}, f"Yahoo's detailed data for {ticker} is unavailable ({last[:150].rstrip(".")}). Showing basic quote data instead."


def quick(ticker: str) -> dict:
    """Basic quote numbers from Yahoo's chart data (a lighter endpoint that is rarely throttled)."""
    try:
        fi = _yf().Ticker(ticker).fast_info
        out = {}
        for key, label in (("last_price", "Share price"), ("market_cap", "Market cap"), ("year_high", "52-week high"),
                           ("year_low", "52-week low"), ("fifty_day_average", "50-day average"),
                           ("two_hundred_day_average", "200-day average")):
            try:
                v = _clean(fi[key])
            except Exception:  # noqa: BLE001
                v = None
            if v is not None:
                out[label] = _num(v)
        return out
    except Exception:  # noqa: BLE001
        return {}


# ---------------------------------------------------------------- performance since pitch date
def performance(ticker: str, benchmark: str, since: str, until: str | None = None, sector_etf: str | None = None
                ) -> tuple[dict | None, pd.DataFrame | None, str | None]:
    """Total return (adjusted close) of ticker and benchmark from the pitch date to today, or to `until` (the day a
    stock stopped trading). With sector_etf, that ETF is measured over the same days too (sector_return,
    vs_sector); if Yahoo has no prices for it those are None and the rest still works."""
    try:
        start = pd.Timestamp(since)
        end = pd.Timestamp(until) if until else None
    except Exception:  # noqa: BLE001
        return None, None, f"Bad date '{since}' / '{until}'"
    sector_etf = (sector_etf or "").upper() or None
    if sector_etf == ticker:  # an ETF page compared with itself says nothing
        sector_etf = None
    want = list(dict.fromkeys([ticker, benchmark] + ([sector_etf] if sector_etf else [])))
    try:
        raw = _yf().download(want, start=(start - pd.Timedelta(days=7)).date(),
                             end=(end + pd.Timedelta(days=1)).date() if end is not None else None,
                             progress=False, auto_adjust=True)
        close = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]]
    except Exception as e:  # noqa: BLE001
        return None, None, f"Price download failed: {e}"
    close = close.dropna(how="all")
    if close.empty or ticker not in close or benchmark not in close or close[ticker].dropna().empty:
        return None, None, f"No prices for {ticker} or {benchmark} since {since}"
    # A stock that stopped trading: stop where its own prices stop (don't carry its last price forward to today).
    close = close[close.index <= close[ticker].dropna().index[-1]].ffill()
    after = close[close.index >= start]
    if after.empty:
        return None, None, "Pitch date is after the latest price"
    base = after.iloc[0]
    last = close.iloc[-1]
    stock_ret = last[ticker] / base[ticker] - 1
    bench_ret = last[benchmark] / base[benchmark] - 1
    sec_ret = None
    has_sec = bool(sector_etf) and sector_etf in after and pd.notna(base.get(sector_etf)) and pd.notna(last.get(sector_etf))
    if has_sec:
        sec_ret = float(last[sector_etf] / base[sector_etf] - 1)
    extra = has_sec and sector_etf != benchmark
    cols = [ticker, benchmark] + ([sector_etf] if extra else [])
    indexed = (after[cols] / base[cols] * 100).rename(
        columns={benchmark: f"{benchmark} (benchmark)", **({sector_etf: f"{sector_etf} (sector)"} if extra else {})})
    return {
        "start_date": after.index[0].date().isoformat(),
        "start_price": float(base[ticker]),
        "last_date": close.index[-1].date().isoformat(),
        "last_price": float(last[ticker]),
        "stock_return": float(stock_ret),
        "bench_return": float(bench_ret),
        "excess_return": float(stock_ret - bench_ret),
        "sector_etf": sector_etf,
        "sector_return": sec_ret,
        "vs_sector": float(stock_ret) - sec_ret if sec_ret is not None else None,
    }, indexed, None


def period_return(ticker: str, since: str, until: str | None = None) -> tuple[float | None, str | None]:
    """Total return of one ticker (e.g. a benchmark ETF) between two dates."""
    try:
        start, end = pd.Timestamp(since), (pd.Timestamp(until) if until else None)
        raw = _yf().download([ticker], start=(start - pd.Timedelta(days=7)).date(),
                             end=(end + pd.Timedelta(days=1)).date() if end is not None else None,
                             progress=False, auto_adjust=True)
        close = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]].rename(columns={"Close": ticker})
        col = close[ticker].dropna()
    except Exception as e:  # noqa: BLE001
        return None, f"Price download failed: {e}"
    after = col[col.index >= start]
    if after.empty:
        return None, f"No prices for {ticker} after {since}"
    return float(after.iloc[-1] / after.iloc[0] - 1), None


def not_trading(tickers: list[str], probe: str = "SPY") -> tuple[list[str], str | None]:
    """Tickers with no Yahoo price in the last three weeks (likely acquired, taken private or delisted).
    One download for all of them. A well-known ticker (SPY) is included as a check: if even it has no prices,
    Yahoo is unreachable and nothing is reported."""
    tickers = sorted({t.upper() for t in tickers if t})
    if not tickers:
        return [], None
    start = (dt.date.today() - dt.timedelta(days=21)).isoformat()
    try:
        raw = _yf().download(tickers + [probe], start=start, progress=False, auto_adjust=True, threads=True)
    except Exception as e:  # noqa: BLE001
        return [], f"Price download failed: {e}"
    if raw is None or raw.empty:
        return [], "Yahoo returned no prices at all; try again later."
    close = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]]
    if probe not in close or close[probe].dropna().empty:
        return [], "Yahoo isn't answering right now; try again later."
    return [t for t in tickers if t not in close or close[t].dropna().empty], None


# ---------------------------------------------------------------- recent results
RESULT_LINES = ["Total Revenue", "Gross Profit", "Operating Income", "Net Income", "Diluted EPS"]


def recent_results(ticker: str) -> tuple[pd.DataFrame | None, str | None]:
    try:
        df = _yf().Ticker(ticker).quarterly_income_stmt
    except Exception as e:  # noqa: BLE001
        return None, f"Yahoo request failed: {e}"
    if df is None or df.empty:
        return None, "Yahoo has no quarterly results for this ticker"
    lines = [l for l in RESULT_LINES if l in df.index]
    out = df.loc[lines].iloc[:, :5]
    out.columns = [c.strftime("%b %Y") if hasattr(c, "strftime") else str(c) for c in out.columns]
    return out.apply(lambda col: col.map(lambda v: _num(_clean(v)) or "")), None


def news(ticker: str, n: int = 8) -> list[dict]:
    try:
        raw = _yf().Ticker(ticker).news or []
    except Exception:  # noqa: BLE001
        return []
    out = []
    for item in raw[:n]:
        c = item.get("content", item)
        url = (c.get("canonicalUrl") or {}).get("url") if isinstance(c.get("canonicalUrl"), dict) else c.get("link")
        out.append({
            "title": c.get("title"),
            "publisher": (c.get("provider") or {}).get("displayName") if isinstance(c.get("provider"), dict) else c.get("publisher"),
            "date": (c.get("pubDate") or "")[:10] or (
                dt.datetime.fromtimestamp(c["providerPublishTime"]).date().isoformat() if c.get("providerPublishTime") else ""),
            "url": url,
        })
    return [o for o in out if o["title"]]


# ---------------------------------------------------------------- peers
def industry_peers(industry_key: str | None, exclude: str, n: int = 10) -> tuple[list[dict], str | None]:
    if not industry_key:
        return [], "No Yahoo industry for this stock"
    try:
        top = _yf().Industry(industry_key).top_companies
    except Exception as e:  # noqa: BLE001
        return [], f"Yahoo industry lookup failed: {e}"
    if top is None or top.empty:
        return [], "Yahoo returned no companies for this industry"
    out = []
    for sym, row in top.iterrows():
        if str(sym).upper() == exclude.upper():
            continue
        out.append({"ticker": str(sym).upper(), "name": row.get("name")})
        if len(out) >= n:
            break
    return out, None


# ---------------------------------------------------------------- company logo (free, no key)
def logo(ticker: str, website: str | None) -> tuple[bytes, str] | None:
    """(image bytes, mime type) or None. Tries Financial Modeling Prep's public ticker-logo images, then the
    company website's icon from Google's favicon service. Fetched on the server, so the page only shows a logo
    that really loaded."""
    import urllib.parse
    import urllib.request

    urls = [f"https://financialmodelingprep.com/image-stock/{urllib.parse.quote(ticker.upper())}.png"]
    if website:
        w = website.strip()
        host = urllib.parse.urlsplit(w if "://" in w else "https://" + w).netloc.lower().removeprefix("www.")
        if host:
            urls.append(f"https://www.google.com/s2/favicons?domain={host}&sz=128")
    for u in urls:
        try:
            req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0 (AIM Pitch Library)"})
            with urllib.request.urlopen(req, timeout=8) as r:
                ctype = (r.headers.get("Content-Type") or "").split(";")[0].strip()
                data = r.read(400_000)
            if r.status == 200 and ctype.startswith("image/") and len(data) > 200:
                return data, ctype
        except Exception:  # noqa: BLE001 - 404s and timeouts just mean "try the next source"
            continue
    return None
