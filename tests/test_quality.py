"""Offline tests for the enrichment-quality summary."""
import json
import sys
from pathlib import Path

import pytest

import quality as q


def row(postcode, found="yes", note=""):
    return {"postcode": postcode, "found": found, "note": note}


def test_district_from_canonical_and_invalid():
    assert q.district(row("SW1A 1AA")) == "SW1A"
    assert q.district(row("M1 1AE")) == "M1"
    assert q.district(row("london", found="no", note="invalid postcode format")) == q.INVALID
    assert q.district(row("", found="no", note="invalid postcode format")) == q.INVALID


def test_summarize_counts_and_percents():
    rows = ([row("SW1A 1AA"), row("EH1 1YZ")]
            + [row("ZZ9 9ZZ", found="no", note="not found")]
            + [row("london", found="no", note="invalid postcode format")])
    s = q.summarize(rows)
    assert (s["rows"], s["found"], s["not_found"], s["invalid"]) == (4, 2, 1, 1)
    assert s["districts"]["SW1A"] == {"rows": 1, "found": 1, "not_found": 0, "invalid": 0}
    assert s["districts"][q.INVALID]["invalid"] == 1
    assert s["flags"] == []  # no district reaches MIN_ROWS


def test_flag_needs_min_rows_and_rate():
    # 4 rows, half failed: under MIN_ROWS, no flag
    small = [row(f"ZZ9 {i}ZZ", found="no", note="not found") for i in range(2)] + \
            [row(f"AB1 {i}AB") for i in range(2)]
    assert q.summarize(small)["flags"] == []
    # 6 rows, 2 failed: 33% > 30% -> flag
    big = [row(f"ZZ9 {i}ZZ", found="no", note="not found") for i in range(2)] + \
          [row(f"AB1 {i}AB") for i in range(4)]
    flags = q.summarize(big)["flags"]
    # both failures are ZZ9 but district groups by outward code per row:
    # ZZ9 has 2 rows (both failed) under MIN_ROWS, so still no flag
    assert flags == []


def test_flag_fires_on_concentrated_failures():
    rows = ([row(f"ZZ9 {i}ZZ", found="no", note="not found") for i in range(1, 6)]
            + [row(f"AB1 {i}AB") for i in range(1, 10)])
    s = q.summarize(rows)
    assert len(s["flags"]) == 1
    assert s["flags"][0].startswith("ZZ9: 5 of 5 rows failed (100%)")


def test_flag_counts_invalid_too():
    rows = [row("bad", found="no", note="invalid postcode format") for _ in range(6)]
    assert len(q.summarize(rows)["flags"]) == 1


def test_markdown_shape():
    rows = [row("SW1A 1AA"), row("ZZ9 9ZZ", found="no", note="not found")]
    md = q.render_markdown(q.summarize(rows), "enriched.csv")
    assert md.startswith("# Enrichment quality: `enriched.csv`")
    assert "2 rows: 1 enriched (50.0%), 1 not found (50.0%), 0 invalid format (0.0%)." in md
    assert "| SW1A | 1 | 1 | 0 | 0 |" in md
    assert "## Flags" in md and "None:" in md


