"""Blended performance of pitched stocks by vote: did the stocks the fund added beat the ones it turned down?

Each original pitch is measured from its pitch date: the stock's total return (adjusted close, so dividends count)
and its return minus its portfolio's benchmark over the same days. Groups are equal-weighted (every pitch counts
the same), which is the "blended" number, shown as the average (mean) or the median of the pitches. Because pitches span many years, three views are given:
- since pitch: raw return to today (old pitches weigh heavily),
- first 12 months: only pitches at least a year old, each measured over the year after its pitch (fairest comparison),
- annualized: return per year since pitch, so a 2016 pitch and a 2025 pitch are on the same scale.
A stock marked as no longer public (acquired, taken private, delisted) is measured from its pitch to the day it
stopped trading, and its benchmark over the same days. If Yahoo still has its price history that is used; if not,
the price at pitch and the final (deal) price entered on the stock page give a price return.
Each pitch is also compared with its sector ETF (db.sector_etf: the stock's own ETF, else the portfolio's sector
map, else the default map) over the same days.
Prices come free from Yahoo Finance in one download for all tickers.
"""
from __future__ import annotations

import statistics as stats

import pandas as pd

from . import db, market

GROUPS = ["Added", "Not added", "Vote unknown"]


def prices(tickers: list[str], start: str) -> tuple[pd.DataFrame | None, str | None]:
    """Adjusted daily closes for all tickers from start to today, one column per ticker."""
    tickers = sorted({t for t in tickers if t})
    if not tickers:
        return None, "No tickers."
    try:
        raw = market._yf().download(tickers, start=(pd.Timestamp(start) - pd.Timedelta(days=7)).date(),
                                    progress=False, auto_adjust=True, threads=True)
    except Exception as e:  # noqa: BLE001
        return None, f"Price download failed: {e}"
    if raw is None or raw.empty:
        return None, "Yahoo returned no prices."
    close = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]].rename(columns={"Close": tickers[0]})
    return close.dropna(how="all").ffill(), None


def _ret(col: pd.Series, start: pd.Timestamp, end: pd.Timestamp | None = None) -> tuple[float | None, pd.Timestamp | None]:
    after = col[col.index >= start].dropna()
    if after.empty:
        return None, None
    base = after.iloc[0]
    upto = after if end is None else after[after.index <= end]
    if upto.empty or not base:
        return None, None
    return float(upto.iloc[-1] / base - 1), upto.index[-1]


def _manual(r: dict, s: dict) -> float | None:
    """Price return from the pitch's price at pitch to the final (deal) price, when both are known."""
    p0, p1 = r.get("price_at_pitch"), s.get("final_price")
    return (p1 / p0 - 1) if p0 and p1 else None


def sector_etfs(rows: list[dict]) -> dict[int, tuple[str | None, str]]:
    """Pitch id -> (sector ETF, where it came from), with the map read once."""
    emap, own = db.sector_etf_map(), db.stock_sector_etfs()
    return {r["id"]: db.sector_etf(r["ticker"], r.get("sector"), r.get("portfolio"), emap, own) for r in rows}


