"""The short KPI report: what a PM needs to see this week, on a page or two, plus a compact note per stock.

Works on any saved news pack (old ones too), with or without the optional AI flags. Without AI, headlines are
sorted by simple rules: is the headline about the company at all, and is it an event (deal, offering, guidance,
results, rating change, management change, legal, buyback/dividend) or just noise (quote pages, listicles)?
"""
from __future__ import annotations

import datetime as dt
import re

# ---------------------------------------------------------------- reading headlines
# (tag, priority, pattern) - first match wins, so the more specific events come first
EVENTS = [
    ("Insider", 3, r"\b(director|officer|ceo|cfo|chair\w*|president|insider|evp|svp)\b.{0,50}\b(acquires|buys|bought|"
                   r"sells|sold|purchases?d?|disposes?)\b.{0,30}\bshares\b|insider (buying|selling)"),
    ("Deal", 5, r"\b(acquir\w*|acquisition|merger|merge[sd]?|takeover|buyout|divest\w*|spin-?off|"
                r"sells? (its|unit|stake|business)|agrees? to buy|deal to buy|to be acquired)\b"),
    ("Offering", 5, r"\b(public offering|share offering|stock offering|secondary offering|private placement|"
                    r"convertible (senior )?notes|prices? .{0,30}(offering|shares)|equity raise)\b"),
    ("Guidance", 5, r"\b(guidance|outlook|forecasts?)\b"),
    ("Management", 4, r"\b(ceo|cfo|chief executive|chief financial|appoints?|appointed|names? .{0,40}"
                      r"(ceo|cfo|president|chair\w*)|steps down|resigns?|retires?|succession)\b"),
    ("Results", 4, r"\b(results|earnings|quarterly|q[1-4]|fy ?\d{2,4}|beats?|misses|sales (rise|fall|jump|drop)\w*|"
                   r"revenue (rise|fall|jump|drop|grow)\w*)\b"),
    ("Rating", 3, r"\b(upgrade[sd]?|downgrade[sd]?|price target|initiat\w*|coverage|reiterat\w*|maintains|"
                  r"overweight|underweight|outperform|underperform|buy rating|sell rating)\b"),
    ("Legal", 3, r"\b(lawsuit|class action|investigation|probe|subpoena|charges|settle\w*|fined?|recall\w*|"
                 r"antitrust|indict\w*)\b"),
    ("Buyback/dividend", 2, r"\b(buyback|repurchase\w*|dividend\w*)\b"),
]
_POS = re.compile(r"\b(upgrade[sd]?|raises?|raised|beats?|record|tops|boost\w*|hikes?|strong|surge[sd]?|jumps?|"
                  r"soar\w*|outperform|overweight|upgraded|initiated at buy|buy rating|accelerat\w*)\b")
_NEG = re.compile(r"\b(downgrade[sd]?|cuts?|lowers?|lowered|miss(es|ed)?|weak\w*|plunge[sd]?|falls?|drops?|"
                  r"slump\w*|warns?|underperform|underweight|sell rating|probe|lawsuit|class action|"
                  r"investigation|offering|dilut\w*|resigns?|steps down|recall\w*|charges)\b")
# headlines that are never worth a PM's time
_JUNK = re.compile(r"(stock price,? (news|quote)|quote,? news|price targets? & recommendations|analyst insights|"
                   r"stock quote|historical prices|stocks? to (buy|watch)|^top \d+|\bbest .{0,30}stocks\b|"
                   r"should you (buy|sell)|here's why investors|is it time to|earnings to watch|stocks? with|"
                   r"\d+ stocks\b|which is the better|stock forecasts?\b|analyst predictions|industry outlook|"
                   r"earnings estimates|lagging .{0,30} this year|stock (performance|analysis)\b|"
                   r"(buy|sell|hold) or (buy|sell|hold)\b)", re.I)
