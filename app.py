"""AIM Pitch Library: upload pitches, search them, and track each stock's thesis.

Run with:  streamlit run app.py
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
from pathlib import Path

import pandas as pd
import streamlit as st

# Load optional settings (e.g. PITCHLIB_DATA_DIR) from a .env file next to this script, if present.
_env = Path(__file__).with_name(".env")
if _env.exists():
    for line in _env.read_text().splitlines():
        if "=" in line and not line.strip().startswith("#"):
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

# On Streamlit Community Cloud, settings come from the app's Secrets instead of .env.
try:
    for _k, _v in dict(st.secrets).items():
        if isinstance(_v, str):
            os.environ.setdefault(_k, _v)
except Exception:  # noqa: BLE001 - having no secrets file locally is normal
    pass



def _pitchlib_modules() -> dict:
    import sys
    return {n: m for n, m in list(sys.modules.items()) if n == "pitchlib" or n.startswith("pitchlib.")}


def _drop_stale_pitchlib() -> None:
    """After a code update, Streamlit Cloud can leave a mix of old and new library modules in memory (seen as
    KeyError: 'pitchlib.x' or a missing attribute). Drop them all if any file changed since it was loaded."""
    import sys
    mods = _pitchlib_modules()
    for m in mods.values():
        f, t = getattr(m, "__file__", None), getattr(m, "_aim_loaded", None)
        try:
            stale = bool(f and t and os.path.getmtime(f) > t)
        except OSError:
            stale = True
        if stale:
            for n in mods:
                sys.modules.pop(n, None)
            return


_drop_stale_pitchlib()
try:
    from pitchlib import themes, trends, split, aifile, autofill, cloud, db, extract, ingest, market, perf, report, review, search, storage, ui, sec, trading, fixedincome  # noqa: E402
except (KeyError, ImportError, AttributeError):  # half-reloaded after an update: start the library modules fresh
    import sys as _sys
    for _n in _pitchlib_modules():
        _sys.modules.pop(_n, None)
    from pitchlib import themes, trends, split, aifile, autofill, cloud, db, extract, ingest, market, perf, report, review, search, storage, ui, sec, trading, fixedincome  # noqa: E402
import time as _time  # noqa: E402
for _m in _pitchlib_modules().values():
    if getattr(_m, "_aim_loaded", None) is None:
        _m._aim_loaded = _time.time()

st.set_page_config(page_title="AIM Pitch Library", page_icon="📈", layout="wide", initial_sidebar_state="collapsed")
try:
    db.init()
except cloud.CloudError as _e:
    st.error(f"The library could not be loaded from Supabase, so the app stopped to protect it. {_e}")
    st.stop()


# ------------------------------------------------------------------ who is using it (viewer vs editor)
def _signed_in_email() -> str:
    """The viewer's email when the hosting platform provides one (Streamlit Cloud private apps)."""
    try:
        u = st.user
        return (u.get("email") or "") if hasattr(u, "get") else (getattr(u, "email", "") or "")
    except Exception:  # noqa: BLE001
        return ""


EDITOR_CODE = os.environ.get("EDITOR_CODE", "").strip()
if "editor" not in st.session_state:
    # With no editor code configured (running on a laptop), everyone can edit.
    st.session_state.editor = None if EDITOR_CODE else (_signed_in_email() or "local user")


def is_editor() -> bool:
    return bool(st.session_state.editor)


def who() -> str:
    return st.session_state.editor or _signed_in_email() or "viewer"


EDIT_PAGES = ["Upload a pitch", "Bulk upload", "Settings"]
ALL_PAGES = ["Search", "Stock page", "Upload a pitch", "Bulk upload", "KPI report", "Review flags", "Trends", "Fixed Income",
             "AI prompts", "Library",
             "Activity", "Settings"]
PAGES = [p_ for p_ in ALL_PAGES if is_editor() or p_ not in EDIT_PAGES]


# ------------------------------------------------------------------ cached market data
# Only successful answers are cached. A failed Yahoo call (often a brief throttle on the shared cloud server)
# raises _Miss inside the cached function, so it is not stored and the next page view simply tries again.
class _Miss(Exception):
    pass


def _ok(r) -> bool:
    """A (data, error) answer is worth caching only if it has data and no error."""
    return not r[-1] and r[0] is not None and not (hasattr(r[0], "__len__") and len(r[0]) == 0)


def _check(r, good: bool):
    if not good:
        raise _Miss(r)
    return r


def _miss_ok(call, *a):
    try:
        return call(*a)
    except _Miss as m:
        return m.args[0]


@st.cache_data(ttl=3600, show_spinner=False, max_entries=1000)
def _lookup(t):
    r = market.lookup(t)
    return _check(r, _ok(r))


@st.cache_data(ttl=3600, show_spinner=False, max_entries=1000)
def _info(t):
    r = market.info(t)
    return _check(r, _ok(r))


@st.cache_data(ttl=3600, show_spinner=False, max_entries=1000)
def _perf(t, b, since, until=None, sec=None):
    r = market.performance(t, b, since, until, sec)
    return _check(r, not r[-1] and r[0] is not None)


@st.cache_data(ttl=3600, show_spinner=False, max_entries=1000)
def _results(t):
    r = market.recent_results(t)
    return _check(r, _ok(r))


@st.cache_data(ttl=3600, show_spinner=False, max_entries=1000)
def _measure(t, key):
    r = market.measure(t, key)
    return _check(r, _ok(r))


@st.cache_data(ttl=3600, show_spinner=False, max_entries=1000)
def _quick(t):
    r = market.quick(t)
    return _check(r, bool(r))


@st.cache_data(ttl=86400, show_spinner=False, max_entries=1000)
def _logo(t, website):
    r = market.logo(t, website)
    return _check(r, r is not None)


def c_lookup(t): return _miss_ok(_lookup, t)  # noqa: E704
def c_info(t): return _miss_ok(_info, t)  # noqa: E704
def c_perf(t, b, since, until=None, sec=None): return _miss_ok(_perf, t, b, since, until, sec)  # noqa: E704
def c_results(t): return _miss_ok(_results, t)  # noqa: E704
def c_measure(t, key): return _miss_ok(_measure, t, key)  # noqa: E704
def c_quick(t): return _miss_ok(_quick, t)  # noqa: E704
def c_logo(t, website): return _miss_ok(_logo, t, website)  # noqa: E704


@st.cache_data(ttl=3600, show_spinner=False, max_entries=1000)
def _period_return(t, since, until):
    r = market.period_return(t, since, until)
    return _check(r, r[0] is not None)


def c_period_return(t, since, until): return _miss_ok(_period_return, t, since, until)  # noqa: E704


@st.cache_data(ttl=3600, show_spinner=False)
def c_news(t):
    return market.news(t)


@st.cache_data(ttl=3600, show_spinner="Fetching the file…", max_entries=50)
def c_file(path):
    return db.read_file(path)


@st.cache_data(ttl=86400, show_spinner=False)
def c_peers(industry_key, t):
    return market.industry_peers(industry_key, t)


# ------------------------------------------------------------------ navigation helpers
# The URL names the page so a refresh stays put: ?page=review-flags, and ?ticker=PUK for a stock page
# (so shared stock links work). Search, the home page, has no parameters.
PAGE_SLUG = {p_: p_.lower().replace(" ", "-") for p_ in ALL_PAGES}
SLUG_PAGE = {v: k for k, v in PAGE_SLUG.items()}
if "page" not in st.session_state:
    qp = st.query_params
    if qp.get("ticker"):  # a shared link to a stock page opens that stock
        st.session_state.page = "Stock page"
        st.session_state.ticker = qp.get("ticker").upper()
    else:
        st.session_state.page = SLUG_PAGE.get((qp.get("page") or "").lower(), "Search")
if st.session_state.page not in PAGES:
    st.session_state.page = "Search"
if "nav" not in st.session_state:
    st.session_state.nav = st.session_state.page


def go_stock(ticker: str):
    st.session_state.page = "Stock page"
    st.session_state.ticker = ticker.upper()
    st.session_state.nav = "Stock page"


def open_button(ticker: str, key: str, label: str | None = None):
    st.button(label or f"Open {ticker}", key=key, on_click=go_stock, args=(ticker,))


def fmt_pct(x):
    return "n/a" if x is None else f"{x * 100:+.1f}%"


def fmt_price(v, cur=None):
    if v is None:
        return "n/a"
    return f"{v:,.2f} {cur or ''}".strip()


ui.inject()
SHORT = {"Upload a pitch": "Upload", "Stock page": "Stock", "AI prompts": "Prompts", "Fixed Income": "Fixed inc."}  # short tab labels so the bar fits one row
AUTO_PF = "From the AI file"


def _nav_changed():
    if st.session_state.nav:
        st.session_state.page = st.session_state.nav
    else:  # clicking the current tab again would clear it; keep the page
        st.session_state.nav = st.session_state.page


def _editor_box():
    if is_editor():
        st.caption(f"Editing as **{st.session_state.editor}**")
        if st.button("Stop editing", key="stop_edit"):
            st.session_state.editor = None
            st.rerun()
        return
    with st.form("editor_login", border=False):
        st.caption("Viewing only. Editors (upload, edit KPIs, reports) enter the club's editor code.")
        nm = st.text_input("Your name", value=_signed_in_email())
        code = st.text_input("Editor code", type="password")
        if st.form_submit_button("Start editing", type="primary"):
            if code.strip() == EDITOR_CODE and nm.strip():
                st.session_state.editor = nm.strip()
                db.log(nm.strip(), "signed in as editor")
                st.rerun()
            else:
                st.error("Enter your name and the right code.")


with st.container(key="topbar"):
    where = "club library" if cloud.enabled() else (
        "demo" if os.environ.get("PITCHLIB_DEMO") == "1" else "this computer")
    if EDITOR_CODE:
        c_brand, c_nav, c_ed = st.columns([3.2, 7.6, 1.3], vertical_alignment="center")
    else:
        c_brand, c_nav = st.columns([3.2, 8.8], vertical_alignment="center")
    c_brand.markdown(f'<div class="aim-brand">AIM Pitch Library<small>{ui.esc(where)}</small></div>',
                     unsafe_allow_html=True)
    if st.session_state.nav not in PAGES:
        st.session_state.nav = st.session_state.page
    c_nav.segmented_control("Go to", PAGES, key="nav", format_func=lambda x: SHORT.get(x, x),
                            on_change=_nav_changed, label_visibility="collapsed")
    if EDITOR_CODE:
        with c_ed.popover("✎ Editing" if is_editor() else "Sign in", width="stretch"):
            _editor_box()

page = st.session_state.page
# Keep the URL in step with the page (the stock page sets its own ?ticker=). Only touches the URL when it differs.
if page != "Stock page":
    _want = {} if page == "Search" else {"page": PAGE_SLUG[page]}
    if st.query_params.to_dict() != _want:
        st.query_params.from_dict(_want)
elif "page" in st.query_params:
    del st.query_params["page"]


# ================================================================== AI pitch file helpers
def prompt_box(kind: str, key: str):
    """The copy-paste prompt, with the steps a student follows."""
    label = {"revisit": "revisit", "bulk": "bulk"}.get(kind, "pitch")
    if kind == "bulk":
        st.markdown(
            "1. Open your own AI chatbot (ChatGPT, Claude, Gemini, Copilot…) in a **new chat**.\n"
            "2. Attach the **.zip** (or several pitches' files at once) and paste the prompt below. Name files or folders "
            "with the ticker and date, e.g. `NVDA/2024-03-15/writeup.pdf`, so the chatbot can group them. If it can't "
            "open a .zip, attach the files directly.\n"
            "3. Save the reply (`bulk_aim.json`, or copy the code block). If it lists groups under *not_done*, reply "
            "\"continue\" and save that reply too. About 3 to 5 pitches per chat works best.\n"
            "4. In **Bulk upload**, add the same .zip or files **plus** the reply file(s) and import. Each entry is "
            "matched to its pitch by ticker, type and date.\n\n"
            "**Files with several pitches each** (e.g. a semester's combined write-ups PDF): attach that file, several "
            "of them, or a .zip of them with this prompt, then use **Bulk upload → A combined write-up**. The reply "
            "gives each stock's file and pages, so each pitch gets only its own pages.")
        st.code(aifile.prompt_text(kind), language="text")
        st.download_button("Download the bulk prompt (.txt)", aifile.prompt_text(kind).encode(),
                           file_name="AIM_bulk_prompt.txt", key=f"dlp_{key}")
        return
    st.markdown(
        f"1. Open your own AI chatbot (ChatGPT, Claude, Gemini, Copilot…) in a **new chat**.\n"
        f"2. Attach the {label} files (write-up, model, deck) and paste the prompt below (use the copy icon).\n"
        f"3. Save the reply: download the `.json` file if the chatbot offers one, or copy the code block.\n"
        f"4. Upload that file or paste the reply here. The library checks it and tells you exactly what to fix.")
    st.code(aifile.prompt_text(kind), language="text")
    st.download_button(f"Download the {label} prompt (.txt)", aifile.prompt_text(kind).encode(),
                       file_name=f"AIM_{label}_prompt.txt", key=f"dlp_{key}")


def ai_input(key: str) -> tuple[str, str]:
    """Upload-or-paste widget. Returns (text, filename)."""
    up = st.file_uploader("AI pitch file (.json or .txt)", type=["json", "txt"], key=f"aif_{key}")
    pasted = st.text_area("…or paste the chatbot's whole reply", key=f"aip_{key}", height=140,
                          placeholder='{ "format": "aim-pitch-v1", ... }')
    if up is not None:
        return aifile.decode(up.getvalue()), up.name
    return pasted, "pasted.json"


def show_result(errors: list[str], warns: list[str]):
    if errors:
        st.error("**Not imported. Fix these and try again** (you can paste these lines back into your chatbot):\n\n"
                 + "\n".join(f"- {e}" for e in errors))
    for w in warns:
        st.warning(w)


def ai_import_box(p, expanded=False):
    if not is_editor():
        return
    label = "revisit" if p["kind"] == "revisit" else "pitch"
    with st.expander(("🔁 Replace" if p["extraction_status"] == "done" else "📥 Import") + " the AI pitch file", expanded=expanded):
        if st.toggle(f"Show the {label} prompt", key=f"pt_{p['id']}"):
            prompt_box(p["kind"], f"pd{p['id']}")
        text, fname = ai_input(f"pd{p['id']}")
        if st.button("Check and import", key=f"aib_{p['id']}", type="primary", disabled=not text.strip()):
            errors, warns = ingest.import_ai_file(p["id"], text, fname)
            show_result(errors, warns)
            if not errors:
                db.log(who(), "imported AI pitch file", p["ticker"], f"{p['kind']} {p['pitch_date'] or ''}")
                st.success("Imported. Drivers, risks, KPIs, catalysts and comps are updated.")
                st.button("Refresh the page", key=f"aiok_{p['id']}")


# ================================================================== SEARCH
def page_search():
    ui.page_head("Search pitches", "Search by company or ticker, industry, sector, or any keyword or theme "
                 "(e.g. <i>pricing power</i>, <i>\"AI buildout\"</i>). Quote a phrase to match it exactly.")
    if not db.all_stocks():
        with st.container(border=True):
            st.markdown("<div style='text-align:center;padding:16px 0 4px'><h3>The library is empty</h3>"
                        "<p class='aim-sub'>Add the first pitch with <b>Upload</b>, or load the history with "
                        "<b>Bulk upload</b> (files, a .zip, or a whole folder).</p></div>", unsafe_allow_html=True)
            if is_editor():
                _, a, b, _ = st.columns([3, 1.3, 1.3, 3])
                a.button("Upload a pitch", type="primary", on_click=lambda: _goto("Upload a pitch"), width="stretch")
                b.button("Bulk upload", on_click=lambda: _goto("Bulk upload"), width="stretch")
            else:
                st.caption("Editors can add pitches after signing in with the editor code (top right).")
        return
    q = st.text_input("Search", placeholder="e.g. NVDA, semiconductors, Healthcare, pricing power",
                      label_visibility="collapsed", icon=":material/search:")
    sectors = sorted({s["sector"] for s in db.all_stocks() if s.get("sector")})
    c1, c2, c3, c4 = st.columns(4)
    comps = db.competitions()
    pf = c1.selectbox("Portfolio or competition",
                      ["All"] + list(db.funds()) + ([db.ALL_COMPETITIONS] if comps else []) + list(comps),
                      format_func=pf_label)
    sec = c2.selectbox("Sector", ["All"] + sectors)
    kind = c3.selectbox("Type", ["All", "pitch", "revisit"], format_func=lambda k: {"pitch": "Pitches", "revisit": "Revisits"}.get(k, k))
    added = c4.selectbox("Added?", ["All", "Yes", "No", "Unknown"],
                         help="Based on the vote on the stock's latest pitch.",
                         format_func=lambda k: {"Yes": "Added", "No": "Not added", "Unknown": "Vote unknown"}.get(k, k))
    counts = db.theme_counts()
    # Row 2 sits on the same 4-column grid as row 1: driver type spans two columns, then semester and sort.
    d1, d4, d2 = st.columns([2, 1, 1])
    terms = d4.multiselect("Semester or school year",
                           trends.term_options([r_["pitch_date"] for r_ in db.rows("SELECT pitch_date FROM pitches")]),
                           placeholder="Semester / school year", label_visibility="collapsed", key="s_terms",
                           help="Fall = Aug to Dec, Spring = Jan to Jul; a school year runs Aug to Jul. "
                                "Unknown = pitches with no date.")
    th = d1.multiselect("Driver type", [n for n in themes.NAMES if counts.get(n)],
                        format_func=lambda n: f"{n} ({counts.get(n, 0)})",
                        placeholder="Driver type: store growth, macro tailwind, mispricing, new contracts, revenue mix…",
                        label_visibility="collapsed")
    sort_opts = (["Most relevant"] if q else []) + ["Pitch date: newest first", "Pitch date: oldest first",
                                                     "Ticker: A to Z", "Ticker: Z to A"]
    sort = d2.selectbox("Sort", sort_opts, label_visibility="collapsed", key=f"sort_{bool(q)}")
    e1, e2, e3, e4 = st.columns(4)
    multi = e1.checkbox("Pitched more than once", help="Only stocks with two or more original pitches.")
    blanks = db.gaps()
    only_blank = e2.checkbox(f"Missing information ({len(blanks)})",
                             help="Only stocks with blank fields: company name, sector or industry, or on the latest "
                                  "pitch the date, portfolio, price target, recommendation, analysts, summary, "
                                  "documents or AI pitch file. A vote of Unknown is not counted as missing.")
    flags = _all_reviews()
    flagged = {t for t, r_ in flags.items() if r_["ips"] or r_["pt_level"]}
    only_flag = e3.checkbox(f"Review flags ({len(flagged)})",
                            help="Only held stocks with an IPS review trigger (trailing the fund benchmark by the "
                                 "review threshold) or at / past their price target. Details on the Review flags page.")
    held_now = {h["ticker"] for h in report.holdings()}
    only_held = e4.checkbox(f"In the portfolio now ({len(held_now)})",
                            help="Only stocks the funds hold today: from the latest FactSet holdings files when an editor "
                                 "has loaded them (Library > Trading history), otherwise stocks whose latest pitch was "
                                 "voted Added and not dropped by a revisit.")
    fstat = trading.fund_status_all()
    res = search.search(q, None if pf == "All" else pf, None if sec == "All" else sec, None if kind == "All" else kind,
                        th or None, None if added == "All" else added)
    n_orig = {x["ticker"]: x["n_original"] or 0 for x in db.all_stocks()}
    if multi:
        res = [r for r in res if n_orig.get(r["ticker"], 0) > 1]
    if only_blank:
        res = [r for r in res if r["ticker"] in blanks]
    if only_flag:
        res = [r for r in res if r["ticker"] in flagged]
    if only_held:
        res = [r for r in res if r["ticker"] in held_now]
    if terms:
        res = [r for r in res if trends.in_terms(r["pitch_date"], terms)]
    if sort.startswith("Pitch date"):
        dated = sorted([r for r in res if r["pitch_date"]], key=lambda r: r["pitch_date"], reverse="newest" in sort)
        res = dated + [r for r in res if not r["pitch_date"]]  # unknown dates last either way
    elif sort.startswith("Ticker"):
        res = sorted(res, key=lambda r: ((r["ticker"] or "").upper(), r["pitch_date"] or ""), reverse="Z to A" in sort)
    gone = db.not_public()
    pthemes: dict[int, list[str]] = {}
    for r_ in db.rows("SELECT pitch_id, themes FROM items WHERE type='driver' AND themes IS NOT NULL AND themes != ''"):
        pthemes.setdefault(r_["pitch_id"], [])
        pthemes[r_["pitch_id"]] += [x for x in themes.split(r_["themes"]) if x not in pthemes[r_["pitch_id"]]]
    st.markdown(f'<div class="aim-meta" style="margin:8px 0"><span><b>{len(res)}</b> matching '
                f'pitch{"es" if len(res) != 1 else ""}{" · most relevant first" if q else ""}</span></div>',
                unsafe_allow_html=True)
    for i, r in enumerate(res):
        with st.container(border=True):
            a, b = st.columns([6, 1], vertical_alignment="top")
            kind_chip = ui.chip("Revisit", "warn") if r["kind"] == "revisit" else ui.chip("Pitch", "accent")
            chips = "".join(filter(None, [kind_chip, pf_chip(r["portfolio"], comps),
                                          "" if r["portfolio"] in comps else ui.added_chip(r["added"], r["kind"]),
                                          ui.chip(f"Pitched {n_orig[r['ticker']]}×", "warn")
                                          if n_orig.get(r["ticker"], 0) > 1 else "",
                                          ui.chip(db.listing_label(gone[r["ticker"]]), "bad") if r["ticker"] in gone else "",
                                          ui.chip(f"Fund: {fstat[r['ticker']]['status']}",
                                                  {"Held now": "good", "Sold": "warn"}.get(fstat[r["ticker"]]["status"], ""))
                                          if r["ticker"] in fstat else "",
                                          f'<span class="aim-chip bad" title="Missing: {ui.esc(", ".join(blanks[r["ticker"]]))}">'
                                          f'⚠ Missing {len(blanks[r["ticker"]])}</span>' if r["ticker"] in blanks else ""]
                                         + (review_chips(r["ticker"], r=flags[r["ticker"]]) if r["ticker"] in flags else [])))
            meta = [f"<span>{ui.esc(r['pitch_date'] or 'date unknown')}</span>"]
            if r["recommendation"]:
                meta.append(f"<span>Rec <b>{ui.esc(r['recommendation'])}</b></span>")
            if r["price_target"] is not None:
                meta.append(f"<span>PT <b class='aim-tk'>{ui.esc(fmt_price(r['price_target'], r['price_target_currency']))}</b></span>")
            if r["sector"] or r["industry"]:
                meta.append(f"<span>{ui.esc(' / '.join(filter(None, [r['sector'], r['industry']])))}</span>")
            if r["analysts"]:
                meta.append(f"<span>{ui.esc(r['analysts'])}</span>")
            snip = ""
            if r.get("snippet"):
                safe = ui.esc(r["snippet"].replace("\n", " "))
                safe = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", safe)
                snip = f'<div class="aim-snip">{safe}</div>'
            elif r["exec_summary"]:
                snip = f'<div class="aim-snip">{ui.esc(r["exec_summary"][:300])}{"…" if len(r["exec_summary"]) > 300 else ""}</div>'
            pt = pthemes.get(r["pitch_id"], [])
            pt = [x for x in pt if x in th] + [x for x in pt if x not in th]
            tchips = (f'<div class="aim-chips" style="margin-top:6px">'
                      + "".join(ui.chip(x, "accent" if x in th else "") for x in pt[:5]) + "</div>") if pt else ""
            a.markdown(f'<div class="aim-title">{ui.logo_img(c_logo(r["ticker"], r.get("website")), small=True)}<span class="aim-tk">{ui.esc(r["ticker"])}</span>'
                       f'<span>{ui.esc(r["name"] or "")}</span><span class="aim-chips">{chips}</span></div>'
                       f'<div class="aim-meta">{"".join(meta)}</div>{snip}{tchips}', unsafe_allow_html=True)
            with b:
                open_button(r["ticker"], key=f"s_open_{i}", label="Open")


def _goto(page_name: str):
    st.session_state.page = page_name
    st.session_state.nav = page_name


