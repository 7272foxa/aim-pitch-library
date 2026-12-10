"""Look and feel: the same palette, type and layout as the web/offline version (IBM Plex, deep green accent,
one 1120px column, sticky top bar with tabs, cards and chips)."""
from __future__ import annotations

import html
from urllib.parse import quote

import streamlit as st

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500&family=IBM+Plex+Sans+Condensed:wght@600;700&family=IBM+Plex+Sans:wght@400;500;600;700&display=swap');
:root {
  /* Marquette University: blue #003366, gold #FFCC00 */
  --mu-blue: #003366; --mu-gold: #FFCC00; --mu-gold-deep: #B38F00;
  --bg: #ffffff; --surface: #ffffff; --surface-2: #f1f4f8; --line: #d5dde7; --fg: #14202e; --muted: #556275;
  --accent: #003366; --accent-fg: #ffffff; --accent-soft: #e3ebf4;
  --good: #1d7a46; --good-soft: #e1f3e8; --warn: #9a5b00; --warn-soft: #fbefd9; --bad: #b3261e; --bad-soft: #fbe4e2;
  --font-body: "IBM Plex Sans", system-ui, -apple-system, "Segoe UI", sans-serif;
  --font-head: "IBM Plex Sans Condensed", "IBM Plex Sans", system-ui, sans-serif;
  --font-mono: "IBM Plex Mono", ui-monospace, Menlo, monospace;
}
html, body, .stApp { background: var(--bg); }
.stApp, .stApp p, .stApp li, .stApp label, .stApp input, .stApp textarea, .stApp button { font-family: var(--font-body); }
.stApp h1, .stApp h2, .stApp h3, .stApp h4 { font-family: var(--font-head) !important; color: var(--fg); letter-spacing: 0; }
.stApp h1 { font-size: 28px !important; line-height: 1.15 !important; font-weight: 700 !important; }
.stApp h2 { font-size: 21px !important; font-weight: 700 !important; }
.stApp h3 { font-size: 17px !important; font-weight: 600 !important; }
code, .stCode, pre { font-family: var(--font-mono) !important; }