def test_read_enriched_and_cli(tmp_path, capsys):
    good = tmp_path / "enriched.csv"
    good.write_text("place,postcode,found,note\n"
                    "Parliament,SW1A 1AA,yes,\n"
                    "Nowhere,ZZ9 9ZZ,no,not found\n", encoding="utf-8")
    out = tmp_path / "q.md"
    assert q.main([str(good), "--out", str(out)]) == 0
    assert "1 enriched (50.0%)" in out.read_text()
    assert "0 flag(s) in enriched.csv" in capsys.readouterr().out

    bad = tmp_path / "raw.csv"
    bad.write_text("a,b\n1,2\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        q.main([str(bad)])


def test_empty_enriched_csv(tmp_path):
    p = tmp_path / "e.csv"
    p.write_text("place,postcode,found,note\n", encoding="utf-8")
    rows = q.read_enriched(p)
    s = q.summarize(rows)
    assert s["rows"] == 0 and s["flags"] == []
    assert "0 rows: 0 enriched (0%)" in q.render_markdown(s, "e.csv")


def test_postcodes_summary_flag_end_to_end(tmp_path, monkeypatch):
    """postcodes.py --summary writes the report using the rows just enriched."""
    import postcodes as pc
    fixture = json.loads((Path(__file__).parent / "fixtures" / "batch_response.json").read_text())
    monkeypatch.setattr(pc, "fetch_batch", lambda ps, **kw: {p: fixture.get(p) for p in ps})
    src = tmp_path / "in.csv"
    src.write_text("postcode\nSW1A 1AA\nZZ9 9ZZ\nlondon\n", encoding="utf-8")
    out = tmp_path / "out.csv"
    summary = tmp_path / "quality.md"
    monkeypatch.setattr(sys, "argv",
                        ["postcodes.py", str(src), str(out), "--fresh", "--summary", str(summary)])
    pc.main()
    text = summary.read_text()
    assert text.startswith("# Enrichment quality: `out.csv`")
    assert "1 enriched" in text and "1 not found" in text and "1 invalid" in text


@pytest.mark.parametrize("text", ["", "postcode\n", "postcode,found,note,note\n",
                                  "postcode,found,note\nSW1A 1AA,yes\n",
                                  'postcode,found,note\n"broken,yes,\n',
                                  "postcode,found,note\nSW1A 1AA,maybe,\n",
                                  "postcode,found,note\nSW1A 1AA,yes,not found\n",
                                  "postcode,found,note\nlondon,no,not found\n"])
def test_rejects_bad_enriched_csv_before_replacing_report(tmp_path, text):
    source = tmp_path / "enriched.csv"
    source.write_text(text)
    report = tmp_path / "report.md"
    report.write_text("existing report")
    with pytest.raises(SystemExit) as exc:
        q.main([str(source), "--out", str(report)])
    assert exc.value.code == 2
    assert report.read_text() == "existing report"


def test_reader_normalizes_valid_values_and_keeps_actual_invalid_rows(tmp_path):
    source = tmp_path / "enriched.csv"
    source.write_text("postcode,found,note\n sw1a1aa ,yes,\n,no,invalid postcode format\n")
    rows = q.read_enriched(source)
    assert rows[0]["postcode"] == "SW1A 1AA"
    assert q.summarize(rows)["invalid"] == 1


def test_quality_refuses_report_hardlinked_to_input(tmp_path):
    source = tmp_path / "enriched.csv"
    original = "postcode,found,note\n"
    source.write_text(original)
    alias = tmp_path / "report.md"
    alias.hardlink_to(source)
    with pytest.raises(SystemExit) as exc:
        q.main([str(source), "--out", str(alias)])
    assert exc.value.code == 2
    assert source.read_text() == original


@pytest.mark.parametrize("conflict", ["input-output", "output-summary", "cache-summary"])
def test_enricher_checks_file_conflicts_before_lookup(tmp_path, monkeypatch, conflict):
    import postcodes as pc
    source = tmp_path / "in.csv"
    source.write_text("postcode\nSW1A 1AA\n")
    output, report, cache = (tmp_path / name for name in ("out.csv", "report.md", "cache.db"))
    if conflict == "input-output":
        output.symlink_to(source)
    elif conflict == "output-summary":
        report = output
    else:
        report = cache
    monkeypatch.setattr(pc, "fetch_batch", lambda _: pytest.fail("must not look up a postcode"))
    monkeypatch.setattr(sys, "argv", ["postcodes.py", str(source), str(output),
                                      "--summary", str(report), "--cache", str(cache)])
    with pytest.raises(SystemExit) as exc:
        pc.main()
    assert exc.value.code == 2
    assert source.read_text() == "postcode\nSW1A 1AA\n"
    assert not cache.exists()