# ================================================================== STOCK PAGE
def kpi_editor(it, s):
    """KPI table for one driver/risk plus edit/add forms with the measurability check."""
    t = s["ticker"]
    rows = []
    for k in it["kpis"]:
        val = ""
        if k["yahoo_metric"] and k["yahoo_metric"] != "none":
            v, err = c_measure(t, k["yahoo_metric"])
            val = v or f"({err})"
        rows.append({"KPI": k["name"], "Good if": {"up": "↑ up", "down": "↓ down", "stable": "→ stable"}.get(k["good_direction"], k["good_direction"]),
                     "Current value (Yahoo)": val or "track in filings / news", "Source": k["data_source"],
                     "What it shows": k["description"], "By": k["created_by"]})
    if rows:
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    if not is_editor():
        return
    with st.expander("Edit or add KPIs"):
        st.caption("A KPI is saved only after a check confirms it can be measured from a free source: "
                   "a live Yahoo Finance value if you map it to a Yahoo metric, otherwise a named free source "
                   "(filings, earnings releases, news).")
        options = market.METRIC_CHOICES
        for k in it["kpis"]:
            with st.form(f"kpi_{k['id']}"):
                c1, c2 = st.columns(2)
                name = c1.text_input("KPI", k["name"])
                src = c2.text_input("Data source", k["data_source"] or "")
                desc = st.text_input("What it shows", k["description"] or "")
                c3, c4 = st.columns(2)
                dirn = c3.selectbox("Good direction", ["up", "down", "stable"],
                                    index=["up", "down", "stable"].index(k["good_direction"]) if k["good_direction"] in ("up", "down", "stable") else 0)
                ym = c4.selectbox("Yahoo metric", options, format_func=market.metric_label,
                                  index=options.index(k["yahoo_metric"]) if k["yahoo_metric"] in options else 0)
                c5, c6 = st.columns(2)
                save = c5.form_submit_button("Check and save")
                delete = c6.form_submit_button("Delete KPI")
            if save:
                with st.spinner("Checking the KPI can be measured…"):
                    ok, note = extract.check_kpi(t, s["name"] or t, name, desc, src, ym)
                if ok:
                    db.update_kpi(k["id"], name=name, description=desc, data_source=src, good_direction=dirn,
                                  yahoo_metric=ym, check_note=note)
                    db.log(who(), "edited KPI", t, f"{k['name']} -> {name}")
                    db.reindex(it["pitch_id"])
                    st.success(note)
                    st.rerun()
                else:
                    st.error(note)
            if delete:
                db.delete_kpi(k["id"])
                db.log(who(), "deleted KPI", t, k["name"] or "")
                st.rerun()
        st.markdown("**Add a KPI**")
        with st.form(f"kpi_new_{it['id']}", clear_on_submit=False):
            c1, c2 = st.columns(2)
            name = c1.text_input("KPI", key=f"nk_{it['id']}")
            src = c2.text_input("Data source", key=f"ns_{it['id']}")
            desc = st.text_input("What it shows", key=f"nd_{it['id']}")
            c3, c4 = st.columns(2)
            dirn = c3.selectbox("Good direction", ["up", "down", "stable"], key=f"ndir_{it['id']}")
            ym = c4.selectbox("Yahoo metric", options, format_func=market.metric_label, key=f"nym_{it['id']}")
            add = st.form_submit_button("Check and add")
        if add:
            with st.spinner("Checking the KPI can be measured…"):
                ok, note = extract.check_kpi(t, s["name"] or t, name, desc, src, ym)
            if ok:
                db.add_kpi(it["id"], t, name, desc, src, dirn, ym, note)
                db.log(who(), "added KPI", t, name)
                db.reindex(it["pitch_id"])
                st.success(note)
                st.rerun()
            else:
                st.error(note)


def show_items(p, s):
    items = db.items_for(p["id"])
    if not items:
        if p["extraction_status"] == "failed":
            st.error(f"Import failed: {p['extraction_error']}")
        else:
            st.info("No drivers or risks yet. Import the AI pitch file from the **Pitch details** tab.")
        return
    for typ, title in (("driver", "Growth drivers"), ("risk", "Risk factors")):
        st.subheader(title)
        for it in [i for i in items if i["type"] == typ]:
            with st.container(border=True):
                th = themes.split(it.get("themes"))
                st.markdown(f"**{ui.esc(it['title'])}** " + "".join(ui.chip(x, "accent" if typ == "driver" else "bad")
                                                                     for x in th), unsafe_allow_html=True)
                st.write(it["detail"])
                if is_editor():
                    word = "Driver type" if typ == "driver" else "Risk type"
                    names = themes.NAMES if typ == "driver" else themes.RISK_NAMES
                    with st.popover(word, icon=":material/sell:"):
                        new = st.multiselect(word, names, default=[x for x in th if x in names], key=f"th_{it['id']}",
                                             max_selections=3)
                        if st.button("Save", key=f"thsave_{it['id']}"):
                            db.set_item_themes(it["id"], new, typ)
                            db.log(who(), f"set {word.lower()}", s["ticker"], f"{it['title']}: {', '.join(new) or 'none'}")
                            st.rerun()
                cite = f"{it['source_file']}, {it['location']}"
                if it["quote"]:
                    badge = "✅ quote found in source" if it["quote_verified"] else "⚠️ quote not found word-for-word; check the source"
                    st.caption(f"“{it['quote']}” ({cite}) · {badge}")
                else:
                    st.caption(cite)
                kpi_editor(it, s)


def pf_chip(name: str | None, comps=None) -> str:
    """Chip for where a pitch was made: a fund portfolio, or a competition (shown with a trophy)."""
    if not name:
        return ""
    comps = db.competitions() if comps is None else comps
    if name in comps:
        return ui.chip("🏆 " + (name if name == "Competition" else f"Competition: {name}"), "accent")
    return ui.chip(name)


def pf_options() -> list[str]:
    return list(db.funds()) + list(db.competitions())


def pf_label(name: str) -> str:
    """How a portfolio choice reads in a dropdown: competitions get a trophy."""
    if name in (db.ALL_COMPETITIONS, ) or name in db.competitions():
        return "🏆 " + name + ("" if name in (db.ALL_COMPETITIONS, "Competition") else " (competition)")
    return name


def vote_word(added: str | None, kind: str = "pitch") -> str:
    if added == "Yes":
        return "Added" if kind == "pitch" else "Kept"
    if added == "No":
        return "Not added" if kind == "pitch" else "Dropped"
    return "Vote unknown"


def pitch_history(t: str, all_p: list[dict]):
    """Every pitch and revisit of the stock in date order, plus a way to record an earlier pitch without files."""
    originals = [x for x in all_p if x["kind"] == "pitch"]
    if len(all_p) > 1 or len(originals) > 1:
        st.markdown(f"**Pitch history** · pitched {len(originals)} time{'s' if len(originals) != 1 else ''}"
                    + (f", {len(all_p) - len(originals)} revisit(s)" if len(all_p) > len(originals) else ""))
        hist = []
        for x in sorted(all_p, key=lambda x: x["pitch_date"] or "0000"):
            hist.append({"Date": x["pitch_date"] or "unknown", "Type": "Pitch" if x["kind"] == "pitch" else "Revisit",
                         "Portfolio": x["portfolio"] or "", "Vote": vote_word(x["added"], x["kind"]),
                         "Recommendation": x["recommendation"] or "", "Price target": fmt_price(x["price_target"], x["price_target_currency"]),
                         "Analysts": x["analysts"] or "", "Files": len(db.documents(x["id"])), "Notes": x.get("notes") or ""})
        st.dataframe(pd.DataFrame(hist), hide_index=True, width="stretch")
    if not is_editor():
        return
    with st.expander("➕ Record an earlier pitch of this stock (no files needed)"):
        st.caption("For a pitch you know happened but don't have the documents for. You can add files to it later.")
        with st.form(f"earlier_{t}"):
            a, b, c = st.columns(3)
            d = a.text_input("Pitch date (YYYY-MM-DD, or blank if unknown)")
            pf = b.selectbox("Portfolio", ["(unknown)"] + list(db.portfolios()))
            v = c.selectbox("Vote", ["Unknown", "Yes", "No"], format_func=lambda k: {"Yes": "Added", "No": "Not added"}.get(k, k))
            a, b, c = st.columns(3)
            an = a.text_input("Analysts")
            rec = b.text_input("Recommendation")
            pt = c.text_input("Price target")
            notes = st.text_area("Notes", placeholder="e.g. pitched in Fall 2019 by the previous class; voted down on valuation",
                                 height=80)
            if st.form_submit_button("Save earlier pitch"):
                try:
                    if d.strip():
                        dt.date.fromisoformat(d.strip())
                    ptv = float(pt.replace(",", "").replace("$", "")) if pt.strip() else None
                except ValueError:
                    st.error("The date must be YYYY-MM-DD and the price target a number.")
                else:
                    if d.strip() and ingest.find_pitch(t, "pitch", d.strip()):
                        st.error(f"{t} already has a pitch dated {d.strip()}. Edit that one instead of adding a duplicate.")
                        return
                    pid = db.create_pitch(t, "pitch", None if pf == "(unknown)" else pf, d.strip() or None, v)
                    db.update_pitch(pid, analysts=an or None, recommendation=rec or None, price_target=ptv,
                                    notes=notes or None, extraction_status="skipped")
                    db.reindex(pid)
                    db.log(who(), "recorded an earlier pitch", t, d.strip() or "date unknown")
                    st.rerun()


def pitch_details(p, s):
    c = st.columns(4)
    c[0].metric("Pitch date", p["pitch_date"] or "unknown")
    c[1].metric("Recommendation", p["recommendation"] or "n/a")
    c[2].metric("Price target", fmt_price(p["price_target"], p["price_target_currency"]))
    is_comp = db.is_competition(p["portfolio"])
    if is_comp:
        c[3].metric("Pitched for", "Competition", help="A competition pitch, not a fund pitch, so there is no fund vote.")
    else:
        c[3].metric("Added to portfolio" if p["kind"] == "pitch" else "Kept after revisit", vote_word(p["added"], p["kind"]))
    if p.get("notes"):
        st.info(p["notes"])
    st.markdown(f"**Analysts:** {p['analysts'] or 'n/a'}  \n**{'Competition' if is_comp else 'Portfolio'}:** {p['portfolio'] or 'n/a'}  \n"
                f"**Sector / industry:** {s['sector'] or 'n/a'} / {s['industry'] or 'n/a'}  \n"
                f"**Price at pitch (per pitch):** {fmt_price(p['price_at_pitch'], p['price_target_currency'])}")
    st.markdown("**Executive summary of the thesis**")
    st.write(p["exec_summary"] or "_No AI pitch file imported yet._")
    if p["catalysts"]:
        st.markdown("**Catalysts**")
        for cat in p["catalysts"]:
            st.markdown(f"- {cat['text']}  \n  <small>{cat.get('source_file', '')}, {cat.get('location', '')}</small>",
                        unsafe_allow_html=True)
    status = "imported" if p["extraction_status"] == "done" else "not imported yet"
    st.caption(f"AI pitch file: {status}" + (f". {p['extraction_error']}" if p["extraction_error"] else ""))
    ai_import_box(p, expanded=p["extraction_status"] != "done")
    if not is_editor():
        return
    with st.expander("Correct the pitch details by hand"):
        with st.form(f"edit_{p['id']}"):
            a, b = st.columns(2)
            date = a.text_input("Pitch date (YYYY-MM-DD)", p["pitch_date"] or "")
            rec = b.text_input("Recommendation", p["recommendation"] or "")
            a, a2, b, c_ = st.columns(4)
            pt = a.text_input("Price target", "" if p["price_target"] is None else str(p["price_target"]))
            pap = a2.text_input("Price at pitch", "" if p["price_at_pitch"] is None else str(p["price_at_pitch"]),
                                help="Share price when pitched. Used to measure stocks that no longer trade.")
            ccy = b.text_input("Currency", p["price_target_currency"] or "")
            added = c_.selectbox("Added", ["Yes", "No", "Unknown"],
                                 index=["Yes", "No"].index(p["added"]) if p["added"] in ("Yes", "No") else 2,
                                 help="Ignored for competition pitches (no fund vote).")
            opts = pf_options()
            pf = st.selectbox("Portfolio or competition", opts, format_func=pf_label,
                              index=opts.index(p["portfolio"]) if p["portfolio"] in opts else 0)
            an = st.text_input("Analysts (comma separated)", p["analysts"] or "")
            summ = st.text_area("Executive summary", p["exec_summary"] or "", height=150)
            notes = st.text_area("Notes", p.get("notes") or "", height=70)
            if st.form_submit_button("Save"):
                try:
                    ptv = float(pt.replace(",", "")) if pt.strip() else None
                    papv = float(pap.replace(",", "")) if pap.strip() else None
                    if date.strip():
                        dt.date.fromisoformat(date.strip())
                except ValueError:
                    st.error("Prices must be numbers and the date must be YYYY-MM-DD.")
                else:
                    db.update_pitch(p["id"], pitch_date=date.strip() or None, recommendation=rec or None, price_target=ptv,
                                    price_at_pitch=papv,
                                    price_target_currency=ccy or None, added=added or None, portfolio=pf,
                                    analysts=an or None, exec_summary=summ or None, notes=notes or None)
                    db.log(who(), "edited pitch details", p["ticker"], f"{p['kind']} {date.strip()}")
                    db.reindex(p["id"])
                    st.rerun()
    with st.expander("Delete this pitch"):
        st.warning("This removes the pitch, its files and its extracted drivers, risks and KPIs.")
        if st.button("Delete permanently", key=f"del_{p['id']}"):
            db.delete_pitch(p["id"])
            db.log(who(), "deleted " + p["kind"], p["ticker"], p["pitch_date"] or "")
            st.rerun()


def add_files_box(p):
    """Go back and add new material to an existing pitch or revisit."""
    if not is_editor():
        return
    with st.expander("➕ Add files to this " + ("revisit" if p["kind"] == "revisit" else "pitch")):
        ups = st.file_uploader("Files or a .zip", type=["pdf", "docx", "xlsx", "xlsm", "pptx", "zip"],
                               accept_multiple_files=True, key=f"add_{p['id']}")
        if st.button("Add files", key=f"addbtn_{p['id']}", disabled=not ups):
            files = ingest.expand_uploads([(f.name, f.getvalue()) for f in ups])
            for w in ingest.add_files(p["id"], files):
                st.warning(w)
            db.log(who(), "added files", p["ticker"], ", ".join(n for n, _ in files))
            st.success(f"Added {len(files)} file(s).")
            st.rerun()


def doc_list(p):
    docs = db.documents(p["id"])
    add_files_box(p)
    if not docs:
        st.caption("No files.")
    for d in docs:
        a, b = st.columns([4, 1])
        a.markdown(f"📄 **{d['filename']}** · {d['doc_role']}" + ("" if d["readable"] else f"  \n⚠️ {d['note']}"))
        if cloud.is_cloud_path(d["path"]):
            # Fetch from storage only when asked, so opening a stock page stays fast.
            if st.session_state.get(f"get_{d['id']}"):
                data = c_file(d["path"])
                if data is None:
                    b.caption("file missing")
                else:
                    b.download_button("Save file", data, file_name=d["filename"], key=f"dl_{d['id']}")
            else:
                b.button("Download", key=f"getb_{d['id']}", on_click=lambda k=f"get_{d['id']}": st.session_state.update({k: True}))
        else:
            data = db.read_file(d["path"])
            if data is not None:
                b.download_button("Download", data, file_name=d["filename"], key=f"dl_{d['id']}")
            else:
                b.caption("file missing")


def perf_chart(indexed: pd.DataFrame, ticker: str, bench: str, pitch_date: str):
    """Fixed chart: x runs from the pitch date to today, y fits the data (not from 0), no pan or zoom."""
    import altair as alt

    df = indexed.copy()
    df.index.name = "Date"
    long = df.reset_index().melt("Date", var_name="Series", value_name="Index").dropna()
    lo, hi = float(long["Index"].min()), float(long["Index"].max())
    pad = max((hi - lo) * 0.08, 1.0)
    x0 = max(pd.Timestamp(pitch_date), long["Date"].min())
    names = list(df.columns)
    # Marquette blue for the stock, gold for the benchmark, grey for the sector ETF
    colors = ["#003366", "#C99700", "#7d8a9a"][: len(names)]
    base = alt.Chart(long).encode(
        x=alt.X("Date:T", title=None, scale=alt.Scale(domain=[x0.isoformat(), long["Date"].max().isoformat()], nice=False),
                axis=alt.Axis(format="%b %Y", labelColor="#556275", grid=False)),
        y=alt.Y("Index:Q", title="Indexed to 100 at pitch date",
                scale=alt.Scale(domain=[lo - pad, hi + pad], zero=False, nice=False),
                axis=alt.Axis(labelColor="#556275", titleColor="#556275", gridColor="#e6ebf1")),
        color=alt.Color("Series:N", scale=alt.Scale(domain=names, range=colors),
                        legend=alt.Legend(orient="top", title=None, labelColor="#14202e")),
    )
    lines = base.mark_line(strokeWidth=2.2).encode(
        strokeDash=alt.StrokeDash("Series:N", scale=alt.Scale(domain=names, range=[[1, 0], [1, 0], [5, 3]][: len(names)]),
                                  legend=None),
        tooltip=[alt.Tooltip("Date:T", format="%b %d, %Y"), "Series:N", alt.Tooltip("Index:Q", format=".1f")])
    hundred = alt.Chart(pd.DataFrame({"y": [100]})).mark_rule(color="#9aa6b5", strokeDash=[4, 4]).encode(y="y:Q")
    return (hundred + lines).properties(height=320)


def sector_of(s, anchor) -> tuple[str | None, str]:
    """The sector ETF this stock's pitch is compared with, and a short note on where it came from."""
    etf, why = db.sector_etf(s["ticker"], s.get("sector"), anchor.get("portfolio") if anchor else None)
    if not etf:
        return None, why
    note = {"stock": "set for this stock",
            "portfolio": f"{db.norm_sector(s.get('sector'))} ETF for {anchor.get('portfolio')}",
            "default": f"{db.norm_sector(s.get('sector'))} ETF"}[why]
    return etf, note


def sector_metrics(cols, perf, etf, note, err=None) -> None:
    """Two metrics: the sector ETF's return and the stock's return minus it."""
    if not etf:
        cols[0].metric("Sector ETF return", "n/a", help=f"No sector ETF: {note}. Set the sector (Company details) or "
                                                        "this stock's own ETF (Sector ETF), or map the sector in Settings.")
        return
    r = perf.get("sector_return")
    cols[0].metric(f"{etf} return (sector)", fmt_pct(r) if r is not None else "n/a",
                   help=f"{note}; over the same days" + (f". {err}" if err and r is None else ""))
    cols[1].metric(f"vs. {etf}", fmt_pct(perf["stock_return"] - r) if r is not None else "n/a")


def ended_performance(s, anchor, bench) -> None:
    """Performance of a stock that no longer trades: pitch date to the day it stopped trading. Uses Yahoo's price
    history when Yahoo still has it, else the price at pitch and the final (deal) price."""
    t, end = s["ticker"], s.get("listing_date")
    if not end:
        st.info("Add the date it stopped trading (**No longer public** above) to measure the pitch up to that day.")
        return
    if end <= anchor["pitch_date"]:
        st.warning(f"The end date ({end}) is on or before the pitch date ({anchor['pitch_date']}); check the dates.")
        return
    etf, enote = sector_of(s, anchor)
    perf, chart, perr = c_perf(t, bench, anchor["pitch_date"], end, etf)
    if not perr:
        c = st.columns(4)
        c[0].metric("Price at pitch date", fmt_price(perf["start_price"]), help=f"Close on {perf['start_date']}")
        c[1].metric("Last price", fmt_price(perf["last_price"]), help=f"Last close on Yahoo, {perf['last_date']}")
        c[2].metric(f"{t} return", fmt_pct(perf["stock_return"]))
        c = st.columns(4)
        c[0].metric(f"{bench} return (benchmark)", fmt_pct(perf["bench_return"]), help="Over the same days")
        c[1].metric(f"vs. {bench}", fmt_pct(perf["excess_return"]))
        sector_metrics(c[2:], perf, etf, enote)
        st.altair_chart(perf_chart(chart, t, bench, anchor["pitch_date"]), width="stretch")
        st.caption(f"Total return from the pitch date ({anchor['pitch_date']}) to the last trading day on Yahoo "
                   f"({perf['last_date']}); the benchmark and sector ETF over the same days.")
        last_px = s.get("final_price")  # Yahoo's adjusted close isn't the deal price, so only compare a typed one
    else:
        p0, p1 = anchor.get("price_at_pitch"), s.get("final_price")
        if not (p0 and p1):
            st.info(f"Yahoo no longer has {t}'s price history. To measure this pitch, add the **final price** "
                    "(deal price per share or last trade) under **No longer public** above, and the **price at pitch** "
                    "under Pitch details → *Correct the pitch details by hand*."
                    + ("" if p0 else " The price at pitch is blank.") + ("" if p1 else " The final price is blank."))
            return
        ret = p1 / p0 - 1
        bret, berr = c_period_return(bench, anchor["pitch_date"], end)
        sret, serr = c_period_return(etf, anchor["pitch_date"], end) if etf else (None, None)
        c = st.columns(4)
        c[0].metric("Price at pitch", fmt_price(p0), help="From the pitch (Pitch details)")
        c[1].metric("Final price", fmt_price(p1), help=f"{s['listing_status']} on {end}")
        c[2].metric(f"{t} return", fmt_pct(ret))
        c = st.columns(4)
        c[0].metric(f"{bench} return (benchmark)", fmt_pct(bret) if bret is not None else "n/a", help="Over the same days")
        c[1].metric(f"vs. {bench}", fmt_pct(ret - bret) if bret is not None else "n/a")
        sector_metrics(c[2:], {"stock_return": ret, "sector_return": sret}, etf, enote, serr)
        st.caption(f"Yahoo no longer has {t}'s price history, so this is the price return from the price at pitch to "
                   f"the final price (dividends not included); {bench}{' and ' + etf if etf else ''} from {anchor['pitch_date']} to {end}."
                   + (f" {berr}" if berr else ""))
        last_px = p1
    if anchor["price_target"] and last_px:
        st.caption(f"Pitch price target {fmt_price(anchor['price_target'], anchor['price_target_currency'])}: the final "
                   f"price was {fmt_pct(last_px / anchor['price_target'] - 1)} from it.")


def listing_banner(s) -> None:
    if not s.get("listing_status"):
        return
    bits = [f"**No longer public: {s['listing_status'].lower()}**" + (f" on {s['listing_date']}" if s.get("listing_date") else "")]
    if s.get("final_price"):
        bits.append(f"final price {fmt_price(s['final_price'], s.get('currency'))}")
    note = (s.get("listing_note") or "").strip()
    if note and note[-1] not in ".!?":
        note += "."
    st.info(", ".join(bits) + "." + (f" {note}" if note else "")
            + " Live Yahoo numbers are skipped; performance runs to the end date.", icon=":material/do_not_disturb_on:")


def listing_box(s) -> None:
    """Editors: mark the stock as no longer public, edit the details, or mark it public again."""
    t = s["ticker"]
    with st.popover("No longer public" + (" ✓" if s.get("listing_status") else "")):
        st.caption("For a stock that stopped trading: acquired, taken private, merged, delisted or bankrupt. Its "
                   "pitches stay in the library. The app stops asking Yahoo for live numbers and measures performance "
                   "from the pitch to the end date.")
        reasons = db.LISTING_REASONS
        why = st.selectbox("What happened", reasons, key=f"ls_why_{t}",
                           index=reasons.index(s["listing_status"]) if s.get("listing_status") in reasons else 0)
        a, b = st.columns(2)
        end = a.text_input("Last trading day (YYYY-MM-DD)", s.get("listing_date") or "", key=f"ls_date_{t}",
                           help="Deal close or delisting date.")
        fp = b.text_input("Final price per share", "" if s.get("final_price") is None else f"{s['final_price']:g}",
                          key=f"ls_px_{t}", help="Deal price (cash per share) or last trade. Used when Yahoo no "
                                                 "longer has the price history.")
        note = st.text_input("Note", s.get("listing_note") or "", key=f"ls_note_{t}",
                             placeholder="e.g. Acquired by Microsoft for $95 cash per share")
        c1, c2 = st.columns(2)
        if c1.button("Save", type="primary", key=f"ls_save_{t}"):
            try:
                fpv = float(fp.replace(",", "").replace("$", "")) if fp.strip() else None
                if end.strip():
                    dt.date.fromisoformat(end.strip())
            except ValueError:
                st.error("The date must be YYYY-MM-DD and the price a number.")
            else:
                db.set_listing(t, why, end.strip() or None, fpv, note.strip() or None)
                db.log(who(), "marked no longer public", t, " ".join(filter(None, [why, end.strip(), fp.strip()])))
                st.rerun()
        if s.get("listing_status") and c2.button("Still trading (undo)", key=f"ls_undo_{t}"):
            db.set_listing(t, None)
            db.log(who(), "marked public again", t)
            st.rerun()


