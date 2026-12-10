"""IPS review triggers (course Project 12) and price-target flags for the stocks the fund holds.

Which stocks: report.holdings(): today's FactSet holdings files when loaded (Library > Trading history), else those
the fund added (the latest original pitch was voted Added and no later revisit dropped it). Older pitches with no vote record were marked Added when the stock is in the portfolio today, so this
is the current holdings list. Competition pitches and stocks marked no longer public are left out.

IPS review trigger: the stock trails its fund benchmark (International: ACWX, Small Cap: IWM, set in Settings) by
at least 15 percentage points ("Review") or 25 points ("Serious review") over any of four windows, all ending on the
latest close: 3 months, year to date, 1 year, and since the pitch (inception to date). Total return from adjusted
closes (dividends count), stock minus benchmark. When the stock was pitched after a window starts, that window is
measured from the pitch date instead (marked "since pitch"), so the fund is only judged on the time it held it.

Price-target flag: the latest price compared with the price target (the latest one: a later revisit's target
replaces the pitch's). "At PT" once the price reaches the target, "Past PT" once it is 10% or more beyond it
(both editable in Settings). A target below the price at pitch is treated as a downside target, so "beyond" means
below it. If Yahoo's price at the pitch date is far from the pitch's own price at pitch (a stock split, or a target
in another currency), the flag is held back as "Check PT".

Prices: Yahoo Finance, free, one download for all tickers.
"""
from __future__ import annotations

import datetime as dt

import pandas as pd

from . import db, report

DEFAULTS = {"ips_review_pts": 15.0, "ips_serious_pts": 25.0, "pt_reached_pct": 0.0, "pt_past_pct": 10.0}
PERIODS = ["3 months", "YTD", "1 year", "Since pitch"]
IPS_WORDS = {2: "Serious review", 1: "Review", 0: ""}
PT_WORDS = {2: "Past PT", 1: "At PT", 0: ""}


# ---------------------------------------------------------------- thresholds
def thresholds() -> dict[str, float]:
    saved = db.get_settings("ips_") | db.get_settings("pt_")
    out = dict(DEFAULTS)
    for k in out:
        try:
            out[k] = float(saved[k])
        except (KeyError, TypeError, ValueError):
            pass
    return out


def save_thresholds(values: dict[str, float]) -> None:
    db.set_settings({k: float(v) for k, v in values.items() if k in DEFAULTS})


def describe(th: dict[str, float]) -> str:
    return (f"IPS review when a stock trails its fund benchmark by {th['ips_review_pts']:g} points or more "
            f"(serious review at {th['ips_serious_pts']:g}) over 3 months, year to date, 1 year or since the pitch. "
            + ("Price-target flag once the price reaches the target" if th["pt_reached_pct"] == 0 else
               f"Price-target flag once the price is {th['pt_reached_pct']:g}% past the target")
            + f" (strong flag at {th['pt_past_pct']:g}% or more past it).")


# ---------------------------------------------------------------- which stocks
def holdings(only: str | None = None) -> list[dict]:
    """One row per held stock: the pitch that got it added, its benchmark, and the latest price target.
    With `only`, just that ticker (empty if it isn't held)."""
    held = report.holdings()
    keep = {h["ticker"] for h in held}
    held_port = {h["ticker"]: h["portfolio"] for h in held}
    if only:
        keep &= {only.upper()}
    gone = db.not_public()
    bench = db.portfolios()
    comps = db.competitions()
    out = []
    for t in sorted(keep - set(gone)):
        ps = db.pitches_for(t)
        orig = next((p for p in ps if p["kind"] == "pitch"), None)
        if not orig or orig["portfolio"] in comps:
            continue
        s = db.stock(t) or {}
        pt, pt_cur, pt_from = orig["price_target"], orig["price_target_currency"], f"pitch {orig['pitch_date'] or ''}".strip()
        start = orig["pitch_date"] or orig["created_at"] or ""
        for r in ps:  # newest first: the latest revisit with a target replaces the pitch's
            if (r["kind"] == "revisit" and r["price_target"] and r["added"] != "No"
                    and (r["pitch_date"] or r["created_at"] or "") >= start):
                pt, pt_cur, pt_from = r["price_target"], r["price_target_currency"], f"revisit {r['pitch_date'] or ''}".strip()
                break
        port = held_port.get(t) or orig["portfolio"] or ""
        out.append({"ticker": t, "name": s.get("name") or "", "currency": s.get("currency"),
                    "portfolio": port, "benchmark": bench.get(port, ""),
                    "pitch_id": orig["id"], "pitch_date": orig["pitch_date"], "price_at_pitch": orig["price_at_pitch"],
                    "recommendation": orig["recommendation"], "pt": pt, "pt_currency": pt_cur, "pt_from": pt_from})
    return out


