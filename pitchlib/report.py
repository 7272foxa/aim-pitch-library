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

from . import aifile, db, market

PROMPT_FILE = Path(__file__).resolve().parent.parent / "prompts" / "report_prompt.txt"
FLAGS = ("supports", "challenges", "neutral")
_SUFFIXES = re.compile(r"[,.]?\s+(inc|incorporated|corp|corporation|co|company|ltd|limited|plc|sa|ag|nv|se|"
                       r"holdings?|group|n\.v|s\.a|a/s|asa|ab|oyj|spa|s\.p\.a|kk|co\.,? ltd)\.?$", re.I)


# ---------------------------------------------------------------- which stocks
def holdings() -> list[dict]:
    """Stocks whose most recent original pitch was added to a portfolio (Added = Yes)."""
    return db.rows(
        """SELECT s.ticker, s.name, p.portfolio FROM stocks s
           JOIN pitches p ON p.ticker = s.ticker AND p.kind = 'pitch'
           WHERE p.id = (SELECT id FROM pitches q WHERE q.ticker = s.ticker AND q.kind = 'pitch'
                         ORDER BY COALESCE(q.pitch_date, q.created_at) DESC LIMIT 1)
             AND p.added = 'Yes'
           ORDER BY s.ticker""")


def kpis_for(ticker: str) -> list[dict]:
    return db.rows(
        """SELECT i.type, i.title AS item, k.name AS kpi, k.good_direction AS good_if, k.data_source AS source
           FROM kpis k JOIN items i ON i.id = k.item_id WHERE k.ticker = ? ORDER BY i.type, i.id, k.id""",
        (ticker.upper(),))


# ---------------------------------------------------------------- news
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


def gather(tickers: list[str], days: int = 7) -> dict:
    """The news pack: per stock, its drivers/risks/KPIs and this week's headlines with ids."""
    today = dt.date.today()
    since = (today - dt.timedelta(days=days)).isoformat()
    stocks = []
    for t in tickers:
        s = db.stock(t) or {"ticker": t}
        name = _short_name(s.get("name")) or t
        items = []
        for x in market.news(t, n=15):
            if not x.get("date") or x["date"] >= since:
                items.append(dict(x, via="Yahoo Finance"))
        q = f'"{name}"' if name != t else t
        items += google_news(q, days=days)
        seen, uniq = set(), []
        for x in items:
            k = re.sub(r"\W+", " ", (x.get("title") or "").lower()).strip()
            if k and k not in seen:
                seen.add(k)
                uniq.append(x)
        uniq.sort(key=lambda x: x.get("date") or "", reverse=True)
        for i, x in enumerate(uniq[:15], start=1):
            x["id"] = f"{t}-{i}"
        stocks.append({"ticker": t, "name": s.get("name") or t, "kpis": kpis_for(t), "news": uniq[:15]})
    return {"week_of": today.isoformat(), "days": days, "stocks": stocks}


def pack_text(pack: dict) -> str:
    """The pack as plain text for the chatbot."""
    lines = [f"week_of: {pack['week_of']} (news from the last {pack['days']} days)", ""]
    for s in pack["stocks"]:
        lines.append(f"=== {s['ticker']} ({s['name']}) ===")
        if s["kpis"]:
            lines.append("KPIs (type | driver or risk | KPI | good if | source):")
            for k in s["kpis"]:
                lines.append(f"- {k['type']} | {k['item']} | {k['kpi']} | {k['good_if']} | {k['source']}")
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


def build_pdf(pack: dict, summary: dict | None) -> bytes:
    from fpdf import FPDF

    pdf = FPDF(format="Letter")
    pdf.set_auto_page_break(True, margin=15)
    pdf.set_margins(18, 16, 18)
    pdf.add_page()
    w = pdf.epw

    def para(text, size=10, style="", color=(0, 0, 0), h=5):
        pdf.set_font("Helvetica", style, size)
        pdf.set_text_color(*color)
        pdf.multi_cell(w, h, _latin(text), new_x="LMARGIN", new_y="NEXT")

    para("AIM Pitch Library: Weekly KPI News Report", 16, "B", h=8)
    para(f"Week of {pack['week_of']} - news from the last {pack['days']} days - {len(pack['stocks'])} stocks", 9,
         color=(90, 90, 90))
    pdf.ln(3)
    if summary and summary.get("overview"):
        para("Overview", 12, "B", h=6)
        para(summary["overview"])
        pdf.ln(2)
    colors = {"supports": (20, 120, 60), "challenges": (180, 30, 30), "neutral": (90, 90, 90)}
    for s in pack["stocks"]:
        t = s["ticker"]
        pdf.ln(2)
        pdf.set_draw_color(200, 200, 200)
        pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + w, pdf.get_y())
        pdf.ln(2)
        para(f"{t}  {s['name']}", 12, "B", h=6)
        ss = (summary or {}).get("stocks", {}).get(t)
        news = {x["id"]: x for x in s["news"]}
        if ss:
            if ss["summary"]:
                para(ss["summary"])
            counts = {f: sum(1 for i in ss["items"] if i["flag"] == f) for f in FLAGS}
            para(f"Supports: {counts['supports']}   Challenges: {counts['challenges']}   Neutral: {counts['neutral']}",
                 9, "B", color=(70, 70, 70))
            for it in ss["items"]:
                x = news[it["id"]]
                para(f"[{it['flag'].upper()}] {it['kpi']}", 9, "B", colors[it["flag"]])
                para(it["why"], 9)
                para(f"{x['title']} ({x.get('publisher') or ''}, {x.get('date') or ''})", 8, "I", (60, 60, 60), h=4)
                if x.get("url"):
                    pdf.set_font("Helvetica", "U", 7)
                    pdf.set_text_color(30, 70, 160)
                    pdf.multi_cell(w, 3.5, _latin(x["url"][:150]), link=x["url"], new_x="LMARGIN", new_y="NEXT")
                pdf.ln(1)
        else:
            if not s["news"]:
                para("No news found this week.", 9, "I", (90, 90, 90))
            for x in s["news"][:8]:
                para(f"- {x['title']} ({x.get('publisher') or ''}, {x.get('date') or ''})", 9, h=4.5)
                if x.get("url"):
                    pdf.set_font("Helvetica", "U", 7)
                    pdf.set_text_color(30, 70, 160)
                    pdf.multi_cell(w, 3.5, _latin(x["url"][:150]), link=x["url"], new_x="LMARGIN", new_y="NEXT")
    pdf.ln(4)
    note = ("Summaries and flags were written by an AI chatbot from the headlines above and checked against this "
            "week's news pack; headlines and links come from Yahoo Finance and Google News. Not investment advice."
            if summary else "Headlines only: no AI summary was uploaded for this week.")
    para(note, 7, "I", (110, 110, 110), h=3.5)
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