def sector_etf_box(s, pitch_rows) -> None:
    """Editors: compare this stock with a different sector ETF than the Settings map gives (e.g. SMH for a chip maker)."""
    t = s["ticker"]
    own = db.stock_sector_etfs().get(t)
    original = [p for p in pitch_rows if p["kind"] == "pitch"]
    anchor = original[0] if original else (pitch_rows[0] if pitch_rows else None)
    mapped, why = db.sector_etf("", s.get("sector"), anchor.get("portfolio") if anchor else None, overrides={})
    with st.popover("Sector ETF" + (f": {own}" if own else "")):
        st.caption("Performance is also compared with an ETF for the stock's sector. "
                   + (f"From the sector map (Settings) this stock gets **{mapped}**. " if mapped else
                      f"The sector map gives none ({why}). ")
                   + "Enter a different Yahoo ticker to use for this stock only (e.g. SMH for a chip maker, KRE for a "
                     "regional bank), or leave it blank to use the map.")
        v = st.text_input("This stock's sector ETF", own or "", key=f"secetf_{t}", placeholder=mapped or "e.g. XLK")
        if st.button("Save", type="primary", key=f"secetf_save_{t}"):
            db.set_stock_sector_etf(t, v)
            db.log(who(), "set sector ETF", t, v.strip().upper() or f"back to map ({mapped})")
            st.rerun()


def episode(s, pitch_rows):
    t = s["ticker"]
    gone = bool(s.get("listing_status"))
    info, ierr = ({}, None) if gone else c_info(t)
    if ierr:
        st.warning(ierr)
    original = [p for p in pitch_rows if p["kind"] == "pitch"]
    anchor = original[0] if original else (pitch_rows[0] if pitch_rows else None)
    st.subheader("Performance from the pitch" + (" to the end date" if gone else ""))
    pfs = db.portfolios()
    if anchor and anchor["pitch_date"] and gone:
        ended_performance(s, anchor, pfs.get(anchor["portfolio"] or "", "ACWX"))
    elif anchor and anchor["pitch_date"]:
        bench = pfs.get(anchor["portfolio"] or "", "ACWX")
        etf, enote = sector_of(s, anchor)
        perf, chart, perr = c_perf(t, bench, anchor["pitch_date"], None, etf)
        if perr:
            st.warning(perr + (". If the stock was acquired, taken private or delisted, an editor can mark it "
                               "**No longer public** at the top of the page." if is_editor() else ""))
        else:
            c = st.columns(4)
            c[0].metric("Price at pitch date", fmt_price(perf["start_price"]), help=f"Close on {perf['start_date']}")
            c[1].metric("Latest price", fmt_price(perf["last_price"]), help=f"Close on {perf['last_date']}")
            c[2].metric(f"{t} return", fmt_pct(perf["stock_return"]))
            c = st.columns(4)
            c[0].metric(f"{bench} return (benchmark)", fmt_pct(perf["bench_return"]))
            c[1].metric(f"vs. {bench}", fmt_pct(perf["excess_return"]))
            sector_metrics(c[2:], perf, etf, enote)
            if anchor["price_target"]:
                upside = anchor["price_target"] / perf["last_price"] - 1
                st.caption(f"Pitch price target {fmt_price(anchor['price_target'], anchor['price_target_currency'])}: "
                           f"{fmt_pct(upside)} from the latest price (assumes the target is in the trading currency).")
            st.altair_chart(perf_chart(chart, t, bench, anchor["pitch_date"]), width="stretch")
            st.caption("Total return using Yahoo adjusted closes, from the first trading day on or after the pitch date "
                       f"({anchor['pitch_date']}). Benchmark: {bench} for the {anchor['portfolio']} "
                       f"{'competition' if db.is_competition(anchor['portfolio']) else 'portfolio'} (set in Settings). "
                       + (f"Sector: {etf} ({enote}; map in Settings, or set this stock's own under **Sector ETF**)."
                          if etf else f"No sector ETF ({enote})."))
    else:
        st.info("Add a pitch date (Pitch details tab) to see return since the pitch.")

    if gone:
        st.caption("Key numbers, quarterly results, live KPI values and news aren't shown: the stock no longer trades.")
        kpis = db.rows("SELECT k.*, i.type, i.title AS item_title FROM kpis k JOIN items i ON i.id=k.item_id "
                       "WHERE k.ticker=? ORDER BY i.type, i.id", (t,))
        if kpis:
            st.subheader("Thesis KPIs")
            st.dataframe(pd.DataFrame([{"For": f"{'Driver' if k['type'] == 'driver' else 'Risk'}: {k['item_title']}",
                                        "KPI": k["name"], "Good if": k["good_direction"], "Source": k["data_source"]}
                                       for k in kpis]), hide_index=True, width="stretch")
        return

    st.subheader("Key numbers now")
    if info:
        keys = ["share_price", "revenue_growth_yoy", "gross_margin", "operating_margin", "trailing_pe", "forward_pe", "ev_to_ebitda", "analyst_target"]
        cols = st.columns(4)
        for i, k in enumerate(keys):
            v, _ = market.measure(t, k, info=info)
            cols[i % 4].metric(market.metric_label(k), v or "n/a")
    else:
        q = c_quick(t)
        if q:
            cols = st.columns(len(q) if len(q) < 4 else 3)
            for i, (label, v) in enumerate(q.items()):
                cols[i % len(cols)].metric(label, v)
        else:
            st.caption("Yahoo isn't answering for this stock right now.")
        st.button("Try Yahoo again", key=f"retry_{t}", help="Yahoo sometimes throttles the server for a minute or two.")

    st.subheader("Recent results (quarterly)")
    res, rerr = c_results(t)
    if rerr:
        st.caption(rerr)
    else:
        st.dataframe(res, width="stretch")

    st.subheader("Thesis KPIs")
    kpis = db.rows("SELECT k.*, i.type, i.title AS item_title FROM kpis k JOIN items i ON i.id=k.item_id "
                   "WHERE k.ticker=? ORDER BY i.type, i.id", (t,))
    if kpis:
        out = []
        for k in kpis:
            v = ""
            if k["yahoo_metric"] and k["yahoo_metric"] != "none":
                v, err = c_measure(t, k["yahoo_metric"])
                v = v or f"({err})"
            out.append({"For": f"{'Driver' if k['type'] == 'driver' else 'Risk'}: {k['item_title']}", "KPI": k["name"],
                        "Good if": k["good_direction"], "Current (Yahoo)": v or "filings / news", "Source": k["data_source"]})
        st.dataframe(pd.DataFrame(out), hide_index=True, width="stretch")
    else:
        st.caption("No KPIs yet (they come from the AI pitch file).")

    st.subheader("Recent news")
    items = c_news(t)
    if not items:
        st.caption("No news from Yahoo Finance.")
    for n in items:
        st.markdown(f"- [{n['title']}]({n['url']}) · {n['publisher'] or ''} {n['date']}")


def peers_section(s):
    t = s["ticker"]
    in_lib = {x["ticker"] for x in db.all_stocks()}
    comps = [c for c in db.comps_for(t) if (c["peer_ticker"] or c["peer_name"])]
    st.subheader("From the pitch model's comps table")
    if not comps:
        st.caption("No comps table found in the pitch (or no AI pitch file imported yet).")
    for i, c in enumerate(comps):
        a, b = st.columns([4, 1])
        pt = c["peer_ticker"] or ""
        a.write(f"**{pt}** {c['peer_name'] or ''}" + ("  · 📚 pitched before" if pt in in_lib else ""))
        if pt in in_lib:
            with b:
                open_button(pt, key=f"pc_{i}")
    st.subheader(f"Same industry on Yahoo Finance ({s['industry'] or 'unknown'})")
    peers, perr = c_peers(s.get("industry_key"), t)
    if perr:
        st.caption(perr)
    comp_tickers = {c["peer_ticker"] for c in comps}
    for i, p in enumerate([p for p in peers if p["ticker"] not in comp_tickers]):
        a, b = st.columns([4, 1])
        a.write(f"**{p['ticker']}** {p['name'] or ''}" + ("  · 📚 pitched before" if p["ticker"] in in_lib else ""))
        if p["ticker"] in in_lib:
            with b:
                open_button(p["ticker"], key=f"py_{i}")
    pitched_same = [x for x in db.all_stocks() if x["industry"] and x["industry"] == s["industry"] and x["ticker"] != t]
    if pitched_same:
        st.subheader("Other pitched names in this industry")
        for i, x in enumerate(pitched_same):
            a, b = st.columns([4, 1])
            a.write(f"**{x['ticker']}** {x['name'] or ''}")
            with b:
                open_button(x["ticker"], key=f"pl_{i}")


def fund_chip(t: str) -> str:
    """'Held now' / 'Sold' / 'Not held' from the trading history (separate from the vote)."""
    fs = trading.fund_status(t)
    if not fs:
        return ""
    tone = {"Held now": "good", "Sold": "warn"}.get(fs["status"], "")
    return ui.chip(f"Fund: {fs['status']}", tone)


def fund_trading(t: str):
    """The stock's buys and sells from the FactSet holdings history (Library > Trading history)."""
    rows_ = trading.timeline(t)
    held = trading.held_tickers().get(t)
    if not rows_ and not held:
        return
    stt = trading.status()
    fs = trading.fund_status(t) or {}
    head = "Fund trading" + (f": {fs['status'].lower()} ({fs['detail']})" if fs else "")
    with st.expander(head, expanded=False):
        if rows_:
            st.dataframe(pd.DataFrame(rows_), hide_index=True, width="stretch")
        elif held:
            st.write(f"Held since before {stt['start'] or 'the trading data starts'}, with no trades since.")
        st.caption(f"Month-end FactSet holdings compared month to month (data {stt['start'] or '?'} to "
                   f"{stt['through'] or '?'}; holdings as of {stt['holdings_as_of'] or '?'}). The trade happened "
                   "sometime in the month shown.")


def page_stock():
    stocks = db.all_stocks()
    if not stocks:
        st.info("No stocks yet. Upload a pitch first.")
        return
    tickers = [x["ticker"] for x in stocks]
    cur = st.session_state.get("ticker") or tickers[0]
    if cur not in tickers:
        st.warning(f"{cur} is not in the library yet.")
        cur = tickers[0]
    i = tickers.index(cur)
    prev_t, next_t = tickers[i - 1], tickers[(i + 1) % len(tickers)]
    nav_prev, nav_pick, nav_next = st.columns([1, 6, 1], vertical_alignment="bottom")
    nav_prev.button(f"← {prev_t}", key="stock_prev", on_click=go_stock, args=(prev_t,), width="stretch",
                    help=f"Previous stock alphabetically: {prev_t}")
    nav_next.button(f"{next_t} →", key="stock_next", on_click=go_stock, args=(next_t,), width="stretch",
                    help=f"Next stock alphabetically: {next_t}")
    t = nav_pick.selectbox("Stock", tickers, index=i,
                           format_func=lambda x: f"{x} · {next((s['name'] for s in stocks if s['ticker'] == x), '') or ''}")
    st.session_state.ticker = t
    if st.query_params.get("ticker") != t:
        st.query_params["ticker"] = t
    s = db.stock(t)
    all_p = db.pitches_for(t)
    originals = [p for p in all_p if p["kind"] == "pitch"]
    revisits = [p for p in all_p if p["kind"] == "revisit"]

    latest = originals[0] if originals else (all_p[0] if all_p else None)
    chips = "".join(filter(None, [
        pf_chip(latest["portfolio"]) if latest else "",
        ui.added_chip(latest["added"], latest["kind"]) if latest and not db.is_competition(latest["portfolio"]) else "",
        ui.chip(f"{len(originals)} pitch{'es' if len(originals) != 1 else ''}", "accent"),
        ui.chip(f"{len(revisits)} revisit{'s' if len(revisits) != 1 else ''}", "warn") if revisits else "",
        ui.chip(db.listing_label(s), "bad") if s.get("listing_status") else "",
        fund_chip(t),
    ] + review_chips(t, s)))
    if not s.get("website") and not s.get("listing_status"):
        _inf, _ = c_info(t)
        if _inf.get("website"):
            db.set_website(t, _inf["website"])
            s["website"] = _inf["website"]
    st.markdown(f'<div style="display:flex;gap:14px;align-items:center;margin-top:4px">{ui.logo_img(c_logo(t, s.get("website")))}<div>'
                f'<div class="aim-eyebrow">{ui.esc(" · ".join(filter(None, [s["sector"], s["industry"], s["country"], s["currency"]])))}</div>'
                f'<h1 style="margin:2px 0 6px;display:flex;gap:10px;align-items:baseline;flex-wrap:wrap">'
                f'{ui.esc(s["name"] or t)} <span class="aim-tk" style="font-size:18px;color:var(--muted)">{ui.esc(t)}</span></h1></div></div>'
                f'<div class="aim-chips" style="margin-bottom:12px">{chips}</div>', unsafe_allow_html=True)
    listing_banner(s)
    review_banner(t, s)
    _miss = db.gaps().get(t)
    if _miss:
        st.warning("**Missing information:** " + ", ".join(_miss) + "."
                   + (" Fill company details with **Company details / logo**, pitch fields under Pitch details → "
                      "*Correct the pitch details by hand*, and drivers and risks by importing the AI pitch file."
                      if is_editor() else ""))

    if is_editor():
        with st.container(horizontal=True):
            with st.popover("Company details / logo"):
                st.caption("Fill in or fix the company's details. The logo comes from the ticker, or from the website's icon.")
                nm = st.text_input("Company name", s.get("name") or "", key=f"nm_{t}")
                sc = st.text_input("Sector", s.get("sector") or "", key=f"sc_{t}")
                ind = st.text_input("Industry", s.get("industry") or "", key=f"ind_{t}")
                web = st.text_input("Website", s.get("website") or "", placeholder="https://www.company.com", key=f"web_{t}")
                if st.button("Save details", key=f"websave_{t}"):
                    db.execute("UPDATE stocks SET name=?, sector=?, industry=?, website=? WHERE ticker=?",
                               (nm.strip() or None, sc.strip() or None, ind.strip() or None, web.strip() or None, t))
                    db.reindex_ticker(t)
                    db.log(who(), "edited company details", t, ", ".join(x for x in (nm, sc, ind, web) if x.strip()))
                    st.rerun()

            listing_box(s)
            sector_etf_box(s, all_p)

            with st.popover("Change ticker"):
                st.caption("For a company whose ticker changed (renamed, reclassified, moved exchange). Every pitch, "
                           "revisit, document, KPI and note moves to the new ticker. If the new ticker is already in the "
                           "library, the two are merged.")
                nt = st.text_input("New ticker (Yahoo format, e.g. META, 7203.T)", key=f"newtk_{t}").strip().upper()
                if nt and nt != t and db.stock(nt):
                    st.warning(f"{nt} is already in the library: {t}'s pitches will be merged into it.")
                if st.button("Change ticker", key=f"newtk_btn_{t}", disabled=not nt or nt == t, type="primary"):
                    try:
                        how = db.rename_ticker(t, nt)
                    except ValueError as e:
                        st.error(str(e))
                    else:
                        db.log(who(), "changed ticker", nt, f"{t} -> {nt}" + (" (merged)" if how == "merged" else ""))
                        st.session_state.ticker = nt
                        st.query_params["ticker"] = nt
                        st.cache_data.clear()
                        st.rerun()

    tabs = st.tabs(["Episode (now)", "Pitch details", "Drivers, risks & KPIs", "Original documents",
                    f"Revisits ({len(revisits)})", "Peers", "Similar theses"])
    with tabs[0]:
        episode(s, all_p)
        fund_trading(t)

    p = None
    if originals:
        if len(originals) > 1:
            pick = st.session_state.get(f"pick_{t}", 0)
        else:
            pick = 0
        p = originals[min(pick, len(originals) - 1)]
    with tabs[1]:
        pitch_history(t, all_p)
        if not originals:
            st.info("Only revisits on file for this stock. Upload the original pitch to see its details.")
        else:
            if len(originals) > 1:
                st.selectbox("This stock was pitched more than once. Show:", range(len(originals)), key=f"pick_{t}",
                             format_func=lambda i: f"{originals[i]['pitch_date'] or 'date unknown'} · "
                                                   f"{originals[i]['portfolio'] or 'portfolio unknown'} · "
                                                   f"{'competition' if db.is_competition(originals[i]['portfolio']) else vote_word(originals[i]['added'])}")
            pitch_details(p, s)
    with tabs[2]:
        if p:
            show_items(p, s)
        else:
            st.caption("No original pitch.")
    with tabs[3]:
        for op in originals:
            st.markdown(f"**Pitch of {op['pitch_date'] or 'unknown date'}**")
            doc_list(op)
    with tabs[4]:
        if not revisits:
            st.caption("No revisits yet. Add one from **Upload a pitch**, choosing *Revisit*.")
        for r in revisits:
            with st.container(border=True):
                st.markdown(f"**Revisit · {r['pitch_date'] or 'date unknown'}** · Rec: {r['recommendation'] or 'n/a'} · "
                            f"PT: {fmt_price(r['price_target'], r['price_target_currency'])} · Kept: {r['added'] or 'n/a'}")
                st.write(r["exec_summary"] or "_Not summarized yet._")
                doc_list(r)
                if st.toggle("Show details, drivers and risks from this revisit", key=f"rv_{r['id']}"):
                    pitch_details(r, s)
                    show_items(r, s)
    with tabs[5]:
        peers_section(s)
    with tabs[6]:
        similar_section(s)


def similar_section(s):
    """Other stocks pitched with the same driver types (store growth, macro tailwind, mispricing, ...)."""
    t = s["ticker"]
    mine = []
    for r in db.rows("SELECT themes FROM items WHERE ticker=? AND type='driver'", (t,)):
        mine += [x for x in themes.split(r["themes"]) if x not in mine]
    if not mine:
        st.info("This stock's drivers have no driver types yet. Import its AI pitch file, or set the types on the "
                "**Drivers, risks & KPIs** tab.")
        return
    st.markdown("This stock's driver types: " + " ".join(ui.chip(x, "accent") for x in mine), unsafe_allow_html=True)
    sim = db.similar_stocks(t)
    st.caption("Other pitched stocks with drivers of the same types, most in common first. "
               "Find more on **Search** with the Driver type filter.")
    if not sim:
        st.caption("No other pitched stock shares these driver types yet.")
    for i, d in enumerate(sim):
        with st.container(border=True):
            a, b = st.columns([6, 1], vertical_alignment="top")
            a.markdown(f'<div class="aim-title">{ui.logo_img(c_logo(d["ticker"], d.get("website")), small=True)}'
                       f'<span class="aim-tk">{ui.esc(d["ticker"])}</span><span>{ui.esc(d["name"] or "")}</span>'
                       f'<span class="aim-chips">{ui.added_chip(d["added"])}{"".join(ui.chip(x, "accent") for x in d["shared"])}</span></div>'
                       f'<div class="aim-snip">Drivers: {ui.esc("; ".join(d["drivers"][:4]))}</div>', unsafe_allow_html=True)
            with b:
                open_button(d["ticker"], key=f"sim_{t}_{i}", label="Open")


# ================================================================== UPLOAD (single)
def similar_stock_note(ticker: str, name: str | None, key: str) -> None:
    """Warn when a ticker that isn't in the library looks like a stock that is (other spelling, exchange or ticker),
    with a button to use the existing one instead."""
    if not ticker or db.stock(ticker):
        return
    for s_, why in db.lookalike_stocks(ticker, name):
        st.warning(f"Possible duplicate: **{s_['ticker']}** ({s_.get('name') or 'no name'}) is already in the library "
                   f"({why}). Use it instead unless this really is a different company.")
        st.button(f"Use {s_['ticker']} instead", key=f"{key}_use_{s_['ticker']}",
                  on_click=lambda t_=s_["ticker"]: st.session_state.update(up_ticker=t_))


def page_upload():
    st.header("Upload a pitch or a revisit")
    st.caption("Add the write-up, model and deck in any mix of PDF, Word, Excel and PowerPoint. "
               "Company name, sector and industry fill in from Yahoo Finance.")
    kind_lbl = st.radio("What are you uploading?", ["New pitch", "Revisit by the PM team"], horizontal=True)
    kind = "pitch" if kind_lbl == "New pitch" else "revisit"
    c1, c2 = st.columns([1, 2])
    ticker = c1.text_input("Ticker (Yahoo format, e.g. AAPL, 7203.T, SAP.DE)", key="up_ticker").strip().upper()
    profile = {}
    with c2:
        if ticker:
            existing = db.stock(ticker)
            if existing and existing.get("name"):
                profile = existing
                st.success(f"In the library: **{existing['name']}** · {existing['sector']} / {existing['industry']}")
            else:
                prof, err = c_lookup(ticker)
                if prof:
                    profile = prof
                    st.success(f"**{prof['name']}** · {prof['sector']} / {prof['industry']} · {prof['country']}")
                else:
                    st.warning(err + " You can type the details below.")
                if kind == "revisit":
                    st.info("This stock has no original pitch in the library yet; the revisit will still be filed under it.")
            similar_stock_note(ticker, profile.get("name"), "up")
    with st.expander("Override company name / sector / industry", expanded=bool(ticker) and not profile):
        o1, o2, o3 = st.columns(3)
        name = o1.text_input("Company name", profile.get("name") or "")
        sector = o2.text_input("Sector", profile.get("sector") or "")
        industry = o3.text_input("Industry", profile.get("industry") or "")

    c1, c2, c3 = st.columns(3)
    portfolio = c1.selectbox("Portfolio or competition", [AUTO_PF] + pf_options(), format_func=pf_label,
                             help="'From the AI file' uses the portfolio the chatbot found in the pitch; blank if it couldn't tell. "
                                  "Pick a 🏆 competition for a pitch made for a stock-pitch competition instead of a fund. "
                                  "Add a named competition (e.g. CFA Research Challenge 2025) in Settings.")
    known_date = c2.checkbox("I know the date", value=False,
                             help="If unticked, the date is taken from the AI pitch file.")
    pdate = c2.date_input("Pitch / revisit date", value=dt.date.today(), disabled=not known_date)
    if db.is_competition(portfolio):
        added = None
        c3.caption("**Competition pitch:** no fund vote is recorded. Performance is measured against the "
                   f"competition's benchmark ({db.competitions().get(portfolio)}).")
    else:
        added = c3.radio("Added to portfolio?" if kind == "pitch" else "Kept in portfolio after the revisit?",
                         ["Yes", "No", "Unknown"], horizontal=True,
                         help="Unknown: use when we don't know the outcome (e.g. old pitches).")

    files = st.file_uploader("Files", type=["pdf", "docx", "xlsx", "xlsm", "pptx"], accept_multiple_files=True)
    st.markdown("**AI pitch file** (drivers, risks, KPIs, catalysts, price target, comps). "
                "Optional now; you can import it later from the stock page.")
    with st.expander(f"How to make it: get the {'revisit' if kind == 'revisit' else 'pitch'} prompt"):
        prompt_box(kind, "up")
    ai_text, ai_name = ai_input("up")
    if ai_text.strip():
        chk, errs, wrn = aifile.read(ai_text, expect_ticker=ticker or None, expect_kind=kind)
        if errs:
            show_result(errs, [])
        else:
            st.success(f"AI pitch file looks good: {len(chk['drivers'])} drivers, {len(chk['risks'])} risks, "
                       f"price target {fmt_price(chk['price_target'], chk['price_target_currency'])}.")
    the_date = pdate.isoformat() if known_date else None
    if not the_date and ai_text.strip() and not errs:
        the_date = chk.get("pitch_date") or None
    dup = ingest.find_pitch(ticker, kind, the_date) if ticker and the_date else None
    to_existing = False
    if dup:
        st.warning(f"**{ticker} already has a {kind} dated {the_date}** in the library "
                   f"({len(db.documents(dup['id']))} file(s), portfolio {dup['portfolio'] or 'blank'}).")
        to_existing = st.radio("What should happen?", ["Add these files to the existing one and fill in its blank fields", "Save as a separate "
                               + kind + " anyway"], key="up_dup").startswith("Add")
    if st.button("Save to library", type="primary", disabled=not (ticker and files)):
        stock, err = ingest.ensure_stock(ticker, {"name": name, "sector": sector, "industry": industry})
        with st.spinner("Reading files…"):
            if to_existing:
                pid = dup["id"]
                warns = ingest.add_files(pid, [(f.name, f.getvalue()) for f in files])
                filled, conflicts = ingest.fill_blanks(pid, portfolio=None if portfolio == AUTO_PF else portfolio,
                                                       added=added)
                st.info("Added to the existing " + kind + ": " + ingest.merge_note(filled, conflicts) + ".")
            else:
                pid, warns = ingest.add_pitch(ticker, kind, None if portfolio == AUTO_PF else portfolio,
                                              the_date if known_date else None, added,
                                              [(f.name, f.getvalue()) for f in files])
        for w in warns:
            st.warning(w)
        db.log(who(), f"uploaded {kind}" + (" (added to existing)" if to_existing else ""), ticker,
               f"{len(files)} file(s), portfolio {portfolio}, added {added or 'n/a'}")
        if ai_text.strip():
            errs, wrn = ingest.import_ai_file(pid, ai_text, ai_name, fill_only=to_existing)
            if errs:
                show_result(errs, wrn)
                st.warning("The documents are saved. Fix the AI pitch file and import it from the stock page.")
            else:
                show_result([], wrn)
                st.success("Saved with the AI pitch file.")
        else:
            st.success("Saved. Import the AI pitch file later from the stock page (Pitch details tab).")
        open_button(ticker, key="up_open", label=f"Open {ticker}")