/* one centered working column */
[data-testid="stMainBlockContainer"], .block-container { max-width: 1152px !important; padding: 0 16px 64px !important; }
header[data-testid="stHeader"] { display: none !important; }
[data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"], [data-testid="collapsedControl"] { display: none; }

/* sticky top bar in Marquette blue with a gold rule: brand left, tabs right */
.st-key-topbar { position: sticky; top: 0; z-index: 990; background: var(--mu-blue); margin-bottom: 12px;
  padding: 8px 0 !important; box-shadow: 0 0 0 100vmax var(--mu-blue), 0 4px 0 100vmax var(--mu-gold); clip-path: inset(0 -100vmax -4px); }
[data-testid="stToolbar"], [data-testid="stDecoration"] { display: none !important; }
@media (max-width: 640px) { .st-key-topbar { position: static; } }
[data-testid="stAppViewContainer"] > section, [data-testid="stMain"] { padding-top: 0 !important; }
.st-key-topbar [data-testid="stHorizontalBlock"] { align-items: center; }
.aim-brand { margin-top: -6px; font-family: var(--font-head); font-weight: 700; font-size: 19px; color: #ffffff; white-space: nowrap; line-height: 1.2; }
.aim-brand small { font-family: var(--font-mono); font-weight: 400; font-size: 11px; color: var(--mu-gold);
  letter-spacing: .06em; text-transform: uppercase; margin-left: 8px; }
.st-key-topbar [data-testid="stButtonGroup"] { justify-content: flex-end; }
.st-key-topbar [data-testid="stElementContainer"] { margin: 0; }
.st-key-topbar [data-testid="stMarkdownContainer"] p { margin: 0; }
/* wrap is only a safety net: if the tabs ever outgrow the bar they drop to a second row instead of running under the title */
.st-key-topbar [data-testid="stButtonGroup"] > div { flex-wrap: wrap; justify-content: flex-end; gap: 0; }
/* one row: brand and Editing take only the width they need, the tabs get the rest */
.st-key-topbar [data-testid="stHorizontalBlock"] { flex-wrap: nowrap !important; gap: 16px; }
.st-key-topbar [data-testid="stColumn"]:first-child,
.st-key-topbar [data-testid="stColumn"]:nth-child(3) { flex: 0 0 auto !important; width: auto !important; min-width: 0 !important; }
.st-key-topbar [data-testid="stColumn"]:nth-child(2) { flex: 1 1 auto !important; width: auto !important; min-width: 0 !important; }
.st-key-topbar [data-testid="stColumn"]:nth-child(2) [data-testid="stVerticalBlock"] { align-items: flex-end; }
.st-key-topbar button[data-variant="segmented_control"] {
  border: 0 !important; background: transparent !important; color: rgba(255,255,255,.82) !important; box-shadow: none !important;
  border-radius: 6px !important; padding: 6px 7px !important; min-height: 0 !important; white-space: nowrap; }
.st-key-topbar button[data-variant="segmented_control"] p { font-size: 14px; font-weight: 500; white-space: nowrap; }
/* narrow windows: let the tabs wrap again rather than spill off the bar */
@media (max-width: 1100px) {
  .st-key-topbar [data-testid="stButtonGroup"] > div { flex-wrap: wrap; }
  .st-key-topbar [data-testid="stHorizontalBlock"] { flex-wrap: wrap !important; } }
.st-key-topbar button[data-variant="segmented_control"]:hover { color: #ffffff !important; background: rgba(255,255,255,.08) !important; }
.st-key-topbar button[data-variant="segmented_control"][aria-checked="true"] {
  background: var(--mu-gold) !important; color: var(--mu-blue) !important; }
.st-key-topbar button[data-variant="segmented_control"][aria-checked="true"] p { font-weight: 600; }
.st-key-topbar [data-testid="stPopover"] button { white-space: nowrap; background: transparent !important;
  color: #ffffff !important; border-color: rgba(255,255,255,.5) !important; }
.st-key-topbar [data-testid="stPopover"] button p { color: #ffffff !important; }
.stButton button[kind="primary"], .stFormSubmitButton button[kind="primaryFormSubmit"], .stDownloadButton button[kind="primary"] {
  background: var(--mu-blue) !important; border-color: var(--mu-blue) !important; color: #fff !important; }
.stButton button[kind="primary"]:hover, .stFormSubmitButton button[kind="primaryFormSubmit"]:hover {
  background: #00264d !important; border-color: var(--mu-gold) !important; }
.aim-logo { width: 44px; height: 44px; border-radius: 8px; flex: none; background-repeat: no-repeat;
  background-position: center; background-size: contain; }
.aim-logo.sm { width: 24px; height: 24px; border-radius: 4px; align-self: center; }

.stApp [data-baseweb="input"], .stApp [data-baseweb="base-input"], .stApp [data-baseweb="input"] input,
.stApp [data-baseweb="select"] > div, .stApp [data-baseweb="textarea"], .stApp [data-baseweb="textarea"] textarea,
.stApp [data-testid="stFileUploaderDropzone"],
.stApp .stSelectbox div:has(> input), .stApp .stMultiSelect div:has(> input), .stApp .stTextInput div:has(> input),
.stApp .stDateInput div:has(> input), .stApp .stNumberInput div:has(> input), .stApp .stTextArea div:has(> textarea) { background: #ffffff !important; }
.stApp [data-baseweb="input"], .stApp [data-baseweb="select"] > div, .stApp [data-baseweb="textarea"] { border: 1px solid var(--line) !important; }
/* cards, chips, small type */
[data-testid="stVerticalBlockBorderWrapper"] { background: var(--surface); border-color: var(--line) !important; border-radius: 6px; }
.aim-eyebrow { font-family: var(--font-mono); font-size: 11px; text-transform: uppercase; letter-spacing: .08em; color: var(--muted); }
.aim-sub { color: var(--muted); margin: 2px 0 12px; }
.aim-tk { font-family: var(--font-mono); font-weight: 500; letter-spacing: .02em; font-variant-numeric: tabular-nums; }
.aim-title { font-family: var(--font-head); font-weight: 600; font-size: 17px; color: var(--fg); display: flex; gap: 8px;
  align-items: baseline; flex-wrap: wrap; margin-bottom: 4px; }
.aim-chips { display: inline-flex; gap: 6px; flex-wrap: wrap; vertical-align: middle; }
.aim-chip { display: inline-flex; align-items: center; font-size: 12px; font-weight: 500; padding: 2px 8px; border-radius: 99px;
  background: var(--surface-2); color: var(--muted); white-space: nowrap; font-family: var(--font-body); }
.aim-chip.good { background: var(--good-soft); color: var(--good); } .aim-chip.warn { background: var(--warn-soft); color: var(--warn); }
.aim-chip.bad { background: var(--bad-soft); color: var(--bad); } .aim-chip.accent { background: var(--accent-soft); color: var(--accent); }
.aim-meta { display: flex; flex-wrap: wrap; gap: 4px 14px; color: var(--muted); font-size: 13px; }
.aim-meta b { color: var(--fg); font-weight: 600; }
.aim-snip { color: var(--muted); font-size: 13px; margin-top: 6px; }
.aim-snip strong { color: var(--fg); background: var(--accent-soft); font-weight: 500; padding: 0 2px; border-radius: 3px; }
.aim-foot { color: var(--muted); font-size: 12px; margin-top: 48px; border-top: 1px solid var(--line); padding-top: 12px; }

/* tabs inside a stock page */
.stTabs [data-baseweb="tab-list"] { gap: 4px; border-bottom: 1px solid var(--line); }
.stTabs [data-baseweb="tab"] { font-weight: 500; color: var(--muted); }
.stTabs [aria-selected="true"] { color: var(--accent) !important; }
.stTabs [data-baseweb="tab-highlight"] { background-color: var(--mu-gold) !important; height: 3px; }
[data-testid="stMetricValue"] { font-family: var(--font-head); font-weight: 600; }
[data-testid="stMetricLabel"] p { font-family: var(--font-mono); font-size: 11px !important; text-transform: uppercase; letter-spacing: .06em; color: var(--muted); }
</style>
"""


def inject() -> None:
    st.html(CSS)


def esc(x) -> str:
    return html.escape(str(x if x is not None else ""))


def chip(text, tone: str = "") -> str:
    return f'<span class="aim-chip {tone}">{esc(text)}</span>'


def added_chip(added: str | None, kind: str = "pitch") -> str:
    if not added:
        return ""
    if added not in ("Yes", "No"):
        return chip("Vote unknown" if kind == "pitch" else "Decision unknown")
    word = ("Added" if kind == "pitch" else "Kept") if added == "Yes" else ("Not added" if kind == "pitch" else "Not kept")
    return chip(word, "good" if added == "Yes" else "bad")


def logo_url(website: str | None, size: int = 128) -> str | None:
    """The company's site icon via Google's free favicon service (no key). None without a website."""
    if not website:
        return None
    from urllib.parse import urlsplit
    w = website.strip()
    host = urlsplit(w if "://" in w else "https://" + w).netloc.lower().removeprefix("www.")
    return f"https://www.google.com/s2/favicons?domain={host}&sz={size}" if host else None


def logo_img(img: tuple[bytes, str] | None, small: bool = False) -> str:
    """An inline logo from (bytes, mime type), or nothing."""
    if not img:
        return ""
    import base64
    data, mime = img
    uri = f"data:{mime};base64,{base64.b64encode(data).decode()}"
    return f'<span class="aim-logo{" sm" if small else ""}" style="background-image:url(\'{uri}\')"></span>'


def page_head(title: str, sub: str = "", eyebrow: str = "") -> None:
    parts = []
    if eyebrow:
        parts.append(f'<div class="aim-eyebrow">{esc(eyebrow)}</div>')
    parts.append(f"<h1 style='margin:2px 0 0'>{esc(title)}</h1>")
    if sub:
        parts.append(f'<p class="aim-sub">{sub}</p>')
    st.markdown("".join(parts), unsafe_allow_html=True)
