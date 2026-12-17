"""Upload pipeline: store files, read text, create the pitch, import the AI pitch file, index for search."""
from __future__ import annotations

import json
import re
import uuid
from pathlib import Path

from . import aifile, db, market, parsing


def safe_name(name: str) -> str:
    return re.sub(r"[^\w.\-]+", "_", name)


def ensure_stock(ticker: str, overrides: dict | None = None, only_blank: bool = False) -> tuple[dict, str | None]:
    """Make sure the stock exists, auto-filling name/sector/industry from Yahoo Finance.
    only_blank: the overrides only fill company fields that are blank (for re-uploads of a stock already in the library)."""
    ticker = ticker.strip().upper()
    existing = db.stock(ticker)
    if only_blank and existing and overrides:
        overrides = {k: v for k, v in overrides.items() if not (existing.get(k) or "").strip()}
    err = None
    profile = {}
    if not existing or not existing.get("name"):
        profile, err = market.lookup(ticker)
        profile = profile or {}
    profile.update({k: v for k, v in (overrides or {}).items() if v})
    db.upsert_stock(ticker, **{k: profile.get(k) for k in ("name", "sector", "industry", "industry_key", "country", "currency")})
    if profile.get("website"):
        db.set_website(ticker, profile["website"])
    return db.stock(ticker), err


def add_pitch(ticker: str, kind: str, portfolio: str, pitch_date: str | None, added: str | None,
              files: list[tuple[str, bytes]]) -> tuple[int, list[str]]:
    """Create a pitch (or revisit) and attach files: [(filename, bytes)]. Returns (pitch_id, warnings)."""
    pid = db.create_pitch(ticker.strip().upper(), kind, portfolio, pitch_date, added)
    return pid, add_files(pid, files)


def add_files(pitch_id: int, files: list[tuple[str, bytes]]) -> list[str]:
    """Attach more files to an existing pitch. Marks it for re-extraction. Returns warnings."""
    p = db.pitch(pitch_id)
    warnings = []
    for fname, data in files:
        fname = Path(fname).name
        if Path(fname).suffix.lower() not in parsing.SUPPORTED:
            warnings.append(f"{fname}: skipped (only PDF, DOCX, XLSX, PPTX are supported)")
            continue
        text, readable, note = parsing.extract_text(fname, data)
        path = db.same_stored_file(fname, text) or db.save_file(
            p["ticker"], pitch_id, f"{uuid.uuid4().hex[:6]}_{safe_name(fname)}", data)
        if note:
            warnings.append(f"{fname}: {note}")
        role = "revisit" if p["kind"] == "revisit" else parsing.guess_role(fname)
        db.add_document(pitch_id, fname, str(path), role, text, readable, note)
    if p["extraction_status"] == "done":
        db.update_pitch(pitch_id, extraction_error="New files were added after the AI pitch file was imported. "
                        "If they change the thesis, run the prompt again with all files and re-import.")
    db.reindex(pitch_id)
    return warnings


def find_pitch(ticker: str, kind: str, pitch_date: str | None) -> dict | None:
    """An existing pitch with the same ticker, type and date (used to add files instead of duplicating)."""
    if pitch_date:
        return db.one("SELECT * FROM pitches WHERE ticker=? AND kind=? AND pitch_date=? ORDER BY id DESC LIMIT 1",
                      (ticker.upper(), kind, pitch_date))
    if kind == "pitch":  # undated original pitch: match the single original pitch if there is exactly one
        found = db.rows("SELECT * FROM pitches WHERE ticker=? AND kind='pitch'", (ticker.upper(),))
        return found[0] if len(found) == 1 else None
    return None


def fill_blanks(pitch_id: int, **values) -> tuple[list[str], list[str]]:
    """Fill fields of an existing pitch that are blank from a new upload of the same pitch. Values already there are
    kept; a different new value is reported as a conflict. A vote of Unknown counts as blank.
    Returns (filled labels, conflict notes)."""
    p = db.pitch(pitch_id)
    filled, conflicts, upd = [], [], {}
    for col, new in values.items():
        if new is None or (isinstance(new, str) and not new.strip()) or (col == "added" and new not in ("Yes", "No")):
            continue
        if isinstance(new, (list, dict)) and not new:
            continue
        cur = p.get(col)
        blank = (cur is None or (isinstance(cur, (str, list, dict)) and not (cur.strip() if isinstance(cur, str) else cur))
                 or (col == "added" and cur not in ("Yes", "No")))
        label = FIELD_LABELS.get(col, col)
        if blank:
            upd[col] = new
            filled.append(label)
        elif col not in ("catalysts", "price_target_currency") and not _same(cur, new):
            conflicts.append(f"{label} '{_short(cur)}' (the new upload says '{_short(new)}')")
    if upd:
        db.update_pitch(pitch_id, **upd)
    return filled, conflicts