# ================================================================== BULK UPLOAD
def _combined_dup_note(t: str, company: str | None, kind: str, date: str | None) -> str:
    if not t:
        return ""
    ex = ingest.find_pitch(t, kind, date or None)
    if ex:
        return f"Yes: will add to the existing {kind} ({ex['pitch_date'] or 'undated'}) and fill its blanks"
    sim = [] if db.stock(t) else db.lookalike_stocks(t, company)
    if sim:
        return "Looks like " + ", ".join(f"{s_['ticker']} ({why})" for s_, why in sim) + ": change the ticker if same"
    return "Existing stock, new " + kind if db.stock(t) else "New stock"


def _comb_match(raw: dict, ai_name: str, names: list[str]) -> str:
    """Which combined file an AI entry belongs to. Tries, in order: the entry's "combined_file", the AI file's own
    name (one reply per combined file, e.g. Spring2016.json for Spring2016.pdf), the entry's files_read and cited
    source files, and finally the only file if there is just one. Returns "" if it can't tell."""
    if len(names) == 1:
        return names[0]

    def base(s: str) -> str:
        return Path(str(s or "")).name.lower()

    def stem(s: str) -> str:
        return re.sub(r"[^a-z0-9]+", "", Path(base(s)).stem)

    by_base = {base(n): n for n in names}
    by_stem = {stem(n): n for n in names}
    cf = raw.get("combined_file")
    if cf and (base(cf) in by_base or stem(cf) in by_stem):
        return by_base.get(base(cf)) or by_stem[stem(cf)]
    s_ai = re.sub(r"(bulk|aim|ai|reply|json)+$", "", stem(ai_name)) or stem(ai_name)
    for s_, n in by_stem.items():
        if s_ai and (s_ai == s_ or s_ai.startswith(s_) or s_.startswith(s_ai)):
            return n
    cited = [str(f) for f in (raw.get("files_read") or []) if f]
    for k in ("drivers", "risks", "catalysts"):
        cited += [str(it.get("source_file")) for it in (raw.get(k) or []) if isinstance(it, dict) and it.get("source_file")]
    hits = {by_base.get(base(c)) or by_stem.get(stem(c)) for c in cited} - {None}
    return hits.pop() if len(hits) == 1 else ""


def page_combined():
    """Combined write-ups: PDFs (or Word files) each holding several pitches, e.g. a semester's Equity Fund Reports.
    One file, several files, or a .zip of them."""
    st.caption("For files that hold several pitches each (e.g. a semester's *Equity Fund Reports* PDF). Upload one, "
               "several, or a **.zip** of them. The library splits each file so every stock gets only its own pages "
               "as its original document.")
    st.markdown("**1. Upload the combined file(s)**")
    ups = st.file_uploader("Combined write-ups (.pdf, .docx, or a .zip of them)", type=["pdf", "docx", "zip"],
                           accept_multiple_files=True, key="comb_file")
    st.markdown("**2. Make the AI file:** attach the combined file(s) (or the .zip) to a new chat in your chatbot with the "
                "bulk prompt below. It returns one entry per stock, with each stock's file and pages. For many files you "
                "can also do one chat per file and upload every reply.")
    with st.expander("✨ Bulk prompt"):
        prompt_box("bulk", "comb_pg")
    ais = st.file_uploader("**3. Upload the chatbot's reply** (.json or .txt; one reply for everything, or one per file)",
                           type=["json", "txt"], accept_multiple_files=True, key="comb_ai")
    if not ups:
        return
    problems: list[str] = []
    items = ingest.expand_uploads([(u.name, u.getvalue()) for u in ups], problems)
    for p in problems:
        st.error(p)
    files: dict[str, bytes] = {}
    ai_items = [(a.name, a.getvalue()) for a in (ais or [])]
    for name, data in items:
        ext = Path(name).suffix.lower()
        if ext in (".pdf", ".docx"):
            files[Path(name).name if Path(name).name not in files else name] = data
        elif aifile.looks_like_ai_file(name, data) or (ext == ".json" and b"aim-bulk-v1" in data[:200000]):
            ai_items.append((name, data))  # a reply saved inside the zip
    skipped = [Path(n).name for n, _ in items if Path(n).suffix.lower() not in (".pdf", ".docx", ".json", ".txt")]
    if skipped:
        st.info("Not combined write-ups, so left out: " + ", ".join(skipped) + ". Use *Separate files for each pitch* for those.")
    if not files:
        st.warning("No PDF or Word file found in the upload.")
        return
    names = list(files)
    n_pages = {n: (split.page_count(d) if n.lower().endswith(".pdf") else 0) for n, d in files.items()}
    if len(names) > 1:
        st.caption(f"{len(names)} combined files: " + ", ".join(f"{n} ({n_pages[n]} pages)" if n_pages[n] else n
                                                               for n in names))
    if not ai_items:
        return
    entries = []  # (out, errors, warnings, raw, file name)
    for ai_name, ai_data in ai_items:
        ents, errs, notes = aifile.read_many(aifile.decode(ai_data))
        if errs:
            show_result([f"{ai_name}: {e}" for e in errs], [])
            continue
        for n in notes:
            st.info(f"{ai_name}: {n}" if len(ai_items) > 1 else n)
        entries += [(o, e, w, raw, _comb_match(raw, ai_name, names)) for o, e, w, raw in ents]
    if not entries:
        return
    pfs = list(db.portfolios())
    rows = []
    for out, e, w, raw, fn in entries:
        t = (raw.get("ticker") or "").strip().upper()
        rows.append({"Import": not e and bool(fn), "Ticker": t, "Company": raw.get("company") or "",
                     "Type": raw.get("kind") or "pitch", "Date": raw.get("pitch_date") or "",
                     "File": fn, "Pages": str(raw.get("pages") or ""),
                     "Fund named in file": raw.get("fund_named") or "",
                     "Portfolio": (out or {}).get("portfolio") or "",
                     "Added?": "Unknown", "Check": " ".join(e) if e else (" ".join(w) if w else "OK"),
                     "Already in library?": _combined_dup_note(t, raw.get("company"), raw.get("kind") or "pitch",
                                                               raw.get("pitch_date"))})
    total = sum(n_pages.values())
    st.markdown(f"**4. Check the {len(rows)} pitches found**"
                + (f" (in {len(names)} files)" if len(names) > 1 else (f" (the file has {total} pages)" if total else "")))
    st.caption("Set the portfolio and the vote for each one. The write-ups don't record whether a stock got in, "
               "so 'Added?' says Unknown until you change it. 'Pages' is the range inside that row's file (the cover is page 1).")
    unmatched = sum(1 for r in rows if not r["File"])
    if unmatched:
        st.warning(f"{unmatched} pitch(es) could not be matched to a file. Pick the file in the 'File' column, then tick Import.")
    key = "comb_tbl_" + hashlib.md5("|".join(names + [n for n, _ in ai_items]).encode()).hexdigest()[:10]
    edited = st.data_editor(
        pd.DataFrame(rows), hide_index=True, width="stretch", key=key,
        disabled=["Check", "Fund named in file", "Already in library?"],
        column_config={
            "Import": st.column_config.CheckboxColumn(width="small"),
            "Type": st.column_config.SelectboxColumn(options=["pitch", "revisit"], width="small"),
            "File": st.column_config.SelectboxColumn(options=[""] + names, width="medium"),
            "Portfolio": st.column_config.SelectboxColumn(options=[""] + pfs),
            "Added?": st.column_config.SelectboxColumn(options=["Unknown", "Yes", "No"], width="small", required=True),
            "Check": st.column_config.TextColumn(width="large"),
            "Already in library?": st.column_config.TextColumn(width="medium"),
        })
    bad, nofile = [], []
    for _, r in edited.iterrows():
        if not r["Import"]:
            continue
        if r["File"] not in files:
            nofile.append(r["Ticker"])
        elif r["File"].lower().endswith(".pdf") and not split.parse_pages(r["Pages"], n_pages[r["File"]]):
            bad.append(r["Ticker"])
    if nofile:
        st.warning("No file picked for: " + ", ".join(nofile) + ". They will be skipped.")
    if bad:
        st.warning("No usable page range for: " + ", ".join(bad) + ". They will get their whole file.")
    if not st.button("Create these pitches", type="primary"):
        return
    log = []
    with db.deferred_push():
        for i, (_, r) in enumerate(edited.iterrows()):
            t = (r["Ticker"] or "").strip().upper()
            fn = r["File"]
            if not r["Import"] or not t or i >= len(entries) or fn not in files:
                continue
            data = files[fn]
            stem = Path(fn).stem
            out, _, _, raw, _ = entries[i]  # by row, so a stock that appears twice keeps both entries
            raw = dict(raw, ticker=t, kind=r["Type"], pitch_date=r["Date"] or None,
                       portfolio=r["Portfolio"] or raw.get("portfolio"))
            date = r["Date"] or None
            piece, note = (split.pdf_pages(data, r["Pages"]) if fn.lower().endswith(".pdf") else (None, "not a PDF"))
            fname = f"{t}_{date or 'undated'}_{stem}.pdf" if piece else Path(fn).name
            ingest.ensure_stock(t, {"name": raw.get("company"), "sector": raw.get("sector"), "industry": raw.get("industry")},
                                only_blank=True)
            existing = ingest.find_pitch(t, r["Type"], date)
            merged = ""
            if existing:
                pid = existing["id"]
                ingest.add_files(pid, [(fname, piece or data)])
                merged = " · " + ingest.merge_note(*ingest.fill_blanks(pid, portfolio=r["Portfolio"] or None,
                                                                       added=r["Added?"]))
            else:
                pid, _ = ingest.add_pitch(t, r["Type"], r["Portfolio"] or None, date, r["Added?"] or None,
                                          [(fname, piece or data)])
            e2, w2 = ingest.import_ai_file(pid, json.dumps(raw), f"{t}_ai_from_{stem}.json", fill_only=bool(existing))
            db.log(who(), "imported from combined write-up", t, f"{Path(fn).name} ({note})")
            log.append((("❌ " if e2 else "✅ ") + f"{t} {r['Type']} {date or ''}"
                        + (f" ({Path(fn).name})" if len(names) > 1 else "") + ": "
                        + (" ".join(e2) if e2 else ("added to the existing pitch" + merged if existing else "created"))
                        + (f" · {note}" if piece else " · whole file attached"), w2))
    for line, notes_ in log:
        st.write(line)
        if notes_:
            with st.expander(f"{len(notes_)} note(s) to check"):
                st.markdown("\n".join(f"- {n}" for n in notes_))
    st.success("Done. Open each stock from Search to check it.")


def page_bulk():
    st.header("Bulk upload")
    mode = st.segmented_control("What are you uploading?", ["Separate files for each pitch", "A combined write-up (several pitches in one file)"],
                                default="Separate files for each pitch", key="bulk_mode")
    if mode and mode.startswith("A combined"):
        page_combined()
        return
    st.caption("Load the pitch history, or add new material to stocks already in the library. "
               "Upload loose files, .zip archives (folders inside are kept) or a whole folder. The ticker and date "
               "are read from file and folder names, e.g. `NVDA/2024-03-15/writeup.pdf` or `NVDA_2024-03-15_deck.pptx`. "
               "Check the table, fix anything wrong, then import. Files with the same ticker, type and date become one pitch. "
               "AI pitch files (.json from the prompt) can go in the same batch: they are matched to their pitch by ticker, type and date.")
    with st.expander("✨ Make the AI pitch files for the whole batch in one chat (bulk prompt)"):
        prompt_box("bulk", "bulk_pg")
    c1, c2, c3 = st.columns(3)
    batch_pf = c1.selectbox("Portfolio for this batch", [AUTO_PF] + list(db.portfolios()),
                            help="'From the AI file' fills each pitch's portfolio from its AI pitch file (blank if unclear).")
    batch_kind = c2.selectbox("Type for this batch", ["pitch", "revisit"],
                              help="Files whose path contains 'revisit' are marked as revisits automatically.")
    batch_added = c3.selectbox("Added (default)", ["Yes", "No", "Unknown"])

    sources = ["Files or .zip", "A folder (browse)"] + ([] if cloud.enabled() else ["A folder path on this computer"])
    src = st.radio("Source", sources, horizontal=True)
    raw: list[tuple[str, bytes]] = []
    if src == "Files or .zip":
        ups = st.file_uploader("Files or zips", type=["pdf", "docx", "xlsx", "xlsm", "pptx", "zip", "json", "txt"],
                               accept_multiple_files=True, key="bulk_files")
        raw = [(f.name, f.getvalue()) for f in ups or []]
    elif src == "A folder (browse)":
        ups = st.file_uploader("Folder", type=["pdf", "docx", "xlsx", "xlsm", "pptx", "zip", "json", "txt"],
                               accept_multiple_files="directory", key="bulk_dir")
        raw = [(f.name, f.getvalue()) for f in ups or []]
    else:
        folder = st.text_input("Folder path", placeholder="e.g. C:/Users/you/Documents/AIM Pitches or ~/AIM Pitches",
                               help="Best for large histories: no upload size limit. Subfolders are included.")
        if folder:
            if not Path(folder).expanduser().is_dir():
                st.error("That folder does not exist on this computer.")
            else:
                with st.spinner("Reading folder…"):
                    raw = [(n, d) for n, d in ingest.read_local_folder(folder)]
    zip_problems: list[str] = []
    files = ingest.expand_uploads(raw, zip_problems)
    for msg in zip_problems:
        st.error(msg)
    ai_files = [(n, d) for n, d in files if aifile.looks_like_ai_file(n, d)]
    files = [(n, d) for n, d in files if not aifile.looks_like_ai_file(n, d) and not n.lower().endswith((".json", ".txt"))]
    if ai_files:
        st.write(f"**{len(ai_files)}** AI pitch file(s) found; they are imported after the documents.")
    if not files and not ai_files:
        return
    if not files:
        if st.button("Import the AI pitch files", type="primary"):
            for line in import_many_ai_files(ai_files):
                st.write(line)
        return
    st.write(f"**{len(files)}** supported file(s) found.")
    data_by_path = {}
    for name, data in files:
        data_by_path[name] = data
    df = pd.DataFrame([{
        "file": name, "ticker": ingest.guess_ticker(name), "type": ingest.guess_kind(name) or batch_kind,
        "portfolio": batch_pf, "date": ingest.guess_date(name) or "", "added": batch_added,
    } for name in data_by_path])
    edited = st.data_editor(
        df, hide_index=True, width="stretch", disabled=["file"],
        column_config={
            "type": st.column_config.SelectboxColumn(options=["pitch", "revisit"]),
            "portfolio": st.column_config.SelectboxColumn(options=[AUTO_PF] + list(db.portfolios())),
            "added": st.column_config.SelectboxColumn(options=["Yes", "No", "Unknown"]),
            "date": st.column_config.TextColumn(help="YYYY-MM-DD, or blank to read it from the pitch"),
        })
    merge = st.checkbox("If the stock already has a matching pitch (same ticker, type and date, or its only undated "
                        "original pitch), add these files to it instead of creating a new one", value=True)
    missing = edited[edited["ticker"].fillna("").str.strip() == ""]
    if len(missing):
        st.warning(f"{len(missing)} file(s) have no ticker; fill them in before importing.")
    bad_dates = [d for d in edited["date"].fillna("") if d and not _is_date(d)]
    if bad_dates:
        st.warning(f"Fix these dates (use YYYY-MM-DD): {', '.join(sorted(set(bad_dates)))}")
    dup_lines = bulk_duplicate_check(edited.fillna(""), merge)
    if dup_lines:
        with st.expander(f"⚠️ Duplicate check: {len(dup_lines)} thing(s) to look at", expanded=True):
            st.markdown("\n".join(f"- {x}" for x in dup_lines))
    if st.button("Import", type="primary", disabled=bool(len(missing) or bad_dates) or (edited.empty and not ai_files)):
        edited = edited.fillna("")
        edited["ticker"] = edited["ticker"].astype(str).str.strip().str.upper()
        edited["date"] = edited["date"].astype(str).str.strip()
        # One pitch per stock, type and date: files of the same pitch stay together even if their rows differ
        # in portfolio or vote (the first non-blank value wins).
        groups = edited.groupby(["ticker", "type", "date"], dropna=False, sort=False)
        bar = st.progress(0.0)
        log, merged_ids = [], set()
        for n, ((tk, kind, date), g) in enumerate(groups, start=1):
            pf = next((x for x in g["portfolio"] if x and x != AUTO_PF), AUTO_PF)
            added = next((x for x in g["added"] if x in ("Yes", "No")), next((x for x in g["added"] if x), ""))
            _, err = ingest.ensure_stock(tk)
            if err:
                log.append(f"⚠️ {tk}: {err}")
            files_g = [(fn, data_by_path[fn]) for fn in g["file"]]
            existing = ingest.find_pitch(tk, kind, date or None) if merge else None
            if existing:
                pid = existing["id"]
                merged_ids.add(pid)
                warns = ingest.add_files(pid, files_g)
                note = ingest.merge_note(*ingest.fill_blanks(pid, portfolio=None if pf in (AUTO_PF, "") else pf,
                                                             added=added, pitch_date=date or None))
                msg = (f"added {len(g)} file(s) to the existing {kind} of {existing['pitch_date'] or 'unknown date'}"
                       f" ({note})")
            else:
                pid, warns = ingest.add_pitch(tk, kind, None if pf in (AUTO_PF, "") else pf, date or None, added or None, files_g)
                msg = f"new {kind} with {len(g)} file(s)"
            log += [f"⚠️ {tk}: {w}" for w in warns]
            log.append(f"✅ {tk}: {msg}")
            bar.progress(n / max(len(groups), 1))
        st.success(f"Done: {len(groups)} pitch(es) created or updated.")
        db.log(who(), "bulk upload", None, f"{len(groups)} pitch(es), {len(edited)} file(s)")
        log += import_many_ai_files(ai_files, fill_ids=merged_ids)
        for line in log:
            st.write(line)


def bulk_duplicate_check(edited: pd.DataFrame, merge: bool) -> list[str]:
    """What in a bulk-upload table would duplicate the library: tickers that look like a stock already in it under
    another ticker, and pitches that already exist (merged when the merge box is ticked, duplicated if not)."""
    out, seen = [], set()
    for _, r in edited.iterrows():
        tk = str(r["ticker"]).strip().upper()
        if not tk:
            continue
        if tk not in seen:
            seen.add(tk)
            for s_, why in ([] if db.stock(tk) else db.lookalike_stocks(tk)):
                out.append(f"**{tk}** looks like **{s_['ticker']}** ({s_.get('name') or 'no name'}), already in the "
                           f"library ({why}). Change the ticker to {s_['ticker']} in the table if it's the same company.")
        key = (tk, r["type"], str(r["date"]).strip())
        if key in seen:
            continue
        seen.add(key)
        ex = ingest.find_pitch(tk, r["type"], key[2] or None)
        if ex:
            when = ex["pitch_date"] or "undated"
            out.append(f"**{tk}** already has a {r['type']} ({when}): " + (
                "these files will be **added to it** and its blank fields filled in (existing values are kept)." if merge else
                "the merge box is off, so a **second copy** will be created."))
    return out


def import_many_ai_files(ai_files: list[tuple[str, bytes]], fill_ids: set | None = None) -> list[str]:
    """Match each AI pitch file (or each entry of a bulk file) to its pitch by ticker, type and date and import it.
    For pitches in fill_ids (already in the library before a bulk upload merged into them), only blank fields are
    filled. Returns log lines."""
    log = []
    for name, data in ai_files:
        entries, errs, notes = aifile.read_many(aifile.decode(data))
        if errs:
            log.append(f"❌ {name}: " + " ".join(errs))
            continue
        for n in notes:
            log.append(f"ℹ️ {name}: {n}")
        for out, errs, _, raw in entries:
            label = f"{name} · {raw.get('ticker') or '?'} {raw.get('kind') or ''} {raw.get('pitch_date') or ''}".strip()
            if errs:
                log.append(f"❌ {label}: " + " ".join(errs))
                continue
            p, why = ingest.match_ai_file(out)
            if not p:
                log.append(f"❌ {label}: {why}")
                continue
            errs, wrn = ingest.import_ai_file(p["id"], json.dumps(raw), name, fill_only=p["id"] in (fill_ids or ()))
            if errs:
                log.append(f"❌ {label}: " + " ".join(errs))
            else:
                log.append(f"✅ {label} → {p['ticker']} {p['kind']} {p['pitch_date'] or ''}"
                           + (f" ({len(wrn)} note(s): " + " ".join(wrn) + ")" if wrn else ""))
    return log


def _is_date(x: str) -> bool:
    try:
        dt.date.fromisoformat(x.strip())
        return True
    except ValueError:
        return False


# ================================================================== LIBRARY
def page_library():
    st.header("Library")
    stocks = db.all_stocks()
    if not stocks:
        st.info("Empty. Upload a pitch first.")
        return
    names = (["Stocks", "Trading history", "Bulk edit pitches", "Auto-fill missing info", "Possible duplicates",
              "No longer public", "Import AI files"] if is_editor() else ["Stocks", "Trading history"])
    tabs = st.tabs(names)
    with tabs[0]:
        blanks = db.gaps()
        df = pd.DataFrame(stocks)[["ticker", "name", "sector", "industry", "portfolios", "n_original", "n_pitches", "last_date"]]
        df["n_original"] = df["n_original"].fillna(0).astype(int)
        df["missing"] = [", ".join(blanks.get(t_, [])) for t_ in df["ticker"]]
        df["status"] = [db.listing_label(s_) or "Trading" for s_ in stocks]
        fstat = trading.fund_status_all()
        df["fund"] = [fstat.get(t_, {}).get("status", "") for t_ in df["ticker"]]
        df.columns = ["Ticker", "Company", "Sector", "Industry", "Portfolio(s)", "Times pitched", "Pitches + revisits",
                      "Latest date", "Missing information", "Status", "Fund status"]
        if not fstat:
            df = df.drop(columns=["Fund status"])
        pdates = db.rows("SELECT ticker, pitch_date FROM pitches")
        f1, f2 = st.columns([1.4, 2])
        lterms = f1.multiselect("Pitched in", trends.term_options([r_["pitch_date"] for r_ in pdates]), key="lib_terms",
                                placeholder="Any semester / school year",
                                help="Only stocks with a pitch or revisit dated in one of these. Fall = Aug to Dec, "
                                     "Spring = Jan to Jul; Unknown = a pitch with no date.")
        if lterms:
            keep_t = {r_["ticker"] for r_ in pdates if trends.in_terms(r_["pitch_date"], lterms)}
            df = df[df["Ticker"].isin(keep_t)]
        with f2:
            st.write("")
            if st.toggle(f"Only stocks with missing information ({len(blanks)})", key="lib_blank"):
                df = df[df["Missing information"] != ""]
        st.caption("Click a column header to sort.")
        st.dataframe(df, hide_index=True, width="stretch")
        c1, c2 = st.columns([3, 1])
        t = c1.selectbox("Open a stock", [s_["ticker"] for s_ in stocks])
        with c2:
            st.write("")
            open_button(t, key="lib_open", label="Open")
        pending = db.rows("SELECT p.id, p.ticker, p.kind, p.pitch_date FROM pitches p "
                          "WHERE extraction_status NOT IN ('done', 'skipped')")
        if pending:
            st.subheader(f"{len(pending)} pitch(es) without an AI pitch file")
            st.dataframe(pd.DataFrame(pending), hide_index=True)
    with tabs[1]:
        trading_tab()
    if not is_editor():
        st.caption("Editors can bulk edit pitches and import AI pitch files here.")
        return
    with tabs[2]:
        bulk_edit()
    with tabs[3]:
        auto_fill()
    with tabs[4]:
        duplicates_tab()
    with tabs[5]:
        not_public_tab()
    with tabs[6]:
        st.caption("Each file is matched to its pitch or revisit by ticker, type and date.")
        many = st.file_uploader("AI pitch files", type=["json", "txt"], accept_multiple_files=True, key="lib_ai")
        if st.button("Import them", disabled=not many):
            for line in import_many_ai_files([(f.name, f.getvalue()) for f in many]):
                st.write(line)
            db.log(who(), "imported AI pitch files (batch)", None, f"{len(many)} file(s)")


