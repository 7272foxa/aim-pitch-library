"""Read and check the "AIM pitch file" a student gets back from their own AI chatbot.

No API key is involved: the student pastes prompts/pitch_prompt.txt (or revisit_prompt.txt) into ChatGPT,
Claude, Gemini, Copilot etc. together with the pitch files, and uploads or pastes the JSON reply here.

The reader is forgiving about how the reply was copied (code fences, chat text around it, curly quotes,
trailing commas) and strict about the content. Every problem comes back as a plain-English message that
names the exact field, so the student can fix it or ask their chatbot to fix it.
"""
from __future__ import annotations

import datetime as dt
import json
import re
from pathlib import Path

FORMAT = "aim-pitch-v1"
MAX_BYTES = 2_000_000
PROMPT_DIR = Path(__file__).resolve().parent.parent / "prompts"

YAHOO_METRICS = [
    "share_price", "revenue_ttm", "revenue_growth_yoy", "earnings_growth_yoy", "gross_margin", "operating_margin",
    "ebitda_margin", "net_margin", "roe", "eps_ttm", "forward_eps", "free_cash_flow", "total_debt", "debt_to_equity",
    "trailing_pe", "forward_pe", "ev_to_ebitda", "dividend_yield", "analyst_target", "short_interest",
    "quarterly_revenue", "quarterly_capex", "quarterly_inventory",
]
THESIS_STATUS = ["intact", "weakened", "broken", "changed"]
TEMPLATE_TEXT = {"Three to five sentences on the thesis.", "What changed since the pitch and whether the thesis still holds.",
                 "Short name of the growth driver", "Short name of the risk"}

PAID_SOURCES = re.compile(
    r"\b(factset|bloomberg|lseg|refinitiv|eikon|capital ?iq|capiq|s&p global market intelligence|pitchbook|"
    r"morningstar direct|thomson ?reuters|ycharts|koyfin pro|visible alpha|sentieo|alphasense|preqin|ihs markit|"
    r"gartner|idc|statista)\b", re.I)
FREE_SOURCES = re.compile(
    r"(yahoo|10-?k|10-?q|8-?k|20-?f|6-?k|40-?f|annual report|quarterly report|interim report|half[- ]year|"
    r"earnings|results|press release|investor[- ]relations|\bir\b|edgar|\bsec\b|filing|proxy|def ?14a|"
    r"conference call|transcript|presentation|company (website|reports?|disclosures?)|management (guidance|commentary)|"
    r"guidance|fred|\bbls\b|census|\beia\b|\bbea\b|federal reserve|central bank|government|ministry|eurostat|oecd|"
    r"world bank|\bimf\b|statistic|association|industry (data|report|body)|\bnews|google finance|macrotrends|"
    r"stockanalysis|finviz|nasdaq\.com|marketwatch|\bwsj\b|reuters|\bft\b|\bcnbc|exchange (filing|announcement)|"
    r"tdnet|edinet|companies house|sedar|\bhkex|\basx\b|regulator|faa|fda|clinicaltrials|patent|price list|website)",
    re.I)

DIRECTION_SYNONYMS = {
    "up": "up", "increase": "up", "increasing": "up", "higher": "up", "rising": "up", "rise": "up", "grow": "up",
    "growing": "up", "positive": "up", "higher is better": "up",
    "down": "down", "decrease": "down", "decreasing": "down", "lower": "down", "falling": "down", "fall": "down",
    "declining": "down", "lower is better": "down",
    "stable": "stable", "flat": "stable", "steady": "stable", "maintain": "stable", "stay stable": "stable",
}


def prompt_text(kind: str) -> str:
    name = {"revisit": "revisit_prompt.txt", "bulk": "bulk_prompt.txt"}.get(kind, "pitch_prompt.txt")
    return (PROMPT_DIR / name).read_text(encoding="utf-8")


def kpi_source_check(data_source: str) -> tuple[str, str]:
    """('ok' | 'paid' | 'unknown', note). Rule-based stand-in for the old AI measurability check."""
    src = (data_source or "").strip()
    if not src:
        return "unknown", "no data source given"
    paid = PAID_SOURCES.search(src)
    if paid and not FREE_SOURCES.search(PAID_SOURCES.sub("", src)):
        return "paid", f"'{paid.group(0)}' is a paid source. Name a free one (Yahoo Finance, 10-Q/10-K, earnings release, IR site, FRED, news)."
    if FREE_SOURCES.search(src):
        return "ok", f"free source: {src}"
    return "unknown", f"'{src}' is not a source the library recognizes as free. Check it can be found without a paid terminal."