def _same(a, b) -> bool:
    try:
        return abs(float(a) - float(b)) < 1e-9
    except (TypeError, ValueError):
        return " ".join(str(a).split()).lower() == " ".join(str(b).split()).lower()


def _short(x, n: int = 60) -> str:
    x = " ".join(str(x).split())
    return x if len(x) <= n else x[:n - 1] + "…"


FIELD_LABELS = {"portfolio": "portfolio", "added": "vote", "pitch_date": "date", "analysts": "analysts",
                "recommendation": "recommendation", "price_target": "price target",
                "price_target_currency": "price target currency", "price_at_pitch": "price at pitch",
                "exec_summary": "thesis summary", "catalysts": "catalysts"}


def merge_note(filled: list[str], conflicts: list[str]) -> str:
    """One line for the upload log about what a merge into an existing pitch filled in or kept."""
    parts = []
    if filled:
        parts.append("filled blank " + ", ".join(filled))
    if conflicts:
        parts.append("kept existing values where the upload differs: " + "; ".join(conflicts))
    return ". ".join(parts) if parts else "no blank fields to fill"


def import_ai_file(pitch_id: int, text: str, filename: str = "ai_pitch_file.json",
                   fill_only: bool = False) -> tuple[list[str], list[str]]:
    """Check a student's AI pitch file and load it into the pitch. Returns (errors, warnings).
    On errors nothing is changed. The checked file is saved next to the pitch's documents.
    fill_only (a re-upload of a pitch already in the library): only blank fields are filled, values already there are
    kept (differences are listed in the warnings), and drivers/risks/KPIs are loaded only if the pitch has none."""
    p = db.pitch(pitch_id)
    out, errors, warns = aifile.read(text, expect_ticker=p["ticker"], expect_kind=p["kind"])
    if errors:
        return errors, warns
    docs = [d for d in db.documents(pitch_id) if d["readable"]]
    corpus = "\n\n".join(d["text"] or "" for d in docs)
    if corpus.strip():
        missing = aifile.verify_quotes(out, corpus)
        if missing:
            warns.append(f"{missing} quote(s) were not found word for word in the documents (marked ⚠ on the stock page).")
    else:
        aifile.verify_quotes(out, "")
        warns.append("No readable documents are attached yet, so quotes could not be checked. Add the original files.")
    summary = out["exec_summary"]
    if out.get("thesis_status"):
        summary = f"Thesis {out['thesis_status']}. " + summary
    fields = dict(
        analysts=", ".join(out["analysts"]) or None,
        recommendation=out["recommendation"],
        price_target=out["price_target"],
        price_target_currency=out["price_target_currency"] or (db.stock(p["ticker"]) or {}).get("currency"),
        price_at_pitch=out["price_at_pitch"],
        exec_summary=summary,
        catalysts=out["catalysts"],
        extraction_status="done",
        extraction_error=None,
    )
    if out.get("portfolio") and out["portfolio"] in db.portfolios():
        if not p.get("portfolio"):
            fields["portfolio"] = out["portfolio"]
        elif p["portfolio"] != out["portfolio"]:
            warns.append(f"The file says {out['portfolio']} but the library has {p['portfolio']}; kept the library's portfolio.")
    elif not p.get("portfolio"):
        warns.append("The portfolio is blank (the files didn't say). Set it under Pitch details > Correct the pitch details.")
    if not p.get("pitch_date") and out["pitch_date"]:
        fields["pitch_date"] = out["pitch_date"]
    elif p.get("pitch_date") and out["pitch_date"] and out["pitch_date"] != p["pitch_date"]:
        warns.append(f"The file says {out['pitch_date']} but the library has {p['pitch_date']}; kept the library's date.")
    has_items = bool(db.one("SELECT 1 FROM items WHERE pitch_id=? LIMIT 1", (pitch_id,)))
    if fill_only:
        keep_status = {k: fields.pop(k) for k in ("extraction_status", "extraction_error")}
        filled, conflicts = fill_blanks(pitch_id, **fields)
        if not has_items:
            db.update_pitch(pitch_id, **keep_status)
        if filled:
            warns.append("Filled blank " + ", ".join(filled) + " on the existing pitch.")
        warns += [f"Kept the existing {c}" for c in conflicts]
    else:
        db.update_pitch(pitch_id, **fields)
    s = db.stock(p["ticker"]) or {}
    fill = {k: out[k] for k in ("sector", "industry") if out.get(k) and not s.get(k)}
    if out.get("company") and not s.get("name"):
        fill["name"] = out["company"]
    if out.get("website"):
        db.set_website(p["ticker"], out["website"])
    if fill:
        db.upsert_stock(p["ticker"], **{**{k: s.get(k) for k in ("name", "sector", "industry", "industry_key", "country", "currency")}, **fill})
    items = [dict(it, type="driver") for it in out["drivers"]] + [dict(it, type="risk") for it in out["risks"]]
    if fill_only and has_items:
        warns.append("The existing pitch already has drivers, risks and KPIs, so they were kept. To replace them, "
                     "use Replace the AI pitch file on the stock page.")
        db.reindex(pitch_id)
        return [], warns
    db.replace_extraction(pitch_id, p["ticker"], items, out["comps"])
    db.save_file(p["ticker"], pitch_id, "ai_pitch_file.json", json.dumps(out, indent=2).encode("utf-8"))
    db.reindex(pitch_id)
    return [], warns


