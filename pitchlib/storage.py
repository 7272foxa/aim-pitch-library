"""Keep the Supabase bucket small (Settings > Storage): see what takes space, then clean up in one click.

What can go, and why it is safe:
- Old backups: every backup is a full copy of the library, so they add up fastest. Keeps the last 7 days and one copy
  a month for the last 3 months (the daily job keeps the same set).
- Files nothing points to: left behind by deleted or merged pitches, or by an upload that failed half-way. Only files
  older than an hour count, so an upload in progress is never touched.
- Duplicate files: the same file uploaded more than once (same size and checksum). The library rows are pointed at
  one copy and the extra copies are removed. Nothing is downloaded to find them.
- Saved KPI report PDFs: they are rebuilt from the report's saved data when someone downloads them.
- Compacting the database: removes leftover rows of deleted pitches, tidies the search index and reclaims free space.
"""
from __future__ import annotations

import datetime as dt
import os
import re
import sqlite3

from . import cloud, db

GROUPS = [("db/", "Library database (live copy)"), ("backups/", "Backups of the database"),
          ("files/reports/", "Saved KPI report PDFs"), ("files/", "Pitch files (write-ups, models, decks)")]
_MD5 = re.compile(r"[0-9a-f]{32}")   # a plain upload's checksum (multipart uploads have other eTags; skipped)
_AI_JSON = re.compile(r"^files/[^/]+/(\d+)/ai_pitch_file\.json$")


def group_of(key: str) -> str:
    for prefix, label in GROUPS:
        if key.startswith(prefix):
            return label
    return "Other"


def scan() -> list[dict]:
    return cloud.list_all("")


def usage(objs: list[dict]) -> list[dict]:
    out: dict[str, dict] = {label: {"What": label, "Files": 0, "MB": 0.0} for _, label in GROUPS}
    for o in objs:
        g = out.setdefault(group_of(o["key"]), {"What": group_of(o["key"]), "Files": 0, "MB": 0.0})
        g["Files"] += 1
        g["MB"] += o["size"] / 1e6
    rows_ = [dict(r, MB=round(r["MB"], 1)) for r in out.values() if r["Files"]]
    total = sum(o["size"] for o in objs) / 1e6
    return rows_ + [{"What": "Total", "Files": len(objs), "MB": round(total, 1)}]