def tickers_and_start(hs: list[dict], today: dt.date | None = None) -> tuple[tuple, str]:
    """Every ticker and benchmark to download, and the first date needed (1 year back, or the oldest pitch)."""
    today = today or dt.date.today()
    tks = {h["ticker"] for h in hs} | {h["benchmark"] for h in hs if h["benchmark"]}
    start = (today - dt.timedelta(days=380)).isoformat()
    dates = [h["pitch_date"] for h in hs if h["pitch_date"]]
    return tuple(sorted(tks)), min([start] + dates)


# ---------------------------------------------------------------- the checks
def _on_or_before(col: pd.Series, day: pd.Timestamp):
    s = col[col.index <= day]
    return (s.index[-1], float(s.iloc[-1])) if not s.empty else (None, None)


def _on_or_after(col: pd.Series, day: pd.Timestamp):
    s = col[col.index >= day]
    return (s.index[0], float(s.iloc[0])) if not s.empty else (None, None)


def _level(excess: float | None, th: dict) -> int:
    if excess is None:
        return 0
    pts = -excess * 100
    return 2 if pts >= th["ips_serious_pts"] else 1 if pts >= th["ips_review_pts"] else 0


def evaluate(h: dict, close: pd.DataFrame | None, th: dict | None = None) -> dict:
    """All four windows vs. the benchmark, and the price vs. the target, for one held stock."""
    th = th or thresholds()
    t, b = h["ticker"], h["benchmark"]
    res = {**h, "periods": {}, "ips": 0, "worst": None, "price": None, "last_date": None,
           "pt_gap": None, "pt_level": 0, "pt_check": "", "notes": []}
    col = close[t].dropna() if close is not None and t in close else pd.Series(dtype=float)
    if col.empty:
        res["notes"].append("no Yahoo prices (renamed or delisted? check the stock page)")
        return res
    end = col.index[-1]
    res["price"], res["last_date"] = float(col.iloc[-1]), end.date().isoformat()
    bcol = close[b].dropna() if b and b in close else pd.Series(dtype=float)
    bcol = bcol[bcol.index <= end]
    if not b:
        res["notes"].append("no benchmark (portfolio blank)")
    pitch = pd.Timestamp(h["pitch_date"]) if h.get("pitch_date") else None
    starts = {"3 months": end - pd.DateOffset(months=3), "YTD": pd.Timestamp(end.year - 1, 12, 31),
              "1 year": end - pd.DateOffset(years=1), "Since pitch": pitch}
    for name, ws in starts.items():
        if ws is None:
            res["periods"][name] = None
            continue
        clipped = name == "Since pitch" or (pitch is not None and pitch > ws)
        how = _on_or_after if clipped else _on_or_before
        d0, p0 = how(col, pitch if clipped else ws)
        if d0 is None or d0 >= end:
            res["periods"][name] = None
            continue
        sret = res["price"] / p0 - 1
        bret = exc = None
        if not bcol.empty:
            bd0, bp0 = how(bcol, pitch if clipped else ws)
            if bd0 is not None and bp0:
                bret = float(bcol.iloc[-1]) / bp0 - 1
                exc = sret - bret
        lvl = _level(exc, th)
        res["periods"][name] = {"from": d0.date().isoformat(), "since_pitch": clipped and name != "Since pitch",
                                "stock": sret, "bench": bret, "excess": exc, "level": lvl}
        if exc is not None and (res["worst"] is None or exc < res["periods"][res["worst"]]["excess"]):
            res["worst"] = name
        res["ips"] = max(res["ips"], lvl)
    if pitch is None:
        res["notes"].append("no pitch date, so no since-pitch figure")

    # price target
    pt = h.get("pt")
    if pt:
        down = bool(h.get("price_at_pitch") and pt < h["price_at_pitch"])
        gap = (res["price"] / pt - 1) if not down else (1 - res["price"] / pt)
        res["pt_gap"], res["pt_down"] = gap, down
        lvl = 2 if gap * 100 >= th["pt_past_pct"] else 1 if gap * 100 >= th["pt_reached_pct"] else 0
        cur = (h.get("currency") or "").upper()
        ptc = (h.get("pt_currency") or "").upper()
        if cur and ptc and cur != ptc:
            res["pt_check"] = f"target is in {ptc}, the stock trades in {cur}"
        elif h.get("price_at_pitch") and pitch is not None:
            _, y0 = _on_or_after(col, pitch)
            if y0 and not 0.6 <= y0 / h["price_at_pitch"] <= 1.6:
                res["pt_check"] = (f"price at pitch {h['price_at_pitch']:,.2f} vs Yahoo {y0:,.2f}: "
                                   "a split or another currency?")
        res["pt_level"] = 0 if res["pt_check"] else lvl
    return res


