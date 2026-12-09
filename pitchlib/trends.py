"""Numbers for the Trends page: pitches and approvals by year, approval rate, which driver and risk types show
up most and which ones get voted in, revisits kept vs dropped. Everything comes from the library database."""
from __future__ import annotations

import datetime as dt
from collections import Counter, defaultdict

from . import db, themes


def school_year(date: str | None) -> str | None:
    """'2024-25' for any date from Aug 2024 to Jul 2025."""
    try:
        d = dt.date.fromisoformat((date or "")[:10])
    except ValueError:
        return None
    start = d.year if d.month >= 8 else d.year - 1
    return f"{start}-{str(start + 1)[2:]}"


def year_of(date: str | None, mode: str = "semester") -> str:
    """mode 'semester': '2024-25 Fall' (Aug-Dec) or '2024-25 Spring' (Jan-Jul); 'school': '2024-25'."""
    sy = school_year(date)
    if not sy:
        return "Unknown"
    if mode == "semester":
        y = int(date[:4])
        return f"Fall {y}" if int(date[5:7]) >= 8 else f"Spring {y}"
    return sy


def period_key(label: str):
    """Sort periods in time order: Fall 2024 before Spring 2025; Unknown last."""
    if label == "Unknown":
        return (9999, 9)
    if label.startswith(("Fall", "Spring")):
        sem, y = label.split()
        return (int(y), 0 if sem == "Spring" else 1)
    return (int(label[:4]), 0)


def term_options(dates) -> list[str]:
    """Choices for a semester / school year filter: each school year ('School year 2024-25') followed by its
    semesters ('Fall 2024', 'Spring 2025'), newest first, then 'Unknown' if any pitch has no usable date."""
    sems = {year_of(d, "semester") for d in dates}
    unknown = "Unknown" in sems
    sems.discard("Unknown")
    out = []
    for sy in sorted({school_year(f"{s.split()[1]}-{'09' if s.startswith('Fall') else '03'}-01") for s in sems},
                     reverse=True):
        out.append(f"School year {sy}")
        start = int(sy[:4])
        out += [s for s in (f"Spring {start + 1}", f"Fall {start}") if s in sems]
    return out + (["Unknown"] if unknown else [])


def in_terms(date: str | None, picked) -> bool:
    """True if a pitch date falls in any picked semester or school year ('Unknown' = no usable date).
    An empty pick matches everything."""
    if not picked:
        return True
    sem = year_of(date, "semester")
    return sem in picked or (sem != "Unknown" and f"School year {school_year(date)}" in picked)


def vote(added: str | None) -> str:
    """Added, Not added, or Vote unknown (blank or 'Unknown'). Unknown votes are left out of approval rates."""
    return "Added" if added == "Yes" else "Not added" if added == "No" else "Vote unknown"


def pitches(portfolio: str | None = None, kind: str = "pitch", mode: str = "semester") -> list[dict]:
    q = "SELECT p.*, s.sector, s.industry, s.name FROM pitches p JOIN stocks s ON s.ticker = p.ticker WHERE p.kind = ?"
    args: list = [kind]
    if portfolio == db.ALL_COMPETITIONS:
        q += " AND p.portfolio IN (SELECT name FROM portfolios WHERE type = 'competition')"
    elif portfolio == db.ALL_FUNDS:
        q += " AND COALESCE(p.portfolio, '') NOT IN (SELECT name FROM portfolios WHERE type = 'competition')"
    elif portfolio:
        q += " AND p.portfolio = ?"
        args.append(portfolio)
    rows = db.rows(q, args)
    for r in rows:
        r["year"] = year_of(r["pitch_date"], mode) if r["pitch_date"] else "Unknown"
        r["vote"] = vote(r["added"])
    return rows


def rate(added: int, voted: int) -> float | None:
    return added / voted if voted else None


