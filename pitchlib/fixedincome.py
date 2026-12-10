"""Fixed Income portfolio vs. its benchmark (AGG by default), from the trading history.

The Fixed Income fund holds bond ETFs and funds and changes them in rebalances rather than through pitches, so it is
measured on its own. The trading history keeps only the month and the kind of each change (no weights, FactSet data
is licensed), so every measure here is equal-weighted:

- Holdings: each fund's total return vs. the benchmark over the time it was held (from the month-end its position
  opened, or the start of the data, to the month-end it was sold out, or today).
- Rebalances: for each month with changes, what happened next. A buy or add "helped" when that fund then beat the
  benchmark; a sale or trim "helped" when the fund sold then trailed it. Measured over the 12 months after the
  month-end (or to today if less), from Yahoo adjusted closes, so distributions count.
"""
from __future__ import annotations

import datetime as dt

import pandas as pd

from . import db, trading

DEFAULT_BENCHMARK = "AGG"
HORIZON_DAYS = 365
BUY_SIDE = {"new", "add"}
SELL_SIDE = {"trim", "exit"}


def benchmark() -> str:
    return (db.get_settings("fi_benchmark").get("fi_benchmark") or DEFAULT_BENCHMARK).upper()


def set_benchmark(t: str) -> None:
    db.set_settings({"fi_benchmark": (t or DEFAULT_BENCHMARK).strip().upper()})


def _ticker(r: dict) -> str:
    return r.get("ticker") or trading.clean_ticker(r.get("raw_ticker"))


def trades() -> list[dict]:
    return [dict(r, tk=_ticker(r)) for r in trading.trades(portfolio=trading.FIXED_INCOME)]


def holdings_now() -> list[dict]:
    return [h for h in trading.held_now(include_fixed_income=True) if h["portfolio"] == trading.FIXED_INCOME]


def tickers_and_start() -> tuple[tuple, str | None]:
    tks = {r["tk"] for r in trades() if r["tk"]} | {h["ticker"] for h in holdings_now() if h["ticker"]}
    st_ = trading.status()
    if not tks:
        return (), None
    return tuple(sorted(tks | {benchmark()})), st_.get("start")


def _px(close: pd.DataFrame, t: str, day: str | None, after: bool = True) -> tuple[float | None, pd.Timestamp | None]:
    if close is None or t not in close.columns or not day:
        return None, None
    col = close[t].dropna()
    ts = pd.Timestamp(day)
    part = col[col.index >= ts] if after else col[col.index <= ts]
    if part.empty:
        return None, None
    i = 0 if after else -1
    return float(part.iloc[i]), part.index[i]


def _ret(close, t, start: str, end: str | None) -> float | None:
    a, _ = _px(close, t, start, after=True)
    if end:
        b, _ = _px(close, t, end, after=False)
    else:
        col = close[t].dropna() if close is not None and t in close.columns else None
        b = float(col.iloc[-1]) if col is not None and not col.empty else None
    if not a or b is None:
        return None
    return b / a - 1


def _ann(r: float | None, start: str, end: str | None) -> float | None:
    if r is None:
        return None
    days = ((dt.date.fromisoformat(end) if end else dt.date.today()) - dt.date.fromisoformat(start)).days
    if days < 365 or r <= -1:
        return None
    return (1 + r) ** (365 / days) - 1


def holding_periods(close: pd.DataFrame | None) -> list[dict]:
    """One row per fund position (a fund bought, sold and bought again has two)."""
    st_ = trading.status()
    start = st_.get("start")
    bench = benchmark()
    by: dict[str, list[dict]] = {}
    names: dict[str, str] = {}
    for r in trades():
        by.setdefault(r["tk"], []).append(r)
        names[r["tk"]] = r["security"]
    held = {h["ticker"]: h for h in holdings_now() if h["ticker"]}
    out = []
    for t in sorted(set(by) | set(held)):
        runs = trading._runs(by.get(t, [])) if t in by else [{"opened": None, "opened_after": None, "closed": None}]
        for run in runs:
            s, e = run["opened"] or start, run["closed"]
            if not s:
                continue
            fr, br = _ret(close, t, s, e), _ret(close, bench, s, e)
            out.append({"ticker": t, "fund": names.get(t) or (held.get(t) or {}).get("security", ""),
                        "from": s if run["opened"] else f"before {s}", "to": e or "held now",
                        "fund_ret": fr, "bench_ret": br, "excess": None if fr is None or br is None else fr - br,
                        "fund_ann": _ann(fr, s, e), "bench_ann": _ann(br, s, e), "_start": s, "_end": e})
    return out


