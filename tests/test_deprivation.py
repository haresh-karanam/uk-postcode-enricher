"""Tests for the English deprivation lookup: building, loading and attaching."""
import csv
import gzip
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import deprivation as dep
import postcodes as pc

HEADER = list(dep.PUBLISHED.values())


def published_row(lsoa="E01000001", score="8.742", rank="26525", decile="8",
                  income="10", employment="10"):
    return {"lsoa": lsoa, "imd_score": score, "imd_rank": rank, "imd_decile": decile,
            "income_decile": income, "employment_decile": employment}


def write_published(path, rows, header=HEADER):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=header, extrasaction="ignore")
        writer.writeheader()
        writer.writerows({dep.PUBLISHED[k]: v for k, v in row.items()} for row in rows)
    return path


def test_build_writes_a_gzipped_lookup(tmp_path):
    source = write_published(tmp_path / "published.csv", [published_row(), published_row("E01000002", decile="1")])
    counts = dep.build(source, tmp_path / "lookup.csv.gz")
    assert counts == {"rows": 2, "kept": 2, "written": str(tmp_path / "lookup.csv.gz")}
    with gzip.open(tmp_path / "lookup.csv.gz", "rt", encoding="utf-8") as f:
        assert f.readline().strip().split(",") == list(dep.PUBLISHED)
    loaded = dep.load(tmp_path / "lookup.csv.gz")
    assert loaded["E01000001"]["imd_score"] == 8.742
    assert loaded["E01000002"]["imd_decile"] == 1


def test_build_rejects_bad_rows(tmp_path):
    cases = {
        "duplicate": [published_row(), published_row()],
        "scottish code": [published_row("S01000001")],
        "decile zero": [published_row(decile="0")],
        "decile eleven": [published_row(decile="11")],
        "fractional decile": [published_row(decile="8.5")],
        "text rank": [published_row(rank="high")],
    }
    for name, rows in cases.items():
        source = write_published(tmp_path / f"{name}.csv", rows)
        with pytest.raises(ValueError):
            dep.build(source, tmp_path / f"{name}.csv.gz")


def test_build_rejects_a_file_without_the_published_columns(tmp_path):
    source = write_published(tmp_path / "short.csv", [{"lsoa": "E01000001"}],
                             header=["LSOA code (2021)", "Score"])
    with pytest.raises(ValueError, match="missing columns"):
        dep.build(source, tmp_path / "out.csv.gz")


def test_load_rejects_missing_or_empty_files(tmp_path):
    with pytest.raises(ValueError, match="not found"):
        dep.load(tmp_path / "absent.csv.gz")
    empty = tmp_path / "empty.csv"
    empty.write_text(",".join(dep.PUBLISHED) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="empty"):
        dep.load(empty)


def test_attach_counts_every_row_once(tmp_path):
    lookup = {"E01000001": {"imd_score": 8.742, "imd_rank": 26525, "imd_decile": 8,
                            "income_decile": 10, "employment_decile": 10}}
    rows = [{"lsoa_code": "E01000001"}, {"lsoa_code": "S01000001"},
            {"lsoa_code": "E99999999"}, {"lsoa_code": ""},
            {"lsoa": "E01000002"}, {"lsoa": "Westminster 018C", "lsoa_code": ""}]
    stats = dep.attach(rows, lookup)
    assert stats == {"matched": 1, "outside_england": 1, "unknown_lsoa": 2, "no_lsoa": 2}
    assert rows[0]["imd_decile"] == 8 and rows[0]["imd_rank"] == 26525
    assert all(rows[i][c] == "" for i in (1, 2, 3, 4, 5) for c in dep.COLUMNS)


def test_write_csv_adds_the_extra_columns_last():
    import tempfile
    src = [{"postcode": "SW1A 1AA"}]
    enriched = [{"postcode": "SW1A 1AA", "found": "yes", "note": "", "country": "England",
                 "imd_decile": 8}]
    with tempfile.TemporaryDirectory() as temp:
        out = Path(temp) / "out.csv"
        pc.write_csv(src, enriched, out, extra_fields=("imd_decile",))
        header = out.read_text(encoding="utf-8").splitlines()[0].split(",")
    assert header[:3] == ["postcode", "found", "note"]
    assert header[-1] == "imd_decile"
    assert "lsoa" in header


@pytest.mark.skipif(not dep.LOOKUP.exists(),
                    reason="the lookup is built locally from the published file")
def test_local_lookup_is_real_and_complete():
    lookup = dep.load()
    assert len(lookup) == 33755
    assert all(code.startswith("E") for code in lookup)
    assert all(1 <= record["imd_decile"] <= 10 for record in lookup.values())
    assert dep.load()["E01000001"] == {"imd_score": 8.742, "imd_rank": 26525,
                                       "imd_decile": 8, "income_decile": 10,
                                       "employment_decile": 10}
    most_deprived = min(lookup.values(), key=lambda record: record["imd_rank"])
    assert most_deprived["imd_decile"] == 1