BULK_FIELDS = {  # label -> (column, choices or None for free text)
    "Vote (Added?)": ("added", ["Yes", "No", "Unknown"]),
    "Portfolio": ("portfolio", None),
    "Type": ("kind", ["pitch", "revisit"]),
    "Pitch date": ("pitch_date", None),
    "Recommendation": ("recommendation", None),
    "Analysts": ("analysts", None),
}


HELD_HELP = ("Reference only, not editable. Held now = in the portfolio today; Sold = held at some point since the "
             "trading data starts, not now; Not held = never held. From the trading history and FactSet holdings "
             "(Library > Trading history); without them, from the votes (Held now or Not held only).")


def _held_label(ticker: str, fstat: dict, held_now: dict) -> str:
    """Fund status for the bulk-edit table: Held now (portfolio) / Sold / Not held."""
    if ticker in held_now:
        return "Held now" + (f" ({held_now[ticker]})" if held_now[ticker] else "")
    if fstat:
        return fstat.get(ticker, {}).get("status", "") or "Not held"
    return "Not held"


def bulk_edit():
    """Edit many pitches at once: change cells in the table, or tick rows and set one field for all of them."""
    st.caption("Filter the list, then either select rows and set one field for all of them (or delete them), or "
               "switch to **Edit cells one by one**. Every change is logged under Activity.")
    if st.session_state.get("bd_msg"):
        st.success(st.session_state.pop("bd_msg"))
    pfs = pf_options()
    c1, c2, c3, c4 = st.columns([2, 1, 1, 1])
    q = c1.text_input("Filter by ticker or company", key="be_q")
    comps = db.competitions()
    f_pf = c2.selectbox("Portfolio", ["All", "(blank)"] + pfs + ([db.ALL_COMPETITIONS] if comps else []), key="be_pf",
                        format_func=pf_label)
    f_vote = c3.selectbox("Vote", ["All", "Yes", "No", "Unknown"], key="be_vote",
                          format_func=lambda k: {"Yes": "Added", "No": "Not added"}.get(k, k))
    f_kind = c4.selectbox("Type", ["All", "pitch", "revisit"], key="be_kind")
    rows = db.rows("""SELECT p.id, p.ticker, s.name, p.kind, p.pitch_date, p.portfolio, p.added, p.recommendation,
                             p.price_target, p.analysts FROM pitches p JOIN stocks s ON s.ticker = p.ticker
                      ORDER BY p.ticker, COALESCE(p.pitch_date, p.created_at)""")
    ql = q.strip().lower()
    rows = [r for r in rows if (not ql or ql in r["ticker"].lower() or ql in (r["name"] or "").lower())
            and (f_pf == "All" or (r["portfolio"] or "(blank)") == f_pf
                 or (f_pf == db.ALL_COMPETITIONS and r["portfolio"] in comps))
            and (f_vote == "All" or (r["added"] if r["added"] in ("Yes", "No") else "Unknown") == f_vote)
            and (f_kind == "All" or r["kind"] == f_kind)]
    f_terms = st.multiselect("Semester or school year", trends.term_options([r_["pitch_date"] for r_ in db.rows("SELECT pitch_date FROM pitches")]),
                             key="be_terms", placeholder="Any semester / school year", label_visibility="collapsed")
    rows = [r for r in rows if trends.in_terms(r["pitch_date"], f_terms)]
    if not rows:
        st.info("No pitches match.")
        return
    fstat = trading.fund_status_all()
    held_now = {h["ticker"]: h.get("portfolio") or "" for h in report.holdings()}
    orig = pd.DataFrame([{"Select": False, "id": r["id"], "Ticker": r["ticker"], "Company": r["name"] or "",
                          "Fund status": _held_label(r["ticker"], fstat, held_now),
                          "Type": r["kind"], "Pitch date": r["pitch_date"] or "", "Portfolio": r["portfolio"] or "",
                          "Added?": "n/a (competition)" if r["portfolio"] in comps else
                          (r["added"] if r["added"] in ("Yes", "No") else "Unknown"),
                          "Recommendation": r["recommendation"] or "",
                          "Price target": r["price_target"], "Analysts": r["analysts"] or ""} for r in rows])
    ids_sig = hashlib.md5(",".join(str(r["id"]) for r in rows).encode()).hexdigest()[:8]
    # The key changes whenever the rows shown change, so a selection made on an older table is never reused.
    key = f"be_tbl_{q}_{f_pf}_{f_vote}_{f_kind}_{'|'.join(f_terms)}_{ids_sig}_{st.session_state.get('be_ver', 0)}"
    mode = st.segmented_control("Mode", ["Select rows, then set a field", "Edit cells one by one"],
                                default="Select rows, then set a field", key="be_mode") or "Select rows, then set a field"
    shown = orig.drop(columns=["Select"])
    if mode.startswith("Select"):
        st.caption("Click a row's box to select it. **Shift-click** another to select everything in between; "
                   "the box in the header selects all rows shown.")
        ev = st.dataframe(shown, hide_index=True, width="stretch", key=key + "_sel", on_select="rerun",
                          selection_mode="multi-row", column_config={"id": None,
                                                                     "Fund status": st.column_config.TextColumn(help=HELD_HELP),
                                                                     "Price target": st.column_config.NumberColumn(format="%.2f")})
        sel = [int(shown.iloc[i]["id"]) for i in ev.selection.rows if 0 <= i < len(shown)]
        ed = orig
    else:
        ed = st.data_editor(shown, hide_index=True, width="stretch", key=key, disabled=["id", "Ticker", "Company", "Fund status"],
                            column_config={
                                "id": None,
                                "Fund status": st.column_config.TextColumn(help=HELD_HELP),
                                "Type": st.column_config.SelectboxColumn(options=["pitch", "revisit"], required=True),
                                "Portfolio": st.column_config.SelectboxColumn(options=[""] + pfs),
                                "Added?": st.column_config.SelectboxColumn(
                                    options=["Yes", "No", "Unknown", "n/a (competition)"], required=True),
                                "Price target": st.column_config.NumberColumn(format="%.2f"),
                            })
        sel = []
    st.caption(f"{len(rows)} pitch(es) shown" + (f", {len(sel)} selected." if mode.startswith("Select") else "."))
    if not mode.startswith("Select"):
        if st.button("Save table edits", type="primary"):
            _save_table_edits(orig, ed)
        return
    a, b, c = st.columns([1.3, 1.5, 1])
    field = a.selectbox("Set for selected rows", list(BULK_FIELDS), key="be_field")
    col, choices = BULK_FIELDS[field]
    if col == "portfolio":
        choices = pfs
    if choices:
        val = b.selectbox("Value", choices, key=f"be_val_{col}",
                          format_func=lambda k: {"Yes": "Added", "No": "Not added"}.get(k, k) if col == "added"
                          else pf_label(k) if col == "portfolio" else k)
    else:
        val = b.text_input("Value", key=f"be_val_{col}",
                           placeholder="YYYY-MM-DD" if col == "pitch_date" else "")
    with c:
        st.write("")
        go = st.button(f"Apply to {len(sel)} selected", disabled=not sel, type="primary")
    _bulk_delete(sel, rows)
    if go:
        if col == "pitch_date" and val.strip() and not _is_date(val):
            st.error("Pitch date must be YYYY-MM-DD.")
            return
        with db.deferred_push():
            for pid in sel:
                db.update_pitch(int(pid), **{col: (val.strip() if isinstance(val, str) else val) or None})
                db.reindex(int(pid))
            db.log(who(), "bulk edit", None, f"{field} = {val} on {len(sel)} pitch(es)")
        st.session_state.be_ver = st.session_state.get("be_ver", 0) + 1
        st.success(f"Set {field} to {val} on {len(sel)} pitch(es).")
        st.rerun()


def trading_tab():
    """What the funds actually bought, held and sold (FactSet holdings via the Trading History Explorer)."""
    stt = trading.status()
    st.caption("From month-end FactSet holdings, compared month to month by the AIM Trading History Explorer (another "
               "AIM 4330 group's Project 5). Only the month and the kind of trade are kept: no share counts, weights "
               "or prices (FactSet data is licensed). A trade shown for a month-end happened sometime during that "
               "month.")
    if stt["trades"] or stt["holdings"]:
        held_txt = ", ".join(f"{h['portfolio']} {h['n']}" for h in stt["holdings"]) or "none loaded"
        st.markdown(f"**Trades:** {stt['trades']} from {stt['start'] or '?'} to {stt['through'] or '?'}  \n"
                    f"**Held now** (as of {stt['holdings_as_of'] or '?'}): {held_txt}")
        if stt["stale"]:
            st.warning(f"The holdings files are more than {trading.STALE_DAYS} days old. An editor should load the "
                       "latest FactSet Weights exports.")
    else:
        st.info("No trading data yet." + (" Load it below." if is_editor() else " An editor loads it here."))
    st.caption("Fixed Income trades and rebalances have their own page: **Fixed Income** in the top bar.")
    if st.session_state.get("tr_msg"):
        st.success(st.session_state.pop("tr_msg"))
    for w_ in st.session_state.pop("tr_warn", []):
        st.warning(w_)

    views = ["Trades"]
    if is_editor():
        views = ["Load data", "Owned, not in library", "Votes from trades", "Matching"] + views
    view = st.radio("Show", views, horizontal=True, key="tr_view", label_visibility="collapsed")

    if view == "Load data":
        st.markdown("**1. Trades:** `Master_Trading_History.xlsx` (sheet *Adjusted trades*) or its trades CSV. "
                    "Replaces the trades of each portfolio in the file.")
        f = st.file_uploader("Trading history workbook or CSV", type=["xlsx", "csv"], key="tr_file")
        st.markdown("**2. Held now:** the latest FactSet *Weights* export for each portfolio (Small Cap, International, "
                    "Fixed Income). Names with a portfolio weight above 0 count as held; benchmark-only rows are "
                    "skipped. Add a Ticker column to the export if you can (names are matched otherwise). Replaces "
                    "that portfolio's holdings.")
        hf = st.file_uploader("FactSet Weights exports", type=["xlsx"], accept_multiple_files=True, key="tr_hold")
        if st.button("Load", type="primary", disabled=not (f or hf)):
            msgs = []
            with db.deferred_push():
                try:
                    if f:
                        r = trading.import_trades(trading.read_trades(f.name, f.getvalue()))
                        sk = ", ".join(f"{v} {k}" for k, v in r["skipped"].items())
                        msgs.append(f"{r['trades']} trades for {', '.join(r['portfolios'])}"
                                    + (f" (skipped {sk})" if sk else "")
                                    + (f"; {r['unmatched']} with no ticker, see Matching" if r["unmatched"] else ""))
                    for h_ in hf or []:
                        r = trading.import_holdings(trading.read_holdings(h_.name, h_.getvalue()))
                        msgs.append(f"{r['portfolio']}: {r['held']} held as of {r['as_of']}"
                                    + (f"; {len(r['unmatched'])} names not matched, see Matching" if r["unmatched"] else ""))
                        if r.get("warning"):
                            st.session_state.setdefault("tr_warn", []).append(r["warning"])
                    trading.rematch()
                except ValueError as e:
                    st.error(str(e))
                    msgs = []
            if msgs:
                db.log(who(), "loaded trading history", None, "; ".join(msgs))
                st.session_state.tr_msg = "Loaded. " + "; ".join(msgs) + "."
                st.cache_data.clear()
                st.rerun()
        on = db.get_settings("held_source").get("held_source", "trading") != "votes"
        new_on = st.toggle("Use the holdings files for the held list (Review flags, KPI report)", value=on,
                           key="tr_src", help="Off: a stock counts as held when its latest pitch was voted Added and "
                                              "no later revisit dropped it.")
        if new_on != on:
            db.set_settings({"held_source": "trading" if new_on else "votes"})
            st.rerun()

    elif view == "Owned, not in library":
        miss = trading.missing_from_library()
        st.caption("Stocks the funds hold today, or bought and later sold since the trading data starts, with no pitch "
                   "in the library. Everything the fund owned was pitched at some point, so each can be added as an "
                   "original pitch voted **Added**, with the date, analysts, target and files left blank (they show "
                   "up under missing information). Name, sector and industry come from Yahoo. Sector and other ETFs "
                   "are left unticked: they are rebalancing positions, not pitches.")
        if not miss:
            st.success("Every stock the funds owned is in the library.")
        else:
            df = pd.DataFrame(miss)
            df.insert(0, "Add", ~df["etf"])
            df["first_bought"] = df["first_bought"].fillna("before " + (trading.status()["start"] or "the data"))
            df["sold"] = df["sold"].fillna("")
            df["etf"] = df["etf"].map({True: "ETF", False: ""})
            only = st.radio("Show", ["All", "Held now", "Sold"], horizontal=True, key="tr_miss_f")
            if only != "All":
                df = df[df["status"] == only]
            ed = st.data_editor(df[["Add", "ticker", "security", "portfolio", "status", "etf", "first_bought", "sold"]],
                                hide_index=True, width="stretch", key=f"tr_miss_{only}",
                                disabled=["ticker", "security", "portfolio", "status", "etf", "first_bought", "sold"],
                                column_config={"ticker": "Ticker", "security": "Name (FactSet)", "portfolio": "Portfolio",
                                               "status": "Fund status", "etf": "Type",
                                               "first_bought": "Bought (month ending)", "sold": "Sold out (month ending)"})
            pick = [miss[i] for i in ed.index[ed["Add"]]]
            st.caption(f"{len(df)} shown, {len(pick)} ticked.")
            if st.button(f"Add {len(pick)} stock(s) to the library", type="primary", disabled=not pick):
                with st.spinner("Adding, with company details from Yahoo..."):
                    done = trading.add_missing(pick, who())
                trading.rematch()
                st.session_state.tr_msg = (f"Added {len(done)} stock(s) as Added pitches with blank details: "
                                           + ", ".join(done) + ".")
                st.cache_data.clear()
                st.rerun()

    elif view == "Votes from trades":
        sugg, conf = trading.review_votes()
        st.caption(f"A pitch counts as **Added** when the fund opened a new position in that portfolio within "
                   f"{trading.VOTE_WINDOW_DAYS // 30} months after the pitch, and **Not added** when it didn't (once "
                   f"the data covers those months). A pitch from before the data starts is Added if the stock was "
                   f"already held then. A revisit counts as **Dropped** if the stock was sold out within "
                   f"{trading.VOTE_WINDOW_DAYS // 30} months. Only Unknown or blank votes are filled; votes already "
                   f"recorded are never changed.")
        st.subheader(f"Suggested votes ({len(sugg)})")
        if sugg:
            df = pd.DataFrame(sugg)
            df.insert(0, "Save", True)
            df["suggest"] = [("Kept" if v == "Yes" else "Dropped") if k == "revisit" else
                             ("Added" if v == "Yes" else "Not added") for v, k in zip(df["suggest"], df["kind"])]
            ed = st.data_editor(df[["Save", "ticker", "name", "kind", "portfolio", "pitch_date", "vote", "suggest", "why"]],
                                hide_index=True, width="stretch", key="tr_sugg",
                                disabled=["ticker", "name", "kind", "portfolio", "pitch_date", "vote", "suggest", "why"],
                                column_config={"ticker": "Ticker", "name": "Company", "kind": "Type",
                                               "portfolio": "Portfolio", "pitch_date": "Date", "vote": "Vote now",
                                               "suggest": "From trades", "why": "Evidence"})
            pick = [sugg[i]["pitch_id"] for i in ed.index[ed["Save"]]]
            if st.button(f"Save {len(pick)} vote(s)", type="primary", disabled=not pick):
                n = trading.apply_votes(pick, sugg, who())
                st.session_state.tr_msg = f"Saved {n} vote(s) from the trading history."
                st.cache_data.clear()
                st.rerun()
        else:
            st.write("Nothing to fill.")
        st.subheader(f"Conflicts ({len(conf)})")
        st.caption("A recorded vote the trades disagree with. Nothing is changed: open the stock and fix the vote, "
                   "or leave it if the trades are misleading (a re-pitch, a buy for another reason).")
        if conf:
            st.dataframe(pd.DataFrame(conf)[["ticker", "name", "kind", "portfolio", "pitch_date", "vote", "suggest", "why"]]
                         .rename(columns={"ticker": "Ticker", "name": "Company", "kind": "Type", "portfolio": "Portfolio",
                                          "pitch_date": "Date", "vote": "Vote now", "suggest": "Trades say (Yes = added/kept)",
                                          "why": "Evidence"}), hide_index=True, width="stretch")
            c1, c2 = st.columns([3, 1])
            t_ = c1.selectbox("Open a stock", sorted({c_["ticker"] for c_ in conf}), key="tr_conf_open")
            with c2:
                st.write("")
                open_button(t_, key="tr_conf_btn", label="Open")

    elif view == "Matching":
        um = trading.unmatched()
        st.caption("FactSet rows with no ticker: old identifiers, SEDOL/CUSIP codes, or names in the holdings file "
                   "that aren't in the trades or the library. Type the Yahoo ticker (as in the library) and save; "
                   "leave blank to ignore. Old FactSet suffixes (SUPN.1) and library company names are matched "
                   "automatically.")
        if not um:
            st.success("Everything is matched.")
        else:
            df = pd.DataFrame(um)
            df["ticker"] = ""
            ed = st.data_editor(df[["where", "portfolio", "factset", "security", "rows", "ticker"]], hide_index=True,
                                width="stretch", key="tr_match",
                                disabled=["where", "portfolio", "factset", "security", "rows"],
                                column_config={"where": "From", "portfolio": "Portfolio", "factset": "FactSet ID",
                                               "security": "Name", "rows": "Rows", "ticker": "Ticker"})
            if st.button("Save matches", type="primary"):
                n = 0
                with db.deferred_push():
                    for i, r in ed.iterrows():
                        if str(r["ticker"]).strip():
                            trading.set_match(um[i]["key"], str(r["ticker"]))
                            n += 1
                st.session_state.tr_msg = f"Saved {n} match(es)."
                st.rerun()
        if st.button("Match everything again", help="After uploading new pitches or changing tickers."):
            n = trading.rematch()
            st.session_state.tr_msg = f"Re-matched: {n} row(s) changed."
            st.rerun()

    elif view == "Trades":
        tr = [r for r in trading.trades() if r["portfolio"] != trading.FIXED_INCOME]
        if not tr:
            st.write("No trades loaded.")
            return
        lib = {s_["ticker"] for s_ in db.all_stocks()}
        df = pd.DataFrame(tr)
        c1, c2, c3 = st.columns(3)
        ports = c1.multiselect("Portfolio", sorted(df["portfolio"].unique()), key="tr_ports", placeholder="All")
        acts = c2.multiselect("Trade", list(trading.ACTIONS.values()), key="tr_acts",
                              placeholder="All but small changes",
                              help="Small changes (under 2% of the position: reinvested distributions, fractional "
                                   "shares) are hidden unless picked here.")
        q = c3.text_input("Ticker or name", key="tr_q")
        df["Trade"] = df["action"].map(trading.ACTIONS)
        df["In library"] = df["ticker"].isin(lib).map({True: "Yes", False: ""})
        if ports:
            df = df[df["portfolio"].isin(ports)]
        if acts:
            df = df[df["Trade"].isin(acts)]
        else:
            df = df[df["action"] != "minor"]
        if q.strip():
            ql = q.strip().lower()
            df = df[df["ticker"].fillna("").str.lower().str.contains(ql, regex=False)
                    | df["security"].fillna("").str.lower().str.contains(ql, regex=False)]
        out = df[["date", "portfolio", "ticker", "security", "Trade", "In library", "note"]].sort_values(
            "date", ascending=False).rename(columns={"date": "Month ending", "portfolio": "Portfolio", "ticker": "Ticker",
                                                     "security": "Company", "note": "Note"})
        st.caption(f"{len(out)} trades. Click a column header to sort.")
        st.dataframe(out, hide_index=True, width="stretch")
        st.download_button("Download CSV", out.to_csv(index=False).encode(), "aim_trades.csv", "text/csv")



def _pct(x, signed: bool = True) -> str:
    return "" if x is None or pd.isna(x) else (f"{x * 100:+.1f}%" if signed else f"{x * 100:.1f}%")


FI_BLUE, FI_GOLD, FI_GREY = "#003366", "#C99700", "#9aa6b5"


def _axis(**kw):
    import altair as alt
    return alt.Axis(labelColor="#556275", titleColor="#556275", gridColor="#e6ebf1", **kw)