def _old_enough(o: dict, now: dt.datetime) -> bool:
    try:
        t = dt.datetime.fromisoformat(o["updated"].replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return False
    return (now - t).total_seconds() > 3600


def _ref_keys() -> tuple[set[str], set[int]]:
    paths = {r["path"] for r in db.rows("SELECT path FROM documents")} | \
            {r["path"] for r in db.rows("SELECT path FROM reports WHERE path IS NOT NULL")}
    keys = {cloud.key_of(p) for p in paths if cloud.is_cloud_path(p)}
    pids = {r["id"] for r in db.rows("SELECT id FROM pitches")}
    return keys, pids


def plan(objs: list[dict], today: dt.date | None = None) -> dict:
    """What a clean-up would remove. Nothing is changed here."""
    today = today or dt.date.today()
    now = dt.datetime.now(dt.timezone.utc)
    refs, pids = _ref_keys()

    backups = cloud.backups_to_drop([o["key"] for o in objs if o["key"].startswith("backups/")], today)

    orphans = []
    for o in objs:
        k = o["key"]
        if not k.startswith("files/") or k.startswith("files/reports/") or k in refs or not _old_enough(o, now):
            continue
        m = _AI_JSON.match(k)
        if m and int(m.group(1)) in pids:   # the AI pitch file of a pitch that still exists
            continue
        orphans.append(k)

    # Duplicates among files the library uses: same size + checksum. Keep the oldest key of each set.
    by_sum: dict[tuple[str, int], list[dict]] = {}
    for o in objs:
        if o["key"] in refs and _MD5.fullmatch(o["etag"]) and o["size"] and not o["key"].startswith("files/reports/"):
            by_sum.setdefault((o["etag"], o["size"]), []).append(o)
    dups = []
    for group in by_sum.values():
        if len(group) > 1:
            group.sort(key=lambda o: (o["updated"], o["key"]))
            dups.append({"keep": group[0]["key"], "drop": [o["key"] for o in group[1:]], "size": group[0]["size"]})

    reports = [o["key"] for o in objs if o["key"].startswith("files/reports/")]
    size = {o["key"]: o["size"] for o in objs}
    mb = lambda keys: round(sum(size.get(k, 0) for k in keys) / 1e6, 1)  # noqa: E731
    return {"backups": backups, "backups_mb": mb(backups),
            "orphans": orphans, "orphans_mb": mb(orphans),
            "dups": dups, "dups_n": sum(len(d["drop"]) for d in dups), "dups_mb": mb([k for d in dups for k in d["drop"]]),
            "reports": reports, "reports_mb": mb(reports)}


def db_waste() -> dict:
    """Leftover rows and free space in the database file."""
    q = {
        "search entries for deleted pitches": "SELECT COUNT(*) FROM search_index WHERE pitch_id NOT IN (SELECT id FROM pitches)",
        "documents of deleted pitches": "SELECT COUNT(*) FROM documents WHERE pitch_id NOT IN (SELECT id FROM pitches)",
        "drivers/risks of deleted pitches": "SELECT COUNT(*) FROM items WHERE pitch_id NOT IN (SELECT id FROM pitches)",
        "KPIs of deleted drivers": "SELECT COUNT(*) FROM kpis WHERE item_id NOT IN (SELECT id FROM items)",
        "peers of deleted pitches": "SELECT COUNT(*) FROM comps WHERE pitch_id NOT IN (SELECT id FROM pitches)",
        "stocks with no pitches": "SELECT COUNT(*) FROM stocks WHERE ticker NOT IN (SELECT ticker FROM pitches)",
    }
    conn = sqlite3.connect(db.DB_PATH)
    try:
        out = {k: conn.execute(v).fetchone()[0] for k, v in q.items()}
        page = conn.execute("PRAGMA page_size").fetchone()[0]
        out["free_mb"] = round(conn.execute("PRAGMA freelist_count").fetchone()[0] * page / 1e6, 1)
    finally:
        conn.close()
    out["file_mb"] = round(os.path.getsize(db.DB_PATH) / 1e6, 1)
    return out


def compact_db() -> tuple[float, float]:
    """Remove leftover rows of deleted pitches, merge the search index and VACUUM. Returns (MB before, MB after).
    Stocks with no pitches are kept: they may have trading history or be about to get a pitch."""
    before = os.path.getsize(db.DB_PATH) / 1e6
    with db.connect() as c:
        c.execute("DELETE FROM search_index WHERE pitch_id NOT IN (SELECT id FROM pitches)")
        c.execute("DELETE FROM kpis WHERE item_id IN (SELECT id FROM items WHERE pitch_id NOT IN (SELECT id FROM pitches))")
        c.execute("DELETE FROM items WHERE pitch_id NOT IN (SELECT id FROM pitches)")
        c.execute("DELETE FROM kpis WHERE item_id NOT IN (SELECT id FROM items)")
        c.execute("DELETE FROM comps WHERE pitch_id NOT IN (SELECT id FROM pitches)")
        c.execute("DELETE FROM documents WHERE pitch_id NOT IN (SELECT id FROM pitches)")
        c.execute("INSERT INTO search_index(search_index) VALUES ('optimize')")
    conn = sqlite3.connect(db.DB_PATH, isolation_level=None)
    try:
        conn.execute("VACUUM")
    finally:
        conn.close()
    if cloud.enabled():   # VACUUM changes no rows, so upload it ourselves
        cloud.push_db(db.DB_PATH)
    return round(before, 1), round(os.path.getsize(db.DB_PATH) / 1e6, 1)


def apply(p: dict, backups: bool, orphans: bool, dups: bool, reports: bool) -> dict:
    """Carry out the chosen parts of a plan. Database rows are repointed before any file is deleted."""
    done = {"deleted": 0, "repointed": 0}
    gone: list[str] = []
    if dups and p["dups"]:
        with db.deferred_push(), db.connect() as c:
            for d in p["dups"]:
                for k in d["drop"]:
                    n = c.execute("UPDATE documents SET path=? WHERE path=?",
                                  (cloud.to_path(d["keep"]), cloud.to_path(k))).rowcount
                    done["repointed"] += n
                gone.extend(d["drop"])
    if reports and p["reports"]:
        db.execute("UPDATE reports SET path=NULL WHERE path LIKE ?", (cloud.PREFIX + "files/reports/%",))
        gone.extend(p["reports"])
    if orphans:
        gone.extend(p["orphans"])
    if backups:
        gone.extend(p["backups"])
    for i in range(0, len(gone), 100):     # the delete call takes a list; keep each request small
        cloud.delete(gone[i:i + 100])
    done["deleted"] = len(gone)
    return done
