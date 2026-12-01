"""Read PDF, DOCX, XLSX and PPTX files into text with page / slide / sheet markers.

Every chunk is tagged like  [FILE: deck.pptx | SLIDE 4]  so the AI can cite where a
driver or risk came from.
"""
from __future__ import annotations

import io
import re
from pathlib import Path

SUPPORTED = {".pdf", ".docx", ".xlsx", ".xlsm", ".pptx"}
MAX_SHEET_ROWS = 200
MAX_SHEET_COLS = 30


def guess_role(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    name = filename.lower()
    if ext in {".xlsx", ".xlsm"}:
        return "model"
    if ext == ".pptx" or "deck" in name or "presentation" in name or "slides" in name:
        return "deck"
    if "revisit" in name or "update" in name:
        return "revisit"
    return "write-up"


def extract_text(filename: str, data: bytes) -> tuple[str, bool, str]:
    """Return (text, readable, note). `readable` is False for scanned/empty files."""
    ext = Path(filename).suffix.lower()
    try:
        if ext == ".pdf":
            text = _pdf(filename, data)
        elif ext == ".docx":
            text = _docx(filename, data)
        elif ext in {".xlsx", ".xlsm"}:
            text = _xlsx(filename, data)
        elif ext == ".pptx":
            text = _pptx(filename, data)
        else:
            return "", False, f"Unsupported file type {ext}"
    except Exception as e:  # noqa: BLE001 - surface any reader failure to the user
        return "", False, f"Could not read file: {e}"
    body_chars = len(re.sub(r"\[FILE:[^\]]*\]|\s", "", text))
    if body_chars < 40:
        return text, False, "Little or no text found (scanned PDF or image-only file?). The file is stored but not searchable."
    return text, True, ""


def _pdf(filename: str, data: bytes) -> str:
    import pdfplumber

    parts = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            parts.append(f"[FILE: {filename} | PAGE {i}]\n{page.extract_text() or ''}")
    return "\n\n".join(parts)


def _docx(filename: str, data: bytes) -> str:
    import docx

    d = docx.Document(io.BytesIO(data))
    # Word has no reliable page numbers; tag by section heading and paragraph number instead.
    parts = [f"[FILE: {filename} | START]"]
    para_no = 0
    for block in _iter_docx_blocks(d):
        if isinstance(block, str):
            para_no += 1
            if not block.strip():
                continue
            parts.append(f"[FILE: {filename} | PARA {para_no}] {block}")
        else:
            parts.append(f"[FILE: {filename} | TABLE]\n{block}")
    return "\n".join(parts)


def _iter_docx_blocks(d):
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    for child in d.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            yield Paragraph(child, d).text
        elif tag == "tbl":
            t = Table(child, d)
            lines = []
            for r in t.rows:
                cells = []
                for c in r.cells:
                    txt = c.text.strip().replace("\n", " ")
                    if not cells or cells[-1] != txt:
                        cells.append(txt)
                lines.append(" | ".join(cells))
            yield "\n".join(lines)


def _xlsx(filename: str, data: bytes) -> str:
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    parts = []
    for ws in wb.worksheets:
        lines = []
        for r_i, row in enumerate(ws.iter_rows(max_col=MAX_SHEET_COLS, values_only=True)):
            if r_i >= MAX_SHEET_ROWS:
                lines.append("... (rows truncated)")
                break
            vals = ["" if v is None else _fmt(v) for v in row]
            if any(vals):
                lines.append(" | ".join(vals).rstrip(" |"))
        if lines:
            parts.append(f"[FILE: {filename} | SHEET {ws.title}]\n" + "\n".join(lines))
    return "\n\n".join(parts)


def _fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:,.4g}" if abs(v) < 1e4 else f"{v:,.0f}"
    return str(v).strip()


def _pptx(filename: str, data: bytes) -> str:
    from pptx import Presentation

    prs = Presentation(io.BytesIO(data))
    parts = []
    for i, slide in enumerate(prs.slides, start=1):
        texts = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                t = shape.text_frame.text.strip()
                if t:
                    texts.append(t)
            if getattr(shape, "has_table", False) and shape.has_table:
                for r in shape.table.rows:
                    texts.append(" | ".join(c.text.strip() for c in r.cells))
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                texts.append(f"(Speaker notes) {notes}")
        parts.append(f"[FILE: {filename} | SLIDE {i}]\n" + "\n".join(texts))
    return "\n\n".join(parts)
