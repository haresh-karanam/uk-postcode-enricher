"""Offline CSV validation tests for the CLI."""
import pytest

import postcodes as pc


@pytest.mark.parametrize(('content', 'reason'), [
    ('', 'needs a header'),
    ('wrong,id\n', 'missing postcode column'),
    ('postcode,postcode\n', 'duplicate column names'),
    ('postcode,note\n', 'reserved for output: note'),
    ('postcode,id\nSW1A 1AA,1,extra\n', 'expected 2 fields, got 3'),
    ('postcode,id\nSW1A 1AA\n', 'expected 2 fields, got 1'),
    ('postcode,id\n"SW1A 1AA,1\n', 'Invalid CSV'),
])
def test_bad_csv_does_not_fetch_or_overwrite(tmp_path, monkeypatch, capsys, content, reason):
    src, out = tmp_path / 'in.csv', tmp_path / 'out.csv'
    src.write_text(content)
    out.write_text('existing output')
    def unexpected_fetch(*args):
        pytest.fail('Malformed CSV should not reach the API')
    monkeypatch.setattr(pc, 'fetch_batch', unexpected_fetch)
    monkeypatch.setattr('sys.argv', ['postcodes.py', '--fresh', str(src), str(out)])
    with pytest.raises(SystemExit) as err:
        pc.main()
    assert err.value.code == 2
    assert reason in capsys.readouterr().err
    assert out.read_text() == 'existing output'


def test_custom_column_keeps_quoted_data_and_uses_canonical_output(tmp_path, monkeypatch):
    src, out = tmp_path / 'in.csv', tmp_path / 'out.csv'
    src.write_text('location,id\nsw1a1aa,"site, one"\n\n', encoding='utf-8-sig')
    monkeypatch.setattr(pc, 'fetch_batch', lambda values: {v: {'postcode': v} for v in values})
    monkeypatch.setattr('sys.argv', ['postcodes.py', '--fresh', '--column', 'location', str(src), str(out)])
    pc.main()
    row, = pc.read_csv(out)
    assert row['id'] == 'site, one'
    assert row['postcode'] == 'SW1A 1AA'
    assert 'location' not in row


def test_header_only_csv_preserves_extra_column(tmp_path, monkeypatch):
    src, out = tmp_path / 'in.csv', tmp_path / 'out.csv'
    src.write_text('postcode,customer_id\n')
    monkeypatch.setattr('sys.argv', ['postcodes.py', '--fresh', str(src), str(out)])
    pc.main()
    assert out.read_text().splitlines()[0].startswith('customer_id,postcode,found,note,')
    assert pc.read_csv(out) == []
