"""Downloads: write a query's FULL result (no row cap) as CSV, TSV, JSON, HTML or Excel.

Each writer consumes runner.stream() batch by batch into a temporary file. The view then sends
the finished file with an exact Content-Length, so a download either arrives complete or fails
visibly: a partial file is never saved silently.

Fidelity and safety
- CSV/TSV: UTF-8 with BOM (Excel shows Hindi etc. correctly). Text starting with = + - @ TAB CR
  gets a leading ' so a spreadsheet can't run it as a formula. Numbers are untouched.
- JSON: an array of objects; integers beyond 2^53 and long decimals are strings (as in the app).
- HTML: a standalone page; every value is escaped.
- Excel: real numbers and dates; text is always stored as text (never a formula); numbers with
  more than 15 digits are stored as text so Excel can't round them; characters Excel can't store
  are removed and cells over 32,767 characters are shortened, each change listed on a "Notes"
  sheet; more than 1,048,575 rows continue on the next sheet.
"""
import csv
import datetime
import decimal
import html
import io
import json
import re
import unicodedata

from django.conf import settings
from django.utils import timezone

from . import runner

FORMATS = {   # key: (content type, extension, label)
    "csv": ("text/csv; charset=utf-8", "csv", "CSV"),
    "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx", "Excel"),
    "json": ("application/json; charset=utf-8", "json", "JSON"),
    "html": ("text/html; charset=utf-8", "html", "HTML"),
    "tsv": ("text/tab-separated-values; charset=utf-8", "tsv", "TSV"),
}
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
PLAIN_NUMBER = re.compile(r"-?\d+(\.\d+)?")
XLSX_MAX_ROWS = 1_048_575          # data rows per sheet (one row is the header)
XLSX_MAX_CELL = 32_767


class ExportError(Exception):
    pass


class Counter:
    def __init__(self):
        self.rows = 0
        self.bytes = 0


def xlsx_available():
    try:
        import openpyxl  # noqa: F401
    except ImportError:
        return False
    return True


def available_formats():
    return [(k, v[2]) for k, v in FORMATS.items() if k != "xlsx" or xlsx_available()]


def filename(name, ext):
    """Readable, safe file name: 'Daily signups_20261202-1730.csv' (Unicode allowed)."""
    # Keep letters, combining marks (Hindi vowel signs, virama), digits, '-', '_', '.', spaces.
    safe = "".join(ch if unicodedata.category(ch)[0] in "LMN" or ch in "-_. " else " " for ch in (name or ""))
    safe = re.sub(r"\s+", " ", safe).strip(" .")[:80] or "query"
    return f"{safe}_{timezone.localtime():%Y%m%d-%H%M}.{ext}"


def _text(v):
    """A raw MySQL value as text (exact: Decimal keeps every digit)."""
    if v is None:
        return ""
    if isinstance(v, (bytes, bytearray)):
        return runner._clean(v)
    return str(v)


def _csv_cell(v):
    """One CSV/TSV cell. Anything that becomes text (strings, decoded binary, column names) is
    checked for a leading = + - @ so a spreadsheet can't run it as a formula; numbers aren't."""
    if v is None or isinstance(v, (int, float, decimal.Decimal, datetime.date, datetime.time, datetime.timedelta)):
        return _text(v)
    s = v if isinstance(v, str) else _text(v)
    if s.startswith(FORMULA_START) and not PLAIN_NUMBER.fullmatch(s):
        return "'" + s
    return s


def _check_size(fileobj, max_bytes, stream):
    if fileobj.tell() > max_bytes:
        stream.close()                       # stops the MySQL query too
        raise ExportError(f"The download is larger than {settings.DOWNLOAD_MAX_MB} MB. "
                          "Filter or aggregate the query, then download again.")


