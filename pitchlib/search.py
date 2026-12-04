"""Full-text search over pitches, ranked by relevance (SQLite FTS5 / BM25 with field weights)."""
from __future__ import annotations

import re

from . import db

# Column weights for bm25(): pitch_id, ticker, name, sector, industry, summary, items, doctext
WEIGHTS = "0, 20.0, 12.0, 6.0, 6.0, 4.0, 4.0, 1.0"


def _fts_query(q: str, mode: str) -> str:
    phrases = re.findall(r'"([^"]+)"', q)
    rest = re.sub(r'"[^"]+"', " ", q)
    words = [w for w in re.findall(r"[\w.\-]+", rest) if w]
    terms = [f'"{p}"' for p in phrases] + [f'"{w}"*' for w in words]
    return f" {mode} ".join(terms)


def search(q: str, portfolio: str | None = None, sector: str | None = None, kind: str | None = None,
           themes: list[str] | None = None, added: str | None = None) -> list[dict]:
    """themes: only pitches with a driver of any of these types. added: 'Yes' = stocks whose latest pitch was
    added to a portfolio, 'No' = voted down, 'Unknown' = vote not known."""
    q = (q or "").strip()
    filters, params = [], []
    if portfolio == db.ALL_COMPETITIONS:
        filters.append("p.portfolio IN (SELECT name FROM portfolios WHERE type = 'competition')")
    elif portfolio == db.ALL_FUNDS:
        filters.append("COALESCE(p.portfolio, '') NOT IN (SELECT name FROM portfolios WHERE type = 'competition')")
    elif portfolio:
        filters.append("p.portfolio = ?"); params.append(portfolio)
    if sector:
        filters.append("s.sector = ?"); params.append(sector)
    if kind:
        filters.append("p.kind = ?"); params.append(kind)
    if added in ("Yes", "No", "Unknown"):  # the stock's status: its latest original pitch's vote
        cond = {"Yes": "q.added = 'Yes'", "No": "q.added = 'No'",
                "Unknown": "COALESCE(q.added, '') NOT IN ('Yes', 'No')"}[added]
        filters.append(f"""EXISTS (SELECT 1 FROM pitches q WHERE q.ticker = p.ticker
            AND q.kind = 'pitch' AND {cond} AND q.id = (SELECT id FROM pitches r WHERE r.ticker = p.ticker
            AND r.kind = 'pitch' ORDER BY COALESCE(r.pitch_date, r.created_at) DESC LIMIT 1))""")
    if themes:
        filters.append("p.id IN (SELECT pitch_id FROM items WHERE type='driver' AND ("
                       + " OR ".join("('; ' || themes || '; ') LIKE ?" for _ in themes) + "))")
        params.extend(f"%; {t}; %" for t in themes)
    where = (" AND " + " AND ".join(filters)) if filters else ""

    base = """SELECT p.id AS pitch_id, p.ticker, p.kind, p.portfolio, p.pitch_date, p.recommendation, p.price_target,
                     p.price_target_currency, p.added, p.analysts, p.exec_summary, p.extraction_status,
                     s.name, s.sector, s.industry, s.website"""
    if not q:
        return db.rows(base + f""", 0 AS score, '' AS snippet FROM pitches p JOIN stocks s ON s.ticker=p.ticker
                       WHERE 1=1 {where} ORDER BY COALESCE(p.pitch_date, p.created_at) DESC""", params)

    results, seen = [], set()
    # Exact ticker match first, then all-words matches, then any-word matches.
    for r in db.rows(base + f""", 1000 AS score, '' AS snippet FROM pitches p JOIN stocks s ON s.ticker=p.ticker
                     WHERE UPPER(p.ticker) = ? {where} ORDER BY p.pitch_date DESC""", [q.upper(), *params]):
        seen.add(r["pitch_id"]); results.append(r)
    for mode in ("AND", "OR"):
        fq = _fts_query(q, mode)
        if not fq:
            break
        try:
            found = db.rows(base + f""", -bm25(search_index, {WEIGHTS}) AS score,
                        snippet(search_index, -1, '**', '**', ' … ', 18) AS snippet
                        FROM search_index JOIN pitches p ON p.id = search_index.pitch_id
                        JOIN stocks s ON s.ticker = p.ticker
                        WHERE search_index MATCH ? {where}
                        ORDER BY bm25(search_index, {WEIGHTS})""", [fq, *params])
        except Exception:  # noqa: BLE001 - malformed query: fall back to nothing rather than crash
            found = []
        for r in found:
            if r["pitch_id"] not in seen:
                seen.add(r["pitch_id"]); results.append(r)
    return results
