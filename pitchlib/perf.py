"""Blended performance of pitched stocks by vote: did the stocks the fund added beat the ones it turned down?

Each original pitch is measured from its pitch date: the stock's total return (adjusted close, so dividends count)
and its return minus its portfolio's benchmark over the same days. Groups are equal-weighted (every pitch counts
the same), which is the "blended" number. Because pitches span many years, three views are given:
- since pitch: raw return to today (old pitches weigh heavily),
- first 12 months: only pitches at least a year old, each measured over the year after its pitch (fairest comparison),
- annualized: return per year since pitch, so a 2016 pitch and a 2025 pitch are on the same scale.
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


def per_pitch(rows: list[dict], close: pd.DataFrame | None) -> list[dict]:
    """One line per pitch: returns since pitch, over its first 12 months, and annualized, each also vs. benchmark."""
    bench = db.portfolios()
    out = []
    for r in rows:
        d = {"Ticker": r["ticker"], "Company": r.get("name") or "", "Pitch date": r.get("pitch_date") or "",
             "Portfolio": r.get("portfolio") or "", "Vote": r["vote"], "Benchmark": bench.get(r.get("portfolio") or "", ""),
             "Return": None, "Benchmark return": None, "Excess": None, "Years": None, "Annualized": None,
             "Annualized excess": None, "12m return": None, "12m excess": None, "Note": ""}
        out.append(d)
        if not r.get("pitch_date"):
            d["Note"] = "no pitch date"
            continue
        if close is None or r["ticker"] not in close or close[r["ticker"]].dropna().empty:
            d["Note"] = "no price data (delisted or renamed?)"
            continue
        start = pd.Timestamp(r["pitch_date"])
        ret, last = _ret(close[r["ticker"]], start)
        if ret is None:
            d["Note"] = "no prices after the pitch date"
            continue
        first = close[r["ticker"]][close.index >= start].dropna().index[0]
        years = max((last - first).days / 365.25, 0)
        d.update({"Return": ret, "Years": round(years, 1)})
        if years >= 0.25:
            d["Annualized"] = (1 + ret) ** (1 / years) - 1
        b = d["Benchmark"]
        if b and b in close:
            bret, _ = _ret(close[b], start, last)
            if bret is not None:
                d["Benchmark return"] = bret
                d["Excess"] = ret - bret
                if d["Annualized"] is not None:
                    d["Annualized excess"] = d["Annualized"] - ((1 + bret) ** (1 / years) - 1)
        elif not b:
            d["Note"] = "no benchmark (portfolio blank)"
        if years >= 1:
            end = start + pd.Timedelta(days=365)
            r12, _ = _ret(close[r["ticker"]], start, end)
            d["12m return"] = r12
            if b and b in close and r12 is not None:
                b12, _ = _ret(close[b], start, end)
                if b12 is not None:
                    d["12m excess"] = r12 - b12
    return out


def _avg(xs):
    return sum(xs) / len(xs) if xs else None


def _med(xs):
    return stats.median(xs) if xs else None


def blended(lines: list[dict]) -> list[dict]:
    """Equal-weighted results for each vote group."""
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
        res.append({
            "Group": g, "Pitches": len(ls), "With prices": len(rets),
            "12m avg return": _avg(r12), "12m avg vs benchmark": _avg(e12),
            "12m beat benchmark": (sum(1 for x in e12 if x > 0) / len(e12)) if e12 else None, "12m pitches": len(e12),
            "Since pitch avg return": _avg(rets), "Since pitch median": _med(rets),
            "Since pitch avg vs benchmark": _avg(exc), "Beat benchmark": (sum(1 for x in exc if x > 0) / len(exc)) if exc else None,
            "Annualized avg vs benchmark": _avg(ann),
        })
    return res