# ------------------------------------------------------------------ parsing the pasted / uploaded text
def _candidate(text: str) -> str:
    text = text.lstrip("﻿").strip()
    fences = re.findall(r"```[a-zA-Z]*\s*\n?(.*?)```", text, re.S)
    for f in fences:
        if FORMAT in f or '"drivers"' in f:
            return f.strip()
    if fences and len(fences) == 1:
        return fences[0].strip()
    a, b = text.find("{"), text.rfind("}")
    if a == -1 or b <= a:
        return text
    return text[a:b + 1]


def _repair(s: str) -> str:
    s = s.replace("“", '"').replace("”", '"').replace("„", '"').replace(" ", " ")
    s = re.sub(r",\s*([}\]])", r"\1", s)                        # trailing commas
    s = re.sub(r"^\s*//.*$", "", s, flags=re.M)                  # whole-line // comments
    return s


def _where(s: str, e: json.JSONDecodeError) -> str:
    line = s.splitlines()[e.lineno - 1] if 0 < e.lineno <= len(s.splitlines()) else ""
    return f"line {e.lineno}, column {e.colno}: {e.msg}. The line reads: {line.strip()[:120]}"


def parse(text: str) -> tuple[dict | None, list[str], list[str]]:
    """Text -> (raw dict or None, errors, warnings)."""
    if not text or not text.strip():
        return None, ["The file is empty. Paste the whole reply from your AI chatbot, or upload the .json file it made."], []
    if len(text.encode("utf-8", "ignore")) > MAX_BYTES:
        return None, ["The file is over 2 MB, which is far bigger than a pitch file should be. Check you uploaded the AI's JSON reply, not a pitch document."], []
    s = _candidate(text)
    if "{" not in s:
        return None, ["No JSON found. The AI's reply should be one block starting with { and ending with }. "
                      "Ask the chatbot: \"Reply again with only the JSON code block.\""], []
    try:
        return json.loads(s), [], []
    except json.JSONDecodeError as e:
        first = e
    fixed = _repair(s)
    try:
        return json.loads(fixed), [], ["Fixed small formatting problems in the JSON (curly quotes or trailing commas)."]
    except json.JSONDecodeError:
        pass
    if s.count("{") > s.count("}") or s.count("[") > s.count("]"):
        return None, ["The AI's reply looks cut off before the end of the JSON. Ask the chatbot to resend the full JSON "
                      "(or \"continue\"), then copy all of it. If it keeps stopping early, attach fewer files at once."], []
    return None, [f"The JSON could not be read at {_where(s, first)}. "
                  "Ask the chatbot: \"Your JSON is invalid; resend it as valid JSON only.\""], []


# ------------------------------------------------------------------ checking the content
def _num(v):
    if v is None or v == "":
        return None, None
    if isinstance(v, bool):
        return None, "is true/false, not a number"
    if isinstance(v, (int, float)):
        return float(v), None
    m = re.fullmatch(r"\s*[^\d\-.]{0,4}\s*(-?[\d,]*\.?\d+)\s*([A-Za-z]{0,4})\s*", str(v))
    if m:
        try:
            return float(m.group(1).replace(",", "")), None
        except ValueError:
            pass
    return None, f"must be a number like 48.5 (got '{v}')"


_DATE_FORMATS = ["%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y", "%m/%d/%y", "%B %d, %Y", "%b %d, %Y", "%d %B %Y", "%d %b %Y", "%B %d %Y"]


def _date(v):
    if v in (None, ""):
        return None, None
    s = str(v).strip()
    for f in _DATE_FORMATS:
        try:
            return dt.datetime.strptime(s, f).date().isoformat(), None
        except ValueError:
            continue
    return None, f"must be a date like 2024-03-15 (got '{s}')"


def _s(v) -> str:
    return "" if v is None else str(v).strip()


