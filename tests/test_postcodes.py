"""Offline tests for the postcode enricher.

The API fixture (tests/fixtures/batch_response.json) is a real postcodes.io
batch response recorded on 10 December 2026; tests replay it through a fake
fetcher, so no test touches the network.
"""
import json
from pathlib import Path

import pytest

import postcodes as pc

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "batch_response.json").read_text())


def fake_fetcher(postcodes):
    """Replay the recorded batch response; unknown inputs get result None."""
    return {p: FIXTURE.get(p) for p in postcodes}


def test_normalize_canonicalises_case_and_spacing():
    assert pc.normalize("sw1a1aa") == "SW1A 1AA"
    assert pc.normalize("  sw1a   1aa ") == "SW1A 1AA"
    assert pc.normalize("EH1 1YZ") == "EH1 1YZ"
    assert pc.normalize("m1  1ae") == "M1 1AE"


def test_normalize_rejects_bad_shapes():
    for bad in ("london", "SW1A 1A", "123 456", "", None, "SW1A 1AAA"):
        assert pc.normalize(bad) is None
        assert not pc.is_valid(bad)


def test_cache_roundtrip(tmp_path):
    cache = pc.Cache(tmp_path / "c.db")
    cache.put("SW1A 1AA", {"region": "London"})
    assert cache.get("SW1A 1AA") == {"region": "London"}
    assert cache.get("ZZ9 9ZZ") is pc.MISSING  # never fetched
    cache.put("ZZ9 9ZZ", None)
    assert cache.get("ZZ9 9ZZ") is None  # cached not-found is a hit, not a miss
    cache.close()


def test_fetch_batch_chunks_and_maps_results():
    calls = []

    def opener(chunk):
        calls.append(list(chunk))
        return {"result": [{"query": q, "result": {"postcode": q} if not q.startswith("ZZ") else None}
                           for q in chunk]}

    pcs = [f"SW{i // 10 + 1} {i % 10}AA" for i in range(200)] + ["ZZ9 9ZZ"]
    pcs += [pcs[0]]
    out = pc.fetch_batch(pcs, opener=opener)
    assert len(calls) == 3 and len(calls[0]) == 100 and len(calls[2]) == 1  # batch size respected
    assert out["SW1 1AA"] == {"postcode": "SW1 1AA"}
    assert out["ZZ9 9ZZ"] is None


def test_fetch_batch_retries_then_raises():
    attempts = []

    def flaky(chunk):
        attempts.append(1)
        if len(attempts) == 1:
            raise OSError("connection reset")
        return {"result": [{"query": q, "result": None} for q in chunk]}

    out = pc.fetch_batch(["SW1A 1AA"], opener=flaky)
    assert out == {"SW1A 1AA": None}
    assert len(attempts) == 2  # one retry was enough

    def broken(chunk):
        raise OSError("down")

    with pytest.raises(RuntimeError):
        pc.fetch_batch(["SW1A 1AA"], opener=broken)


def test_enrich_mixed_input_and_cache(tmp_path):
    raws = ["sw1a1aa", "london", "ZZ9 9ZZ", "BT7 1NN", "sw1a1aa"]
    cache = pc.Cache(tmp_path / "c.db")
    rows = pc.enrich(raws, cache=cache, fetcher=fake_fetcher)
    assert len(rows) == 5
    assert rows[0]["found"] == "yes" and rows[0]["region"] == "London"
    assert rows[0]["postcode"] == "SW1A 1AA"
    assert rows[1]["found"] == "no" and rows[1]["note"] == "invalid postcode format"
    assert rows[1]["postcode"] == "london"  # raw text kept for bad rows
    assert rows[2]["found"] == "no" and rows[2]["note"] == "not found"
    assert rows[3]["found"] == "yes" and rows[3]["country"] == "Northern Ireland"
    assert rows[4] == rows[0]  # duplicates enrich identically
    cache.close()

    # Second run with a fresh cache file but a fetcher that must not be called:
    # the shared cache file above still has every answer.
    def forbidden(_):
        raise AssertionError("network call in cached run")

    cache = pc.Cache(tmp_path / "c.db")
    again = pc.enrich(raws, cache=cache, fetcher=forbidden)
    assert [r["found"] for r in again] == ["yes", "no", "no", "yes", "yes"]
    cache.close()