def page_fixed_income():
    """The Fixed Income fund on its own: holdings over time, rebalances, and both against its benchmark."""
    import altair as alt
    bench = fixedincome.benchmark()
    ui.page_head("Fixed Income",
                 f"The bond ETFs and funds the Fixed Income portfolio holds and its rebalances, measured against "
                 f"<b>{bench}</b>. These are changed in rebalances rather than pitched, so they are kept apart from "
                 f"the stock pitches, votes and review flags.", "Portfolio")
    tr = fixedincome.trades()
    hold = fixedincome.holdings_now()
    stt = trading.status()
    if not tr and not hold:
        st.info("No Fixed Income data yet. An editor loads it in Library > Trading history > Load data (the trading "
                "history workbook and the FactSet Weights exports).")
        return
    c1, c2 = st.columns([4, 1])
    c1.caption(f"Holdings as of {hold[0]['as_of'] if hold else '?'}; trades {stt['start'] or '?'} to "
               f"{stt['through'] or '?'} (month-end FactSet holdings). No weights are stored, so every figure is "
               f"equal-weighted. Changes under {trading.MINOR_PCT:g}% of a position (reinvested distributions) "
               f"aren't counted as rebalances.")
    if is_editor():
        with c2.popover(f"Benchmark: {bench}"):
            nb = st.text_input("Fixed Income benchmark ticker", value=bench, key="fi_bench")
            if st.button("Save", key="fi_bench_save") and nb.strip() and nb.strip().upper() != bench:
                fixedincome.set_benchmark(nb)
                st.rerun()

    rb0 = fixedincome.rebalances(None)
    k = st.columns(4)
    k[0].metric("Funds held now", len(hold))
    k[1].metric("Funds held since " + (stt["start"] or "")[:4], len({p_["ticker"] for p_ in fixedincome.periods_for_chart()}))
    k[2].metric("Rebalances", len(rb0))
    k[3].metric("Last rebalance", rb0[0]["date"] if rb0 else "none")

    # ---- holdings timeline (no prices needed)
    st.subheader("Holdings over time")
    per = fixedincome.periods_for_chart()
    if per:
        df = pd.DataFrame(per)
        df["Status"] = df["held"].map({True: "Held now", False: "Sold"})
        order = (df.sort_values(["held", "start"], ascending=[False, True])["ticker"].drop_duplicates().tolist())
        bars = alt.Chart(df).mark_bar(cornerRadius=3, height=14).encode(
            x=alt.X("start:T", title=None, axis=_axis(format="%Y", grid=True, tickCount="year")),
            x2="end:T",
            y=alt.Y("ticker:N", sort=order, title=None, axis=_axis(grid=False, labelOverlap=False)),
            color=alt.Color("Status:N", scale=alt.Scale(domain=["Held now", "Sold"], range=[FI_BLUE, FI_GREY]),
                            legend=alt.Legend(orient="top", title=None, labelColor="#14202e")),
            tooltip=[alt.Tooltip("ticker:N", title="Ticker"), alt.Tooltip("fund:N", title="Fund"),
                     alt.Tooltip("from_label:N", title="Held from"), alt.Tooltip("to_label:N", title="To")])
        rules = alt.Chart(pd.DataFrame({"date": [r["date"] for r in rb0]})).mark_rule(
            color=FI_GOLD, strokeDash=[4, 3], strokeWidth=1.5).encode(
            x="date:T", tooltip=[alt.Tooltip("date:T", title="Rebalance (month ending)", format="%b %Y")])
        st.altair_chart((rules + bars).properties(height=max(180, 26 * len(order))), use_container_width=True)
        st.caption(f"Each bar is a position, from the month-end it first shows to the month-end it is gone. Gold "
                   f"dashed lines are rebalance months. Positions held before {stt['start']} start at the left edge.")

    st.divider()
    close = None
    if st.toggle(f"Show returns vs. {bench} (downloads prices from Yahoo, a few seconds)", key="fi_perf"):
        tks, start = fixedincome.tickers_and_start()
        with st.spinner("Getting prices..."):
            close, err = _miss_ok(_perf_prices, tks, start)
        if err:
            st.warning(err)
    if close is None:
        st.caption("Turn on returns to see the portfolio, each fund and each rebalance against the benchmark.")
    else:
        cv = fixedincome.current_vs_bench(close)
        m = st.columns(len(cv))
        for i, (name, v) in enumerate(cv.items()):
            m[i].metric(f"{name}: today's funds vs. {bench}", _pct(v["excess"]) or "n/a",
                        help=f"Equal-weighted average of today's {v['n']} funds: {_pct(v['holdings'])}; "
                             f"{bench}: {_pct(v['bench'])}. As if today's funds were held the whole window.")

        st.subheader(f"Equal-weighted holdings vs. {bench}, indexed to 100")
        idx = fixedincome.portfolio_index(close)
        if idx is not None and not idx.empty:
            long = idx.reset_index().rename(columns={"index": "Date"})
            long = long.rename(columns={long.columns[0]: "Date"}).melt("Date", var_name="Series", value_name="Index")
            names = list(idx.columns)
            lo, hi = float(long["Index"].min()), float(long["Index"].max())
            pad = max((hi - lo) * 0.08, 1.0)
            line = alt.Chart(long).mark_line(strokeWidth=2).encode(
                x=alt.X("Date:T", title=None, axis=_axis(format="%b %Y", grid=False)),
                y=alt.Y("Index:Q", title="Indexed to 100", scale=alt.Scale(domain=[lo - pad, hi + pad], zero=False),
                        axis=_axis()),
                color=alt.Color("Series:N", scale=alt.Scale(domain=names, range=[FI_BLUE, FI_GOLD]),
                                legend=alt.Legend(orient="top", title=None, labelColor="#14202e", labelLimit=0)),
                tooltip=[alt.Tooltip("Date:T", format="%b %d, %Y"), "Series:N", alt.Tooltip("Index:Q", format=".1f")])
            rules = alt.Chart(pd.DataFrame({"date": [r["date"] for r in rb0]})).mark_rule(
                color=FI_GREY, strokeDash=[4, 3]).encode(x="date:T")
            st.altair_chart((rules + line).properties(height=320), use_container_width=True)
            last = idx.iloc[-1]
            st.caption(f"A reconstruction: an equal mix of whichever funds were held each day, not the portfolio's "
                       f"actual return (real weights differ). Since {stt['start']}: holdings "
                       f"{last.iloc[0] - 100:+.1f}%, {bench} {last.iloc[1] - 100:+.1f}%. Grey dashed lines are "
                       f"rebalances.")

    hp = fixedincome.holding_periods(close)
    cur = [r for r in hp if r["to"] == "held now"]
    st.subheader(f"Held now ({len(cur)})")
    if close is not None:
        bars = pd.DataFrame([{"Ticker": r["ticker"], "Fund": r["fund"], "vs": r["excess"], "From": r["from"],
                              "Result": "Ahead of " + bench if (r["excess"] or 0) >= 0 else "Behind " + bench}
                             for r in cur if r["excess"] is not None])
        if not bars.empty:
            ch = alt.Chart(bars).mark_bar(cornerRadius=3, height=16).encode(
                x=alt.X("vs:Q", title=f"Return minus {bench} since bought", axis=_axis(format="+%")),
                y=alt.Y("Ticker:N", sort="-x", title=None, axis=_axis(grid=False)),
                color=alt.Color("Result:N", scale=alt.Scale(domain=[f"Ahead of {bench}", f"Behind {bench}"],
                                                            range=[FI_BLUE, FI_GOLD]),
                                legend=alt.Legend(orient="top", title=None, labelColor="#14202e")),
                tooltip=["Ticker", "Fund", alt.Tooltip("From:N", title="Held from"),
                         alt.Tooltip("vs:Q", format="+.1%", title=f"vs. {bench}")])
            zero = alt.Chart(pd.DataFrame({"x": [0]})).mark_rule(color="#556275").encode(x="x:Q")
            st.altair_chart((ch + zero).properties(height=max(140, 30 * len(bars))), use_container_width=True)
    rows_ = [{"Ticker": r["ticker"], "Fund": r["fund"], "Held from (month ending)": r["from"],
              "Fund return": _pct(r["fund_ret"]), bench: _pct(r["bench_ret"]), f"vs. {bench}": _pct(r["excess"]),
              "Fund / yr": _pct(r["fund_ann"]), f"{bench} / yr": _pct(r["bench_ann"])} for r in cur]
    if rows_:
        df = pd.DataFrame(rows_)
        if close is None:
            df = df[["Ticker", "Fund", "Held from (month ending)"]]
        st.dataframe(df, hide_index=True, width="stretch")
    past = [r for r in hp if r["to"] != "held now"]
    if past:
        with st.expander(f"Sold funds ({len(past)})" + (": how they did while held" if close is not None else "")):
            df = pd.DataFrame([{"Ticker": r["ticker"], "Fund": r["fund"], "Held from": r["from"], "To": r["to"],
                                "Fund return": _pct(r["fund_ret"]), bench: _pct(r["bench_ret"]),
                                f"vs. {bench}": _pct(r["excess"])} for r in past])
            if close is None:
                df = df[["Ticker", "Fund", "Held from", "To"]]
            st.dataframe(df, hide_index=True, width="stretch")
            ex = [r["excess"] for r in past if r["excess"] is not None]
            if ex:
                st.caption(f"Average vs. {bench} while held: {_pct(sum(ex) / len(ex))} "
                           f"({sum(x > 0 for x in ex)} of {len(ex)} beat it).")

    rb = fixedincome.rebalances(close)
    st.subheader(f"Rebalances ({len(rb)})")
    if close is not None:
        edf = pd.DataFrame([{"Month": r["date"], "Edge": r["edge"], "Window": f"{r['months']} months",
                             "Changes": f"{r['buys']} buy/add, {r['sells']} sell/trim",
                             "Result": "Helped" if r["edge"] >= 0 else "Hurt"} for r in rb if r["edge"] is not None])
        if not edf.empty:
            ch = alt.Chart(edf).mark_bar(cornerRadius=3, size=36).encode(
                x=alt.X("Month:N", title="Rebalance (month ending)", sort=None, axis=_axis(labelAngle=0, grid=False)),
                y=alt.Y("Edge:Q", title=f"Edge vs. {bench}, next 12 months", axis=_axis(format="+%")),
                color=alt.Color("Result:N", scale=alt.Scale(domain=["Helped", "Hurt"], range=[FI_BLUE, FI_GOLD]),
                                legend=alt.Legend(orient="top", title=None, labelColor="#14202e")),
                tooltip=["Month", "Changes", "Window", alt.Tooltip("Edge:Q", format="+.1%")])
            zero = alt.Chart(pd.DataFrame({"y": [0]})).mark_rule(color="#556275").encode(y="y:Q")
            st.altair_chart((ch + zero).properties(height=260), use_container_width=True)
        st.caption(f"**Edge** = for each change, the bought fund's return minus {bench}'s (or, for a sale, "
                   f"{bench}'s minus the sold fund's) over the next 12 months (less for a recent rebalance), "
                   f"averaged over the changes. Above 0 means the rebalance helped.")
    for r in rb:
        label = f"Month ending {r['date']}: {r['buys']} buy/add, {r['sells']} sell/trim"
        if close is not None and r["edge"] is not None:
            label += f"  |  edge {_pct(r['edge'])} over {r['months']} mo"
        with st.expander(label):
            df = pd.DataFrame([{"Ticker": l["ticker"], "Fund": l["fund"], "Trade": l["trade"],
                                f"Fund next {r['months']} mo": _pct(l["fund_ret"]),
                                f"vs. {bench}": _pct(l["excess"]),
                                "Helped?": "" if l["helped"] is None else ("Yes" if l["helped"] else "No")}
                               for l in r["legs"]])
            if close is None:
                df = df[["Ticker", "Fund", "Trade"]]
            else:
                st.caption(f"{bench} over the same {r['months']} months: {_pct(r['bench_ret'])}.")
            st.dataframe(df, hide_index=True, width="stretch")


def not_public_tab():
    """Stocks that stopped trading: the list (editable), and a check for library stocks Yahoo has no recent price for."""
    st.caption("Stocks that were acquired, taken private, merged, delisted or went bankrupt. They keep their pitches; "
               "the app skips live Yahoo numbers for them and measures performance from the pitch to the last trading "
               "day. If Yahoo no longer has the price history, the **final price** (deal price per share) and the "
               "pitch's price at pitch are used.")
    if st.session_state.get("np_msg"):
        st.success(st.session_state.pop("np_msg"))
    gone = db.not_public()
    every = {x["ticker"]: x for x in db.all_stocks()}
    st.subheader(f"Marked ({len(gone)})")
    if gone:
        orig = pd.DataFrame([{"Ticker": t, "Company": g["name"] or "", "What happened": g["listing_status"],
                              "Last trading day": g["listing_date"] or "", "Final price": g["final_price"],
                              "Note": g["listing_note"] or "", "Still trading (remove)": False} for t, g in sorted(gone.items())])
        ed = st.data_editor(orig, hide_index=True, width="stretch", key=f"np_tbl_{st.session_state.get('np_ver', 0)}",
                            disabled=["Ticker", "Company"], column_config={
                                "What happened": st.column_config.SelectboxColumn(options=db.LISTING_REASONS, required=True),
                                "Final price": st.column_config.NumberColumn(format="%.2f"),
                                "Last trading day": st.column_config.TextColumn(help="YYYY-MM-DD")})
        if st.button("Save changes", key="np_save"):
            bad = [r["Ticker"] for _, r in ed.iterrows() if r["Last trading day"] and not _is_date(str(r["Last trading day"]))]
            if bad:
                st.error("Last trading day must be YYYY-MM-DD: " + ", ".join(bad))
            else:
                n = 0
                with db.deferred_push():
                    for (_, o), (_, r) in zip(orig.iterrows(), ed.iterrows()):
                        if r["Still trading (remove)"]:
                            db.set_listing(r["Ticker"], None)
                            db.log(who(), "marked public again", r["Ticker"])
                            n += 1
                        elif not o.equals(r):
                            fp = None if pd.isna(r["Final price"]) else float(r["Final price"])
                            db.set_listing(r["Ticker"], r["What happened"], str(r["Last trading day"]).strip() or None,
                                           fp, str(r["Note"]).strip() or None)
                            db.log(who(), "edited no-longer-public details", r["Ticker"])
                            n += 1
                st.session_state.np_ver = st.session_state.get("np_ver", 0) + 1
                st.session_state.np_msg = f"Saved {n} change(s)."
                st.rerun()
    else:
        st.caption("None yet.")

    st.subheader("Mark more")
    st.caption("Pick the stocks, or let the app find library stocks that Yahoo has no price for in the last three "
               "weeks (one download for all of them, about 10 to 30 seconds). Then add each one's date and final "
               "price in the table above or on its stock page.")
    if st.button("Find stocks Yahoo can't price", key="np_find"):
        with st.spinner(f"Checking {len(every) - len(gone)} stocks..."):
            miss, err = market.not_trading([t for t in every if t not in gone])
        if err:
            st.warning(err)
        else:
            st.session_state.np_suggest = miss
            if not miss:
                st.success("Every stock in the library has a recent price on Yahoo.")
    sugg = [t for t in st.session_state.get("np_suggest", []) if t in every and t not in gone]
    if sugg:
        st.warning(f"No recent Yahoo price for {len(sugg)} stock(s): " + ", ".join(sugg) + ". Some may only need a "
                   "new ticker (renamed or moved exchange): use **Change ticker** on the stock page for those.")
    opts = [t for t in every if t not in gone]
    a, b = st.columns([3, 1.2])
    pick = a.multiselect("Stocks", opts, default=sugg, key=f"np_pick_{len(sugg)}",
                         format_func=lambda t: f"{t} · {every[t]['name'] or ''}")
    why = b.selectbox("What happened", db.LISTING_REASONS, key="np_why")
    if st.button(f"Mark {len(pick)} as no longer public", type="primary", disabled=not pick, key="np_mark"):
        with db.deferred_push():
            for t in pick:
                db.set_listing(t, why)
            db.log(who(), "marked no longer public", None, f"{why}: {', '.join(pick)}")
        st.session_state.np_suggest = [t for t in sugg if t not in pick]
        st.session_state.np_msg = f"Marked {len(pick)} stock(s). Add their last trading day and final price above."
        st.rerun()


def duplicates_tab():
    """Stocks that look like the same company under two tickers, and pitches entered twice (same stock, type, date)."""
    if st.session_state.get("dup_msg"):
        st.success(st.session_state.pop("dup_msg"))
    st.caption("Uploads now warn before adding a duplicate. This tab finds the ones already in the library.")
    st.subheader("Same company under two tickers")
    pairs = db.duplicate_stocks()
    if not pairs:
        st.success("None found.")
    for i, (a, b, why) in enumerate(pairs):
        na, nb = (db.one("SELECT COUNT(*) AS n FROM pitches WHERE ticker=?", (x["ticker"],))["n"] for x in (a, b))
        c1, c2 = st.columns([3, 2])
        c1.markdown(f"**{a['ticker']}** ({a.get('name') or 'no name'}, {na} pitch(es)) and "
                    f"**{b['ticker']}** ({b.get('name') or 'no name'}, {nb} pitch(es)): {why}.")
        keep = c2.selectbox("Keep the ticker", [a["ticker"], b["ticker"]], key=f"dup_keep_{i}",
                            label_visibility="collapsed", format_func=lambda k: f"Merge into {k}")
        if c2.button("Merge", key=f"dup_go_{i}"):
            old = b["ticker"] if keep == a["ticker"] else a["ticker"]
            with db.deferred_push():
                db.rename_ticker(old, keep)
                db.log(who(), "merged duplicate stock", keep, f"{old} -> {keep}")
            st.session_state.dup_msg = f"Merged {old} into {keep}. Same-date pitches, if any, are listed below."
            st.rerun()
    st.subheader("Pitches entered twice")
    groups = db.duplicate_pitches()
    if not groups:
        st.success("None found.")
        return
    st.caption("Same stock, type and date. **Combine** keeps the copy with the most files and the AI pitch file, "
               "moves the other copies' files into it, fills its blank fields from them, then deletes the copies.")
    for i, g in enumerate(groups):
        keep = max(g, key=lambda p: (p["extraction_status"] == "done", p["n_docs"], -p["id"]))
        c1, c2 = st.columns([5, 1])
        c1.markdown(f"**{g[0]['ticker']}** {g[0]['kind']} {g[0]['pitch_date']}: {len(g)} copies")
        c1.dataframe(pd.DataFrame([{"Keep": "✓" if p["id"] == keep["id"] else "", "Portfolio": p["portfolio"] or "",
                                    "Vote": vote_word(p["added"], p["kind"]), "Files": p["n_docs"],
                                    "AI pitch file": "yes" if p["extraction_status"] == "done" else "no",
                                    "Price target": p["price_target"], "Analysts": p["analysts"] or ""} for p in g]),
                     hide_index=True, width="stretch")
        with c2:
            st.write("")
            if st.button("Combine", key=f"dupp_{i}", type="primary"):
                with db.deferred_push():
                    db.merge_pitches(keep["id"], [p["id"] for p in g if p["id"] != keep["id"]])
                    db.log(who(), "combined duplicate pitches", g[0]["ticker"],
                           f"{g[0]['kind']} {g[0]['pitch_date']}: {len(g)} -> 1")
                st.session_state.dup_msg = f"Combined {len(g)} copies of {g[0]['ticker']} {g[0]['pitch_date']} into one."
                st.rerun()


def _bulk_delete(sel: list[int], shown_rows: list[dict]) -> None:
    """Delete the selected pitches in one go, after the editor confirms."""
    with st.expander(f"🗑️ Delete selected ({len(sel)})", expanded=False):
        if not sel:
            st.caption("Select rows in the table above (shift-click for a range, header box for all shown), "
                       "then come back here to delete them.")
            return
        by_id = {r["id"]: r for r in shown_rows}
        picked = [by_id[i] for i in sel if i in by_id]
        tickers = sorted({r["ticker"] for r in picked})
        st.warning(f"This permanently removes {len(picked)} pitch(es)/revisit(s) across {len(tickers)} stock(s), "
                   "with their files and their drivers, risks and KPIs. It can't be undone.")
        st.caption("Selected: " + ", ".join(f"{r['ticker']} {r['kind']} {r['pitch_date'] or '(no date)'}"
                                             for r in picked[:40]) + (" ..." if len(picked) > 40 else ""))
        drop = st.checkbox("Also remove stocks left with no pitches", value=True, key="bd_drop")
        confirm = st.text_input("Type DELETE to confirm", key=f"bd_conf_{st.session_state.get('be_ver', 0)}")
        if st.button(f"Delete {len(picked)} permanently", type="primary", disabled=confirm.strip() != "DELETE",
                     key="bd_go"):
            with db.deferred_push():
                gone = db.delete_pitches([r["id"] for r in picked], drop_empty_stocks=drop)
                for r in picked:
                    db.log(who(), "deleted " + r["kind"] + " (bulk)", r["ticker"], r["pitch_date"] or "")
                db.log(who(), "bulk delete", None, f"{len(picked)} pitch(es)" +
                       (f"; removed stocks {', '.join(gone)}" if gone else ""))
            st.session_state.be_ver = st.session_state.get("be_ver", 0) + 1
            st.session_state.bd_msg = f"Deleted {len(picked)} pitch(es)" + (
                f" and removed {len(gone)} stock(s) left empty: {', '.join(gone)}." if gone else ".")
            st.rerun()


def auto_fill():
    """Suggest values for blank fields from free sources; the editor ticks which ones to save."""
    st.caption("Looks for blank company names, sectors, industries, pitch dates, portfolios, price targets and "
               "recommendations, using Yahoo Finance, the SEC's company records, and what the uploaded write-ups say. "
               "Nothing is saved until you click Save. Votes, analysts, thesis summaries, drivers and risks are never "
               "guessed: those come from the AI pitch file or from you.")
    if st.session_state.get("af_msg"):
        st.success(st.session_state.pop("af_msg"))
    blanks = db.gaps()
    fillable = {"company name", "sector", "industry", "pitch date", "portfolio", "price target", "recommendation"}
    todo = [t for t, m in blanks.items() if fillable & set(m)]
    if not todo:
        st.success("No blank fields that auto-fill can help with.")
        return
    st.write(f"{len(todo)} stock(s) have blanks that auto-fill can try.")
    if market.detail_paused():
        st.info("Yahoo Finance is refusing requests right now, so company details come from the SEC's records.")
    if st.button("Find fixes", type="primary", key="af_find"):
        bar = st.progress(0.0, text="Starting...")

        def _prog(i, n, t):
            bar.progress(i / max(n, 1), text=f"Checking {t}..." if t else "Done")
        st.session_state.af_props = autofill.proposals(todo, progress=_prog)
        st.session_state.af_ver = st.session_state.get("af_ver", 0) + 1
    props = st.session_state.get("af_props")
    if props is None:
        return
    if not props:
        st.info("Nothing could be filled from the free sources. The remaining blanks need the AI pitch file or a person.")
        return
    df = pd.DataFrame([{"Save": True, "Ticker": p["ticker"], "Field": p["label"],
                        "Suggested value": (f"{p['value']:g}" if isinstance(p["value"], float) else str(p["value"])),
                        "Where it came from": p["source"]} for p in props])
    st.caption(f"{len(props)} suggestion(s). Untick any you don't want, or correct the value, then save.")
    ed = st.data_editor(df, hide_index=True, width="stretch", key=f"af_ed_{st.session_state.get('af_ver', 0)}",
                        disabled=["Ticker", "Field", "Where it came from"],
                        column_config={"Save": st.column_config.CheckboxColumn(width="small"),
                                       "Where it came from": st.column_config.TextColumn(width="large")})
    if st.button(f"Save {int(ed['Save'].sum())} ticked", key="af_save", disabled=not ed["Save"].any()):
        chosen, bad = [], []
        for p, (_, row) in zip(props, ed.iterrows()):
            if not row["Save"]:
                continue
            v = str(row["Suggested value"]).strip()
            if not v:
                continue
            if p["field"] == "price_target":
                try:
                    v = float(v.replace("$", "").replace(",", ""))
                except ValueError:
                    bad.append(f"{p['ticker']}: '{v}' is not a number")
                    continue
            if p["field"] == "pitch_date" and not _is_date(v):
                bad.append(f"{p['ticker']}: '{v}' is not YYYY-MM-DD")
                continue
            chosen.append({**p, "value": v})
        with db.deferred_push():
            n = autofill.apply(chosen)
            if n:
                db.log(who(), "auto-filled missing info", None,
                       "; ".join(f"{c['ticker']} {c['label'].lower()}" for c in chosen)[:900])
        for x in bad:
            st.error(x)
        st.session_state.af_props = None
        st.session_state.af_msg = f"Saved {n} value(s)."
        st.rerun()


def _save_table_edits(orig: pd.DataFrame, ed: pd.DataFrame) -> None:
    """Write the cells changed in the bulk-edit table."""
    cols = {"Type": "kind", "Pitch date": "pitch_date", "Portfolio": "portfolio", "Added?": "added",
            "Recommendation": "recommendation", "Price target": "price_target", "Analysts": "analysts"}
    changed, bad = 0, []
    with db.deferred_push():
        for (_, o), (_, n) in zip(orig.iterrows(), ed.iterrows()):
            upd = {}
            for label, colname in cols.items():
                ov, nv = o[label], n[label]
                if pd.isna(ov) and pd.isna(nv) or ov == nv:
                    continue
                if colname == "pitch_date" and str(nv).strip() and not _is_date(str(nv)):
                    bad.append(f"{o['Ticker']}: '{nv}' is not YYYY-MM-DD")
                    continue
                upd[colname] = None if (pd.isna(nv) or str(nv).strip() in ("", "n/a (competition)")) else (
                    float(nv) if colname == "price_target" else str(nv).strip())
            if upd:
                db.update_pitch(int(o["id"]), **upd)
                db.reindex(int(o["id"]))
                changed += 1
        if changed:
            db.log(who(), "bulk edit (table)", None, f"{changed} pitch(es) changed")
    for x in bad:
        st.error(x)
    st.session_state.be_ver = st.session_state.get("be_ver", 0) + 1
    st.success(f"Saved changes to {changed} pitch(es).")
    if changed:
        st.rerun()


# ================================================================== AI PROMPTS
def page_prompts():
    st.header("AI prompts")
    st.caption("Any AI chatbot works (ChatGPT, Claude, Gemini, Copilot…), free or paid, school or personal account. "
               "Nothing is tied to one person's account: the prompt and the file it produces belong to the library.")
    st.caption("What the prompts ask for: drivers and risks (with driver and risk types for Search and Trends), KPIs "
               "named the way the company names them in its SEC filings (so the KPI report can find them), price "
               "target (flagging conflicting ones), portfolio (Micro-Cap and the AIM Equity Fund count as Small Cap) and, for combined files, "
               "each stock's pages. The vote is never taken from the AI: set it when you upload.")
    t1, t2, tb, t3 = st.tabs(["New pitch", "PM revisit", "Many pitches / combined file (bulk)", "Check a file"])
    with t1:
        prompt_box("pitch", "pp")
    with t2:
        prompt_box("revisit", "pr")
    with tb:
        prompt_box("bulk", "pb")
    with t3:
        st.caption("Check an AI pitch file (single or bulk) without saving anything.")
        text, _ = ai_input("chk")
        if st.button("Check", disabled=not text.strip()):
            entries, errs, notes = aifile.read_many(text)
            show_result(errs, notes)
            for out, e2, w2, raw in entries:
                label = f"{raw.get('ticker') or '?'} {raw.get('kind') or ''} {raw.get('pitch_date') or ''}"
                if out:
                    st.success(f"{label}: valid. {len(out['drivers'])} drivers, {len(out['risks'])} risks, "
                               f"{sum(len(i['kpis']) for i in out['drivers'] + out['risks'])} KPIs, {len(out['comps'])} comps.")
                    for w in w2:
                        st.warning(f"{label}: {w}")
                else:
                    st.error(f"{label}: " + " ".join(e2))


