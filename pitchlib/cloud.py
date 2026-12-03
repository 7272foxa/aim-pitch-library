"""Permanent storage on Supabase Storage (free tier), used when SUPABASE_URL and SUPABASE_KEY are set.

How it works: the library database is a single SQLite file. On start the app downloads it from the
'pitchlib' bucket; after every change it uploads it again, and once a day it also keeps a dated copy
under backups/. Original pitch files are stored in the same bucket under files/.

Without the two settings (running on a laptop) everything stays in the local data folder, as before.
Only the Python standard library is used, so the daily backup job can run it with no installs.
"""
from __future__ import annotations

import datetime as dt
import gzip
import json
import os
import threading
import urllib.error
import urllib.parse
import urllib.request

BUCKET = os.environ.get("SUPABASE_BUCKET", "pitchlib")
DB_KEY = "db/pitchlib.db.gz"   # gzip-compressed: text compresses ~5x, keeping it under the 50 MB file limit
PREFIX = "sb://"            # documents.path values that live in the bucket start with this

_lock = threading.Lock()
_last_backup: str | None = None


class CloudError(RuntimeError):
    pass


def _url() -> str:
    """The project's base URL. Accepts what people paste from the Supabase dashboard, including the
    'RESTful endpoint' (https://xxx.supabase.co/rest/v1/) or a URL without https://."""
    u = os.environ.get("SUPABASE_URL", "").strip().strip('"').strip("'")
    if not u:
        return ""
    if "://" not in u:
        u = "https://" + u
    p = urllib.parse.urlsplit(u)
    return f"{p.scheme}://{p.netloc}"


def _key() -> str:
    return os.environ.get("SUPABASE_KEY", "").strip()


def enabled() -> bool:
    return bool(_url() and _key())


def _headers(extra: dict | None = None) -> dict:
    k = _key()
    h = {"apikey": k}
    if k.startswith("eyJ"):  # legacy service_role JWT keys also go in Authorization
        h["Authorization"] = f"Bearer {k}"
    h.update(extra or {})
    return h


def _req(method: str, path: str, data: bytes | None = None, headers: dict | None = None, timeout: int = 120):
    req = urllib.request.Request(f"{_url()}/storage/v1/{path}", data=data, method=method, headers=_headers(headers))
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise CloudError(f"Could not reach Supabase: {e}") from e


def _obj(key: str) -> str:
    return f"object/{BUCKET}/{urllib.parse.quote(key)}"


def _missing(status: int, body: bytes) -> bool:
    """Supabase answers a missing object with 404, or 400 + a 'not_found' body on some versions."""
    if status == 404:
        return True
    if status == 400:
        t = body.decode("utf-8", "ignore").lower()
        return "not_found" in t or "not found" in t
    return False


def ensure_bucket() -> None:
    status, body = _req("GET", f"bucket/{BUCKET}")
    if status == 200:
        return
    status, body = _req("POST", "bucket", json.dumps({"id": BUCKET, "name": BUCKET, "public": False}).encode(),
                        {"Content-Type": "application/json"})
    if status not in (200, 201) and b"already exists" not in body.lower():
        raise CloudError(f"Could not create the storage bucket '{BUCKET}' ({status}): {body[:300]!r}. "
                         "Check SUPABASE_URL and that SUPABASE_KEY is the secret (service role) key.")


def put(key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
    status, body = _req("POST", _obj(key), data, {"Content-Type": content_type, "x-upsert": "true"})
    if status not in (200, 201):
        raise CloudError(f"Upload of {key} failed ({status}): {body[:300]!r}")


def get(key: str) -> bytes | None:
    """The object's bytes, or None if it does not exist. Raises CloudError on any other problem."""
    status, body = _req("GET", _obj(key))
    if status == 200:
        return body
    if _missing(status, body):
        return None
    raise CloudError(f"Download of {key} failed ({status}): {body[:300]!r}")


def delete(keys: list[str]) -> None:
    if keys:
        _req("DELETE", f"object/{BUCKET}", json.dumps({"prefixes": keys}).encode(), {"Content-Type": "application/json"})


def list_keys(prefix: str) -> list[dict]:
    body = json.dumps({"prefix": prefix, "limit": 1000, "offset": 0,
                       "sortBy": {"column": "name", "order": "asc"}}).encode()
    status, out = _req("POST", f"object/list/{BUCKET}", body, {"Content-Type": "application/json"})
    if status != 200:
        raise CloudError(f"Listing {prefix} failed ({status}): {out[:300]!r}")
    return json.loads(out)


# ---------------------------------------------------------------- the database file
def pull_db(local_path) -> bool:
    """Download the library database. True if one existed. Raises CloudError if Supabase can't be read,
    so the app never starts empty and then overwrites the real library."""
    ensure_bucket()
    data = get(DB_KEY)
    if data is None:
        return False
    import uuid
    tmp = f"{local_path}.{uuid.uuid4().hex[:8]}.download"  # unique, so two sessions starting at once can't collide
    with open(tmp, "wb") as f:
        f.write(gzip.decompress(data))
    os.replace(tmp, local_path)
    return True


def push_db(local_path) -> None:
    """Upload the database after a change, plus one dated backup copy per day."""
    global _last_backup
    with _lock:
        with open(local_path, "rb") as f:
            data = gzip.compress(f.read(), compresslevel=6)
        put(DB_KEY, data)
        today = dt.date.today().isoformat()
        if _last_backup != today:
            put(f"backups/pitchlib-{today}.db.gz", data)
            _last_backup = today


# ---------------------------------------------------------------- original files
def file_key(ticker: str, pitch_id: int, name: str) -> str:
    return f"files/{ticker}/{pitch_id}/{name}"


def is_cloud_path(path: str | None) -> bool:
    return bool(path) and path.startswith(PREFIX)


def to_path(key: str) -> str:
    return PREFIX + key


def key_of(path: str) -> str:
    return path[len(PREFIX):]
