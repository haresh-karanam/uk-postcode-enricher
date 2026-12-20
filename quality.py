"""Summarise the quality of a postcode-enrichment run.

After postcodes.py enriches a CSV, this module answers "how good was my
input data?": how many rows enriched, how many were well-formed but unknown
to postcodes.io, how many were not postcodes at all - and where the bad
rows concentrate. The per-district view groups rows by outward code (the
part before the space, like SW1A) and flags any district with at least
MIN_ROWS rows where more than FLAG_RATE of them failed, so a systematic
problem (a wrong column, a stale extract) shows up as a named flag instead
of hiding in a file-wide average.

Use it two ways:
    python postcodes.py in.csv out.csv --summary quality.md   # during a run
    python quality.py out.csv --out quality.md                # on any enriched CSV

Honest caveats: "not found" means postcodes.io does not know the postcode,
which can also happen for brand-new postcodes, so a flag is a prompt to
look, not proof the data is wrong. Districts are grouped from the cleaned
postcode; rows with an invalid shape are reported together under
(invalid), wherever they came from.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from postcodes import _load_csv, normalize, require_distinct_paths

MIN_ROWS = 5        # a district needs this many rows before a flag is fair
FLAG_RATE = 0.3     # ...and more than this share of failures to be flagged

INVALID = "(invalid)"
COLUMNS = ["postcode", "found", "note"]


def district(row: dict) -> str:
    """Outward code ('SW1A' from 'SW1A 1AA'), or (invalid) for bad shapes."""
    if row.get("note") == "invalid postcode format":
        return INVALID
    outward = str(row.get("postcode", "")).split(" ")[0].strip()
    return outward or INVALID


def summarize(rows: list[dict]) -> dict:
    """Counts overall and per district, plus flags for concentrated failures."""
    found = sum(r.get("found") == "yes" for r in rows)
    invalid = sum(r.get("note") == "invalid postcode format" for r in rows)
    not_found = len(rows) - found - invalid
    districts: dict[str, dict] = {}
    for r in rows:
        d = districts.setdefault(district(r), {"rows": 0, "found": 0, "not_found": 0, "invalid": 0})
        d["rows"] += 1
        if r.get("found") == "yes":
            d["found"] += 1
        elif r.get("note") == "invalid postcode format":
            d["invalid"] += 1
        else:
            d["not_found"] += 1
    flags = []
    for name, d in sorted(districts.items()):
        failed = d["not_found"] + d["invalid"]
        if d["rows"] >= MIN_ROWS and failed / d["rows"] > FLAG_RATE:
            flags.append(f"{name}: {failed} of {d['rows']} rows failed "
                         f"({round(100 * failed / d['rows'])}%)")
    return {"rows": len(rows), "found": found, "not_found": not_found,
            "invalid": invalid, "districts": districts, "flags": flags}


def render_markdown(s: dict, source: str) -> str:
    """Render the summary as a Markdown report."""
    def pct(n: int) -> str:
        return f"{round(100 * n / s['rows'], 1)}%" if s["rows"] else "0%"

    lines = [f"# Enrichment quality: `{source}`", "",
             f"{s['rows']} rows: {s['found']} enriched ({pct(s['found'])}), "
             f"{s['not_found']} not found ({pct(s['not_found'])}), "
             f"{s['invalid']} invalid format ({pct(s['invalid'])}).", "",
             "| district | rows | enriched | not found | invalid |", "|---|---|---|---|---|"]
    for name, d in sorted(s["districts"].items(), key=lambda kv: -kv[1]["rows"]):
        lines.append(f"| {name} | {d['rows']} | {d['found']} | {d['not_found']} | {d['invalid']} |")
    lines += ["", "## Flags", ""]
    if s["flags"]:
        lines += [f"- {f}" for f in s["flags"]]
    else:
        lines.append(f"None: no district with {MIN_ROWS}+ rows failed more than "
                     f"{round(100 * FLAG_RATE)}% of its rows.")
    lines += ["", "'Not found' means postcodes.io does not know the postcode; brand-new "
              "postcodes can be missing, so a flag is a prompt to look, not proof the data is wrong."]
    return "\n".join(lines) + "\n"


def read_enriched(path: Path) -> list[dict]:
    """Read an enriched CSV written by postcodes.py."""
    header, rows = _load_csv(path)
    missing = [c for c in COLUMNS if c not in header]
    if missing:
        raise ValueError(f"{path.name} is missing enriched columns: {', '.join(missing)}")
    for index, row in enumerate(rows, start=1):
        found, note, postcode = (row[key] for key in ("found", "note", "postcode"))
        normalized = normalize(postcode)
        allowed = ((found, note) == ("yes", "") and normalized is not None
                   or (found, note) == ("no", "not found") and normalized is not None
                   or (found, note) == ("no", "invalid postcode format") and normalized is None)
        if not allowed:
            raise ValueError(f"Data row {index}: postcode, found and note do not agree")
        if normalized is not None:
            row["postcode"] = normalized
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Summarise the quality of an enriched postcode CSV.")
    ap.add_argument("input", type=Path, help="enriched CSV written by postcodes.py")
    ap.add_argument("--out", type=Path, help="write the Markdown report here (default: print it)")
    args = ap.parse_args(argv)
    try:
        require_distinct_paths(input=args.input, report=args.out)
        rows = read_enriched(args.input)
    except (OSError, RuntimeError, ValueError) as exc:
        ap.error(str(exc))
    s = summarize(rows)
    md = render_markdown(s, args.input.name)
    if args.out:
        args.out.write_text(md, encoding="utf-8")
    else:
        print(md)
    print(f"{len(s['flags'])} flag(s) in {args.input.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
