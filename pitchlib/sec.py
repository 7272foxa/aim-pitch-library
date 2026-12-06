"""KPI updates from SEC EDGAR (free, no key). For each stock: its latest quarterly/annual report and latest
earnings release, and the sentences in them that mention each KPI.

The SEC asks every automated request to say who is calling with a contact email (its fair-access policy), set
SEC_CONTACT in the app's secrets to change it (default below, chosen by the club in Dec 2026). Max 10 requests a second.
Companies that don't file with the SEC (many non-US listings) simply get no filings."""
from __future__ import annotations

import html
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request

PERIODIC = ("10-Q", "10-K", "20-F", "40-F")
RELEASES = ("8-K", "6-K")
_lock = threading.Lock()
_last = [0.0]
_tickers: dict | None = None
_titles: dict = {}


DEFAULT_CONTACT = "allan.fox@marquette.edu"


def contact() -> str:
    return os.environ.get("SEC_CONTACT", "").strip() or DEFAULT_CONTACT


def enabled() -> bool:
    return "@" in contact()


def _get(url: str, timeout: int = 30) -> bytes | None:
    with _lock:  # stay well under the SEC's 10 requests per second
        wait = 0.15 - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
    req = urllib.request.Request(url, headers={"User-Agent": f"AIM Pitch Library {contact()}",
                                               "Accept-Encoding": "identity"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(12_000_000)
    except (urllib.error.URLError, TimeoutError, OSError):
        return None


def cik(ticker: str) -> int | None:
    global _tickers
    if _tickers is None:
        raw = _get("https://www.sec.gov/files/company_tickers.json")
        if not raw:
            return None
        vals = json.loads(raw).values()
        _tickers = {v["ticker"].upper(): int(v["cik_str"]) for v in vals}
        _titles.update({int(v["cik_str"]): v.get("title") for v in vals})
    t = ticker.upper()
    return _tickers.get(t) or _tickers.get(t.replace(".", "-")) or _tickers.get(t.split(".")[0] if "." in t else "")


def company_name(ticker: str) -> str | None:
    """The company's name as the SEC lists it (used when Yahoo refuses the profile lookup)."""
    c = cik(ticker)
    if not c or not _titles:
        return None
    t = _titles.get(c)
    return t.title() if t and t.isupper() else t


def profile(ticker: str) -> dict:
    """{name, industry (the SEC's SIC description), sector (a rough sector from the SIC code)} or {}."""
    c = cik(ticker)
    if not c:
        return {}
    raw = _get(f"https://data.sec.gov/submissions/CIK{c:010d}.json")
    if not raw:
        return {}
    j = json.loads(raw)
    name = j.get("name") or company_name(ticker)
    if name and name.isupper():
        name = name.title()
    sic = str(j.get("sic") or "")
    return {"name": name, "industry": (j.get("sicDescription") or "").title() or None, "sector": sic_sector(sic)}


def sic_sector(sic: str) -> str | None:
    """Rough Yahoo-style sector from a 4-digit SIC code."""
    if not sic.isdigit():
        return None
    n = int(sic)
    best = None
    for lo, hi, sec in ((100, 999, "Consumer Defensive"), (1000, 1499, "Basic Materials"), (1300, 1399, "Energy"),
                        (1500, 1799, "Industrials"), (2000, 2199, "Consumer Defensive"), (2800, 2829, "Basic Materials"),
                        (2830, 2836, "Healthcare"), (2900, 2999, "Energy"), (3570, 3579, "Technology"),
                        (3600, 3699, "Technology"), (3670, 3679, "Technology"), (3840, 3851, "Healthcare"),
                        (3700, 3799, "Industrials"), (4000, 4799, "Industrials"), (4800, 4899, "Communication Services"),
                        (4900, 4999, "Utilities"), (5000, 5199, "Industrials"), (5200, 5999, "Consumer Cyclical"),
                        (6000, 6499, "Financial Services"), (6500, 6799, "Real Estate"), (7370, 7379, "Technology"),
                        (8000, 8099, "Healthcare"), (7000, 7999, "Consumer Cyclical"), (8700, 8799, "Industrials"),
                        (2200, 3999, "Industrials")):
        if lo <= n <= hi and (best is None or hi - lo < best[0]):
            best = (hi - lo, sec)
    return best[1] if best else None


def _doc_url(c: int, acc: str, doc: str) -> str:
    return f"https://www.sec.gov/Archives/edgar/data/{c}/{acc.replace('-', '')}/{doc}"


def _exhibit(c: int, acc: str) -> str | None:
    """The earnings-release exhibit (EX-99.1) of an 8-K/6-K, if there is one."""
    raw = _get(f"https://www.sec.gov/Archives/edgar/data/{c}/{acc.replace('-', '')}/index.json")
    if not raw:
        return None
    names = [i["name"] for i in json.loads(raw).get("directory", {}).get("item", [])]
    for n in names:
        if re.search(r"ex-?99", n, re.I) and n.lower().endswith((".htm", ".html", ".txt")):
            return _doc_url(c, acc, n)
    return None


def latest_filings(ticker: str) -> list[dict]:
    """[{form, date, period, url, label}] for the latest quarterly/annual report and the latest earnings release."""
    c = cik(ticker)
    if not c:
        return []
    raw = _get(f"https://data.sec.gov/submissions/CIK{c:010d}.json")
    if not raw:
        return []
    rec = json.loads(raw).get("filings", {}).get("recent", {})
    rows = list(zip(rec.get("form", []), rec.get("filingDate", []), rec.get("accessionNumber", []),
                    rec.get("primaryDocument", []), rec.get("reportDate", []), rec.get("items", [""] * 10**4)))
    out = []
    per = next((r for r in rows if r[0] in PERIODIC), None)
    if per:
        out.append({"form": per[0], "date": per[1], "period": per[4], "url": _doc_url(c, per[2], per[3]),
                    "label": f"{per[0]} filed {per[1]}"})
    for r in rows[:60]:
        if r[0] in RELEASES and (r[0] == "6-K" or "2.02" in (r[5] or "")):
            url = _exhibit(c, r[2]) or _doc_url(c, r[2], r[3])
            out.append({"form": r[0], "date": r[1], "period": r[4], "url": url,
                        "label": f"Earnings release ({r[0]}) filed {r[1]}"})
            break
    return out


def text_of(url: str) -> str:
    raw = _get(url)
    if not raw:
        return ""
    return html_text(raw.decode("utf-8", "ignore"))


def html_text(h: str) -> str:
    h = re.sub(r"(?is)<(script|style|ix:header)[^>]*>.*?</\1>", " ", h)
    h = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h\d)>", ". ", h)
    h = re.sub(r"<[^>]+>", " ", h)
    h = html.unescape(h).replace("\xa0", " ")
    h = re.sub(r"\s+", " ", h)
    return re.sub(r"(\.\s*){2,}", ". ", h)


def sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z(“\"])", text)
    return [p.strip() for p in parts if 40 <= len(p.strip()) <= 700]


def mentions(sents: list[str], terms: list[str], hits, n: int = 2) -> list[str]:
    """The sentences that name the KPI (all of its key words, or two of them), preferring ones with numbers."""
    need = min(2, len(terms))
    scored = []
    for i, s in enumerate(sents):
        h = hits(s, terms)
        if terms and h >= need:
            num = bool(re.search(r"\d+(\.\d+)?\s*(%|percent|basis points|bps)|\$\s?\d", s))
            scored.append((h + (2 if num else 0), -i, s))
    scored.sort(reverse=True)
    out = []
    for _, _, s in scored:
        if s not in out:
            out.append(s if len(s) <= 420 else s[:417] + "…")
        if len(out) >= n:
            break
    return out