def test_csv_roundtrip_keeps_extra_columns(tmp_path):
    src = tmp_path / "in.csv"
    src.write_text("postcode,place\nSW1A 1AA,Houses of Parliament\nlondon,bad\n")
    rows = pc.read_csv(src)
    enriched = pc.enrich([r["postcode"] for r in rows], fetcher=fake_fetcher)
    out = tmp_path / "out" / "enriched.csv"
    pc.write_csv(rows, enriched, out)
    back = pc.read_csv(out)
    assert back[0]["place"] == "Houses of Parliament"
    assert back[0]["admin_district"] == "Westminster"
    assert back[1]["note"] == "invalid postcode format"


def test_cli_end_to_end_offline(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(pc, "fetch_batch", lambda pcs, **kw: fake_fetcher(pcs))
    src = tmp_path / "in.csv"
    src.write_text("postcode,place\nSW1A 1AA,Parliament\nZZ9 9ZZ,made up\n")
    out = tmp_path / "out.csv"
    monkeypatch.setattr("sys.argv",
                        ["postcodes.py", "--fresh", str(src), str(out)])
    pc.main()
    printed = capsys.readouterr().out
    assert "1 enriched" in printed and "1 not found" in printed
    assert out.exists()


COMPLETE = FIXTURE["SW1A 1AA"]


@pytest.mark.parametrize("items", [
    [],
    [{"query": "SW1A 1AA"}],
    [{"query": "EH1 1YZ", "result": None}],
    [{"query": "SW1A 1AA", "result": {"postcode": "EH1 1YZ"}}],
    [{"query": "SW1A 1AA", "result": False}],
    [{"query": "SW1A 1AA", "result": None}] * 2,
])
def test_batch_rejects_ambiguous_responses(items):
    with pytest.raises(RuntimeError, match="batch failed"):
        pc.fetch_batch(["SW1A 1AA"], opener=lambda _: {"result": items}, retries=0)


def test_malformed_batch_does_not_cache_partial_answers(tmp_path):
    cache = pc.Cache(tmp_path / "c.db")
    try:
        with pytest.raises(ValueError, match="exactly the requested"):
            pc.enrich(["SW1A 1AA", "ZZ9 9ZZ"], cache=cache,
                      fetcher=lambda _: {"SW1A 1AA": COMPLETE})
        assert cache.get("SW1A 1AA") is pc.MISSING
        assert cache.get("ZZ9 9ZZ") is pc.MISSING
    finally:
        cache.close()


def test_cli_does_not_overwrite_output_when_lookup_fails(tmp_path, monkeypatch, capsys):
    src, out = tmp_path / "in.csv", tmp_path / "out.csv"
    src.write_text("postcode\nSW1A 1AA\n")
    out.write_text("existing output")
    monkeypatch.setattr(pc, "fetch_batch", lambda _: {})
    monkeypatch.setattr("sys.argv", ["postcodes.py", "--fresh", str(src), str(out)])
    with pytest.raises(SystemExit) as err:
        pc.main()
    assert err.value.code == 1
    assert "Lookup failed" in capsys.readouterr().err
    assert out.read_text() == "existing output"


def test_cache_max_age_refetches_stale_entries(tmp_path):
    cache = pc.Cache(tmp_path / "c.db")
    cache.put("SW1A 1AA", COMPLETE)
    cache.put("ZZ9 9ZZ", None)
    cache.db.execute("UPDATE postcodes SET fetched_at = datetime('now', '-30 days')")
    cache.db.commit()
    assert cache.get("SW1A 1AA") == COMPLETE  # no age limit: still a hit
    assert cache.get("SW1A 1AA", max_age_days=7) is pc.MISSING  # stale under a limit

    assert cache.get("ZZ9 9ZZ") is None
    assert cache.get("ZZ9 9ZZ", max_age_days=7) is pc.MISSING

    calls = []

    def fetcher(postcodes):
        calls.append(list(postcodes))
        return {p: FIXTURE.get(p) for p in postcodes}

    rows = pc.enrich(["SW1A 1AA", "ZZ9 9ZZ"], cache=cache, fetcher=fetcher, max_age_days=7)
    assert calls == [["SW1A 1AA", "ZZ9 9ZZ"]]  # stale entry was re-fetched
    assert rows[0]["found"] == "yes"
    assert cache.get("SW1A 1AA", max_age_days=7) == COMPLETE  # fresh again
    cache.close()
