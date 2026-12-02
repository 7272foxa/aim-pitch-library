"""Cut one pitch's pages out of a combined write-up (several pitches in one PDF)."""
from __future__ import annotations

import io
import re


def parse_pages(spec: str | None, n_pages: int) -> list[int]:
    """'3-5, 9' -> [2, 3, 4, 8] (0-based, within the file). Empty or invalid -> []."""
    out: list[int] = []
    for part in re.split(r"[,;]", str(spec or "")):
        m = re.fullmatch(r"\s*(\d+)\s*(?:[-–to]+\s*(\d+))?\s*", part)
        if not m:
            continue
        a = int(m.group(1))
        b = int(m.group(2) or a)
        for p in range(min(a, b), max(a, b) + 1):
            if 1 <= p <= n_pages and p - 1 not in out:
                out.append(p - 1)
    return out


def page_count(data: bytes) -> int:
    from pypdf import PdfReader
    return len(PdfReader(io.BytesIO(data)).pages)


def pdf_pages(data: bytes, spec: str | None) -> tuple[bytes | None, str]:
    """(the PDF with only those pages, a note). None if the range doesn't fit the file."""
    from pypdf import PdfReader, PdfWriter
    r = PdfReader(io.BytesIO(data))
    idx = parse_pages(spec, len(r.pages))
    if not idx:
        return None, f'pages "{spec}" do not fit this {len(r.pages)}-page file'
    w = PdfWriter()
    for i in idx:
        w.add_page(r.pages[i])
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue(), f"pages {idx[0] + 1}-{idx[-1] + 1} of {len(r.pages)}"