def run(close: pd.DataFrame | None, hs: list[dict] | None = None, th: dict | None = None) -> list[dict]:
    th = th or thresholds()
    hs = holdings() if hs is None else hs
    out = [evaluate(h, close, th) for h in hs]
    worst = lambda r: r["periods"][r["worst"]]["excess"] if r["worst"] else 0  # noqa: E731
    return sorted(out, key=lambda r: (-r["ips"], -r["pt_level"], worst(r), r["ticker"]))


def counts(res: list[dict]) -> dict[str, int]:
    return {"held": len(res), "serious": sum(r["ips"] == 2 for r in res), "review": sum(r["ips"] == 1 for r in res),
            "past_pt": sum(r["pt_level"] == 2 for r in res), "at_pt": sum(r["pt_level"] == 1 for r in res),
            "check_pt": sum(bool(r["pt_check"]) for r in res), "no_prices": sum(r["price"] is None for r in res)}


def why(r: dict) -> str:
    """One line on what tripped, e.g. 'Trails IWM by 31 pts over 1 year (also YTD)'."""
    if not r["ips"]:
        return ""
    w = r["periods"][r["worst"]]
    top = worst_name(r)
    # a window shorter than the holding is measured from the pitch, so it repeats "since pitch": name it once
    bad = [n for n in PERIODS if r["periods"].get(n) and r["periods"][n]["level"] and not r["periods"][n]["since_pitch"]]
    more = [n for n in bad if n != top]
    return (f"Trails {r['benchmark']} by {-w['excess'] * 100:.0f} pts {_over(top)}"
            + (f" (also {', '.join(_over(m) for m in more)})" if more else ""))


def worst_name(r: dict) -> str:
    """The window with the worst result, calling a window measured from the pitch 'Since pitch'."""
    return "Since pitch" if r["periods"][r["worst"]]["since_pitch"] else r["worst"]


def _over(n: str) -> str:
    return {"Since pitch": "since the pitch", "YTD": "year to date"}.get(n, f"over {n}")


def pt_line(r: dict) -> str:
    if r["pt_gap"] is None:
        return "no price target" if not r.get("pt") else ""
    side = "below" if r.get("pt_down") else "above"
    g = r["pt_gap"] * 100
    if g >= 0:
        return f"{abs(g):.0f}% {side} the {r['pt_from']} target of {r['pt']:,.2f}"
    return f"{abs(g):.0f}% to go to the {r['pt_from']} target of {r['pt']:,.2f}"


def table(res: list[dict]) -> list[dict]:
    """Flat rows for a dataframe / CSV."""
    out = []
    for r in res:
        d = {"Ticker": r["ticker"], "Company": r["name"], "Portfolio": r["portfolio"], "Benchmark": r["benchmark"],
             "Pitch date": r["pitch_date"] or "", "IPS flag": IPS_WORDS[r["ips"]], "Trigger": why(r)}
        for n in PERIODS:
            p = r["periods"].get(n)
            d[f"{n} vs bench"] = p["excess"] if p else None
        d.update({"Price": r["price"], "Price target": r.get("pt"),
                  "Past PT by": r["pt_gap"], "PT flag": "Check PT" if r["pt_check"] else PT_WORDS[r["pt_level"]],
                  "Note": "; ".join(filter(None, [r["pt_check"]] + r["notes"]))})
        out.append(d)
    return out