def _list(v):
    if v is None:
        return []
    if isinstance(v, list):
        return v
    return [v]


def norm_portfolio(v) -> str | None:
    """'International' / 'Small Cap' from what a chatbot writes (intl, small-cap, SMID...), else None."""
    t = re.sub(r"[^a-z]", "", _s(v).lower())
    if not t or t in ("null", "none", "unknown", "unclear", "na"):
        return None
    if t.startswith("int") or "international" in t or "global" in t or "exus" in t:
        return "International"
    if "small" in t or "micro" in t or t in ("smallcap", "sc", "smid") or re.fullmatch(r"(aim)?equity(fund|portfolio)?", t):
        # the historical "AIM Equity Fund" is the Small Cap fund (Allan, 2026-12-06)
        return "Small Cap"
    if "competition" in t or "challenge" in t or "contest" in t:
        return "Competition"  # a pitch made for a stock-pitch competition, not a fund
    return None


def validate(raw, expect_ticker: str | None = None, expect_kind: str | None = None) -> tuple[dict | None, list[str], list[str]]:
    """Raw dict -> (clean dict, errors, warnings). Errors block the import; warnings are shown but allowed."""
    errors: list[str] = []
    warns: list[str] = []
    if not isinstance(raw, dict):
        return None, ["The JSON must be one object { ... }, not a list or a single value."], []

    fmt = _s(raw.get("format"))
    if fmt != FORMAT:
        if not fmt and ("drivers" in raw or "risks" in raw):
            warns.append(f'The "format" line is missing; it should be "format": "{FORMAT}". Read it anyway.')
        else:
            errors.append(f'This is not an AIM pitch file: "format" should be "{FORMAT}" (got "{fmt or "nothing"}"). '
                          "Use the prompt from the library's upload page.")
            return None, errors, warns

    kind = _s(raw.get("kind")).lower() or (expect_kind or "pitch")
    if kind not in ("pitch", "revisit"):
        errors.append(f'"kind" must be "pitch" or "revisit" (got "{raw.get("kind")}").')
    elif expect_kind and kind != expect_kind:
        errors.append(f"This file was made with the {kind} prompt, but you are importing it into a {expect_kind}. "
                      f"Import it on the {kind}'s page instead, or run the {expect_kind} prompt.")

    ticker = _s(raw.get("ticker")).upper()
    if not ticker:
        errors.append('"ticker" is missing.')
    elif expect_ticker and ticker != expect_ticker.upper():
        if ticker.split(".")[0] == expect_ticker.upper().split(".")[0]:
            warns.append(f"The file says {ticker} and the library has {expect_ticker.upper()}; treated as the same stock.")
        else:
            errors.append(f"This file is for {ticker}, but you are importing it into {expect_ticker.upper()}. "
                          "Check you picked the right file (or the right stock).")

    if _s(raw.get("exec_summary")) in TEMPLATE_TEXT or any(
            isinstance(it, dict) and _s(it.get("title")) in TEMPLATE_TEXT for it in _list(raw.get("drivers")) + _list(raw.get("risks"))):
        errors.append("The file still contains the example text from the prompt (e.g. \"Short name of the growth driver\"). "
                      "Make sure the pitch files were attached, and ask the chatbot to fill in the real values.")
        return None, errors, warns

    out: dict = {"format": FORMAT, "kind": kind, "ticker": ticker,
                 "company": _s(raw.get("company")) or None, "sector": _s(raw.get("sector")) or None,
                 "industry": _s(raw.get("industry")) or None, "website": _s(raw.get("website")) or None}

    out["portfolio"] = norm_portfolio(raw.get("portfolio")) or norm_portfolio(raw.get("fund_named"))
    if _s(raw.get("portfolio")) and not out["portfolio"]:
        warns.append(f'"portfolio" "{_s(raw.get("portfolio"))}" is not International, Small Cap or a competition; left blank.')

    out["pitch_date"], e = _date(raw.get("pitch_date"))
    if e:
        errors.append(f'"pitch_date" {e}.')

    an = raw.get("analysts")
    out["analysts"] = [_s(a) for a in (re.split(r"\s*[,;]\s*|\s+and\s+", an) if isinstance(an, str) else _list(an)) if _s(a)]

    out["recommendation"] = _s(raw.get("recommendation")) or None
    for key in ("price_target", "price_at_pitch"):
        out[key], e = _num(raw.get(key))
        if e:
            errors.append(f'"{key}" {e}.')
    out["price_target_currency"] = (_s(raw.get("price_target_currency")).upper() or None)
    if _s(raw.get("price_target_conflict")):
        warns.append(f"Two price targets in the pitch: {_s(raw.get('price_target_conflict'))} "
                     "Check which one is right and fix it on the stock page if needed.")
    if out["price_target"] is None and kind == "pitch" and not any('"price_target"' in x for x in errors):
        warns.append("No price target in the file. Every pitch should have one: check the write-up or model, then add it "
                     "by hand on the stock page if the AI missed it.")
    if out["price_target"] is not None and not out["price_target_currency"]:
        warns.append("Price target has no currency; assumed the stock's trading currency.")

    out["exec_summary"] = _s(raw.get("exec_summary"))
    if not out["exec_summary"]:
        errors.append('"exec_summary" is empty. It should be 3 to 5 sentences on the thesis.')

    ts = _s(raw.get("thesis_status")).lower() or None
    if ts and ts not in THESIS_STATUS:
        warns.append(f'"thesis_status" should be one of {", ".join(THESIS_STATUS)} (got "{ts}"); ignored.')
        ts = None
    out["thesis_status"] = ts if kind == "revisit" else None

    cats = []
    for i, c in enumerate(_list(raw.get("catalysts")), start=1):
        if isinstance(c, str):
            c = {"text": c}
        if not isinstance(c, dict) or not _s(c.get("text")):
            errors.append(f"Catalyst {i} needs a \"text\".")
            continue
        cats.append({"text": _s(c.get("text")), "source_file": _s(c.get("source_file")), "location": _s(c.get("location"))})
    out["catalysts"] = cats

    for key, label in (("drivers", "Driver"), ("risks", "Risk")):
        val = raw.get(key)
        if val is not None and not isinstance(val, list):
            errors.append(f'"{key}" must be a list [ ... ].')
            val = []
        items = []
        for i, it in enumerate(val or [], start=1):
            where = f"{label} {i}"
            if not isinstance(it, dict):
                errors.append(f"{where} must be an object {{ ... }} with title, detail, quote, source_file, location, kpis.")
                continue
            title = _s(it.get("title"))
            if title:
                where += f' ("{title[:50]}")'
            else:
                errors.append(f'{where} has no "title".')
            if not _s(it.get("quote")):
                warns.append(f"{where} has no quote, so it can't be checked against the documents.")
            if not _s(it.get("source_file")) or not _s(it.get("location")):
                warns.append(f"{where} doesn't say which file and page it came from.")
            kpis = []
            kv = it.get("kpis")
            if kv is not None and not isinstance(kv, list):
                errors.append(f'{where}: "kpis" must be a list [ ... ].')
                kv = []
            if not kv:
                warns.append(f"{where} has no KPIs.")
            for j, k in enumerate(kv or [], start=1):
                kw = f"{where}, KPI {j}"
                if not isinstance(k, dict):
                    errors.append(f"{kw} must be an object with name, description, data_source, good_direction, yahoo_metric.")
                    continue
                name = _s(k.get("name"))
                if name:
                    kw += f' ("{name[:40]}")'
                else:
                    errors.append(f'{kw} has no "name".')
                gd_raw = _s(k.get("good_direction")).lower()
                gd = DIRECTION_SYNONYMS.get(gd_raw)
                if not gd:
                    errors.append(f'{kw}: "good_direction" must be "up", "down" or "stable" (got "{k.get("good_direction")}").')
                ym = _s(k.get("yahoo_metric")).lower() or "none"
                if ym not in YAHOO_METRICS and ym != "none":
                    warns.append(f'{kw}: "{ym}" is not a Yahoo metric the library knows; set to "none".')
                    ym = "none"
                src = _s(k.get("data_source")) or ("Yahoo Finance" if ym != "none" else "")
                status, note = kpi_source_check(src)
                if status == "paid":
                    errors.append(f"{kw}: {note}")
                elif status == "unknown" and ym == "none":
                    warns.append(f"{kw}: {note}")
                kpis.append({"name": name, "description": _s(k.get("description")), "data_source": src,
                             "good_direction": gd or "up", "yahoo_metric": ym,
                             "check_note": "From the AI pitch file" + (f"; {note}" if status == "ok" else "")})
            from . import themes as _themes
            kind_ = "driver" if key == "drivers" else "risk"
            th = _themes.norm(it.get("themes") or it.get("driver_types") or it.get("risk_types") or [], kind_)
            if not th:
                th = _themes.classify(title, _s(it.get("detail")), kind=kind_)
            items.append({"title": title, "detail": _s(it.get("detail")), "quote": _s(it.get("quote")),
                          "source_file": _s(it.get("source_file")), "location": _s(it.get("location")), "kpis": kpis,
                          "themes": th})
        out[key] = items
    if not out["drivers"] and not out["risks"]:
        (errors if kind == "pitch" else warns).append("The file has no drivers and no risks.")
    elif kind == "pitch":
        if not out["drivers"]:
            warns.append("No growth drivers in the file.")
        if not out["risks"]:
            warns.append("No risk factors in the file.")

    comps = []
    for c in _list(raw.get("comps")):
        if isinstance(c, str):
            c = {"name": c}
        if isinstance(c, dict) and (_s(c.get("ticker")) or _s(c.get("name"))):
            comps.append({"ticker": _s(c.get("ticker")).upper() or None, "name": _s(c.get("name")) or _s(c.get("ticker"))})
    out["comps"] = comps

    out["files_read"] = [_s(f) for f in _list(raw.get("files_read")) if _s(f)]
    out["files_not_read"] = [_s(f) for f in _list(raw.get("files_not_read")) if _s(f)]
    if out["files_not_read"]:
        warns.append("The AI could not read: " + ", ".join(out["files_not_read"]) +
                     ". Drivers, KPIs or comps from those files may be missing. Try another chatbot, or save the file as PDF and run the prompt again.")
    return (None if errors else out), errors, warns