# law-firm "investor alert" ads: real signal that something happened, but one line is enough
_LAWFIRM = re.compile(r"(shareholder alert|investor alert|investors? (who|with) (lost|losses)|class action (filed|"
                      r"lawsuit) .{0,40}(deadline|reminder)|rosen law|pomerantz|levi & korsinsky|bragar|faruqi|"
                      r"kessler topaz|glancy|bronstein|schall law|robbins geller|investors are encouraged)", re.I)
_COMMON = set("""first general american united national international global new clear blue royal great best
central southern northern western eastern pacific atlantic first united state public energy power systems""".split())
_SUFFIX = re.compile(r"[,.]?\s+(inc|incorporated|corp|corporation|co|company|ltd|limited|plc|sa|ag|nv|se|"
                     r"holdings?|group|n\.v|s\.a|a/s|asa|ab|oyj|spa|s\.p\.a|kk|p\.l\.c|co\.,? ltd)\.?$", re.I)


def short_name(name: str | None) -> str:
    n = (name or "").strip()
    for _ in range(3):
        n = _SUFFIX.sub("", n).strip()
    return n


def _name_patterns(ticker: str, name: str) -> list[re.Pattern]:
    """Ways a headline can name the company: ticker, short name, or a distinctive first word."""
    pats = [re.compile(rf"(?<![A-Za-z]){re.escape(ticker)}(?![A-Za-z])")]
    sn = short_name(name)
    if sn and sn.upper() != ticker:
        pats.append(re.compile(rf"\b{re.escape(sn)}", re.I))
        first = sn.split()[0].strip(",.")
        if first.isupper() and len(first) >= 2 and len(sn.split()) > 1:      # AIA Group -> AIA, BAE Systems -> BAE
            pats.append(re.compile(rf"(?<![A-Za-z]){re.escape(first)}(?![A-Za-z])"))
        elif len(first) >= 4 and first.lower() not in _COMMON and len(sn.split()) > 1:
            pats.append(re.compile(rf"\b{re.escape(first)}\b", re.I))
    return pats


def read_headline(x: dict, pats: list[re.Pattern]) -> dict:
    """{about: names the company, junk, tag, prio, tone (+1/0/-1)} for one headline."""
    t = x.get("title") or ""
    low = t.lower()
    about = any(p.search(t) for p in pats)
    out = {"about": about, "junk": bool(_JUNK.search(t)), "tag": None, "prio": 0, "tone": 0}
    if _LAWFIRM.search(t):
        out.update(tag="Legal", prio=1, tone=-1, lawfirm=True)
        return out
    for tag, prio, pat in EVENTS:
        if re.search(pat, low):
            out.update(tag=tag, prio=prio)
            break
    pos, neg = len(_POS.findall(low)), len(_NEG.findall(low))
    out["tone"] = (pos > neg) - (neg > pos)
    return out


# ---------------------------------------------------------------- reading filing quotes
_UP = re.compile(r"\b(increased|increase of|grew|rose|up \d|higher|expanded|improved|growth of)\b", re.I)
_DOWN = re.compile(r"\b(decreased|decrease of|declined|decline of|fell|down \d|lower|contracted|"
                   r"deteriorated|dropped)\b", re.I)
_NUM = re.compile(r"\d+(\.\d+)?\s*(%|percent|basis points|bps)|\$\s?\d")


def quote_direction(text: str) -> str | None:
    up, down = _UP.search(text or ""), _DOWN.search(text or "")
    if up and not down:
        return "up"
    if down and not up:
        return "down"
    if up and down:      # the first one usually describes the KPI itself
        return "up" if up.start() < down.start() else "down"
    return None


def _clean_quote(text: str) -> bool:
    """False for table soup: runs of '?', or a sentence that is mostly numbers."""
    t = text or ""
    letters = sum(c.isalpha() for c in t)
    return t.count("?") <= 1 and letters >= 0.55 * max(1, len(t.replace(" ", "")))