# ---------------------------------------------------------------- PDF report
def build_pdf(res: list[dict], th: dict, as_of: str) -> bytes:
    from fpdf import FPDF

    from .report import BLUE, GOLD, GREY, _latin
    red, amber, green = (180, 30, 30), (176, 110, 0), (20, 120, 60)
    pdf = FPDF(format="Letter")
    pdf.set_auto_page_break(True, margin=15)
    pdf.set_margins(16, 16, 16)
    pdf.add_page()
    w = pdf.epw

    def para(text, size=10, style="", color=(0, 0, 0), h=5):
        pdf.set_font("Helvetica", style, size)
        pdf.set_text_color(*color)
        pdf.multi_cell(w, h, _latin(text), new_x="LMARGIN", new_y="NEXT")

    def head_row(cols, heads):
        pdf.set_font("Helvetica", "B", 7.5)
        pdf.set_fill_color(*BLUE)
        pdf.set_text_color(255, 255, 255)
        for c, hd in zip(cols, heads):
            pdf.cell(c, 6, _latin(hd), border=0, fill=True, align="C" if hd not in ("Ticker", "Company", "Target from / note") else "L")
        pdf.ln()

    def pct(x, signed=True):
        return "n/a" if x is None else (f"{x * 100:+.1f}" if signed else f"{x * 100:.1f}")

    c = counts(res)
    para("AIM Pitch Library", 9, "B", GOLD)
    para("IPS Review Triggers", 20, "B", BLUE, h=10)
    para(f"As of {as_of}  |  {c['held']} held stocks  |  prices from Yahoo Finance (adjusted closes)", 9, color=GREY)
    pdf.ln(1)
    pdf.set_draw_color(*GOLD)
    pdf.set_line_width(0.8)
    pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + w, pdf.get_y())
    pdf.set_line_width(0.2)
    pdf.ln(3)
    para("Summary", 12, "B", BLUE, h=6)
    para(f"{c['serious']} stock(s) trail their benchmark by {th['ips_serious_pts']:g}+ points (serious review) and "
         f"{c['review']} more by {th['ips_review_pts']:g}+ points (review). {c['past_pt']} stock(s) are "
         f"{th['pt_past_pct']:g}%+ past their price target and {c['at_pt']} more have reached it (consider trimming "
         f"or selling, or raising the target)." + (f" {c['check_pt']} price target(s) need checking." if c["check_pt"] else ""), 10)
    pdf.ln(2)

    # IPS table
    flagged = [r for r in res if r["ips"]]
    para("Review triggers: performance vs. fund benchmark (percentage points)", 12, "B", BLUE, h=6)
    para("Stock total return minus its benchmark's (International: ACWX, Small Cap: IWM) over each window, ending "
         f"{as_of}. * = held for less than the window, so measured from the pitch date.", 8, color=GREY, h=4)
    pdf.ln(1)
    cols = [16, 50, 16, 20, 20, 20, 20, 22]
    heads = ["Ticker", "Company", "Bench", "3 months", "YTD", "1 year", "Since pitch", "Flag"]
    head_row(cols, heads)
    for r in (flagged or []):
        pdf.set_font("Helvetica", "B", 8)
        pdf.set_text_color(0, 0, 0)
        pdf.cell(cols[0], 5.5, _latin(r["ticker"]))
        pdf.set_font("Helvetica", "", 8)
        pdf.cell(cols[1], 5.5, _latin((r["name"] or "")[:30]))
        pdf.cell(cols[2], 5.5, _latin(r["benchmark"]), align="C")
        for i, n in enumerate(PERIODS):
            p = r["periods"].get(n)
            lvl = p["level"] if p else 0
            pdf.set_text_color(*(red if lvl == 2 else amber if lvl == 1 else (0, 0, 0)))
            pdf.set_font("Helvetica", "B" if lvl else "", 8)
            pdf.cell(cols[3 + i], 5.5, (pct(p["excess"]) + ("*" if p["since_pitch"] else "")) if p else "n/a", align="C")
        pdf.set_text_color(*(red if r["ips"] == 2 else amber))
        pdf.set_font("Helvetica", "B", 8)
        pdf.cell(cols[7], 5.5, IPS_WORDS[r["ips"]], align="C")
        pdf.ln()
        pdf.set_text_color(*GREY)
        pdf.set_font("Helvetica", "", 7)
        pdf.cell(cols[0], 4, "")
        pdf.cell(w - cols[0], 4, _latin(f"{r['portfolio']} · pitched {r['pitch_date'] or 'n/a'} · " + why(r)))
        pdf.ln(5)
    if not flagged:
        para("No held stock trails its benchmark by the review threshold over any window.", 9, "I", green)
    pdf.ln(3)

    # PT table
    pts = sorted([r for r in res if r["pt_level"] or r["pt_check"]],
                 key=lambda r: (bool(r["pt_check"]), -(r["pt_gap"] or 0)))
    para("Price target reached or passed", 12, "B", BLUE, h=6)
    para("Latest close vs. the latest price target (a revisit's target replaces the pitch's). A stock past its target "
         "has used up the pitch's upside: revisit the thesis, raise the target, or trim/sell.", 8, color=GREY, h=4)
    pdf.ln(1)
    cols2 = [16, 44, 18, 18, 18, 70]
    head_row(cols2, ["Ticker", "Company", "Price", "Target", "Past PT by", "Target from / note"])
    for r in pts:
        pdf.set_text_color(0, 0, 0)
        pdf.set_font("Helvetica", "B", 8)
        pdf.cell(cols2[0], 5.5, _latin(r["ticker"]))
        pdf.set_font("Helvetica", "", 8)
        pdf.cell(cols2[1], 5.5, _latin((r["name"] or "")[:26]))
        pdf.cell(cols2[2], 5.5, f"{r['price']:,.2f}" if r["price"] else "n/a", align="C")
        pdf.cell(cols2[3], 5.5, f"{r['pt']:,.2f}", align="C")
        pdf.set_text_color(*((90, 90, 90) if r["pt_check"] else red if r["pt_level"] == 2 else amber))
        pdf.set_font("Helvetica", "B", 8)
        pdf.cell(cols2[4], 5.5, "check" if r["pt_check"] else f"{r['pt_gap'] * 100:+.0f}%", align="C")
        pdf.set_font("Helvetica", "", 7)
        pdf.set_text_color(*GREY)
        pdf.cell(cols2[5], 5.5, _latin((r["pt_check"] or f"{r['pt_from']}" + (" (downside target)" if r.get("pt_down") else ""))[:58]))
        pdf.ln()
    if not pts:
        para("No held stock has reached its price target.", 9, "I", green)
    pdf.ln(3)

    # everything else
    rest = [r for r in res if not r["ips"]]
    if rest:
        para("All other held stocks (no IPS trigger)", 12, "B", BLUE, h=6)
        head_row(cols, heads)
        for r in rest:
            pdf.set_text_color(0, 0, 0)
            pdf.set_font("Helvetica", "B", 8)
            pdf.cell(cols[0], 5, _latin(r["ticker"]))
            pdf.set_font("Helvetica", "", 8)
            pdf.cell(cols[1], 5, _latin((r["name"] or "")[:30]))
            pdf.cell(cols[2], 5, _latin(r["benchmark"]), align="C")
            for i, n in enumerate(PERIODS):
                p = r["periods"].get(n)
                pdf.cell(cols[3 + i], 5, (pct(p["excess"]) + ("*" if p["since_pitch"] else "")) if p else "n/a", align="C")
            pdf.set_text_color(*GREY)
            pdf.cell(cols[7], 5, _latin("; ".join(r["notes"])[:18] if r["notes"] else "OK"), align="C")
            pdf.ln()
    pdf.ln(4)
    para("Thresholds (editable in Settings): " + describe(th) + " Stocks counted: the latest original pitch was voted "
         "Added and no later revisit dropped it; older pitches without a vote record were marked Added if the stock "
         "is in the portfolio today. Not investment advice.", 7, "I", (110, 110, 110), h=3.5)
    return bytes(pdf.output())
