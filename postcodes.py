"""Validate, normalise and enrich UK postcodes with geography from postcodes.io.

Takes a CSV with a postcode column, cleans each postcode (case and spacing),
looks the valid ones up against the free postcodes.io API (no key needed) in
batches of 100, caches every answer in a local SQLite database so re-runs are
instant and mostly offline, and writes a CSV with the input columns plus
geography: country, region, local authority, ward, constituency, lat/long.

Run it:
    python postcodes.py data/sample_postcodes.csv outputs/enriched.csv

Rows whose postcode has an invalid shape are kept and marked found=no with a
note, as are well-formed postcodes the API does not know. Nothing is dropped
silently: every input row gets exactly one output row.
"""
import argparse
import csv
import json
import re
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path

API = "https://api.postcodes.io"
BATCH_SIZE = 100
CACHE_DB = Path(__file__).parent / "postcodes_cache.db"

# Canonical UK postcode: outward code (1-2 letters, digit, optional letter or
# digit), a space, inward code (digit + two letters). This checks shape, not
# existence; the API decides existence.
POSTCODE_RE = re.compile(r"^\s*([A-Za-z]{1,2}\d[A-Za-z\d]?)\s*(\d[A-Za-z]{2})\s*$")

FIELDS = ["postcode", "country", "region", "admin_district", "admin_ward",
          "parliamentary_constituency", "latitude", "longitude",
          "eastings", "northings", "lsoa", "msoa"]

MISSING = object()  # sentinel: not in the cache (a cached None means "known not-found")


def normalize(raw) -> str | None:
    """Canonical 'SW1A 1AA' form, or None if the shape is not a UK postcode."""
    m = POSTCODE_RE.match(str(raw or ""))
    if not m:
        return None
    return f"{m.group(1).upper()} {m.group(2).upper()}"


def is_valid(raw) -> bool:
    return normalize(raw) is not None


class Cache:
    """SQLite cache of API answers, keyed by canonical postcode."""

    def __init__(self, path: Path = CACHE_DB):
        self.db = sqlite3.connect(str(path))
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS postcodes "
            "(postcode TEXT PRIMARY KEY, payload TEXT, fetched_at TEXT)")

    def get(self, postcode: str):
        row = self.db.execute(
            "SELECT payload FROM postcodes WHERE postcode = ?", (postcode,)).fetchone()
        return json.loads(row[0]) if row else MISSING

    def put(self, postcode: str, payload) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO postcodes VALUES (?, ?, datetime('now'))",
            (postcode, json.dumps(payload)))
        self.db.commit()

    def close(self) -> None:
        self.db.close()


def fetch_batch(postcodes: list[str], opener=None, retries: int = 2) -> dict:
    """One batch call: {canonical postcode: result dict or None}.

    postcodes.io accepts up to 100 postcodes per POST. A postcode it does not
    know comes back with result=null. `opener` is injectable so tests never
    touch the network.
    """
    def default_opener(chunk):
        body = json.dumps({"postcodes": chunk}).encode()
        req = urllib.request.Request(
            f"{API}/postcodes", data=body,
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)

    opener = opener or default_opener
    out = {}
    for i in range(0, len(postcodes), BATCH_SIZE):
        chunk = postcodes[i:i + BATCH_SIZE]
        last_err = None
        for attempt in range(retries + 1):
            try:
                resp = opener(chunk)
                for item in resp["result"]:
                    out[item["query"]] = item["result"]
                break
            except Exception as e:  # network or JSON failure: retry, then give up loudly
                last_err = e
                if attempt < retries:
                    time.sleep(1)
        else:
            raise RuntimeError(f"postcodes.io batch failed after {retries + 1} tries: {last_err}")
    return out


def _row(postcode: str, result, note: str = "") -> dict:
    row = {f: "" for f in FIELDS}
    row["postcode"] = postcode
    if result is None:
        row["found"] = "no"
        row["note"] = note or "not found"
        return row
    row.update({f: result.get(f) if result.get(f) is not None else "" for f in FIELDS})
    row["found"] = "yes"
    row["note"] = note
    return row


