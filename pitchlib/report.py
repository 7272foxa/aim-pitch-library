"""Weekly KPI news report: gather news per stock, let a student summarize it in their own chatbot, build a PDF, email it.

No API key: the summary step works like the AI pitch file. The library builds a news pack plus a standard prompt,
the student pastes both into any chatbot, and uploads the JSON reply (format aim-report-v1). Headlines and links
always come from the pack, never from the chatbot, so the report cannot contain invented links.
"""
from __future__ import annotations

import datetime as dt
import email.utils
import json
import os
import re
import smtplib
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from email.message import EmailMessage
from pathlib import Path

from . import aifile, db, digest, market, sec

PROMPT_FILE = Path(__file__).resolve().parent.parent / "prompts" / "report_prompt.txt"
FLAGS = ("supports", "challenges", "neutral")
_SUFFIXES = re.compile(r"[,.]?\s+(inc|incorporated|corp|corporation|co|company|ltd|limited|plc|sa|ag|nv|se|"
                       r"holdings?|group|n\.v|s\.a|a/s|asa|ab|oyj|spa|s\.p\.a|kk|co\.,? ltd)\.?$", re.I)


# ---------------------------------------------------------------- which stocks
def holdings() -> list[dict]:
    """Stocks whose most recent original pitch was added (Added = Yes) and not dropped by a later revisit (Kept = No)."""
    return db.rows(
        """SELECT s.ticker, s.name, p.portfolio FROM stocks s
           JOIN pitches p ON p.ticker = s.ticker AND p.kind = 'pitch'
           WHERE p.id = (SELECT id FROM pitches q WHERE q.ticker = s.ticker AND q.kind = 'pitch'
                         ORDER BY COALESCE(q.pitch_date, q.created_at) DESC LIMIT 1)
             AND p.added = 'Yes'
             AND NOT EXISTS (SELECT 1 FROM pitches r WHERE r.ticker = s.ticker AND r.kind = 'revisit' AND r.added = 'No'
                             AND COALESCE(r.pitch_date, r.created_at) >= COALESCE(p.pitch_date, p.created_at))
           ORDER BY s.ticker""")


def kpis_for(ticker: str) -> list[dict]:
    """The stock's KPIs with the driver/risk each one tracks (latest version of each KPI name)."""
    rows = db.rows(
        """SELECT i.type, i.title AS item, k.name AS kpi, k.good_direction AS good_if, k.data_source AS source,
                  k.yahoo_metric, k.description
           FROM kpis k JOIN items i ON i.id = k.item_id JOIN pitches p ON p.id = i.pitch_id
           WHERE k.ticker = ? ORDER BY COALESCE(p.pitch_date, p.created_at) DESC, i.type, i.id, k.id""",
        (ticker.upper(),))
    seen, out = set(), []
    for r in rows:
        key = (r["kpi"] or "").strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(r)
    return out


# words that say nothing about which KPI a headline is about
_STOP = set("""a an the and or of for to in on at by with from per vs versus its it is are be as this that than into over
under up down new total net non annual quarterly quarter year yoy qoq ttm growth rate ratio level levels number
percent share shares company company's business segment metric metrics data trend trends change changes key
average avg based adjusted gaap using use current""".split())


def _terms(*texts: str) -> list[str]:
    words = []
    for t in texts:
        for w in re.findall(r"[A-Za-z][A-Za-z&\-]+", t or ""):
            lw = w.lower().strip("-")
            if len(lw) >= 3 and lw not in _STOP and lw not in words:
                words.append(lw)
    return words