# ================================================================== SETTINGS
DEFAULT_COL = "Default (all others)"


def sector_etf_settings() -> None:
    st.subheader("Sector ETFs")
    st.caption("Each pitch is also compared with an ETF for its stock's sector, so you can see how it did against its "
               "sector as well as its portfolio benchmark. Sectors are Yahoo's 11. A portfolio's column is used for its "
               "pitches; a blank cell, or a portfolio without a column, uses the default. Defaults: SPDR Select Sector "
               "ETFs (US large cap); Small Cap uses the Invesco S&P SmallCap 600 sector ETFs (PSCU covers both utilities "
               "and communication services; no small-cap real estate fund, so it uses XLRE); International uses the "
               "iShares Global sector ETFs (global, about 60% US: there is no liquid ex-US sector set). A single stock "
               "can get its own ETF on its page (**Sector ETF**).")
    emap = db.sector_etf_map()
    pfs = list(db.portfolios())
    shown = [DEFAULT_COL] + [p for p in pfs if p in emap] + [p for p in pfs if p not in emap]
    if not st.toggle("Show all portfolios as columns", key="secetf_all"):
        shown = [DEFAULT_COL] + [p for p in pfs if p in emap]
        extra = [p for p in pfs if p not in emap]
        if extra:
            st.caption("Using the default: " + ", ".join(extra) + ". Switch on the toggle to give them their own column.")
    df = pd.DataFrame([{"Sector": sec, **{c: (emap.get("" if c == DEFAULT_COL else c) or {}).get(sec, "") for c in shown}}
                       for sec in db.SECTORS])
    ed = st.data_editor(df, hide_index=True, disabled=["Sector"], key="secetf_ed", width="stretch", height=35 * 12 + 3,
                        column_config={c: st.column_config.TextColumn(c, help="Yahoo ticker; blank = default")
                                       for c in shown})
    c1, c2 = st.columns([1, 3])
    if c1.button("Save sector ETFs", type="primary", key="secetf_save"):
        new = {k: v for k, v in emap.items() if k not in ("", *shown)}  # keep hidden columns as they are
        for c in shown:
            new["" if c == DEFAULT_COL else c] = {r["Sector"]: str(r[c] or "").strip().upper() for _, r in ed.iterrows()}
        db.set_sector_etf_map(new)
        db.log(who(), "edited sector ETF map")
        st.rerun()
    if c2.button("Reset to the defaults", key="secetf_reset"):
        db.set_sector_etf_map(db.DEFAULT_SECTOR_ETFS)
        db.log(who(), "reset sector ETF map")
        st.rerun()
    odd = sorted({(r["sector"] or "").strip() for r in db.rows("SELECT sector FROM stocks")
                  if (r["sector"] or "").strip() and not db.norm_sector(r["sector"])})
    if odd:
        st.warning("These sectors in the library aren't one of Yahoo's 11, so those stocks get no sector ETF: "
                   + ", ".join(odd) + ". Fix the sector on the stock page (Company details) or run Auto-fill.")
    own = db.stock_sector_etfs()
    if own:
        st.caption("Stocks with their own sector ETF: " + ", ".join(f"{k} → {v}" for k, v in sorted(own.items())))


def page_settings():
    st.header("Settings")
    st.subheader("Portfolios, competitions and benchmarks")
    comps = db.competitions()
    st.dataframe(pd.DataFrame([{"Name": k, "Type": "Competition" if k in comps else "Fund portfolio", "Benchmark": v}
                               for k, v in db.portfolios().items()]), hide_index=True)
    st.caption("Competitions are for pitches made for a stock-pitch competition instead of a fund. They have no fund "
               "vote, are left out of the fund approval rates and the KPI report, and are measured against their own benchmark.")
    with st.form("pf"):
        a, b, c = st.columns([2, 1.3, 1.2])
        n = a.text_input("Name", placeholder="e.g. Small Cap, or CFA Research Challenge 2025")
        bm = b.text_input("Benchmark ticker (Yahoo)", placeholder="e.g. IWM, SPY, ACWI")
        typ = c.radio("Type", ["Fund portfolio", "Competition"], horizontal=True)
        if st.form_submit_button("Add or update") and n and bm:
            db.add_portfolio(n, bm, "competition" if typ == "Competition" else "fund")
            db.log(who(), f"added/updated {typ.lower()}", None, f"{n} vs {bm}")
            st.rerun()
    sector_etf_settings()
    review_settings()
    st.subheader("AI step")
    st.write("The library calls no AI service and needs no API key. Students make the AI pitch file in their own "
             "chatbot with the prompts on the **AI prompts** page (stored in the `prompts/` folder; edit them there).")
    st.subheader("Rebuild search index")
    if st.button("Rebuild"):
        with db.deferred_push():   # one upload at the end, not one per pitch
            for p in db.rows("SELECT id FROM pitches"):
                db.reindex(p["id"])
        st.success("Done.")
    storage_settings()


def storage_settings() -> None:
    st.subheader("Storage (Supabase)")
    if not cloud.enabled():
        st.caption("This copy of the app keeps everything in its local data folder, so there is nothing to clean up here.")
        return
    st.caption("The free Supabase plan allows 1 GB. Check first to see what takes the space; nothing is removed until "
               "you press Clean up. Checking reads only file names and sizes, so it costs no download allowance.")
    if st.button("Check storage", key="sto_check"):
        with st.spinner("Listing the bucket…"):
            try:
                objs = storage.scan()
            except cloud.CloudError as e:
                st.error(str(e))
                return
            st.session_state.sto = {"objs": objs, "plan": storage.plan(objs), "db": storage.db_waste()}
    data = st.session_state.get("sto")
    if not data:
        return
    st.dataframe(pd.DataFrame(storage.usage(data["objs"])), hide_index=True,
                 column_config={"MB": st.column_config.NumberColumn(format="%.1f MB")})
    p, w = data["plan"], data["db"]
    leftovers = sum(v for k, v in w.items() if k not in ("free_mb", "file_mb", "stocks with no pitches"))
    st.markdown("**Clean up**")
    b = st.checkbox(f"Old backups: {len(p['backups'])} ({p['backups_mb']} MB). Keeps the last 7 days and one a month "
                    "for the last 3 months.", value=bool(p["backups"]), disabled=not p["backups"], key="sto_b")
    o = st.checkbox(f"Files nothing in the library points to: {len(p['orphans'])} ({p['orphans_mb']} MB). Left behind by "
                    "deleted or merged pitches.", value=bool(p["orphans"]), disabled=not p["orphans"], key="sto_o")
    d = st.checkbox(f"Duplicate copies of the same file: {p['dups_n']} ({p['dups_mb']} MB). The pitches keep the file; "
                    "they share one copy.", value=bool(p["dups"]), disabled=not p["dups"], key="sto_d")
    r = st.checkbox(f"Saved KPI report PDFs: {len(p['reports'])} ({p['reports_mb']} MB). They are rebuilt from the saved "
                    "report data when downloaded.", value=bool(p["reports"]), disabled=not p["reports"], key="sto_r")
    c = st.checkbox(f"Compact the database ({w['file_mb']} MB now, about {w['free_mb']} MB of free space, "
                    f"{leftovers} leftover rows of deleted pitches)", value=True, key="sto_c")
    if p["orphans"]:
        with st.expander(f"Which files count as unused ({len(p['orphans'])})"):
            st.dataframe(pd.DataFrame({"File": p["orphans"]}), hide_index=True)
    if st.button("Clean up", type="primary", key="sto_go", disabled=not (b or o or d or r or c)):
        with st.spinner("Cleaning up…"):
            try:
                res = storage.apply(p, backups=b, orphans=o, dups=d, reports=r)
                msg = f"Removed {res['deleted']} file(s)"
                if res["repointed"]:
                    msg += f"; {res['repointed']} document(s) now share one copy"
                if c:
                    before, after = storage.compact_db()
                    msg += f"; database {before} MB → {after} MB"
            except cloud.CloudError as e:
                st.error(str(e))
                return
        db.log(who(), "storage clean-up", None, msg)
        st.session_state.pop("sto", None)
        st.success(msg + ". Press Check storage again to see the new totals. Supabase's usage page can take a "
                   "while to catch up.")


# ================================================================== TRENDS
VOTE_COLORS = {"Added": "#1f5c99", "Not added": "#C99700", "Vote unknown": "#c3ccd6"}
PCT = {"Approval rate": st.column_config.NumberColumn(format="percent")}


def vote_bars(data: list[dict], cat: str, horizontal: bool, domain: list | None = None):
    """Stacked Added / Not added bars per category, with the approval rate written beside each bar."""
    import altair as alt

    long = [{cat: d[cat], "Vote": v, "Pitches": d[v], "order": k}
            for d in data for k, v in enumerate(VOTE_COLORS) if d.get(v)]
    if not long:
        return None
    df = pd.DataFrame(long)
    lab = pd.DataFrame([{cat: d[cat], "Pitches": d["Pitches"],
                         "label": f"{d['Approval rate']:.0%}" if d.get("Approval rate") is not None else "n/a"} for d in data])
    order = domain or [d[cat] for d in data]
    color = alt.Color("Vote:N", scale=alt.Scale(domain=list(VOTE_COLORS), range=list(VOTE_COLORS.values())),
                      legend=alt.Legend(orient="top", title=None, labelColor="#14202e"))
    axis = alt.Axis(tickMinStep=1, labelColor="#556275", titleColor="#556275", gridColor="#e6ebf1")
    if horizontal:
        q, c = alt.X("Pitches:Q", title="Pitches", axis=axis), alt.Y(f"{cat}:N", sort=order, title=None,
                                                                     axis=alt.Axis(labelColor="#14202e", labelLimit=240,
                                                                                   labelOverlap=False))
        text = alt.Chart(lab).mark_text(align="left", dx=6, color="#556275", fontSize=12).encode(
            x="Pitches:Q", y=alt.Y(f"{cat}:N", sort=order), text="label:N")
        h = max(140, 32 * len(data))
    else:
        q, c = alt.Y("Pitches:Q", title="Pitches", axis=axis), alt.X(f"{cat}:N", sort=order, title=None,
                                                                     scale=alt.Scale(domain=order),
                                                                     axis=alt.Axis(labelAngle=-45, labelOverlap=False,
                                                                                   labelColor="#14202e"))
        text = alt.Chart(lab).mark_text(baseline="bottom", dy=-4, color="#556275", fontSize=12).encode(
            y="Pitches:Q", x=alt.X(f"{cat}:N", sort=order), text="label:N")
        h = 300
    bars = alt.Chart(df).mark_bar(stroke="#ffffff", strokeWidth=2, cornerRadius=3).encode(
        q, c, color=color, order=alt.Order("order:Q"),
        tooltip=[alt.Tooltip(f"{cat}:N"), "Vote:N", "Pitches:Q"])
    return (bars + text).properties(height=h)


@st.cache_data(ttl=6 * 3600, show_spinner=False, max_entries=20)
def _perf_prices(tickers: tuple, start: str):
    r = perf.prices(list(tickers), start)
    return _check(r, r[0] is not None)


def performance_by_vote(rows: list[dict], key: str) -> None:
    """Blended (equal-weighted) returns of the stocks added vs. the ones not added, from each pitch date."""
    import altair as alt
    st.subheader("How the stocks did: added vs. not added")
    st.caption("Each pitch is measured from its pitch date (total return incl. dividends) and against its portfolio's "
               "benchmark over the same days. Every pitch counts equally. **First 12 months** compares pitches at least "
               "a year old over the year after each pitch, so old and new pitches are on equal footing.")
    if not st.toggle("Show performance (downloads prices from Yahoo, about 10 to 30 seconds the first time)",
                     key=f"tr_perf_{key}"):
        return
    dated = [r for r in rows if r.get("pitch_date")]
    if not dated:
        st.info("No dated pitches in this view.")
        return
    bench = db.portfolios()
    secs = {e for e, _ in perf.sector_etfs(dated).values() if e}
    tickers = tuple(sorted({r["ticker"] for r in dated} | secs | {bench[r["portfolio"]] for r in dated
                                                                    if r.get("portfolio") in bench and bench[r["portfolio"]]}))
    with st.spinner(f"Getting prices for {len(tickers)} tickers..."):
        close, err = _miss_ok(_perf_prices, tickers, min(r["pitch_date"] for r in dated))
    if err:
        st.warning(err)
    lines = perf.per_pitch(rows, close)
    how = st.segmented_control("Show each group's", list(perf.STATS), default="Average", key=f"tr_stat_{key}",
                               help="**Average** (mean) adds every pitch's return and divides by the number of pitches, "
                                    "so one big winner or loser can move it a lot. **Median** is the middle pitch: half "
                                    "did better, half did worse, so outliers don't move it.") or "Average"
    w = perf.STATS[how]
    word = "average" if w == "avg" else "median"
    blend = perf.blended(lines, how)
    if not any(b["With prices"] for b in blend):
        st.info("No price data for these pitches yet.")
        return
    st.caption(f"Showing the **{how.lower()}** {'(mean) ' if w == 'avg' else '(middle pitch) '}of each group's pitches "
               "in every figure, chart and table below. The beat-benchmark rates are the same either way.")
    by = {b["Group"]: b for b in blend}
    a, n = by.get("Added"), by.get("Not added")
    k12, ks12 = f"12m {w} vs benchmark", f"12m {w} vs sector"
    if a and n and a[k12] is not None and n[k12] is not None:
        diff = a[k12] - n[k12]
        st.markdown(f"In the year after the pitch, stocks the fund **added** did {a[k12]:+.1%} vs. "
                    f"their benchmark ({word}, {a['12m pitches']} pitches) and stocks **not added** did "
                    f"{n[k12]:+.1%} ({n['12m pitches']} pitches): the vote "
                    + (f"**picked better by {diff * 100:.1f} percentage points**." if diff > 0
                       else f"**trailed by {-diff * 100:.1f} percentage points**."))
    if a and n and a[ks12] is not None and n[ks12] is not None:
        st.markdown(f"Against their **sector ETFs** over the same year ({word}): added {a[ks12]:+.1%}, "
                    f"not added {n[ks12]:+.1%}.")
    measures = ((f"12m {w} return", f"12m {w} return"), (f"12m {w} vs benchmark", f"12m {w} vs benchmark"),
                (f"12m {w} vs sector ETF", f"12m {w} vs sector"),
                (f"Annualized {w} vs benchmark (since pitch)", f"Annualized {w} vs benchmark"))
    chart = [{"Group": b["Group"], "Measure": m, "Value": b[col]} for b in blend for m, col in measures
             if b[col] is not None]
    if chart:
        ch = alt.Chart(pd.DataFrame(chart)).mark_bar().encode(
            x=alt.X("Group:N", title=None, sort=perf.GROUPS, axis=alt.Axis(labelAngle=0)),
            xOffset=alt.XOffset("Measure:N", sort=[m for m, _ in measures]),
            y=alt.Y("Value:Q", title=f"{how} per group", axis=alt.Axis(format="%")),
            color=alt.Color("Measure:N", legend=alt.Legend(orient="bottom", title=None, labelLimit=0),
                            scale=alt.Scale(domain=[m for m, _ in measures],
                                            range=["#003366", "#FFCC00", "#5b8fc7", "#8a9bb0"])),
            tooltip=["Group", "Measure", alt.Tooltip("Value:Q", format=".1%")]).properties(
                height=280, title=f"{how} of each group's pitches")
        st.altair_chart(ch, width="stretch")
    pct = {c: st.column_config.NumberColumn(format="percent") for c in
           (f"12m {w} return", f"12m {w} vs benchmark", "12m beat benchmark", f"Since pitch {w} return",
            f"Since pitch {w} vs benchmark", "Beat benchmark", f"Annualized {w} vs benchmark",
            "Return", "Benchmark return", "Excess", "Annualized", "Annualized excess", "12m return", "12m excess",
            f"12m {w} vs sector", f"Since pitch {w} vs sector", "Beat sector",
            "Sector return", "vs sector", "12m vs sector", "Annualized vs sector")}
    st.dataframe(pd.DataFrame(blend), hide_index=True, width="stretch", column_config=pct)
    st.caption("Vote unknown is shown on its own and left out of the comparison. Stocks marked **no longer public** "
               "(acquired, taken private, delisted) are measured from the pitch to their last trading day, the "
               "benchmark over the same days. Pitches without a date, a portfolio benchmark or price data are left out "
               "of the figures they can't be measured for; the Note column in *Each pitch* says why.")
    _unpriced = sorted({x["Ticker"] for x in lines if x["Note"].startswith("no price data")})
    if _unpriced:
        st.caption(f"No Yahoo prices for {len(_unpriced)} stock(s): {', '.join(_unpriced)}. If they were acquired or "
                   "delisted, mark them under Library → No longer public so they can be measured to their end date.")
    with st.expander("Each pitch"):
        st.dataframe(pd.DataFrame(lines), hide_index=True, width="stretch", column_config=pct)


def trends_body(rows: list[dict], pf: str | None, mode: str, pick: list[str], years: list[str], key: str):
    if not rows:
        st.info("No pitches match these filters.")
        return
    added = sum(1 for r in rows if r["vote"] == "Added")
    known = sum(1 for r in rows if r["vote"] != "Vote unknown")
    avg = added / known if known else None
    m = st.columns(4)
    m[0].metric("Pitches", len(rows))
    m[1].metric("Added", added)
    m[2].metric("Approval rate", f"{avg:.0%}" if avg is not None else "n/a",
                help="Pitches added ÷ pitches with a known vote (Vote unknown is left out).")
    m[3].metric("Stocks", len({r["ticker"] for r in rows}))

    st.subheader("Pitches by semester" if mode == "semester" else "Pitches by school year")
    yr = trends.by_year(rows)
    ch = vote_bars(yr, "Period", horizontal=False, domain=sorted(pick, key=trends.period_key) or years)
    if ch is not None:
        st.altair_chart(ch, width="stretch")
    st.caption("The % above each bar is the share of that period's pitches with a known vote that were added.")
    with st.expander("See the numbers"):
        st.dataframe(pd.DataFrame(yr), hide_index=True, width="stretch", column_config=PCT)
    if key != "comp":
        performance_by_vote(rows, key)

    for kind, title in (("driver", "Growth driver types"), ("risk", "Risk types")):
        st.subheader(title)
        ts = trends.type_stats(rows, kind)
        st.caption(("Pitches with a driver of each type, and how many of them were added. "
                    if kind == "driver" else "Pitches naming a risk of each type, and how many were still added. ")
                   + (f"Overall approval rate: {avg:.0%}. " if avg is not None else "")
                   + "A pitch can count under more than one type.")
        if not ts:
            st.caption("No types tagged yet.")
            continue
        ch = vote_bars(ts, "Type", horizontal=True)
        if ch is not None:
            st.altair_chart(ch, width="stretch")
        if kind == "driver":
            best = [t for t in ts if t["Added"] + t["Not added"] >= 3]
            if best:
                top = max(best, key=lambda t: t["Approval rate"])
                low = min(best, key=lambda t: t["Approval rate"])
                st.markdown(f"Among types with at least 3 known votes, **{top['Type']}** gets voted in most often "
                            f"({top['Approval rate']:.0%}) and **{low['Type']}** least often ({low['Approval rate']:.0%}).")
        miss = trends.untagged(rows, kind)
        if miss:
            st.caption(f"{miss} {kind}(s) have no type yet. Editors can set one on the stock page.")
        sel = st.selectbox("Show examples of", [t["Type"] for t in ts], key=f"tr_ex_{kind}_{key}")
        ex = trends.examples(rows, kind, sel)
        st.markdown("".join(f"<div style='margin:4px 0'><span class='aim-tk'>{ui.esc(e['ticker'])}</span> "
                            f"{ui.esc(e['title'])} <span class='aim-chips'>{ui.chip(e['vote'], 'good' if e['vote'] == 'Added' else 'bad' if e['vote'] == 'Not added' else '')}"
                            f"{ui.chip(e['year'])}</span></div>" for e in ex), unsafe_allow_html=True)
        with st.expander("See the numbers"):
            st.dataframe(pd.DataFrame(ts), hide_index=True, width="stretch", column_config=PCT)

    st.subheader("Sectors")
    st.dataframe(pd.DataFrame(trends.sector_stats(rows)), hide_index=True, width="stretch", column_config=PCT)
    st.subheader("Most-used KPIs")
    k = trends.common_kpis(rows)
    if k:
        st.dataframe(pd.DataFrame(k), hide_index=True, width="stretch")
    else:
        st.caption("No KPIs yet.")
    st.subheader("Revisits")
    rv = trends.revisits(pf, mode)
    if pick and set(pick) != set(years):
        rv = [r for r in rv if r["Period"] in pick]
    if rv:
        st.dataframe(pd.DataFrame(rv), hide_index=True, width="stretch")
    else:
        st.caption("No revisits in this period.")


def page_trends():
    ui.page_head("Trends", "What the club pitches, what gets voted in, and how that changes over time.", "Library")
    pfs = list(db.funds())
    comps = db.competitions()
    views = ["Combined", "Side by side"] + pfs + (["Competitions"] if comps else [])
    view = st.segmented_control("Portfolios", views, default="Combined", key="tr_view")
    c2, c3 = st.columns([1, 2])
    view = view or "Combined"
    mode = c2.selectbox("Group by", ["semester", "school"], key="tr_mode",
                        format_func=lambda m: {"semester": "Semester (Fall / Spring)", "school": "School year (Aug–Jul)"}[m])
    every = trends.pitches(None, "pitch", mode)
    years = sorted({r["year"] for r in every}, key=trends.period_key)
    pick = c3.multiselect("Periods", years, default=[], key=f"tr_years_{mode}", placeholder="All periods")
    keep = lambda rs: [r for r in rs if not pick or r["year"] in pick]  # noqa: E731
    if not every:
        st.info("No pitches yet. Upload pitches to see trends.")
        return
    if view != "Competitions":
        st.info("**About the vote data:** for many older pitches we have no record of the vote. For those, whether "
                "a stock was added is judged by checking whether it is in the portfolio today, so a stock that was "
                "added and later sold may show as not added.", icon="ℹ️")
    if view == "Competitions":
        st.caption("🏆 Pitches made for competitions. There is no fund vote, so approval rates show n/a.")
        trends_body(keep([r for r in every if r["portfolio"] in comps]), db.ALL_COMPETITIONS, mode, pick, years, "comp")
    elif view == "Combined":
        if comps:
            st.caption("All fund pitches. Competition pitches are on the Competitions view.")
        trends_body(keep([r for r in every if r["portfolio"] not in comps]), db.ALL_FUNDS, mode, pick, years, "all")
    elif view == "Side by side":
        cols = st.columns(len(pfs))
        for col, pf in zip(cols, pfs):
            with col:
                st.markdown(f"<h2 style='margin:12px 0 0;color:var(--mu-blue)'>{ui.esc(pf)}</h2>", unsafe_allow_html=True)
                trends_body(keep([r for r in every if r["portfolio"] == pf]), pf, mode, pick, years, pf)
    else:
        trends_body(keep([r for r in every if r["portfolio"] == view]), view, mode, pick, years, view)


# ================================================================== KPI REPORT
def build_kpi_report(tickers: list[str], days: int) -> None:
    bar = st.progress(0.0, text="Starting…")

    def tick(i, n, t):
        bar.progress(i / max(n, 1), text=f"{t}: drivers, KPIs and news ({i + 1} of {n})" if t else "Done")

    with db.deferred_push():
        pack = report.gather(tickers, days, progress=tick)
        rid = report.save_draft(pack, who())
        db.log(who(), "built KPI report", None, f"report {rid}: {len(tickers)} stocks, "
               f"{sum(len(x['news']) for x in pack['stocks'])} headlines")
    bar.empty()