def by_year(rows: list[dict]) -> list[dict]:
    out = defaultdict(lambda: {"Pitches": 0, "Added": 0, "Not added": 0, "Vote unknown": 0})
    for r in rows:
        out[r["year"]]["Pitches"] += 1
        out[r["year"]][r["vote"]] += 1
    res = []
    for y in sorted(out, key=period_key):
        d = out[y]
        res.append({"Period": y, **d, "Approval rate": rate(d["Added"], d["Added"] + d["Not added"])})
    return res


def type_stats(rows: list[dict], kind: str = "driver") -> list[dict]:
    """For each driver (or risk) type: how many pitches had it, how many of those were added, approval rate."""
    ids = {r["id"]: r for r in rows}
    if not ids:
        return []
    per: dict[str, set] = defaultdict(set)
    for it in db.rows("SELECT pitch_id, themes FROM items WHERE type = ? AND themes IS NOT NULL AND themes != ''", (kind,)):
        if it["pitch_id"] in ids:
            for n in themes.split(it["themes"]):
                per[n].add(it["pitch_id"])
    names = themes.NAMES if kind == "driver" else themes.RISK_NAMES
    out = []
    for n in names:
        ps = per.get(n, set())
        if not ps:
            continue
        added = sum(1 for i in ps if ids[i]["vote"] == "Added")
        no = sum(1 for i in ps if ids[i]["vote"] == "Not added")
        out.append({"Type": n, "Pitches": len(ps), "Added": added, "Not added": no, "Vote unknown": len(ps) - added - no,
                    "Approval rate": rate(added, added + no)})
    return sorted(out, key=lambda d: -d["Pitches"])


def untagged(rows: list[dict], kind: str = "driver") -> int:
    ids = {r["id"] for r in rows}
    return sum(1 for it in db.rows("SELECT pitch_id, themes FROM items WHERE type = ?", (kind,))
               if it["pitch_id"] in ids and not (it["themes"] or "").strip())


def sector_stats(rows: list[dict]) -> list[dict]:
    c: dict[str, Counter] = defaultdict(Counter)
    for r in rows:
        c[r["sector"] or "Unknown"][r["vote"]] += 1
    out = []
    for sct, v in c.items():
        out.append({"Sector": sct, "Pitches": sum(v.values()), "Added": v["Added"],
                    "Approval rate": rate(v["Added"], v["Added"] + v["Not added"])})
    return sorted(out, key=lambda d: -d["Pitches"])


def common_kpis(rows: list[dict], n: int = 12) -> list[dict]:
    ids = {r["id"] for r in rows}
    c: Counter = Counter()
    label: dict[str, str] = {}
    for k in db.rows("SELECT k.name, i.pitch_id FROM kpis k JOIN items i ON i.id = k.item_id"):
        if k["pitch_id"] in ids and k["name"]:
            key = " ".join(k["name"].lower().split())
            c[key] += 1
            label.setdefault(key, k["name"])
    return [{"KPI": label[k], "Times used": v} for k, v in c.most_common(n)]


def examples(rows: list[dict], kind: str, type_name: str, n: int = 6) -> list[dict]:
    ids = {r["id"]: r for r in rows}
    out = []
    for it in db.rows("SELECT pitch_id, ticker, title, themes FROM items WHERE type = ? ORDER BY id DESC", (kind,)):
        if it["pitch_id"] in ids and type_name in themes.split(it["themes"]):
            out.append({"ticker": it["ticker"], "title": it["title"], "vote": ids[it["pitch_id"]]["vote"],
                        "year": ids[it["pitch_id"]]["year"]})
            if len(out) >= n:
                break
    return out


def revisits(portfolio: str | None = None, mode: str = "semester") -> list[dict]:
    rows = pitches(portfolio, "revisit", mode)
    out = defaultdict(Counter)
    for r in rows:
        out[r["year"]]["Kept" if r["added"] == "Yes" else "Dropped" if r["added"] == "No" else "Unknown"] += 1
    return [{"Period": y, "Revisits": sum(v.values()), "Kept": v["Kept"], "Dropped": v["Dropped"],
             "Unknown": v["Unknown"]} for y, v in sorted(out.items(), key=lambda kv: period_key(kv[0]))]
