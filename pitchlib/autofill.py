"""Suggest values for blank fields from free sources, for an editor to review before anything is saved.

- Company name, sector, industry: Yahoo Finance, else the SEC's records (name and SIC industry).
- Pitch date: a date in a document's file name, else a written date near the top of the write-up.
- Portfolio: the fund the write-up names (International, Small Cap / Micro-Cap), else the stock's other pitches.
- Price target and recommendation: stated plainly in the write-up ("price target of $16.04",
  "recommended that X be added"); only when every mention agrees.
Never guessed: the vote, analysts, the thesis summary, drivers and risks (those need the AI pitch file or a person)."""
from __future__ import annotations

import datetime as dt
import re

from . import aifile, db, ingest, market, sec

MONTHS = "january february march april may june july august september october november december".split()
_DATE = re.compile(r"\b(" + "|".join(m.capitalize() for m in MONTHS) + r")\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+((?:19|20)\d\d)\b")
_PT = [re.compile(r"(?:price|target)\s+(?:target|price)\s+(?:of\s+)?(?:US)?\$\s?(\d{1,5}(?:\.\d{1,2})?)", re.I),
       re.compile(r"Price Target\s*\(\$\)\s*:?\s*\$?\s*(\d{1,5}(?:\.\d{1,2})?)", re.I)]
_BUY = re.compile(r"recommend(?:ed|s)?\s+that\s+[^.]{0,80}?\s+be\s+(added|purchased|bought)|recommendation\s*:\s*(buy|strong buy)", re.I)
_SELL = re.compile(r"recommend(?:ed|s)?\s+that\s+[^.]{0,80}?\s+be\s+(sold|removed|trimmed)|recommendation\s*:\s*(sell|hold)", re.I)


def _docs_text(pitch_id: int, limit: int = 60000) -> str:
    docs = [d for d in db.documents(pitch_id) if d["readable"] and d["doc_role"] != "model"]
    docs.sort(key=lambda d: d["doc_role"] != "write-up")
    return "\n".join((d["text"] or "") for d in docs)[:limit]


def _date_from(pitch_id: int) -> tuple[str | None, str]:
    for d in db.documents(pitch_id):
        g = ingest.guess_date(d["filename"])
        if g:
            return g, f"file name {d['filename']}"
    for d in db.documents(pitch_id):
        head = (d["text"] or "")[:2500]
        m = _DATE.search(head)
        if m:
            try:
                v = dt.date(int(m.group(3)), MONTHS.index(m.group(1).lower()) + 1, int(m.group(2))).isoformat()
                return v, f'"{m.group(0)}" near the top of {d["filename"]}'
            except ValueError:
                continue
    return None, ""


def _portfolio_from(p: dict, text: str) -> tuple[str | None, str]:
    funds = db.funds()
    m = re.search(r"AIM\s+(International|Small[- ]?Cap|Micro[- ]?Cap|Equity)[A-Za-z ]{0,20}?(?:Fund|Portfolio)", text, re.I)
    if m:
        v = aifile.norm_portfolio(m.group(1))
        if v in funds:
            return v, f'the write-up names "{m.group(0)}"'
    small = re.search(r"\bIWM\b|Russell\s+2000|Russell\s+Micro[- ]?cap", text, re.I)
    intl = re.search(r"\bACWX\b|ACWI\s+ex[- ]?U\.?S|MSCI\s+EAFE|\bEFA\b", text, re.I)
    if bool(small) != bool(intl):
        hit = small or intl
        v = "Small Cap" if small else "International"
        if v in funds:
            return v, f'the write-up compares against "{hit.group(0)}"'
    other = {x["portfolio"] for x in db.pitches_for(p["ticker"]) if x["portfolio"] in funds and x["id"] != p["id"]}
    if len(other) == 1:
        v = other.pop()
        return v, "the stock's other pitches and revisits"
    return None, ""


def _pt_from(text: str) -> tuple[float | None, str]:
    vals = {float(x) for rx in _PT for x in rx.findall(text)}
    if len(vals) == 1:
        v = vals.pop()
        return v, f"the write-up states a price target of ${v:g}"
    return None, ""


def _rec_from(text: str) -> tuple[str | None, str]:
    b, s = bool(_BUY.search(text)), bool(_SELL.search(text))
    if b and not s:
        return "Buy", "the write-up recommends adding the stock"
    if s and not b:
        m = _SELL.search(text)
        word = (m.group(1) or m.group(2) or "Sell").lower()
        return ("Hold" if word == "hold" else "Sell"), f'the write-up says "{m.group(0)[:60]}"'
    return None, ""


def proposals(tickers: list[str] | None = None, progress=None) -> list[dict]:
    """[{ticker, pitch_id, field, label, value, source}] for blank fields that can be filled."""
    gaps = db.gaps()
    todo = [t for t in (tickers or list(gaps)) if t in gaps]
    out: list[dict] = []
    for i, t in enumerate(todo):
        if progress:
            progress(i, len(todo), t)
        miss = set(gaps[t])
        s = db.stock(t) or {}
        if miss & {"company name", "sector", "industry"}:
            prof, src = {}, ""
            y, _ = market.lookup(t)
            if y and (y.get("sector") or y.get("industry")):
                prof, src = y, "Yahoo Finance"
            else:
                try:
                    prof, src = sec.profile(t), "SEC records"
                except Exception:  # noqa: BLE001
                    prof = {}
                if not prof and y:
                    prof, src = y, "Yahoo Finance"
            for col, lab in (("name", "company name"), ("sector", "sector"), ("industry", "industry")):
                if lab in miss and prof.get(col):
                    out.append({"ticker": t, "pitch_id": None, "field": col, "label": lab.capitalize(),
                                "value": prof[col], "source": src})
        p = db.one("""SELECT * FROM pitches WHERE ticker=? AND kind='pitch'
                      ORDER BY COALESCE(pitch_date, created_at) DESC LIMIT 1""", (t,))
        if not p:
            continue
        text = _docs_text(p["id"])
        for lab, col, fn in (("pitch date", "pitch_date", lambda: _date_from(p["id"])),
                             ("portfolio", "portfolio", lambda: _portfolio_from(p, text)),
                             ("price target", "price_target", lambda: _pt_from(text)),
                             ("recommendation", "recommendation", lambda: _rec_from(text))):
            if lab in miss:
                v, src = fn()
                if v is not None:
                    out.append({"ticker": t, "pitch_id": p["id"], "field": col, "label": lab.capitalize(),
                                "value": v, "source": src})
    if progress:
        progress(len(todo), len(todo), "")
    return out


def apply(items: list[dict]) -> int:
    """Save the chosen suggestions. Only still-blank fields are written. Returns how many were saved."""
    n = 0
    for it in items:
        if it["pitch_id"]:
            p = db.pitch(int(it["pitch_id"]))
            if not p or (p.get(it["field"]) not in (None, "")):
                continue
            v = float(it["value"]) if it["field"] == "price_target" else str(it["value"]).strip()
            extra = {"price_target_currency": "USD"} if it["field"] == "price_target" and not p.get("price_target_currency") else {}
            db.update_pitch(p["id"], **{it["field"]: v}, **extra)
            db.reindex(p["id"])
        else:
            s = db.stock(it["ticker"])
            if not s or (s.get(it["field"]) or "").strip():
                continue
            db.execute(f"UPDATE stocks SET {it['field']}=? WHERE ticker=?", (str(it["value"]).strip(), it["ticker"]))
            db.reindex_ticker(it["ticker"])
        n += 1
    return n