def _stem(w: str) -> str:
    for suf in ("ings", "ing", "ions", "ion", "ers", "es", "ed", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 4:
            return w[: -len(suf)]
    return w


def _hits(title: str, terms: list[str]) -> int:
    """How many of the terms the title mentions (crude stemming: 'openings' matches 'opens')."""
    t = (title or "").lower()
    return sum(1 for w in terms if re.search(rf"\b{re.escape(_stem(w.split('-')[0]))}", t))


def _matches(title: str, terms: list[str]) -> bool:
    """A headline is about a KPI if it names its key words: the only one, or at least two of them."""
    return bool(terms) and _hits(title, terms) >= min(2, len(terms))


def _short_name(name: str | None) -> str:
    n = (name or "").strip()
    for _ in range(2):
        n = _SUFFIXES.sub("", n).strip()
    return n


def google_news(query: str, days: int = 7, n: int = 10) -> list[dict]:
    """Google News RSS search (free, no key)."""
    url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote(f"{query} when:{days}d")
           + "&hl=en-US&gl=US&ceid=US:en")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (AIM Pitch Library)"})
        with urllib.request.urlopen(req, timeout=20) as r:
            root = ET.fromstring(r.read())
    except Exception:  # noqa: BLE001
        return []
    out = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        src = it.find("source")
        publisher = (src.text or "").strip() if src is not None else ""
        if publisher and title.endswith(" - " + publisher):
            title = title[: -len(publisher) - 3]
        try:
            d = email.utils.parsedate_to_datetime(it.findtext("pubDate") or "").date().isoformat()
        except (TypeError, ValueError):
            d = ""
        out.append({"title": title, "publisher": publisher, "date": d, "url": (it.findtext("link") or "").strip(),
                    "via": "Google News"})
        if len(out) >= n:
            break
    return out


def gather(tickers: list[str], days: int = 7, per_kpi_search: bool = True, max_kpi_searches: int = 8,
           progress=None, use_sec: bool = True) -> dict:
    """The KPI news pack. For each stock: its drivers/risks and KPIs, the KPI's current value when Yahoo measures
    it, and recent headlines. Headlines come from Yahoo Finance and Google News (company search, plus one search
    per KPI combining the company name with the KPI's key words). Each headline is matched to the KPIs whose
    key words it mentions; the rest are listed as other company news."""
    today = dt.date.today()
    since = (today - dt.timedelta(days=days)).isoformat()
    port = _portfolios(tickers)
    moves = price_moves(tickers, port, since)
    stocks = []
    for n_done, t in enumerate(tickers):
        if progress:
            progress(n_done, len(tickers), t)
        s = db.stock(t) or {"ticker": t}
        try:
            tk = market._yf().Ticker(t)
        except Exception:  # noqa: BLE001
            tk = None
        name = _short_name(s.get("name")) or t
        q_company = f'"{name}"' if name != t else t
        kpis = kpis_for(t)
        news = []
        for x in market.news(t, n=15):
            if not x.get("date") or x["date"] >= since:
                news.append(dict(x, via="Yahoo Finance", found_for=None))
        news += [dict(x, found_for=None) for x in google_news(q_company, days=days, n=12)]
        for j, k in enumerate(kpis):
            k["terms"] = _terms(k["kpi"])[:4] or _terms(k["item"])[:3]
            k["item_terms"] = _terms(k["item"])[:5]
            k["value"] = None
            if k.get("yahoo_metric") and k["yahoo_metric"] != "none":
                try:
                    v, _err = market.measure(t, k["yahoo_metric"], tk=tk)
                except Exception:  # noqa: BLE001
                    v = None
                k["value"] = v
            if per_kpi_search and j < max_kpi_searches and k["terms"]:
                for x in google_news(f'{q_company} {" ".join(k["terms"][:3])}', days=days, n=5):
                    news.append(dict(x, found_for=j))
        # de-duplicate (keep the KPI search's tag if any copy had one)
        by_title: dict[str, dict] = {}
        for x in news:
            key = re.sub(r"\W+", " ", (x.get("title") or "").lower()).strip()
            if not key:
                continue
            if key in by_title:
                if by_title[key].get("found_for") is None and x.get("found_for") is not None:
                    by_title[key]["found_for"] = x["found_for"]
            else:
                by_title[key] = x
        uniq = sorted(by_title.values(), key=lambda x: x.get("date") or "", reverse=True)[:30]
        for i, x in enumerate(uniq, start=1):
            x["id"] = f"{t}-{i}"
        # match headlines to KPIs: the KPI search that found it, plus any KPI whose key words it mentions
        for k in kpis:
            k["news"] = []
        for x in uniq:
            matched = set()
            if x.get("found_for") is not None:
                matched.add(x["found_for"])
            for j, k in enumerate(kpis):
                if _matches(x["title"], k["terms"]) or _hits(x["title"], k["item_terms"]) >= 2:
                    matched.add(j)
            x["kpis"] = sorted(matched)
            for j in matched:
                kpis[j]["news"].append(x["id"])
            x.pop("found_for", None)
        # what the company's latest SEC filings say about each KPI (whatever the date)
        filings = []
        if use_sec and kpis:
            try:
                for f in sec.latest_filings(t):
                    sents = sec.sentences(sec.text_of(f["url"]))
                    if sents:
                        filings.append(dict(f, sents=sents))
            except Exception:  # noqa: BLE001 - a filing problem never stops the report
                filings = []
        for k in kpis:
            k["filings"] = []
            for f in filings:
                for q in sec.mentions(f["sents"], k["terms"], _hits):
                    k["filings"].append({"label": f["label"], "date": f["date"], "url": f["url"], "text": q})
        stocks.append({"ticker": t, "name": s.get("name") or t, "kpis": kpis, "news": uniq,
                       "portfolio": (port.get(t) or (None, None))[0], "move": moves.get(t),
                       "filings": [{k_: v for k_, v in f.items() if k_ != "sents"} for f in filings]})
    if progress:
        progress(len(tickers), len(tickers), "")
    return {"week_of": today.isoformat(), "days": days, "stocks": stocks, "kind": "kpi"}