def page_report():
    ui.page_head("KPI tracking report",
                 "One button: every stock the fund <b>added</b>, its growth drivers and risks, the KPIs that track "
                 "them, what the latest SEC filings say about each KPI, and recent news on it, as a PDF.", "Portfolio")
    _gone = db.not_public()
    hold = [h["ticker"] for h in report.holdings() if h["ticker"] not in _gone]
    if is_editor():
        with st.container(border=True):
            st.markdown(f"**{len(hold)} added stock(s):** " + (", ".join(hold) if hold else "none yet. "
                        "A stock counts once its latest pitch vote is Added = Yes."))
            with st.expander("Options"):
                everything = [x["ticker"] for x in db.all_stocks()]
                pick = st.multiselect("Stocks (default: added stocks only)", everything,
                                      default=[t for t in hold if t in everything], key="rep_pick")
                days = st.slider("News from the last N days", 3, 30, 14, key="rep_days")
            pick = st.session_state.get("rep_pick", hold)
            days = st.session_state.get("rep_days", 14)
            if st.button(f"Build KPI report ({len(pick)} stocks)", type="primary", disabled=not pick):
                build_kpi_report(pick, days)
                st.rerun()
            st.caption("Takes about 10 to 15 seconds per stock. KPI updates come from each company's latest SEC "
                       "filings (10-Q / 10-K / earnings release) and from Google News and Yahoo Finance; no API key is needed.")
    r = report.latest()
    if not r or not r["pack"]:
        st.info("No report yet." + (" Press Build KPI report to make the first one." if is_editor()
                                    else " An editor can build one."))
        return
    pack = r["pack"]
    n_news = sum(len(x["news"]) for x in pack["stocks"])
    n_kpi = sum(len(x["kpis"]) for x in pack["stocks"])
    st.subheader(f"Latest report: {r['week_of']}")
    n_fil = sum(1 for x in pack["stocks"] for k in x["kpis"] if k.get("filings"))
    st.caption(f"Built by {r['created_by']} · {len(pack['stocks'])} stocks · {n_kpi} KPIs · {n_fil} found in SEC filings · {n_news} headlines · "
               + ("AI flags added" if r["summary"] else "no AI flags (optional)"))
    pdf = c_report_pdf(r["id"], r["path"], r["pack_json"], r["summary_json"])
    a, b = st.columns(2)
    a.download_button("Download PDF", pdf, file_name=f"AIM_KPI_report_{r['week_of']}.pdf", mime="application/pdf",
                      type="primary", width="stretch")
    if is_editor():
        with b.popover("Email the report", width="stretch"):
            if not report.email_ready():
                st.caption("Email isn't set up. Add SMTP_USER and SMTP_PASSWORD (the club Gmail and its app password) "
                           "to the app's secrets.")
            else:
                to = st.text_area("Send to (comma separated)", report.email_settings()["to"])
                if st.button("Send now", type="primary"):
                    rcpt = report.parse_recipients(to)
                    if not rcpt:
                        st.error("Enter at least one email address.")
                    else:
                        try:
                            report.send(pdf, r["week_of"], rcpt, (r["summary"] or {}).get("overview", ""))
                        except Exception as e:  # noqa: BLE001
                            st.error(f"Sending failed: {e}")
                        else:
                            db.execute("UPDATE reports SET emailed_to=? WHERE id=?", (", ".join(rcpt), r["id"]))
                            db.log(who(), "emailed KPI report", None, f"report {r['id']} to {len(rcpt)} recipient(s)")
                            st.success(f"Sent to {len(rcpt)} recipient(s).")
    if r.get("emailed_to"):
        st.caption(f"Emailed to: {r['emailed_to']}")

    if is_editor():
        with st.expander("Optional: add AI flags (supports / challenges) with your own chatbot"):
            st.markdown("Without AI the report matches news to KPIs by key words, but can't say whether the news is "
                        "good or bad for the thesis. To add that: copy the text below into any chatbot, then upload "
                        "its JSON reply. The PDF is rebuilt with the flags.")
            txt = report.prompt_with_pack(pack)
            st.download_button("Download prompt + news pack (.txt)", txt.encode(),
                               file_name=f"AIM_report_prompt_{r['week_of']}.txt")
            st.code(txt, language=None, height=240)
            up = st.file_uploader("Chatbot reply (.json or .txt)", type=["json", "txt"], key=f"rep_up_{r['id']}")
            pasted = st.text_area("…or paste the reply here", key=f"rep_txt_{r['id']}", height=120)
            text = aifile.decode(up.getvalue()) if up else pasted
            if st.button("Check and add flags", disabled=not text.strip()):
                out, errs, wrn = report.read_summary(text, pack)
                show_result(errs, wrn)
                if out:
                    db.execute("UPDATE reports SET summary_json=?, path=NULL WHERE id=?", (json.dumps(out), r["id"]))
                    db.log(who(), "added AI flags to KPI report", None, f"report {r['id']}")
                    st.success("Flags added.")
                    st.button("Show the report")

    if r["summary"] and r["summary"].get("overview"):
        st.info(r["summary"]["overview"])
    icon = {"supports": "🟢", "challenges": "🔴", "neutral": "⚪"}
    for s_ in pack["stocks"]:
        ss = (r["summary"] or {}).get("stocks", {}).get(s_["ticker"]) or {}
        flags = {it["id"]: it for it in ss.get("items", [])}
        news = {x["id"]: x for x in s_["news"]}
        with_news = sum(1 for k in s_["kpis"] if k.get("news") or k.get("filings"))
        with st.expander(f"{s_['ticker']} · {s_['name']} · {len(s_['kpis'])} KPIs, {with_news} with updates"):
            if s_.get("filings"):
                st.caption("SEC filings read: " + " · ".join(f"[{f['label']}]({f['url']})" for f in s_["filings"]))
            if ss.get("summary"):
                st.write(ss["summary"])

            def line(x):
                f = flags.get(x["id"])
                pre = f"{icon[f['flag']]} {ui.esc(f['why'])}<br>" if f else ""
                return (f"<div style='margin:2px 0 6px 18px;font-size:14px'>{pre}<a href='{ui.esc(x.get('url') or '#')}' "
                        f"target='_blank'>{ui.esc(x['title'])}</a> <span style='color:var(--muted);font-size:12px'>"
                        f"{ui.esc(x.get('publisher') or '')} · {ui.esc(x.get('date') or '')}</span></div>")

            used = set()
            groups: dict = {}
            for k in s_["kpis"]:
                groups.setdefault((k.get("type") or "", k.get("item") or ""), []).append(k)
            for (typ, item), ks in sorted(groups.items(), key=lambda g: (g[0][0] != "driver", g[0][0])):
                html = [f"<div class='aim-eyebrow' style='margin-top:10px'>{'Growth driver' if typ == 'driver' else 'Risk'}</div>"
                        f"<div style='font-weight:600'>{ui.esc(item)}</div>"]
                for k in ks:
                    meta = " · ".join(b for b in [f"good if {k['good_if']}" if k.get("good_if") else "",
                                                  f"now {k['value']}" if k.get("value") else ""] if b)
                    html.append(f"<div style='margin:6px 0 2px 8px'><b style='color:var(--mu-blue)'>{ui.esc(k['kpi'])}</b>"
                                f" <span style='color:var(--muted);font-size:12px'>{ui.esc(meta)}</span></div>")
                    for q in k.get("filings") or []:
                        html.append(f"<div style='margin:2px 0 6px 18px;font-size:14px'><span style='font-size:12px;"
                                    f"color:var(--muted)'><a href='{ui.esc(q['url'])}' target='_blank'>{ui.esc(q['label'])}</a></span>"
                                    f"<br><i>“{ui.esc(q['text'])}”</i></div>")
                    ids = [i for i in (k.get("news") or []) if i in news]
                    if not ids and not k.get("filings"):
                        html.append("<div style='margin:0 0 4px 18px;color:var(--muted);font-size:13px'>Not in the latest filings; no news.</div>")
                    for i in ids[:6]:
                        html.append(line(news[i]))
                        used.add(i)
                st.markdown("".join(html), unsafe_allow_html=True)
            rest = [x for x in s_["news"] if x["id"] not in used]
            if rest:
                st.markdown("<div class='aim-eyebrow' style='margin-top:10px'>Other company news</div>"
                            + "".join(line(x) for x in rest[:10]), unsafe_allow_html=True)
            if not s_["news"]:
                st.caption("No news found.")

    past = report.all_reports()[1:]
    if past:
        st.subheader("Earlier reports")
        for p_ in past:
            c1, c2 = st.columns([4, 1])
            c1.write(f"{p_['week_of']} · by {p_['created_by']} · "
                     + ("with AI flags" if p_["summary"] else "key-word matched")
                     + (f" · emailed to {p_['emailed_to']}" if p_.get("emailed_to") else ""))
            if p_["pack"]:
                c2.download_button("PDF", c_report_pdf(p_["id"], p_["path"], p_["pack_json"], p_["summary_json"]),
                                   file_name=f"AIM_KPI_report_{p_['week_of']}.pdf", key=f"rp_{p_['id']}")


@st.cache_data(show_spinner="Building the PDF…", max_entries=20)
def c_report_pdf(rid, path, pack_json, summary_json):
    """Build (or fetch an older saved copy of) a report PDF; the inputs are the cache key."""
    if path:
        data = db.read_file(path)
        if data:
            return data
    # Not stored: the PDF is rebuilt from the saved report data (and cached here), which keeps Supabase storage small.
    return report.build_pdf(json.loads(pack_json), json.loads(summary_json) if summary_json else None)


# ================================================================== IPS REVIEW FLAGS
def _review_prices(hs: list[dict]):
    tks, start = review.tickers_and_start(hs)
    return _miss_ok(_perf_prices, tks, start)


_RV_MEMO: dict = {}  # per page run (the script reruns top to bottom)


def _stock_review(t: str) -> dict | None:
    """This stock's IPS / price-target check, if the fund holds it (prices cached for 6 hours)."""
    memo = _RV_MEMO
    if t not in memo:
        hs = review.holdings(t)
        if not hs:
            memo[t] = None
        else:
            close, _ = _review_prices(hs)
            memo[t] = review.evaluate(hs[0], close) if close is not None else None
    return memo[t]


def _all_reviews() -> dict[str, dict]:
    """Ticker -> review result for every held stock (one cached price download, shared with Review flags)."""
    if "__all__" not in _RV_MEMO:
        hs = review.holdings()
        close = None
        if hs:
            with st.spinner("Checking held stocks for review flags…"):
                close, _ = _review_prices(hs)
        _RV_MEMO["__all__"] = {r["ticker"]: r for r in review.run(close, hs)} if close is not None else {}
    return _RV_MEMO["__all__"]


def review_chips(t: str, s: dict | None = None, r: dict | None = None) -> list[str]:
    if s and s.get("listing_status"):
        return []
    r = r or _stock_review(t)
    if not r:
        return []
    out = []
    if r["ips"]:
        w = r["periods"][r["worst"]]
        out.append(ui.chip(f"⚠ IPS {review.IPS_WORDS[r['ips']].lower()}: {w['excess'] * 100:+.0f} pts vs "
                           f"{r['benchmark']} ({review.worst_name(r).lower()})", "bad" if r["ips"] == 2 else "warn"))
    if r["pt_check"]:
        out.append(ui.chip("Check price target"))
    elif r["pt_level"]:
        out.append(ui.chip(f"🎯 {review.PT_WORDS[r['pt_level']]}: {r['pt_gap'] * 100:+.0f}% vs target",
                           "bad" if r["pt_level"] == 2 else "warn"))
    return out


def review_banner(t: str, s: dict) -> None:
    if s.get("listing_status"):
        return
    r = _stock_review(t)
    if not r or not (r["ips"] or r["pt_level"] or r["pt_check"]):
        return
    lines = []
    if r["ips"]:
        cells = " · ".join(f"{n}: **{r['periods'][n]['excess'] * 100:+.1f}**" + ("*" if r["periods"][n]["since_pitch"] else "")
                           for n in review.PERIODS if r["periods"].get(n) and r["periods"][n]["excess"] is not None)
        lines.append(f"**IPS {review.IPS_WORDS[r['ips']].lower()}.** {review.why(r)}. Points vs. {r['benchmark']}: {cells}.")
    if r["pt_check"]:
        lines.append(f"**Check the price target:** {r['pt_check']}.")
    elif r["pt_level"]:
        lines.append(f"**{review.PT_WORDS[r['pt_level']]}.** Latest price {fmt_price(r['price'])} is {review.pt_line(r)}: "
                     "the pitch's upside is used up. Revisit the thesis, raise the target, or trim/sell.")
    box = st.error if r["ips"] == 2 else st.warning
    box("  \n".join(lines) + "  \nSee **Review flags** for all held stocks.", icon="🚩")


def _pct_cell(p: dict | None) -> str:
    if not p or p["excess"] is None:
        return "<td class='n' style='color:var(--muted)'>n/a</td>"
    tone = {2: "var(--bad)", 1: "var(--warn)"}.get(p["level"], "var(--fg)")
    return (f"<td class='n' style='color:{tone};font-weight:{600 if p['level'] else 400}'>"
            f"{p['excess'] * 100:+.1f}{'*' if p['since_pitch'] else ''}</td>")


def _tk_link(t: str) -> str:
    return f"<b class='aim-tk' style='color:var(--mu-blue)'>{ui.esc(t)}</b>"


def _review_table(rs: list[dict], flags: bool = True) -> str:
    head = "".join(f"<th class='n'>{n}</th>" for n in review.PERIODS)
    body = []
    for r in rs:
        flag = ui.chip(review.IPS_WORDS[r["ips"]], "bad" if r["ips"] == 2 else "warn") if r["ips"] else ""
        if r["pt_level"]:
            flag += " " + ui.chip(f"🎯 {review.PT_WORDS[r['pt_level']]}", "warn")
        sub = review.why(r) if r["ips"] else "; ".join(r["notes"])
        body.append(f"<tr>{'<td>' + flag + '</td>' if flags else ''}<td>{_tk_link(r['ticker'])}</td>"
                    f"<td>{ui.esc(r['name'])}<div class='s'>{ui.esc(sub)}</div></td>"
                    f"<td>{ui.esc(r['portfolio'])}<div class='s'>vs {ui.esc(r['benchmark'] or 'n/a')}</div></td>"
                    f"<td>{ui.esc(r['pitch_date'] or 'n/a')}</td>"
                    + "".join(_pct_cell(r["periods"].get(n)) for n in review.PERIODS) + "</tr>")
    return ("<table class='aim-rv'><thead><tr>" + ("<th>Flag</th>" if flags else "") + "<th>Ticker</th><th>Company</th>"
            "<th>Fund</th><th>Pitched</th>" + head + "</tr></thead><tbody>" + "".join(body) + "</tbody></table>")


def _pt_table(rs: list[dict]) -> str:
    body = []
    for r in rs:
        if r["pt_check"]:
            flag, gap = ui.chip("Check PT"), "<td class='n' style='color:var(--muted)'>check</td>"
        else:
            flag = ui.chip(review.PT_WORDS[r["pt_level"]], "bad" if r["pt_level"] == 2 else "warn")
            gap = (f"<td class='n' style='font-weight:600;color:{'var(--bad)' if r['pt_level'] == 2 else 'var(--warn)'}'>"
                   f"{r['pt_gap'] * 100:+.0f}%</td>")
        note = r["pt_check"] or (f"target from the {r['pt_from']}" + (" (downside target)" if r.get("pt_down") else ""))
        body.append(f"<tr><td>{flag}</td><td>{_tk_link(r['ticker'])}</td><td>{ui.esc(r['name'])}</td>"
                    f"<td class='n'>{fmt_price(r['price'])}</td><td class='n'>{fmt_price(r['pt'], r.get('pt_currency'))}</td>"
                    f"{gap}<td><div class='s'>{ui.esc(note)}</div></td></tr>")
    return ("<table class='aim-rv'><thead><tr><th>Flag</th><th>Ticker</th><th>Company</th><th class='n'>Price</th>"
            "<th class='n'>Target</th><th class='n'>Past target by</th><th>Note</th></tr></thead><tbody>"
            + "".join(body) + "</tbody></table>")


RV_CSS = """<style>.aim-rv{width:100%;border-collapse:collapse;font-size:14px;margin:4px 0 10px}
.aim-rv th{font-size:12px;color:var(--muted);font-weight:600;border-bottom:1px solid var(--line);padding:6px 8px;text-align:left}
.aim-rv td{border-bottom:1px solid var(--line);padding:7px 8px;vertical-align:top}
.aim-rv .n{text-align:right;white-space:nowrap} .aim-rv .s{font-size:12px;color:var(--muted);margin-top:2px}
.aim-rv a{text-decoration:none;color:var(--mu-blue)}</style>"""


def page_review():
    ui.page_head("Review flags",
                 "Course Project 12: held stocks that trail their fund benchmark by the Investment Policy Statement's "
                 "review thresholds, and held stocks at or past their price target (a possible sell or trim).", "Portfolio")
    th = review.thresholds()
    hs = review.holdings()
    if not hs:
        st.info("No held stocks yet. A stock counts once its latest pitch vote is Added, or once an editor loads "
                "the FactSet holdings files (Library > Trading history).")
        return
    if trading.use_for_holdings():
        stt_ = trading.status()
        st.caption(f"Held list from the FactSet holdings files as of {stt_['holdings_as_of']} (Library > Trading "
                   "history); held names not in the library are left out.")
        if stt_["stale"]:
            st.warning(f"The holdings files are more than {trading.STALE_DAYS} days old; the held list may be out of date.")
    with st.spinner(f"Getting prices for {len(hs)} held stocks and their benchmarks..."):
        close, err = _review_prices(hs)
    if err:
        st.warning(err)
    res = review.run(close, hs, th)
    c = review.counts(res)
    as_of = max((r["last_date"] for r in res if r["last_date"]), default=dt.date.today().isoformat())
    m = st.columns(5)
    m[0].metric("Held stocks", c["held"], help="In the latest FactSet holdings files, if loaded; else latest pitch "
                                               "voted Added and not dropped by a later revisit.")
    m[1].metric(f"Serious review ({th['ips_serious_pts']:g}+ pts)", c["serious"])
    m[2].metric(f"Review ({th['ips_review_pts']:g}+ pts)", c["review"])
    m[3].metric(f"Past PT ({th['pt_past_pct']:g}%+)", c["past_pt"])
    m[4].metric("At PT", c["at_pt"])
    st.caption(f"Prices to {as_of} (Yahoo adjusted closes, so dividends count). " + review.describe(th)
               + (" Change the thresholds in **Settings**." if is_editor() else ""))

    a, b, e = st.columns(3)
    pdf = review.build_pdf(res, th, as_of)
    a.download_button("Download report (PDF)", pdf, file_name=f"AIM_IPS_review_{as_of}.pdf", mime="application/pdf",
                      type="primary", width="stretch")
    b.download_button("Download table (CSV)", pd.DataFrame(review.table(res)).to_csv(index=False).encode(),
                      file_name=f"AIM_IPS_review_{as_of}.csv", mime="text/csv", width="stretch")
    if is_editor():
        with e.popover("Email the report", width="stretch"):
            if not report.email_ready():
                st.caption("Email isn't set up. Add SMTP_USER and SMTP_PASSWORD (the club Gmail and its app password) "
                           "to the app's secrets.")
            else:
                to = st.text_area("Send to (comma separated)", report.email_settings()["to"], key="rv_to")
                if st.button("Send now", type="primary", key="rv_send"):
                    rcpt = report.parse_recipients(to)
                    if not rcpt:
                        st.error("Enter at least one email address.")
                    else:
                        body = (f"{c['serious']} serious review, {c['review']} review, {c['past_pt']} past price target, "
                                f"{c['at_pt']} at price target, out of {c['held']} held stocks (prices to {as_of}).")
                        try:
                            report.send_pdf(pdf, f"AIM_IPS_review_{as_of}.pdf", f"AIM IPS review triggers, {as_of}", body, rcpt)
                        except Exception as ex:  # noqa: BLE001
                            st.error(f"Sending failed: {ex}")
                        else:
                            db.log(who(), "emailed IPS review report", None, f"{as_of} to {len(rcpt)} recipient(s)")
                            st.success(f"Sent to {len(rcpt)} recipient(s).")

    st.markdown(RV_CSS, unsafe_allow_html=True)
    st.subheader("IPS review triggers")
    st.caption("Stock return minus its fund benchmark's, in percentage points, over each window ending on the latest "
               "close. * = held for less than the window, so measured from the pitch date.")
    flagged = [r for r in res if r["ips"]]
    if flagged:
        st.markdown(_review_table(flagged), unsafe_allow_html=True)
    else:
        st.success(f"No held stock trails its benchmark by {th['ips_review_pts']:g} points or more over any window.")

    st.subheader("At or past the price target")
    st.caption("Latest close vs. the latest price target (a revisit's target replaces the pitch's). Past the target "
               "means the pitch's upside is used up: revisit the thesis, raise the target, or trim/sell.")
    pts = sorted([r for r in res if r["pt_level"] or r["pt_check"]], key=lambda r: (bool(r["pt_check"]), -(r["pt_gap"] or 0)))
    if pts:
        st.markdown(_pt_table(pts), unsafe_allow_html=True)
    else:
        st.success("No held stock has reached its price target.")

    st.selectbox("Open a stock page", [r["ticker"] for r in res], index=None, key="rv_pt_open",
                 format_func=lambda x: f"{x} · {next((r['name'] for r in res if r['ticker'] == x), '')}",
                 placeholder="Pick a held stock to open its page…", on_change=_rv_open_pick)

    rest = [r for r in res if not r["ips"]]
    with st.expander(f"All other held stocks ({len(rest)}): no IPS trigger"):
        if rest:
            st.markdown(_review_table(rest, flags=False), unsafe_allow_html=True)
    no_pt = [r["ticker"] for r in res if not r.get("pt")]
    if no_pt:
        st.caption(f"No price target on file for: {', '.join(no_pt)} (add it under Pitch details).")


def _rv_open_pick():
    t = st.session_state.get("rv_pt_open")
    st.session_state.rv_pt_open = None
    if t:
        go_stock(t)


def review_settings() -> None:
    st.subheader("Review flags (IPS thresholds and price target)")
    th = review.thresholds()
    st.caption("Used on the **Review flags** page, the stock page badge and the review report.")
    with st.form("rv_th"):
        a, b, c, d = st.columns(4)
        v1 = a.number_input("IPS review: trails benchmark by (pts)", 1.0, 100.0, th["ips_review_pts"], 1.0)
        v2 = b.number_input("Serious review: trails by (pts)", 1.0, 100.0, th["ips_serious_pts"], 1.0)
        v3 = c.number_input("At PT: price past target by (%)", -50.0, 100.0, th["pt_reached_pct"], 1.0)
        v4 = d.number_input("Past PT: price past target by (%)", -50.0, 200.0, th["pt_past_pct"], 1.0)
        if st.form_submit_button("Save thresholds"):
            if v2 < v1 or v4 < v3:
                st.error("The stronger threshold must be at least the first one.")
            else:
                review.save_thresholds({"ips_review_pts": v1, "ips_serious_pts": v2, "pt_reached_pct": v3, "pt_past_pct": v4})
                db.log(who(), "changed review thresholds", None, f"IPS {v1:g}/{v2:g} pts, PT {v3:g}/{v4:g}%")
                st.success("Saved.")


# ================================================================== ACTIVITY
def page_activity():
    st.header("Activity")
    st.caption("Every upload and edit, newest first.")
    log = db.rows("SELECT at AS 'When (UTC)', who AS 'Who', action AS 'What', ticker AS 'Ticker', detail AS 'Detail' "
                  "FROM audit ORDER BY id DESC LIMIT 500")
    if log:
        st.dataframe(pd.DataFrame(log), hide_index=True, width="stretch")
    else:
        st.info("Nothing yet.")


def footer():
    st.markdown('<div class="aim-foot">No API key needed: the AI reading is done in each student\'s own chatbot with '
                'the library\'s prompts (see AI prompts). '
                + ("Saved permanently to the club's Supabase storage, with a daily backup." if cloud.enabled()
                   else f"Data folder: {ui.esc(db.DATA_DIR)}") + '</div>', unsafe_allow_html=True)


# One upload of the library per page run, however many changes it made (pushed even if the run ends in st.rerun).
with db.deferred_push():
    {"Search": page_search, "Stock page": page_stock, "Upload a pitch": page_upload, "Bulk upload": page_bulk,
     "KPI report": page_report, "Review flags": page_review, "Trends": page_trends, "Fixed Income": page_fixed_income, "AI prompts": page_prompts, "Library": page_library, "Activity": page_activity,
     "Settings": page_settings}[page]()
footer()
