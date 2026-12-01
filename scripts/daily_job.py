"""Daily job (run by GitHub Actions): keep the free Supabase project active and keep dated backups.

Supabase pauses free projects after about 7 days without activity; this job reads the library every day so that
never happens, even over breaks. It also saves a dated copy of the library database under backups/ and deletes
daily copies older than 30 days (copies from the 1st of each month are kept).

Needs the repository secrets SUPABASE_URL and SUPABASE_KEY. Standard library only, so nothing to install.
"""
from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pitchlib import cloud  # noqa: E402

KEEP_DAYS = 30


def main() -> int:
    if not cloud.enabled():
        print("SUPABASE_URL / SUPABASE_KEY are not set as repository secrets; nothing to do.")
        return 1
    cloud.ensure_bucket()
    data = cloud.get(cloud.DB_KEY)
    if data is None:
        print("No library saved yet (nobody has uploaded anything). Supabase was still pinged.")
        return 0
    today = dt.date.today()
    cloud.put(f"backups/pitchlib-{today.isoformat()}.db.gz", data)
    print(f"Library is {len(data) / 1e6:.1f} MB compressed; saved backups/pitchlib-{today.isoformat()}.db.gz")
    old = []
    for obj in cloud.list_keys("backups"):
        name = obj.get("name", "")
        try:
            d = dt.date.fromisoformat(name.removeprefix("pitchlib-").removesuffix(".gz").removesuffix(".db"))
        except ValueError:
            continue
        if (today - d).days > KEEP_DAYS and d.day != 1:
            old.append(f"backups/{name}")
    cloud.delete(old)
    print(f"Removed {len(old)} old daily backup(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
