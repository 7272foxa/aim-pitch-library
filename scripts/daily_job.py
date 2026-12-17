"""Daily job (run by GitHub Actions): keep the free Supabase project active and keep dated backups.

Supabase pauses free projects after about 7 days without activity; this job reads the library every day so that
never happens, even over breaks. It also saves a dated copy of the library database under backups/ (copied inside
Supabase, so nothing is downloaded) and deletes daily copies older than 7 days, keeping one copy a month for the last
3 months. Every copy is a full library, so keeping fewer is the biggest saving on the free plan's 1 GB.

Needs the repository secrets SUPABASE_URL and SUPABASE_KEY. Standard library only, so nothing to install.
"""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pitchlib import cloud  # noqa: E402

KEEP_DAYS = 7
KEEP_MONTHS = 3


def main() -> int:
    if not cloud.enabled():
        print("SUPABASE_URL / SUPABASE_KEY are not set as repository secrets; nothing to do.")
        return 1
    cloud.ensure_bucket()
    live = [o for o in cloud.list_all("db") if o["key"] == cloud.DB_KEY]
    if not live:
        print("No library saved yet (nobody has uploaded anything). Supabase was still pinged.")
        return 0
    today = dt.date.today()
    cloud.copy(cloud.DB_KEY, cloud.backup_key(today.isoformat()))
    print(f"Library is {live[0]['size'] / 1e6:.1f} MB compressed; copied to {cloud.backup_key(today.isoformat())}")
    keys = [o["key"] for o in cloud.list_all("backups")]
    old = cloud.backups_to_drop(keys, today, KEEP_DAYS, KEEP_MONTHS)
    cloud.delete(old)
    print(f"Removed {len(old)} old backup(s); {len(keys) - len(old)} kept.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