def match_ai_file(out: dict) -> tuple[dict | None, str]:
    """Find the pitch an AI file belongs to: same ticker and kind, then same date, else the only one."""
    found = db.rows("SELECT * FROM pitches WHERE ticker=? AND kind=? ORDER BY pitch_date", (out["ticker"], out["kind"]))
    if not found:
        return None, f"no {out['kind']} for {out['ticker']} in the library yet. Upload its documents first."
    if out.get("pitch_date"):
        same = [p for p in found if p["pitch_date"] == out["pitch_date"]]
        if len(same) == 1:
            return same[0], ""
        undated = [p for p in found if not p["pitch_date"]]
        if not same and len(undated) == 1:
            return undated[0], ""
    if len(found) == 1:
        return found[0], ""
    return None, (f"{out['ticker']} has {len(found)} {out['kind']}es and none match the file's date "
                  f"({out.get('pitch_date') or 'none'}). Import it from that {out['kind']}'s page instead.")


_JUNK_PARTS = {"__MACOSX"}
_NOT_TICKERS = {"AIM", "PITCH", "PITCHES", "DECK", "MODEL", "FINAL", "DRAFT", "COPY", "WRITEUP", "REVISIT", "UPDATE",
                "INTL", "SMALL", "CAP", "FUND", "FALL", "SPRING", "THE", "NEW", "OLD", "Q1", "Q2", "Q3", "Q4"}
_TICKER_RE = re.compile(r"\s*([A-Za-z0-9]{1,6}(?:\.[A-Za-z]{1,3})?)(?=[\s_\-]|$)")


def is_junk(path: str) -> bool:
    parts = Path(path).parts
    name = Path(path).name
    return (any(p in _JUNK_PARTS for p in parts) or name.startswith(("~$", "._", "."))
            or Path(path).suffix.lower() not in parsing.SUPPORTED | {".json", ".txt"})


def _ticker_token(text: str, require_upper: bool) -> str:
    m = _TICKER_RE.match(text)
    if not m:
        return ""
    tok = m.group(1)
    base = tok.split(".")[0]
    if tok.upper() in _NOT_TICKERS or (base.isdigit() and "." not in tok) or (require_upper and tok != tok.upper()):
        return ""
    if re.fullmatch(r"(19|20)\d\d", base):
        return ""
    return tok.upper()


def guess_ticker(path: str) -> str:
    """Bulk upload helper. Works on a file name or a path inside a zip / folder:
    'AAPL_writeup.pdf', 'AAPL - deck.pptx', 'History/AAPL/2024 pitch/model.xlsx' -> 'AAPL'."""
    p = Path(path)
    tok = _ticker_token(p.stem, require_upper=True)
    if tok:
        return tok
    for part in reversed(p.parts[:-1]):  # nearest folder first
        tok = _ticker_token(part, require_upper=True)
        if tok:
            return tok
    return _ticker_token(p.stem, require_upper=False)


def guess_date(path: str) -> str | None:
    m = re.search(r"(20\d\d)[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])", path)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else None


def guess_kind(path: str) -> str | None:
    low = path.lower()
    return "revisit" if ("revisit" in low or "pm review" in low or "pm update" in low) else None


def expand_uploads(items: list[tuple[str, bytes]], problems: list[str] | None = None) -> list[tuple[str, bytes]]:
    """Unpack any .zip files (nested folders kept in the path) and drop junk files."""
    import io
    import zipfile

    out = []
    for name, data in items:
        if name.lower().endswith(".zip"):
            try:
                with zipfile.ZipFile(io.BytesIO(data)) as z:
                    for info in z.infolist():
                        if not info.is_dir() and not is_junk(info.filename):
                            out.append((info.filename, z.read(info)))
            except (zipfile.BadZipFile, EOFError, OSError, ValueError) as e:
                (problems if problems is not None else []).append(f"{name}: could not be opened as a .zip ({e}). It may be damaged or only partly "
                                "uploaded; try again, or upload the files inside it directly.")
        elif not is_junk(name):
            out.append((name, data))
    return out


def read_local_folder(folder: str) -> list[tuple[str, bytes]]:
    """All supported files (and zips) under a folder on this computer, paths relative to it."""
    root = Path(folder).expanduser()
    items = []
    for f in sorted(root.rglob("*")):
        if f.is_file() and (f.suffix.lower() == ".zip" or not is_junk(str(f.relative_to(root)))):
            items.append((str(f.relative_to(root)), f.read_bytes()))
    return expand_uploads(items)