def rebalances(close: pd.DataFrame | None) -> list[dict]:
    """One row per month with changes: what was bought and sold, and how each did vs. the benchmark afterwards."""
    bench = benchmark()
    by: dict[str, list[dict]] = {}
    for r in trades():
        if r["action"] in BUY_SIDE | SELL_SIDE:
            by.setdefault(r["date"], []).append(r)
    out = []
    today = dt.date.today()
    for d in sorted(by, reverse=True):
        end_d = min(dt.date.fromisoformat(d) + dt.timedelta(days=HORIZON_DAYS), today)
        end = end_d.isoformat() if end_d < today else None
        months = round((end_d - dt.date.fromisoformat(d)).days / 30.4)
        br = _ret(close, bench, d, end)
        legs, edges = [], []
        for r in by[d]:
            fr = _ret(close, r["tk"], d, end)
            ex = None if fr is None or br is None else fr - br
            side = "buy" if r["action"] in BUY_SIDE else "sell"
            helped = None if ex is None or abs(ex) < 1e-6 else (ex > 0 if side == "buy" else ex < 0)
            if ex is not None:
                edges.append(ex if side == "buy" else -ex)
            legs.append({"ticker": r["tk"], "fund": r["security"], "trade": trading.ACTIONS.get(r["action"], r["action"]),
                         "side": side, "fund_ret": fr, "excess": ex, "helped": helped})
        out.append({"date": d, "months": months, "bench_ret": br, "legs": legs,
                    "buys": sum(l["side"] == "buy" for l in legs), "sells": sum(l["side"] == "sell" for l in legs),
                    "edge": sum(edges) / len(edges) if edges else None,
                    "helped": sum(1 for l in legs if l["helped"]), "measured": len(edges)})
    return out


def current_vs_bench(close: pd.DataFrame | None) -> dict:
    """Equal-weighted today's holdings vs. the benchmark over 3 months, YTD and 1 year (as if held the whole time)."""
    bench = benchmark()
    tks = [h["ticker"] for h in holdings_now() if h["ticker"]]
    today = dt.date.today()
    windows = {"3 months": (today - dt.timedelta(days=91)).isoformat(),
               "Year to date": dt.date(today.year, 1, 1).isoformat(),
               "1 year": (today - dt.timedelta(days=365)).isoformat()}
    out = {}
    for name, s in windows.items():
        rs = [x for x in (_ret(close, t, s, None) for t in tks) if x is not None]
        b = _ret(close, bench, s, None)
        p = sum(rs) / len(rs) if rs else None
        out[name] = {"holdings": p, "bench": b, "excess": None if p is None or b is None else p - b, "n": len(rs)}
    return out


def periods_for_chart() -> list[dict]:
    """Every position as a bar for the holdings timeline: ticker, fund, start, end, still held."""
    st_ = trading.status()
    start, through = st_.get("start"), st_.get("through") or dt.date.today().isoformat()
    out = []
    for r in holding_periods(None):
        s = r["_start"]
        out.append({"ticker": r["ticker"], "fund": r["fund"], "start": s, "end": r["_end"] or through,
                    "held": r["_end"] is None, "from_label": r["from"], "to_label": r["to"]})
    return out


def portfolio_index(close: pd.DataFrame | None) -> pd.DataFrame | None:
    """Daily index (100 at the start of the data) of an equal-weighted mix of the funds held each day, rebalanced
    to equal weights daily, vs. the benchmark. A reconstruction from which funds were held, not the fund's actual
    return (real weights differ)."""
    if close is None:
        return None
    bench = benchmark()
    st_ = trading.status()
    start = st_.get("start")
    if not start or bench not in close.columns:
        return None
    px = close[close.index >= pd.Timestamp(start)]
    rets = px.pct_change()
    held = pd.DataFrame(False, index=px.index, columns=px.columns)
    for r in periods_for_chart():
        if r["ticker"] not in held.columns:
            continue
        s = pd.Timestamp(r["start"])
        e = pd.Timestamp(r["end"]) if not r["held"] else px.index.max()
        held.loc[(held.index > s) & (held.index <= e), r["ticker"]] = True
    funds = [c for c in px.columns if c != bench or held[c].any()]
    port = rets[funds].where(held[funds]).mean(axis=1, skipna=True).fillna(0)
    out = pd.DataFrame({"Fixed Income (equal-weighted)": 100 * (1 + port).cumprod(),
                        bench: 100 * (1 + rets[bench].fillna(0)).cumprod()})
    return out