def write(fmt, stream, fileobj, title="query"):
    """Consume runner.stream() (raw values) into fileobj (binary). -> Counter."""
    if fmt not in FORMATS:
        raise ExportError("Unknown download format.")
    counter = Counter()
    max_bytes = settings.DOWNLOAD_MAX_MB * 1024 * 1024
    try:
        if fmt in ("csv", "tsv"):
            _write_csv(stream, fileobj, counter, max_bytes, "," if fmt == "csv" else "\t")
        elif fmt == "json":
            _write_json(stream, fileobj, counter, max_bytes)
        elif fmt == "html":
            _write_html(stream, fileobj, counter, max_bytes, title)
        else:
            _write_xlsx(stream, fileobj, counter, max_bytes)
    finally:
        stream.close()                       # no-op when finished; stops MySQL otherwise
    counter.bytes = fileobj.tell()
    return counter


def _write_csv(stream, out, counter, max_bytes, delimiter):
    text = io.TextIOWrapper(out, encoding="utf-8", newline="", write_through=True)
    try:
        text.write("﻿")                 # BOM: Excel then reads UTF-8 correctly
        w = csv.writer(text, delimiter=delimiter, lineterminator="\r\n")
        w.writerow([_csv_cell(c) for c in next(stream)])     # column names are user-controlled too
        for batch in stream:
            w.writerows([[_csv_cell(v) for v in row] for row in batch])
            counter.rows += len(batch)
            _check_size(out, max_bytes, stream)
        text.flush()
    finally:
        text.detach()                        # keep `out` open for the response


def _write_json(stream, out, counter, max_bytes):
    columns = next(stream)
    out.write(b"[")
    first = True
    for batch in stream:
        for row in batch:
            obj = dict(zip(columns, (runner._clean(v) for v in row)))
            out.write((b"" if first else b",\n") + json.dumps(obj, ensure_ascii=False).encode())
            first = False
        counter.rows += len(batch)
        _check_size(out, max_bytes, stream)
    out.write(b"]\n")


