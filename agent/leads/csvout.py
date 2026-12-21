"""The lead CSV: fixed columns, safe to open in a spreadsheet.

- Cells that start with = + - @ a tab or a carriage return get a leading ' (no formula runs on open).
- Lists and dicts become JSON (then the same rule applies).
- UTF-8 with a byte order mark, CRLF line endings (what spreadsheet apps expect).
- OpenStreetMap rows carry the ODbL attribution in their own column, so the file stays one table.
"""

import csv
import io
import json

COLUMNS = (
    "name",
    "category",
    "source",
    "link",
    "address_or_area",
    "phone",
    "email",
    "website_status",
    "website",
    "website_check",
    "opening_hours",
    "attribution",
    # Added after v1, at the end, so readers of the first columns are unaffected.
    "phone_e164",
    "mobile",
    "whatsapp",
    "facebook",
    "instagram",
    "contact_score",
    "contact_source",
)
FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")
BOM = "\ufeff"


def cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple, dict)):
        text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    else:
        text = str(value)
    return "'" + text if text.startswith(FORMULA_STARTS) else text


def to_csv(rows: list[dict]) -> bytes:
    out = io.StringIO(newline="")
    writer = csv.writer(out, lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerow(COLUMNS)
    for row in rows:
        writer.writerow([cell(row.get(column)) for column in COLUMNS])
    return (BOM + out.getvalue()).encode("utf-8")
