"""Attach English Indices of Deprivation 2025 figures to enriched postcode rows.

The published file covers England only, one row per 2021 LSOA. A postcode in
Scotland, Wales or Northern Ireland has no English LSOA, so its deprivation
columns stay blank and the run counts it separately instead of pretending.

Build the shipped lookup from the published file:

    python deprivation.py --build File_7_IoD2025_All_Ranks_Scores_Deciles_Population_Denominators.csv

Source: Ministry of Housing, Communities and Local Government, English indices
of deprivation 2025, Open Government Licence v3.0.
"""
import argparse
import csv
import gzip
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LOOKUP = HERE / "data" / "imd2025_lsoa.csv.gz"

# Columns added to an enriched row. Decile 1 is the most deprived 10% in England.
COLUMNS = ("imd_decile", "imd_rank", "income_decile", "employment_decile")
PUBLISHED = {
    "lsoa": "LSOA code (2021)",
    "imd_score": "Index of Multiple Deprivation (IMD) Score",
    "imd_rank": "Index of Multiple Deprivation (IMD) Rank (where 1 is most deprived)",
    "imd_decile": "Index of Multiple Deprivation (IMD) Decile (where 1 is most deprived 10% of LSOAs)",
    "income_decile": "Income Decile (where 1 is most deprived 10% of LSOAs)",
    "employment_decile": "Employment Decile (where 1 is most deprived 10% of LSOAs)",
}
LSOA_RE = re.compile(r"^E\d{8}$")


def _whole(value, low, high, label):
    try:
        number = float(str(value).strip())
    except (TypeError, ValueError):
        raise ValueError(f"{label} is not a whole number: {value!r}") from None
    if number != int(number):
        raise ValueError(f"{label} is not a whole number: {value!r}")
    number = int(number)
    if not low <= number <= high:
        raise ValueError(f"{label} out of range: {number}")
    return number


def build(source: Path, out: Path = LOOKUP) -> dict:
    """Turn the published file into a small gzipped lookup and report what was kept."""
    counts = {"rows": 0, "kept": 0}
    seen = set()
    with open(source, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        missing = [name for name in PUBLISHED.values() if name not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"published file is missing columns: {', '.join(missing)}")
        rows = []
        for line, raw in enumerate(reader, start=2):
            counts["rows"] += 1
            lsoa = (raw[PUBLISHED["lsoa"]] or "").strip()
            if not LSOA_RE.match(lsoa):
                raise ValueError(f"line {line}: not an English 2021 LSOA code: {lsoa!r}")
            if lsoa in seen:
                raise ValueError(f"line {line}: duplicate LSOA {lsoa}")
            seen.add(lsoa)
            rows.append({
                "lsoa": lsoa,
                "imd_score": _whole(round(float(raw[PUBLISHED["imd_score"]]) * 1000), 0, 10_000_000, "imd score"),
                "imd_rank": _whole(raw[PUBLISHED["imd_rank"]], 1, 100_000, "imd rank"),
                "imd_decile": _whole(raw[PUBLISHED["imd_decile"]], 1, 10, "imd decile"),
                "income_decile": _whole(raw[PUBLISHED["income_decile"]], 1, 10, "income decile"),
                "employment_decile": _whole(raw[PUBLISHED["employment_decile"]], 1, 10, "employment decile"),
            })
    if not rows:
        raise ValueError("published file has no data rows")
    out.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(out, "wt", newline="", encoding="utf-8", compresslevel=9) as f:
        writer = csv.DictWriter(f, fieldnames=list(PUBLISHED))
        writer.writeheader()
        writer.writerows(rows)
    counts["kept"] = len(rows)
    counts["written"] = str(out)
    return counts


def _open(path: Path):
    if str(path).endswith(".gz"):
        return gzip.open(path, "rt", newline="", encoding="utf-8")
    return open(path, newline="", encoding="utf-8")


def load(path: Path = LOOKUP) -> dict:
    """{LSOA code: figures}. Scores are kept as thousandths so they stay exact."""
    if not Path(path).exists():
        raise ValueError(f"deprivation lookup not found: {path}")
    lookup = {}
    with _open(Path(path)) as f:
        for raw in csv.DictReader(f):
            lookup[raw["lsoa"]] = {
                "imd_score": int(raw["imd_score"]) / 1000,
                "imd_rank": int(raw["imd_rank"]),
                "imd_decile": int(raw["imd_decile"]),
                "income_decile": int(raw["income_decile"]),
                "employment_decile": int(raw["employment_decile"]),
            }
    if not lookup:
        raise ValueError(f"deprivation lookup is empty: {path}")
    return lookup


def attach(rows: list[dict], lookup: dict) -> dict:
    """Add the deprivation columns to each enriched row; count where they could not be added."""
    stats = {"matched": 0, "outside_england": 0, "unknown_lsoa": 0, "no_lsoa": 0}
    for row in rows:
        # Prefer the code from postcodes.io; fall back to a code already in `lsoa`.
        lsoa = (row.get("lsoa_code") or "").strip()
        if not lsoa and LSOA_RE.match((row.get("lsoa") or "").strip()):
            lsoa = row["lsoa"].strip()
        record = lookup.get(lsoa) if lsoa else None
        if record:
            stats["matched"] += 1
            for column in COLUMNS:
                row[column] = record[column]
            continue
        if not lsoa:
            stats["no_lsoa"] += 1
        elif not lsoa.startswith("E"):
            stats["outside_england"] += 1
        else:
            stats["unknown_lsoa"] += 1
        for column in COLUMNS:
            row[column] = ""
    return stats


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--build", type=Path, metavar="PUBLISHED_CSV",
                    help="rebuild the shipped lookup from the published file")
    ap.add_argument("--out", type=Path, default=LOOKUP, help="where to write the lookup")
    ap.add_argument("--show", metavar="LSOA", help="print the figures for one LSOA code")
    args = ap.parse_args(argv)
    try:
        if args.build:
            counts = build(args.build, args.out)
            print(f"{counts['rows']} published rows, {counts['kept']} kept, wrote {counts['written']}")
            return 0
        lookup = load(args.out)
        print(f"{len(lookup)} English LSOAs in {args.out}")
        if args.show:
            record = lookup.get(args.show.upper())
            if record is None:
                print(f"{args.show.upper()} is not in the English lookup", file=sys.stderr)
                return 1
            print(record)
        return 0
    except (OSError, ValueError) as exc:
        print(f"deprivation: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