HTML_HEAD = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
body{{font:14px/1.45 -apple-system,Segoe UI,Roboto,sans-serif;margin:24px;color:#1d1d1b;background:#fff}}
h1{{font-size:18px;margin:0 0 4px}}p{{color:#6b6b66;margin:0 0 14px}}
table{{border-collapse:collapse;font-size:13px}}th,td{{border:1px solid #e2e1dc;padding:4px 8px;text-align:left;vertical-align:top}}
th{{background:#f6f6f4;position:sticky;top:0}}td.n{{color:#999;font-style:italic}}
@media (prefers-color-scheme:dark){{body{{background:#141413;color:#ececea}}th{{background:#1e1e1c}}th,td{{border-color:#33332f}}}}
</style></head><body>
<h1>{title}</h1><p>Exported {when}</p>
<table><thead><tr>{head}</tr></thead><tbody>
"""


def _write_html(stream, out, counter, max_bytes, title):
    columns = next(stream)
    out.write(HTML_HEAD.format(title=html.escape(title or "Query result"),
                               when=html.escape(f"{timezone.localtime():%Y-%m-%d %H:%M}"),
                               head="".join(f"<th>{html.escape(c)}</th>" for c in columns)).encode())
    for batch in stream:
        rows = []
        for row in batch:
            rows.append("<tr>" + "".join('<td class="n">NULL</td>' if v is None else f"<td>{html.escape(_text(v))}</td>"
                                         for v in row) + "</tr>\n")
        out.write("".join(rows).encode())
        counter.rows += len(batch)
        _check_size(out, max_bytes, stream)
    out.write(f"</tbody></table><p>{counter.rows:,} rows</p></body></html>\n".encode())


def _write_xlsx(stream, out, counter, max_bytes):
    from openpyxl import Workbook
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    from openpyxl.styles import Font

    wb = Workbook(write_only=True)
    notes, noted = [], set()
    columns = next(stream)

    def note(kind, col, text):
        if (kind, col) not in noted:
            noted.add((kind, col))
            notes.append((columns[col] if col is not None else "", text))

    def new_sheet(n):
        ws = wb.create_sheet("Result" if n == 1 else f"Result {n}")
        header = []
        for c in columns:
            cell = WriteOnlyCell(ws, value=ILLEGAL_CHARACTERS_RE.sub("", c))
            cell.data_type = "s"             # a column named "=HYPERLINK(...)" stays text
            cell.font = Font(bold=True)
            header.append(cell)
        ws.append(header)
        return ws

    def text_cell(ws, value, col):
        clean = ILLEGAL_CHARACTERS_RE.sub("", value)
        if clean != value:
            note("illegal", col, "Removed control characters Excel can't store (CSV keeps them).")
        if len(clean) > XLSX_MAX_CELL:
            clean = clean[: XLSX_MAX_CELL - 16] + "…[cut: use CSV]"
            note("long", col, f"Some values were longer than Excel's {XLSX_MAX_CELL:,}-character cell limit and "
                              "were shortened. Download CSV for the full text.")
        cell = WriteOnlyCell(ws, value=clean)
        cell.data_type = "s"                 # always text: a value starting with "=" is NOT a formula
        return cell

    def cell_for(ws, v, col):
        if v is None or isinstance(v, (bool, float)):
            return v
        if isinstance(v, int):
            if abs(v) >= 10 ** 15:
                note("bigint", col, "Numbers with more than 15 digits are stored as text so Excel can't round them.")
                return text_cell(ws, str(v), col)
            return v
        if isinstance(v, decimal.Decimal):
            if not v.is_finite() or len(v.as_tuple().digits) > 15:
                note("decimal", col, "Decimals with more than 15 digits are stored as text so Excel can't round them.")
                return text_cell(ws, str(v), col)
            return float(v)
        if isinstance(v, (datetime.datetime, datetime.date, datetime.time)):
            if getattr(v, "tzinfo", None) is not None:
                v = v.replace(tzinfo=None)
            if getattr(v, "microsecond", 0) % 1000:
                note("micro", col, "Excel keeps times to the millisecond; CSV keeps the full microseconds.")
            return v
        if isinstance(v, datetime.timedelta):
            return text_cell(ws, str(v), col)
        if isinstance(v, (bytes, bytearray)):
            return text_cell(ws, runner._clean(v), col)
        return text_cell(ws, str(v), col)

    try:
        _fill_xlsx(wb, stream, counter, max_bytes, new_sheet, cell_for, note, notes, ILLEGAL_CHARACTERS_RE,
                   WriteOnlyCell, out)
    except BaseException:
        # Stopped midway: close each sheet and delete openpyxl's temp file, or it stays in /tmp.
        for sheet in getattr(wb, "_sheets", []):
            try:
                sheet.close()
                sheet._writer.cleanup()
            except Exception:
                pass
        raise


def _fill_xlsx(wb, stream, counter, max_bytes, new_sheet, cell_for, note, notes, ILLEGAL_CHARACTERS_RE,
               WriteOnlyCell, out):
    approx = 0
    sheet_no, ws, in_sheet = 1, new_sheet(1), 0
    for batch in stream:
        for row in batch:
            if in_sheet >= XLSX_MAX_ROWS:
                sheet_no += 1
                ws, in_sheet = new_sheet(sheet_no), 0
                note("sheets", None, f"More than {XLSX_MAX_ROWS:,} rows: the result continues on the next sheet(s).")
            cells = [cell_for(ws, v, i) for i, v in enumerate(row)]
            ws.append(cells)
            in_sheet += 1
            # size of what was actually written (decoded binary, long decimals, text), not a guess
            approx += sum(len(c.value) if hasattr(c, "value") and isinstance(c.value, str) else 16 for c in cells)
        counter.rows += len(batch)
        if approx > max_bytes:
            stream.close()
            raise ExportError(f"The download is larger than {settings.DOWNLOAD_MAX_MB} MB. "
                              "Filter or aggregate the query, then download again.")
    if notes:
        ns = wb.create_sheet("Notes")

        def text(value):
            cell = WriteOnlyCell(ns, value=ILLEGAL_CHARACTERS_RE.sub("", str(value)))
            cell.data_type = "s"             # column names repeated here are user-controlled
            return cell
        ns.append([text("Column"), text("What changed in this Excel file")])
        for col, note_text in notes:
            ns.append([text(col), text(note_text)])
    wb.save(out)