def _portfolios(tickers: list[str]) -> dict[str, tuple[str | None, str | None]]:
    """ticker -> (portfolio, benchmark) from the stock's latest pitch."""
    try:
        bench = db.portfolios()
    except Exception:  # noqa: BLE001
        bench = {}
    out = {}
    for t in tickers:
        r = db.one("""SELECT portfolio FROM pitches WHERE ticker = ? AND portfolio IS NOT NULL AND portfolio != ''
                      ORDER BY COALESCE(pitch_date, created_at) DESC LIMIT 1""", (t.upper(),))
        p = (r or {}).get("portfolio")
        out[t] = (p, bench.get(p))
    return out


def price_moves(tickers: list[str], port: dict, since: str) -> dict[str, dict]:
    """ticker -> {ret, bench, bench_ret}: price change over the report window (one Yahoo download for all)."""
    benches = sorted({b for _, b in port.values() if b})
    try:
        import pandas as pd
        raw = market._yf().download(list(dict.fromkeys(tickers + benches)), start=dt.date.fromisoformat(since)
                                    - dt.timedelta(days=6), progress=False, auto_adjust=True)
        close = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]].rename(
            columns={"Close": tickers[0]})
        close = close.ffill()
    except Exception:  # noqa: BLE001 - prices are a nice-to-have
        return {}

    def ret(col):
        if col not in close:
            return None
        c = close[col].dropna()
        before = c[c.index < pd.Timestamp(since)]
        if c.empty or before.empty:
            return None
        return float(c.iloc[-1] / before.iloc[-1] - 1)

    b_ret = {b: ret(b) for b in benches}
    out = {}
    for t in tickers:
        r = ret(t)
        if r is not None:
            b = (port.get(t) or (None, None))[1]
            out[t] = {"ret": r, "bench": b, "bench_ret": b_ret.get(b)}
    return out


def pack_text(pack: dict) -> str:
    """The pack as plain text for the chatbot."""
    lines = [f"week_of: {pack['week_of']} (news from the last {pack['days']} days)", ""]
    for s in pack["stocks"]:
        lines.append(f"=== {s['ticker']} ({s['name']}) ===")
        if s["kpis"]:
            lines.append("KPIs (type | driver or risk | KPI | good if | source | current value | headline ids matched):")
            for k in s["kpis"]:
                lines.append(f"- {k['type']} | {k['item']} | {k['kpi']} | {k['good_if']} | {k['source']} | "
                             f"{k.get('value') or 'n/a'} | {', '.join(k.get('news') or []) or 'none'}")
                for q in k.get("filings") or []:
                    lines.append(f"    from {q['label']}: \"{q['text']}\"")
        else:
            lines.append("KPIs: none recorded yet (judge against the stock's general thesis)")
        lines.append("Headlines (id | date | publisher | title | link):")
        if not s["news"]:
            lines.append("- none found this week")
        for x in s["news"]:
            lines.append(f"- {x['id']} | {x.get('date') or ''} | {x.get('publisher') or ''} | {x['title']} | {x.get('url') or ''}")
        lines.append("")
    return "\n".join(lines)


def prompt_with_pack(pack: dict) -> str:
    return PROMPT_FILE.read_text(encoding="utf-8").rstrip() + "\n\n" + pack_text(pack)