def best_quote(quotes: list[dict]) -> dict | None:
    """The filing sentence worth showing: says which way the KPI moved, or at least gives a number."""
    ok = [q for q in quotes if _clean_quote(q.get("text")) and _NUM.search(q.get("text") or "")]
    return next((q for q in ok if quote_direction(q["text"])), None) or (ok[0] if ok else None)


def signal(good_if: str | None, direction: str | None) -> str | None:
    """'good' / 'bad' when the filing's wording moves the KPI the way the thesis wants (or not)."""
    if not direction or good_if not in ("up", "down"):
        return None
    return "good" if direction == good_if else "bad"


# ---------------------------------------------------------------- the digest
def _date(s: str | None) -> str:
    try:
        return dt.date.fromisoformat(s[:10]).strftime("%b %-d")
    except (TypeError, ValueError):
        return s or ""


def build(pack: dict, summary: dict | None = None) -> dict:
    """Everything the short report shows, worked out once (used by the PDF, the email and the app)."""
    week = pack.get("week_of") or dt.date.today().isoformat()
    since = (dt.date.fromisoformat(week) - dt.timedelta(days=int(pack.get("days") or 7))).isoformat()
    ai = (summary or {}).get("stocks", {})
    stocks = []
    for s in pack["stocks"]:
        t = s["ticker"]
        pats = _name_patterns(t, s.get("name") or t)
        flags = {it["id"]: it for it in (ai.get(t) or {}).get("items", [])}
        news = []
        for x in s.get("news") or []:
            r = read_headline(x, pats)
            f = flags.get(x["id"])
            if f:   # the chatbot read it: trust its call on relevance and tone
                r["about"], r["junk"] = True, False
                r["tone"] = {"supports": 1, "challenges": -1}.get(f["flag"], 0)
                r["why"] = f.get("why")
                r["prio"] = max(r["prio"], 3 if f["flag"] != "neutral" else 1)
            news.append(dict(x, **r))
        relevant = [x for x in news if x["about"] and not x["junk"]]
        # events: one headline per kind of event (several outlets usually cover the same one)
        events, seen = [], set()
        for x in sorted(relevant, key=lambda x: (-x["prio"], -(x["tone"] < 0), x.get("date") or ""), reverse=False):
            if x["tag"] and x["tag"] not in seen:
                seen.add(x["tag"])
                events.append(x)
        events.sort(key=lambda x: (-x["prio"], x.get("date") or ""), reverse=False)
        # KPI rows: the best evidence per KPI
        rows, quiet = [], []
        for k in s.get("kpis") or []:
            q = best_quote(k.get("filings") or [])
            kn = [x for x in relevant if x["id"] in (k.get("news") or [])]
            if not (k.get("value") or q):
                quiet.append(k["kpi"])
                continue
            d = quote_direction(q["text"]) if q else None
            rows.append({"type": k.get("type"), "item": k.get("item"), "kpi": k["kpi"], "good_if": k.get("good_if"),
                         "value": k.get("value"), "quote": q, "direction": d,
                         "signal": signal(k.get("good_if"), d), "news": len(kn)})
        rows.sort(key=lambda r: (r["signal"] is None, r["signal"] != "bad", not r["value"], r["direction"] is None))
        filings = s.get("filings") or []
        new_f = [f for f in filings if (f.get("date") or "") >= since]
        stocks.append({
            "ticker": t, "name": s.get("name") or t, "short": short_name(s.get("name")) or t,
            "portfolio": s.get("portfolio"), "move": s.get("move"),
            "filings": filings, "new_filings": new_f,
            "events": events, "relevant": relevant, "n_news": len(news), "n_relevant": len(relevant),
            "rows": rows, "quiet": quiet, "n_kpis": len(s.get("kpis") or []),
            "good": sum(1 for r in rows if r["signal"] == "good"), "bad": sum(1 for r in rows if r["signal"] == "bad"),
            "ai_summary": (ai.get(t) or {}).get("summary"),
        })
    # the front-page list: the strongest events across the portfolio, at most two per stock
    cands = []
    for st in stocks:
        for x in st["events"][:2]:
            if x["prio"] >= 2:
                score = x["prio"] + (1 if x["tone"] < 0 else 0)
                cands.append((score, x.get("date") or "", st["ticker"], x))
    cands.sort(key=lambda c: (c[0], c[1]), reverse=True)
    watch = [{"ticker": c[2], **c[3]} for c in cands[:14]]
    return {
        "week_of": week, "since": since, "days": pack.get("days"),
        "stocks": stocks, "watch": watch,
        "quiet": [st["ticker"] for st in stocks if not st["relevant"]],
        "overview": (summary or {}).get("overview"),
        "n_kpis": sum(st["n_kpis"] for st in stocks),
        "n_new_filings": sum(1 for st in stocks if st["new_filings"]),
        "n_events": sum(1 for st in stocks if st["events"]),
        "n_relevant": sum(st["n_relevant"] for st in stocks), "n_news": sum(st["n_news"] for st in stocks),
    }