def per_pitch(rows: list[dict], close: pd.DataFrame | None, gone: dict[str, dict] | None = None) -> list[dict]:
    """One line per pitch: returns since pitch, over its first 12 months, and annualized, each also vs. benchmark.
    `gone` = db.not_public(): those stocks are measured only up to the day they stopped trading."""
    bench = db.portfolios()
    gone = db.not_public() if gone is None else gone
    secs = sector_etfs(rows)
    out = []
    for r in rows:
        g = gone.get(r["ticker"])
        etf = secs.get(r["id"], (None, ""))[0]
        d = {"Ticker": r["ticker"], "Company": r.get("name") or "", "Pitch date": r.get("pitch_date") or "",
             "Portfolio": r.get("portfolio") or "", "Vote": r["vote"], "Benchmark": bench.get(r.get("portfolio") or "", ""),
             "Status": db.listing_label(g) or "Trading",
             "Return": None, "Benchmark return": None, "Excess": None, "Years": None, "Annualized": None,
             "Annualized excess": None, "12m return": None, "12m excess": None,
             "Sector ETF": etf or "", "Sector return": None, "vs sector": None, "12m vs sector": None,
             "Annualized vs sector": None, "Note": ""}
        out.append(d)
        if not r.get("pitch_date"):
            d["Note"] = "no pitch date"
            continue
        start = pd.Timestamp(r["pitch_date"])
        stop = pd.Timestamp(g["listing_date"]) if g and g.get("listing_date") else None
        if g and stop is not None and stop <= start:
            d["Note"] = "stopped trading before the pitch date (check the dates)"
            continue
        b = d["Benchmark"]
        has_px = close is not None and r["ticker"] in close and not close[r["ticker"]].dropna().empty
        if has_px:
            col = close[r["ticker"]].dropna()
            if g:  # don't carry a delisted stock's last price forward to today
                col = col[col.index <= (stop if stop is not None else col.index[-1])]
            ret, last = _ret(col, start)
            if ret is None:
                d["Note"] = "no prices after the pitch date"
                continue
            first = col[col.index >= start].index[0]
            if g and stop is not None and (stop - last).days > 10:
                d["Note"] = f"Yahoo prices end {last.date()}, before the {stop.date()} end date"
        elif g and stop is not None and _manual(r, g) is not None:
            ret, first, last = _manual(r, g), start, stop
            d["Note"] = "price at pitch to final price (no dividends)"
        else:
            d["Note"] = ("no longer public: add the end date, final price and price at pitch to measure it" if g
                         else "no price data (delisted or renamed? mark it on the stock page)")
            continue
        years = max((last - first).days / 365.25, 0)
        d.update({"Return": ret, "Years": round(years, 1)})
        if years >= 0.25:
            d["Annualized"] = (1 + ret) ** (1 / years) - 1
        bcol = close[b].dropna() if b and close is not None and b in close else None
        if bcol is not None:
            bret, _ = _ret(bcol, start, last)
            if bret is not None:
                d["Benchmark return"] = bret
                d["Excess"] = ret - bret
                if d["Annualized"] is not None:
                    d["Annualized excess"] = d["Annualized"] - ((1 + bret) ** (1 / years) - 1)
        elif not b:
            d["Note"] = "no benchmark (portfolio blank)"
        scol = close[etf].dropna() if etf and close is not None and etf in close else None
        if scol is not None and not scol.empty:
            sret, _ = _ret(scol, start, last)
            if sret is not None:
                d["Sector return"] = sret
                d["vs sector"] = ret - sret
                if d["Annualized"] is not None:
                    d["Annualized vs sector"] = d["Annualized"] - ((1 + sret) ** (1 / years) - 1)
        year_end = start + pd.Timedelta(days=365)
        if g and last < year_end and (pd.Timestamp.today() - start).days >= 365:
            # Stopped trading within a year of the pitch: its first-year result is the result to the end date,
            # compared with the benchmark over the same days.
            d["12m return"] = ret
            if d["Excess"] is not None:
                d["12m excess"] = d["Excess"]
            d["12m vs sector"] = d["vs sector"]
            d["Note"] = (d["Note"] + "; " if d["Note"] else "") + "12m = pitch to end date"
        elif years >= 1:
            r12, _ = _ret(col, start, year_end) if has_px else (None, None)
            d["12m return"] = r12
            if bcol is not None and r12 is not None:
                b12, _ = _ret(bcol, start, year_end)
                if b12 is not None:
                    d["12m excess"] = r12 - b12
            if scol is not None and not scol.empty and r12 is not None:
                s12, _ = _ret(scol, start, year_end)
                if s12 is not None:
                    d["12m vs sector"] = r12 - s12
    return out


def _avg(xs):
    return sum(xs) / len(xs) if xs else None


def _med(xs):
    return stats.median(xs) if xs else None


STATS = {"Average": "avg", "Median": "median"}


def blended(lines: list[dict], how: str = "Average") -> list[dict]:
    """Equal-weighted results for each vote group: the average (mean) or the median of the pitches' returns.
    Column names carry the word ("avg" or "median") so a table or chart always says which one it shows."""
    w = STATS.get(how, "avg")
    f = _med if w == "median" else _avg
    res = []
    for g in GROUPS:
        ls = [x for x in lines if x["Vote"] == g]
        if not ls:
            continue
        rets = [x["Return"] for x in ls if x["Return"] is not None]
        exc = [x["Excess"] for x in ls if x["Excess"] is not None]
        r12 = [x["12m return"] for x in ls if x["12m return"] is not None]
        e12 = [x["12m excess"] for x in ls if x["12m excess"] is not None]
        ann = [x["Annualized excess"] for x in ls if x["Annualized excess"] is not None]
        sec = [x["vs sector"] for x in ls if x["vs sector"] is not None]
        s12 = [x["12m vs sector"] for x in ls if x["12m vs sector"] is not None]
        res.append({
            "Group": g, "Pitches": len(ls), "With prices": len(rets),
            f"12m {w} return": f(r12), f"12m {w} vs benchmark": f(e12),
            "12m beat benchmark": (sum(1 for x in e12 if x > 0) / len(e12)) if e12 else None, "12m pitches": len(e12),
            f"Since pitch {w} return": f(rets),
            f"Since pitch {w} vs benchmark": f(exc), "Beat benchmark": (sum(1 for x in exc if x > 0) / len(exc)) if exc else None,
            f"Annualized {w} vs benchmark": f(ann),
            f"12m {w} vs sector": f(s12), f"Since pitch {w} vs sector": f(sec),
            "Beat sector": (sum(1 for x in sec if x > 0) / len(sec)) if sec else None,
        })
    return res