# ---------------------------------------------------------------- the chatbot's reply
def read_summary(text: str, pack: dict) -> tuple[dict | None, list[str], list[str]]:
    """Check the chatbot's JSON against the pack. Returns (summary, errors, warnings)."""
    raw, errors, warns = aifile.parse(text)
    if errors:
        return None, errors, warns
    if not isinstance(raw, dict) or raw.get("format") != "aim-report-v1":
        return None, ['This is not a weekly report file: "format" must be "aim-report-v1". '
                      "Use the weekly report prompt, not the pitch prompt."], warns
    by_ticker = {s["ticker"]: s for s in pack["stocks"]}
    ids = {x["id"] for s in pack["stocks"] for x in s["news"]}
    out = {"overview": str(raw.get("overview") or "").strip(), "stocks": {}}
    if not out["overview"]:
        warns.append("No overview was given.")
    for st in raw.get("stocks") or []:
        if not isinstance(st, dict):
            continue
        t = str(st.get("ticker") or "").strip().upper()
        if t not in by_ticker:
            warns.append(f"{t or 'A stock'} is not in this week's pack; skipped.")
            continue
        items = []
        for it in st.get("items") or []:
            if not isinstance(it, dict):
                continue
            i = str(it.get("id") or "").strip()
            if i not in ids:
                warns.append(f"{t}: headline id '{i}' is not in the pack (invented or mistyped); skipped.")
                continue
            flag = str(it.get("flag") or "").strip().lower()
            if flag not in FLAGS:
                warns.append(f"{t}: flag '{flag}' for {i} is not supports/challenges/neutral; set to neutral.")
                flag = "neutral"
            items.append({"id": i, "kpi": str(it.get("kpi") or "").strip(), "flag": flag,
                          "why": str(it.get("why") or "").strip()})
        out["stocks"][t] = {"summary": str(st.get("summary") or "").strip(), "items": items}
    missing = [t for t in by_ticker if t not in out["stocks"]]
    if missing:
        warns.append("No summary for: " + ", ".join(missing) + ". Their headlines are listed without one.")
    if not out["stocks"] and not out["overview"]:
        return None, ["The file has no overview and no stock summaries."], warns
    return out, [], warns


# ---------------------------------------------------------------- PDF
def _latin(s) -> str:
    s = str(s or "")
    for a, b in {"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-",
                 "…": "...", " ": " ", "•": "-"}.items():
        s = s.replace(a, b)
    return s.encode("latin-1", "replace").decode("latin-1")


BLUE, GOLD, GREY = (0, 51, 102), (201, 151, 0), (90, 90, 90)
FLAG_COLORS = {"supports": (20, 120, 60), "challenges": (180, 30, 30), "neutral": (90, 90, 90)}


def build_pdf(pack: dict, summary: dict | None) -> bytes:
    """The short report PMs read: front page (events worth a look, scoreboard) and a compact note per stock."""
    return digest.build_pdf(pack, summary)


def email_body(pack: dict, summary: dict | None) -> str:
    return digest.email_text(digest.build(pack, summary))