def email_text(d: dict) -> str:
    """Plain-text version of the front page, for the email body."""
    lines = [f"AIM KPI report, week of {d['week_of']} ({len(d['stocks'])} stocks, news since {_date(d['since'])})", ""]
    if d.get("overview"):
        lines += [d["overview"], ""]
    if d["watch"]:
        lines.append("Worth a look:")
        for x in d["watch"]:
            lines.append(f"- {x['ticker']} [{x['tag']}] {x['title']} ({x.get('publisher') or ''}, {_date(x.get('date'))})")
        lines.append("")
    moved = [s for s in d["stocks"] if (s.get("move") or {}).get("ret") is not None]
    if moved:
        moved.sort(key=lambda s: s["move"]["ret"])
        lines.append("Biggest moves: " + ", ".join(f"{s['ticker']} {s['move']['ret']:+.1%}"
                                                  for s in (moved[:3] + moved[-3:][::-1])))
        lines.append("")
    if d["quiet"]:
        lines += ["No company news: " + ", ".join(d["quiet"]), ""]
    return "\n".join(lines)


# ---------------------------------------------------------------- PDF
NAVY, GOLD, INK, MUTED, LINE = (0, 51, 102), (201, 151, 0), (25, 32, 45), (105, 112, 125), (222, 226, 232)
ZEBRA = (246, 248, 251)
TONE = {1: (22, 128, 61), -1: (190, 30, 45), 0: (110, 118, 130)}
SIG = {"good": (22, 128, 61), "bad": (190, 30, 45)}


def _latin(s) -> str:
    s = str(s or "")
    for a, b in {"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-", "…": "...",
                 " ": " ", "•": "-", " ": " ", " ": " "}.items():
        s = s.replace(a, b)
    return s.encode("latin-1", "replace").decode("latin-1")


def _md(s: str) -> str:
    """Neutralize fpdf2's markdown markers in plain text."""
    return re.sub(r"([*_-])\1", r"\1 \1", s or "")


def _form(label: str) -> str:
    """'Earnings release (8-K) filed 2026-11-05' -> '8-K results'; '10-Q filed ...' -> '10-Q'."""
    f = (label or "").split(" filed")[0]
    m = re.match(r"Earnings release \((.+)\)", f)
    return f"{m.group(1)} results" if m else f


def _pct(v, signed=True) -> str:
    return "" if v is None else (f"{v:+.1%}" if signed else f"{v:.1%}")


