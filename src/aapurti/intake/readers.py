"""Readers that turn a partner's file, whatever its format, into a table of raw strings.

Every reader returns a pandas DataFrame where every value is a ``str`` (or ``""``),
plus a ``_source_row`` column (1-based, as a human would count rows in the
original file) and a dict of what was detected (encoding, delimiter, header rows).
No type conversion happens here: that is the job of ``schema.py``, so a bad value
is never silently coerced before it can be quarantined with a reason.
"""
from __future__ import annotations

import codecs
import csv
import io
import json
from pathlib import Path

import pandas as pd

DELIMITERS = [",", ";", "\t", "|"]


# ---------------------------------------------------------------- encoding
def detect_encoding(data: bytes) -> str:
    """BOM first, then strict UTF-8, then Windows-1252, then charset-normalizer's guess.

    cp1252 is tried before statistical guessing on purpose: it is what Excel
    on a Western-European Windows machine exports, and on short files guessers
    often pick a sibling code page (cp1250, latin-2) that decodes the same bytes
    differently. cp1252 rejects 5 undefined bytes, so this is still a real check.
    """
    for bom, enc in ((codecs.BOM_UTF8, "utf-8-sig"), (codecs.BOM_UTF16_LE, "utf-16"), (codecs.BOM_UTF16_BE, "utf-16")):
        if data.startswith(bom):
            return enc
    for enc in ("utf-8", "cp1252"):
        try:
            data.decode(enc)
            return enc
        except UnicodeDecodeError:
            pass
    try:
        from charset_normalizer import from_bytes
        best = from_bytes(data).best()
        if best is not None and best.encoding:
            return best.encoding
    except ImportError:  # pragma: no cover - optional dependency
        pass
    return "cp1252"


def detect_delimiter(text: str) -> str:
    sample = "\n".join(text.splitlines()[:20])
    try:
        return csv.Sniffer().sniff(sample, delimiters="".join(DELIMITERS)).delimiter
    except csv.Error:
        # Fall back to whichever candidate gives the most consistent column count.
        best, best_score = ",", -1
        for d in DELIMITERS:
            counts = [len(r) for r in csv.reader(io.StringIO(sample), delimiter=d) if r]
            if counts and min(counts) > 1:
                score = counts.count(max(set(counts), key=counts.count))
                if score > best_score:
                    best, best_score = d, score
        return best


# --------------------------------------------------------------------- CSV
def read_delimited(path: Path, encoding: str | None = None, delimiter: str | None = None):
    data = Path(path).read_bytes()
    enc = encoding or detect_encoding(data)
    text = data.decode(enc)
    delim = delimiter or detect_delimiter(text)
    rows = list(csv.reader(io.StringIO(text), delimiter=delim))
    header, body = rows[0], rows[1:]
    header = [h.strip() for h in header]
    records, source_rows, structure = [], [], []
    for i, r in enumerate(body, start=2):
        if not any(cell.strip() for cell in r):
            continue  # blank line
        # A row with the wrong number of fields (e.g. an unquoted delimiter
        # inside a value) can't be mapped reliably: keep it, flag it, and let
        # validation quarantine it rather than guess which column shifted.
        structure.append("" if len(r) == len(header) else f"{len(r)} fields, expected {len(header)}")
        r = (r + [""] * len(header))[: len(header)]
        records.append([c.strip() for c in r])
        source_rows.append(i)
    df = pd.DataFrame(records, columns=header, dtype=str)
    df["_source_row"] = source_rows
    df["_structure_error"] = structure
    return df, {"format": "csv", "encoding": enc, "delimiter": delim}


# ------------------------------------------------------------------- Excel
def read_excel_merged(path: Path, header_rows: list[int], skip_if_first_cell: tuple[str, ...] = ("total",)):
    """Reads an .xlsx whose header spans several rows with merged cells.

    Merged parent cells (e.g. "Shipment" spanning "Ref" and "Date") are
    forward-filled, then header rows are joined with " / ": "Shipment / Ref".
    Rows whose first cell starts with a value in ``skip_if_first_cell`` (e.g. a
    "Total" row) are dropped and reported.
    """
    from openpyxl import load_workbook

    wb = load_workbook(path, data_only=True)
    ws = wb.active
    grid = [[("" if v is None else v) for v in row] for row in ws.iter_rows(values_only=True)]
    for rng in ws.merged_cells.ranges:  # forward-fill merged regions
        top_left = grid[rng.min_row - 1][rng.min_col - 1]
        for r in range(rng.min_row, rng.max_row + 1):
            for c in range(rng.min_col, rng.max_col + 1):
                grid[r - 1][c - 1] = top_left
    width = max(len(r) for r in grid)
    headers = []
    for c in range(width):
        parts = []
        for hr in header_rows:
            v = str(grid[hr - 1][c]).strip() if c < len(grid[hr - 1]) else ""
            if v and (not parts or parts[-1] != v):
                parts.append(v)
        headers.append(" / ".join(parts))
    first_data = max(header_rows) + 1
    records, source_rows, skipped = [], [], []
    for i in range(first_data, len(grid) + 1):
        row = grid[i - 1]
        if not any(str(v).strip() for v in row):
            continue
        if str(row[0]).strip().lower().startswith(skip_if_first_cell):
            skipped.append(i)
            continue
        records.append([_cell_to_str(v) for v in row])
        source_rows.append(i)
    keep = [i for i, h in enumerate(headers) if h]
    df = pd.DataFrame([[r[i] for i in keep] for r in records], columns=[headers[i] for i in keep], dtype=str)
    df["_source_row"] = source_rows
    return df, {"format": "xlsx", "header_rows": header_rows, "skipped_rows": skipped,
                "merged_ranges": [str(r) for r in ws.merged_cells.ranges]}


def _cell_to_str(v) -> str:
    """Excel cells come back typed; render them as text the parser understands."""
    import datetime as _dt
    if isinstance(v, _dt.datetime):
        return v.date().isoformat() if v.time() == _dt.time(0) else v.isoformat()
    if isinstance(v, _dt.date):
        return v.isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


# -------------------------------------------------------------------- JSON
def read_json_nested(path: Path, record_path: list[str], line_path: str, fields: dict[str, str]):
    """Flattens nested JSON into one row per line item.

    ``record_path``: keys from the document root to the list of records.
    ``line_path``: key, inside each record, of its list of line items.
    ``fields``: output column -> dotted path; a path starting with ``line.``
    is read from the line item, anything else from its parent record.
    A record with no (or an empty) line list still yields one row, so the
    problem is visible in quarantine instead of the record silently vanishing.
    """
    doc = json.loads(Path(path).read_text(encoding=detect_encoding(Path(path).read_bytes())))
    records = doc
    for k in record_path:
        records = records[k]
    out, src = [], []
    for ri, rec in enumerate(records, start=1):
        lines = rec.get(line_path) or [{}]
        for li, line in enumerate(lines, start=1):
            row = {}
            for col, dotted in fields.items():
                base, keys = (line, dotted.split(".")[1:]) if dotted.startswith("line.") else (rec, dotted.split("."))
                v = base
                for k in keys:
                    v = v.get(k) if isinstance(v, dict) else None
                row[col] = "" if v is None else str(v).strip()
            out.append(row)
            src.append(f"record {ri} line {li}")
    df = pd.DataFrame(out, columns=list(fields), dtype=str)
    df["_source_row"] = src
    return df, {"format": "json", "records": len(records)}