def build_full_pdf(pack: dict, summary: dict | None) -> bytes:
    """The full report, laid out stock by stock: each driver or risk, the KPIs that track it (current value where
    Yahoo measures it), and the headlines matched to each KPI with links. Unmatched headlines come last."""
    from fpdf import FPDF

    pdf = FPDF(format="Letter")
    pdf.set_auto_page_break(True, margin=15)
    pdf.set_margins(18, 16, 18)
    pdf.add_page()
    w = pdf.epw

    def para(text, size=10, style="", color=(0, 0, 0), h=5, indent=0):
        pdf.set_font("Helvetica", style, size)
        pdf.set_text_color(*color)
        pdf.set_x(pdf.l_margin + indent)
        pdf.multi_cell(w - indent, h, _latin(text), new_x="LMARGIN", new_y="NEXT")

    def link(url, indent=0):
        if url:
            pdf.set_font("Helvetica", "U", 7)
            pdf.set_text_color(30, 70, 160)
            pdf.set_x(pdf.l_margin + indent)
            pdf.multi_cell(w - indent, 3.5, _latin(url[:140]), link=url, new_x="LMARGIN", new_y="NEXT")

    def rule(color=(200, 200, 200), width=0.2):
        pdf.set_draw_color(*color)
        pdf.set_line_width(width)
        pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + w, pdf.get_y())
        pdf.set_line_width(0.2)

    def headline(x, flag_item=None, indent=0):
        if flag_item:
            para(f"[{flag_item['flag'].upper()}] {flag_item['why']}", 8.5, "B", FLAG_COLORS[flag_item["flag"]],
                 h=4.2, indent=indent)
        para(f"- {x['title']}  ({x.get('publisher') or x.get('via') or ''}, {x.get('date') or ''})", 8.5, "",
             (40, 40, 40), h=4.2, indent=indent)
        link(x.get("url"), indent + 2)

    # cover
    para("AIM Pitch Library", 9, "B", GOLD, h=5)
    para("KPI Tracking Report", 20, "B", BLUE, h=10)
    n_kpi = sum(len(s["kpis"]) for s in pack["stocks"])
    para(f"Week of {pack['week_of']}  |  news from the last {pack['days']} days  |  "
         f"{len(pack['stocks'])} stocks in the portfolio  |  {n_kpi} KPIs tracked", 9, color=GREY)
    pdf.ln(1)
    rule(GOLD, 0.8)
    pdf.ln(3)
    if summary and summary.get("overview"):
        para("Overview", 12, "B", BLUE, h=6)
        para(summary["overview"], 10)
        pdf.ln(3)

    # contents table
    para("At a glance", 12, "B", BLUE, h=6)
    cols = [24, 70, 18, 30, 37]
    heads = ["Ticker", "Company", "KPIs", "KPIs updated", "Headlines"]
    if summary:
        cols = [20, 62, 14, 26, 22, 20]
        heads = ["Ticker", "Company", "KPIs", "KPIs updated", "Supports", "Challenges"]
    pdf.set_font("Helvetica", "B", 8)
    pdf.set_fill_color(*BLUE)
    pdf.set_text_color(255, 255, 255)
    for c, hd in zip(cols, heads):
        pdf.cell(c, 6, hd, border=0, fill=True)
    pdf.ln()
    pdf.set_font("Helvetica", "", 8)
    for i, s in enumerate(pack["stocks"]):
        ss = (summary or {}).get("stocks", {}).get(s["ticker"]) or {"items": []}
        vals = [s["ticker"], _latin(s["name"])[:40], str(len(s["kpis"])),
                str(sum(1 for k in s["kpis"] if k.get("news") or k.get("filings"))), str(len(s["news"]))]
        if summary:
            vals = vals[:4] + [str(sum(1 for it in ss["items"] if it["flag"] == "supports")),
                               str(sum(1 for it in ss["items"] if it["flag"] == "challenges"))]
        pdf.set_fill_color(*((241, 244, 248) if i % 2 else (255, 255, 255)))
        pdf.set_text_color(20, 32, 46)
        for c, v in zip(cols, vals):
            pdf.cell(c, 5.5, v, border=0, fill=True)
        pdf.ln()
    pdf.ln(2)

    for s in pack["stocks"]:
        t = s["ticker"]
        pdf.add_page()
        para(f"{t}  {s['name']}", 15, "B", BLUE, h=8)
        rule(GOLD, 0.8)
        pdf.ln(2)
        if s.get("filings"):
            para("SEC filings read: " + "; ".join(f["label"] for f in s["filings"]), 8, "", GREY, h=4)
            pdf.ln(1)
        news = {x["id"]: x for x in s["news"]}
        ss = (summary or {}).get("stocks", {}).get(t)
        flags = {it["id"]: it for it in (ss or {}).get("items", [])}
        if ss and ss.get("summary"):
            para(ss["summary"], 10)
            pdf.ln(2)
        if not s["kpis"]:
            para("No drivers or KPIs are recorded for this stock yet, so all headlines are listed below.",
                 9, "I", GREY)
        # group KPIs by driver / risk, drivers first
        groups: dict[tuple, list] = {}
        for k in s["kpis"]:
            groups.setdefault((k.get("type") or "", k.get("item") or ""), []).append(k)
        used = set()
        for (typ, item), ks in sorted(groups.items(), key=lambda g: (g[0][0] != "driver", g[0][0])):
            label = {"driver": "GROWTH DRIVER", "risk": "RISK"}.get(typ, (typ or "item").upper())
            pdf.ln(1)
            para(label, 7.5, "B", GOLD if typ == "driver" else (180, 30, 30), h=4)
            para(item, 11, "B", (20, 32, 46), h=5.5)
            for k in ks:
                pdf.ln(0.5)
                bits = [f"Good if: {k['good_if']}" if k.get("good_if") else "",
                        f"Now: {k['value']}" if k.get("value") else "",
                        f"Source: {k['source']}" if k.get("source") else ""]
                para(f"KPI: {k['kpi']}", 9.5, "B", BLUE, h=4.8, indent=3)
                if any(bits):
                    para("   ".join(b for b in bits if b), 8, "", GREY, h=4, indent=3)
                for q in k.get("filings") or []:
                    para(f"{q['label']}:", 8, "B", (20, 32, 46), h=4, indent=6)
                    para(f'"{q["text"]}"', 8.5, "I", (40, 40, 40), h=4.2, indent=8)
                    link(q.get("url"), 8)
                ids = [i for i in (k.get("news") or []) if i in news]
                if not ids and not k.get("filings"):
                    para("Not mentioned in the latest filings, and no news on it in this window.", 8, "I",
                         (130, 130, 130), h=4, indent=6)
                elif not ids:
                    para("No news on this KPI in this window.", 8, "I", (130, 130, 130), h=4, indent=6)
                for i in ids[:6]:
                    headline(news[i], flags.get(i), indent=6)
                    used.add(i)
                if len(ids) > 6:
                    para(f"+ {len(ids) - 6} more headlines matched this KPI.", 8, "I", GREY, h=4, indent=6)
        rest = [x for x in s["news"] if x["id"] not in used]
        if rest:
            pdf.ln(2)
            para("OTHER COMPANY NEWS", 7.5, "B", GREY, h=4)
            for x in rest[:10]:
                headline(x, flags.get(x["id"]))
        elif not s["news"]:
            para("No news found in this window.", 9, "I", GREY)
    pdf.ln(4)
    note = ("Filing quotes come from each company's latest SEC filings (EDGAR); "
            "headlines and links come from Yahoo Finance and Google News, matched to each KPI by its key words; "
            "current values come from Yahoo Finance where the KPI is measurable there. ")
    note += ("Summaries and supports/challenges flags were written by an AI chatbot from this news pack and checked "
             "against it. " if summary else "No AI summary was added, so headlines are not judged as good or bad. ")
    para(note + "Not investment advice.", 7, "I", (110, 110, 110), h=3.5)
    return bytes(pdf.output())