def enrich(raw_postcodes: list[str], cache: Cache | None = None,
           fetcher=None) -> list[dict]:
    """Enrich a list of raw postcodes, one output row per input, in order."""
    fetcher = fetcher or fetch_batch
    canon = [normalize(p) for p in raw_postcodes]
    missing = []
    answers = {}
    for p in dict.fromkeys(c for c in canon if c):  # unique, order kept
        hit = cache.get(p) if cache else MISSING
        if hit is MISSING:
            missing.append(p)
        else:
            answers[p] = hit
    if missing:
        fresh = fetcher(missing)
        for p, result in fresh.items():
            answers[p] = result
            if cache:
                cache.put(p, result)
    rows = []
    for raw, c in zip(raw_postcodes, canon):
        if c is None:
            rows.append(_row(str(raw or ""), None, "invalid postcode format"))
        else:
            rows.append(_row(c, answers.get(c)))
    return rows


def _load_csv(path: Path, column: str | None = None) -> tuple[list[str], list[dict]]:
    """Read a well-formed CSV, optionally requiring an input postcode column."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f, strict=True)
        try:
            header = next(reader, [])
            if not header or any(not name.strip() for name in header):
                raise ValueError("CSV needs a header with no blank column names")
            if len(header) != len(set(header)):
                raise ValueError("CSV has duplicate column names")
            if column is not None:
                if column not in header:
                    raise ValueError(f"CSV is missing postcode column {column!r}")
                conflicts = (set(header) - {column}) & (set(FIELDS) | {"found", "note"})
                if conflicts:
                    raise ValueError(f"Rename input columns reserved for output: {', '.join(sorted(conflicts))}")
            rows = []
            for values in reader:
                if not values:  # blank line, not a data row
                    continue
                if len(values) != len(header):
                    raise ValueError(f"CSV line {reader.line_num}: expected {len(header)} fields, got {len(values)}")
                rows.append(dict(zip(header, values)))
            return header, rows
        except csv.Error as exc:
            raise ValueError(f"Invalid CSV near line {reader.line_num}: {exc}") from exc


def read_csv(path: Path) -> list[dict]:
    return _load_csv(path)[1]


def write_csv(input_rows: list[dict], enriched: list[dict], path: Path,
              column: str = "postcode", header: list[str] | None = None) -> None:
    if len(input_rows) != len(enriched):
        raise ValueError("Input and enriched row counts do not match")
    path.parent.mkdir(parents=True, exist_ok=True)
    if header is None:
        header = list(input_rows[0]) if input_rows else []
    extra = [k for k in header if k != column]
    fields = extra + ["postcode", "found", "note"] + [f for f in FIELDS if f != "postcode"]
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for src, row in zip(input_rows, enriched):
            out = {k: src.get(k, "") for k in extra}
            out.update(row)
            w.writerow(out)


def main() -> None:
    ap = argparse.ArgumentParser(description="Enrich a CSV of UK postcodes with geography.")
    ap.add_argument("input", type=Path, help="CSV with a postcode column")
    ap.add_argument("output", type=Path, help="where to write the enriched CSV")
    ap.add_argument("--column", default="postcode", help="name of the postcode column")
    ap.add_argument("--cache", type=Path, default=CACHE_DB, help="SQLite cache file")
    ap.add_argument("--fresh", action="store_true", help="ignore the cache and re-fetch")
    args = ap.parse_args()

    try:
        header, rows = _load_csv(args.input, args.column)
    except (OSError, ValueError) as exc:
        ap.error(str(exc))
    cache = None if args.fresh else Cache(args.cache)
    try:
        enriched = enrich([r.get(args.column, "") for r in rows], cache=cache)
    finally:
        if cache:
            cache.close()
    write_csv(rows, enriched, args.output, column=args.column, header=header)

    found = sum(r["found"] == "yes" for r in enriched)
    invalid = sum(r["note"] == "invalid postcode format" for r in enriched)
    print(f"{len(rows)} rows: {found} enriched, "
          f"{len(rows) - found - invalid} not found, {invalid} invalid format")
    regions = {}
    for r in enriched:
        if r["found"] == "yes":
            regions[r["region"] or r["country"]] = regions.get(r["region"] or r["country"], 0) + 1
    for region, n in sorted(regions.items(), key=lambda kv: -kv[1]):
        print(f"  {region}: {n}")
    print(f"wrote {args.output}")


if __name__ == "__main__":
    sys.exit(main())