def build_pdf(pack: dict, summary: dict | None = None) -> bytes:
    from fpdf import FPDF
    from fpdf.fonts import FontFace

    d = build(pack, summary)
    foot = _latin(f"AIM KPI report, week of {d['week_of']}")

    class Doc(FPDF):
        def footer(self):
            self.set_y(-10)
            self.set_font("Helvetica", "", 6.5)
            self.set_text_color(*MUTED)
            self.cell(0, 4, f"{foot}   |   page {self.page_no()} of {{nb}}", align="R")

    pdf = Doc(format="Letter")
    pdf.set_auto_page_break(True, margin=14)
    pdf.set_margins(14, 14, 14)
    pdf.set_title(f"AIM KPI report, week of {d['week_of']}")
    W = pdf.epw

    def font(size, style="", color=INK):
        pdf.set_font("Helvetica", style, size)
        pdf.set_text_color(*color)

    def fit(text, width) -> str:
        text = _latin(text)
        if pdf.get_string_width(text) <= width:
            return text
        while text and pdf.get_string_width(text + "...") > width:
            text = text[:-1]
        return text.rstrip() + "..."

    def chip(text, color, h=4.2, size=6.5):
        font(size, "B", (255, 255, 255))
        pdf.set_fill_color(*color)
        w = pdf.get_string_width(text) + 3
        pdf.cell(w, h, text, fill=True, align="C")
        return w

    def section(title, note=""):
        pdf.ln(2)
        font(11, "B", NAVY)
        pdf.cell(pdf.get_string_width(title) + 2, 6, title)
        if note:
            font(7.5, "", MUTED)
            pdf.cell(0, 6, _latin(note))
        pdf.ln(6)
        pdf.set_draw_color(*GOLD)
        pdf.set_line_width(0.5)
        pdf.line(pdf.l_margin, pdf.get_y(), pdf.l_margin + W, pdf.get_y())
        pdf.set_line_width(0.2)
        pdf.ln(1.5)

    def news_line(x, ticker=None, indent=0.0, size=8):
        """One headline on one line: [tag] TICK  title (linked)  publisher, date."""
        pdf.set_x(pdf.l_margin + indent)
        y = pdf.get_y()
        used = 0
        if x.get("tag"):
            used += chip(x["tag"].upper(), TONE[x["tone"]]) + 1.5
            pdf.set_x(pdf.l_margin + indent + used)
        if ticker:
            font(size, "B", NAVY)
            pdf.cell(13, 4.2, ticker)
            used += 13
        meta = f"  {x.get('publisher') or x.get('via') or ''}, {_date(x.get('date'))}"
        font(size - 1, "", MUTED)
        mw = pdf.get_string_width(_latin(meta)) + 1
        font(size, "", INK)
        title = fit(x["title"], W - indent - used - mw)
        pdf.cell(pdf.get_string_width(title), 4.2, title, link=x.get("url") or "")
        font(size - 1, "", MUTED)
        pdf.cell(mw, 4.2, _latin(meta))
        pdf.set_xy(pdf.l_margin, y + 4.8)
        if x.get("why"):
            font(7.5, "I", MUTED)
            pdf.set_x(pdf.l_margin + indent + 4)
            pdf.multi_cell(W - indent - 4, 3.6, _latin(x["why"]), new_x="LMARGIN", new_y="NEXT")
            pdf.ln(0.6)

    # ------------------------------------------------ page 1: header
    pdf.add_page()
    pdf.set_fill_color(*NAVY)
    pdf.rect(0, 0, pdf.w, 30, style="F")
    pdf.set_fill_color(*GOLD)
    pdf.rect(0, 30, pdf.w, 1.2, style="F")
    pdf.set_xy(pdf.l_margin, 8)
    font(8, "B", GOLD)
    pdf.cell(0, 4, "AIM PITCH LIBRARY", new_x="LMARGIN", new_y="NEXT")
    font(19, "B", (255, 255, 255))
    pdf.cell(0, 9, f"KPI report - week of {dt.date.fromisoformat(d['week_of']).strftime('%B %-d, %Y')}",
             new_x="LMARGIN", new_y="NEXT")
    font(8.5, "", (205, 215, 230))
    pdf.cell(0, 5, _latin(f"{len(d['stocks'])} holdings  |  news since {_date(d['since'])}  |  "
                          f"{d['n_kpis']} KPIs tracked  |  "
                          + ("AI-checked headlines" if summary else "headlines sorted by rules (no AI)")))
    pdf.set_y(37)

    # stat tiles
    n_watch_stocks = len({x["ticker"] for x in d["watch"]})
    tiles = [(str(len(d["stocks"])), "holdings tracked"),
             (str(n_watch_stocks), "with an event worth a look"),
             (str(sum(s["bad"] for s in d["stocks"])), "KPI readings moving the wrong way"),
             (str(d["n_new_filings"]), "filed with the SEC since " + _date(d["since"]))]
    tw, gap = (W - 3 * 4) / 4, 4
    y0 = pdf.get_y()
    for i, (big, small) in enumerate(tiles):
        x0 = pdf.l_margin + i * (tw + gap)
        pdf.set_fill_color(*ZEBRA)
        pdf.rect(x0, y0, tw, 15, style="F")
        pdf.set_fill_color(*GOLD)
        pdf.rect(x0, y0, 1, 15, style="F")
        pdf.set_xy(x0 + 4, y0 + 2)
        font(14, "B", NAVY)
        pdf.cell(tw - 5, 6, big)
        pdf.set_xy(x0 + 4, y0 + 8.5)
        font(7, "", MUTED)
        pdf.cell(tw - 5, 4, _latin(small))
    pdf.set_y(y0 + 18)

    if d.get("overview"):
        section("Overview")
        font(9.5, "", INK)
        pdf.multi_cell(W, 4.8, _latin(d["overview"]), new_x="LMARGIN", new_y="NEXT")

    section("Worth a look", "company events in the news, most important first")
    if d["watch"]:
        for x in d["watch"]:
            news_line(x, x["ticker"], size=8.5)
    else:
        font(9, "I", MUTED)
        pdf.cell(0, 5, "No deals, offerings, guidance, results, rating or management changes in the news.",
                 new_x="LMARGIN", new_y="NEXT")
    if d["quiet"]:
        pdf.ln(1)
        font(7.5, "", MUTED)
        pdf.multi_cell(W, 3.8, _latin("No company news this period: " + ", ".join(d["quiet"])),
                       new_x="LMARGIN", new_y="NEXT")
    sig = [s for s in d["stocks"] if s["bad"]]
    if sig:
        pdf.ln(1)
        font(7.5, "", MUTED)
        pdf.multi_cell(W, 3.8, _latin("Latest filing wording moves a KPI the wrong way: "
                                      + ", ".join(f"{s['ticker']} ({s['bad']})" for s in sig)
                                      + ". See the stock notes."), new_x="LMARGIN", new_y="NEXT")

    # ------------------------------------------------ scoreboard
    section("Scoreboard", "one line per holding; details in the stock notes")
    has_move = any((s.get("move") or {}).get("ret") is not None for s in d["stocks"])
    cols = (13, 38, 15, 15, 28, 53, 18) if has_move else (13, 48, 0, 0, 30, 69, 28)
    heads = ("Ticker", "Company", f"{d['days']}d move", "vs bench", "Latest filing", "In the news", "KPI read")
    keep = [i for i, c in enumerate(cols) if c]
    font(7.5, "", INK)
    pdf.set_draw_color(*LINE)
    with pdf.table(col_widths=[cols[i] for i in keep], width=W, line_height=4.2, padding=(0.8, 1.2),
                   borders_layout="HORIZONTAL_LINES", text_align="LEFT",
                   headings_style=FontFace(emphasis="BOLD", color=MUTED, fill_color=(255, 255, 255)),
                   repeat_headings=1) as table:
        table.row([heads[i] for i in keep])
        for n_row, s in enumerate(d["stocks"]):
            bg = ZEBRA if n_row % 2 else (255, 255, 255)
            mv = s.get("move") or {}
            lf = max(s["filings"], key=lambda f: f.get("date") or "", default=None)
            lf_txt = ""
            if lf:
                lf_txt = f"{_form(lf['label'])}, {_date(lf.get('date'))}"
            ev = "  ".join(x["tag"] for x in s["events"][:3]) or ("-" if not s["relevant"] else "news only")
            kpi = f"{len(s['rows'])}/{s['n_kpis']}" + (f"  ({s['bad']} off)" if s["bad"] else "")
            vals = [s["ticker"], _latin(s["short"])[:34], _pct(mv.get("ret")),
                    _pct((mv.get("ret") - mv["bench_ret"]) if mv.get("ret") is not None and mv.get("bench_ret")
                         is not None else None), lf_txt, ev, kpi]
            row = table.row()
            for i in keep:
                style = FontFace(color=INK, fill_color=bg, size_pt=7.5)
                if i == 0:
                    style = FontFace(emphasis="BOLD", color=NAVY, fill_color=bg, size_pt=7.5)
                elif i in (2, 3) and vals[i]:
                    style = FontFace(color=TONE[1] if not vals[i].startswith("-") else TONE[-1], fill_color=bg,
                                     size_pt=7.5)
                elif i == 4 and s["new_filings"]:
                    style = FontFace(emphasis="BOLD", color=INK, fill_color=bg, size_pt=7.5)
                elif (i == 5 and any(x["tone"] < 0 for x in s["events"][:3])) or (i == 6 and s["bad"]):
                    style = FontFace(color=TONE[-1], fill_color=bg, size_pt=7.5)
                elif i == 5 and not s["events"]:
                    style = FontFace(color=MUTED, fill_color=bg, size_pt=7.5)
                row.cell(_latin(vals[i]), style=style)
    font(6.5, "", MUTED)
    pdf.multi_cell(W, 3.2, _latin(
        "KPI read = KPIs with a current value (Yahoo) or a mention in the latest SEC filing, out of all KPIs; "
        "\"off\" = the filing's wording moves the KPI against the pitch's \"good if\". Bold filing = filed this period."
        + ("" if has_move else " Price moves appear once the report is rebuilt in the app.")),
        new_x="LMARGIN", new_y="NEXT")

    # ------------------------------------------------ stock notes
    pdf.add_page()
    section("Stock notes", "KPIs with fresh readings, then the top headlines")

    def note(p, s):
        """One stock's block, drawn on p (the real PDF or a dry run)."""
        nonlocal pdf
        old, pdf = pdf, p
        try:
            y = pdf.get_y()
            pdf.set_fill_color(*ZEBRA)
            pdf.rect(pdf.l_margin, y, W, 6.5, style="F")
            pdf.set_xy(pdf.l_margin + 1.5, y + 0.8)
            font(10.5, "B", NAVY)
            pdf.cell(pdf.get_string_width(s["ticker"]) + 3, 5, s["ticker"])
            font(9, "", INK)
            pdf.cell(80, 5, fit(s["name"], 80))
            mv = s.get("move") or {}
            right = []
            if mv.get("ret") is not None:
                right.append(f"{_pct(mv['ret'])} in {d['days']}d")
                if mv.get("bench_ret") is not None:
                    right.append(f"{mv.get('bench') or 'bench'} {_pct(mv['bench_ret'])}")
            if s.get("portfolio"):
                right.append(s["portfolio"])
            font(7.5, "", MUTED)
            pdf.set_xy(pdf.l_margin, y + 0.8)
            pdf.cell(W - 1.5, 5, _latin("   ".join(right)), align="R")
            pdf.set_xy(pdf.l_margin, y + 7.5)
            if s.get("ai_summary"):
                font(8.5, "", INK)
                pdf.multi_cell(W, 4.2, _latin(s["ai_summary"]), new_x="LMARGIN", new_y="NEXT")
            pdf.ln(0.8)
            if s["rows"]:
                shown = s["rows"][:4]
                pdf.set_draw_color(*LINE)
                with pdf.table(col_widths=(52, 13, 103, 14), width=W, line_height=3.6, padding=(0.7, 1),
                               borders_layout="HORIZONTAL_LINES", text_align="LEFT", first_row_as_headings=False,
                               markdown=True) as tb:
                    for r in shown:
                        row = tb.row()
                        what = "Risk" if r["type"] == "risk" else "Driver"
                        item = _md(fit(r["item"] or "", 48)) if r.get("item") else ""
                        row.cell(f"**{_md(_latin(r['kpi']))}**" + (f"\n__{what}: {item}__" if item else ""),
                                 style=FontFace(size_pt=7.3, color=NAVY))
                        row.cell(_latin(f"good if {r['good_if']}" if r["good_if"] else ""),
                                 style=FontFace(size_pt=7, color=MUTED))
                        parts = []
                        if r["value"]:
                            parts.append(f"Now {r['value']} (Yahoo).")
                        q = r["quote"]
                        if q:
                            txt = q["text"]
                            txt = txt if len(txt) <= 170 else txt[:167].rsplit(" ", 1)[0] + "..."
                            parts.append(f"\"{txt}\" ({_form(q['label'])}, {_date(q.get('date'))})")
                        row.cell(_md(_latin(" ".join(parts))), style=FontFace(size_pt=7, color=INK), link=(q or {}).get("url") or None)
                        lab = {"good": "on track", "bad": "watch"}.get(r["signal"] or "", "")
                        row.cell(lab, style=FontFace(emphasis="BOLD", size_pt=7,
                                                     color=SIG.get(r["signal"] or "", MUTED)))
                more = len(s["rows"]) - len(shown)
                if more or s["quiet"]:
                    font(6.8, "", MUTED)
                    bits = []
                    if more:
                        bits.append(f"+{more} more KPI reading{'s' if more > 1 else ''} in the full report")
                    if s["quiet"]:
                        bits.append("no fresh reading: " + ", ".join(s["quiet"]))
                    pdf.cell(0, 3.6, fit("; ".join(bits), W), new_x="LMARGIN", new_y="NEXT")
            elif s["n_kpis"]:
                font(7.5, "I", MUTED)
                pdf.cell(0, 4, "None of the KPIs has a current value or a mention in the latest filing.",
                         new_x="LMARGIN", new_y="NEXT")
            else:
                font(7.5, "I", MUTED)
                pdf.cell(0, 4, "No KPIs recorded for this stock yet.", new_x="LMARGIN", new_y="NEXT")
            pdf.ln(0.8)
            top, ids = [], set()
            for x in s["events"] + sorted(s["relevant"], key=lambda x: (-len(x.get("kpis") or []), x.get("date") or "")):
                if x["id"] not in ids and len(top) < 2:
                    ids.add(x["id"])
                    top.append(x)
            if top:
                for x in top:
                    news_line(x, indent=1, size=7.5)
                rest = s["n_relevant"] - len(top)
                if rest > 0:
                    font(6.8, "", MUTED)
                    pdf.cell(0, 3.4, f"  +{rest} more relevant headline{'s' if rest > 1 else ''} in the app",
                             new_x="LMARGIN", new_y="NEXT")
            else:
                font(7.5, "I", MUTED)
                pdf.cell(0, 4, "No news naming the company this period.", new_x="LMARGIN", new_y="NEXT")
            pdf.ln(2.5)
        finally:
            pdf = old

    for s in d["stocks"]:
        with pdf.offset_rendering() as dry:
            note(dry, s)
        if dry.page_break_triggered:
            pdf.add_page()
        note(pdf, s)

    font(6.5, "I", MUTED)
    pdf.multi_cell(W, 3.2, _latin(
        "How to read this: \"Worth a look\" lists headlines that name the company and describe an event (deal, "
        "offering, guidance, results, rating or management change, legal, buyback/dividend), sorted by rules on the "
        "headline's words; green/red is the headline's wording, not a judgment. KPI readings quote each company's "
        "latest SEC filing (EDGAR) or Yahoo Finance; \"on track\"/\"watch\" compares the filing's up/down wording "
        "with the pitch's \"good if\" and should be checked against the filing. Listicles, quote pages and headlines "
        "that don't name the company are left out. The full report (every KPI, every quote and headline) is a "
        "separate download in the app. Not investment advice."), new_x="LMARGIN", new_y="NEXT")

    return bytes(pdf.output())