# ---------------------------------------------------------------- email
def email_settings() -> dict:
    return {
        "host": os.environ.get("SMTP_HOST", "smtp.gmail.com"),
        "port": int(os.environ.get("SMTP_PORT", "465") or 465),
        "user": os.environ.get("SMTP_USER", "").strip(),
        "password": os.environ.get("SMTP_PASSWORD", "").strip(),
        "to": os.environ.get("REPORT_TO", "").strip(),
    }


def email_ready() -> bool:
    e = email_settings()
    return bool(e["user"] and e["password"])


def send(pdf: bytes, week_of: str, to: list[str], overview: str = "") -> None:
    """overview: the email's text above the attachment note (the short report's front page as text)."""
    e = email_settings()
    msg = EmailMessage()
    msg["Subject"] = f"AIM weekly KPI news report, week of {week_of}"
    msg["From"] = e["user"]
    msg["To"] = ", ".join(to)
    msg.set_content((overview + "\n\n" if overview else "") +
                    "The full report is attached as a PDF.\n\nSent by the AIM Pitch Library.")
    msg.add_attachment(pdf, maintype="application", subtype="pdf", filename=f"AIM_KPI_report_{week_of}.pdf")
    if e["port"] == 465:
        with smtplib.SMTP_SSL(e["host"], e["port"], timeout=30) as s:
            s.login(e["user"], e["password"])
            s.send_message(msg)
    else:
        with smtplib.SMTP(e["host"], e["port"], timeout=30) as s:
            s.starttls()
            s.login(e["user"], e["password"])
            s.send_message(msg)


def parse_recipients(text: str) -> list[str]:
    return [a for a in re.split(r"[,;\s]+", text or "") if re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", a)]


# ---------------------------------------------------------------- saved reports
def save_draft(pack: dict, who: str) -> int:
    return db.execute("INSERT INTO reports(week_of, created_by, pack_json) VALUES (?,?,?)",
                      (pack["week_of"], who, json.dumps(pack)))


def latest() -> dict | None:
    r = db.one("SELECT * FROM reports ORDER BY id DESC LIMIT 1")
    return _load(r)


def all_reports() -> list[dict]:
    return [_load(r) for r in db.rows("SELECT * FROM reports ORDER BY id DESC LIMIT 100")]


def _load(r):
    if r:
        r["pack"] = json.loads(r["pack_json"]) if r.get("pack_json") else None
        r["summary"] = json.loads(r["summary_json"]) if r.get("summary_json") else None
    return r