def read(text: str, expect_ticker: str | None = None, expect_kind: str | None = None) -> tuple[dict | None, list[str], list[str]]:
    raw, errors, warns = parse(text)
    if errors:
        return None, errors, warns
    out, e2, w2 = validate(raw, expect_ticker, expect_kind)
    return out, e2, warns + w2


def read_many(text: str) -> tuple[list[tuple[dict | None, list[str], list[str], dict]], list[str], list[str]]:
    """A bulk reply ({"format": "aim-bulk-v1", "pitches": [...]}), a plain list, or a single pitch file.
    Returns ([(checked entry or None, errors, warnings, raw entry), ...], file-level errors, file-level notes)."""
    raw, errors, warns = parse(text)
    if errors:
        return [], errors, warns
    notes = list(warns)
    if isinstance(raw, dict) and raw.get("format") == "aim-bulk-v1":
        entries = raw.get("pitches") or []
        nd = [str(x) for x in (raw.get("not_done") or []) if str(x).strip()]
        if nd:
            notes.append("The chatbot did not finish: " + "; ".join(nd) + ". Ask it to continue and import that reply too.")
    elif isinstance(raw, list):
        entries = raw
    else:
        entries = [raw]
    if not entries:
        return [], ["The file has no pitches in it."], notes
    out = []
    for e in entries:
        if not isinstance(e, dict):
            out.append((None, ["An entry is not a JSON object."], [], {}))
            continue
        v, e2, w2 = validate(e)
        out.append((v, e2, w2, e))
    return out, [], notes


def decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", "replace")


def looks_like_ai_file(name: str, data: bytes) -> bool:
    """For bulk uploads: is this .json/.txt one of our pitch files?"""
    return Path(name).suffix.lower() in (".json", ".txt") and FORMAT.encode() in data[:MAX_BYTES]


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def verify_quotes(out: dict, corpus: str) -> int:
    """Mark each driver/risk quote found word for word in the documents. Returns how many were not found."""
    nc = _norm(corpus)
    missing = 0
    for key in ("drivers", "risks"):
        for it in out.get(key, []):
            q = _norm(it.get("quote", ""))
            it["quote_verified"] = 1 if q and q in nc else 0
            missing += 0 if it["quote_verified"] or not q else 1
    return missing
