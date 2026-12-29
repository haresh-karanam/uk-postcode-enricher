# uk-postcode-enricher

A small command-line tool that takes a CSV of UK postcodes and adds the geography: country, region, local authority, ward, Westminster constituency and coordinates. It validates and tidies each postcode first, looks the valid ones up against the free [postcodes.io](https://postcodes.io) API (no key needed) in batches of 100, and caches every answer in a local SQLite database so re-running costs no API calls.

Built to practise the kind of plumbing data work actually involves: cleaning messy input, calling an API politely (batching, retries, caching), and failing gracefully when data is bad rather than dropping it.

## What it does

- Normalises postcodes to canonical form (`sw1a1aa` -> `SW1A 1AA`) and rejects shapes that cannot be UK postcodes.
- Looks up unique valid postcodes in batches of up to 100. An incomplete or mismatched batch is retried, never counted as "not found". If retries fail, the run stops before writing an output CSV or caching any new result.
- Caches validated answers, including an explicit "not found", in `postcodes_cache.db` (SQLite). With no age limit, a rerun uses the same cached answers.
- Writes one output row per input row, keeping your own columns. Bad rows are kept and marked (`found=no`, with a note), never silently dropped.

## Run it on a Mac

```
git clone https://github.com/haresh-karanam/uk-postcode-enricher.git
cd uk-postcode-enricher
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python postcodes.py data/sample_postcodes.csv outputs/enriched.csv
```

The sample has 12 rows, including one invalid input and one well-formed postcode that the API did not recognise. A run with an empty cache sends one batch if it succeeds on the first try. Run the same command again and it answers entirely from the cache.

```
python -m pytest -q     # 54 offline tests, plus one that checks a built lookup
```

Every run behind this README was done by the AI assistant on Linux with Python 3.10 on 10 December 2026 (sample run against the live API), 11 December 2026 (CSV checks), 12 December 2026 (26 offline tests covering CSVs, cache age and invalid API batches) 15 December 2026 (the quality summary and 35 offline tests), 20 December 2026 (report validation and file collision checks; 48 offline tests) and 29 December 2026 (the English deprivation join, the LSOA code fix and 54 offline tests, with a 55th that checks a built lookup when one is present). It has not been run on a Mac, so if a step fails there, the error message is the lead to follow.

To use a different input column, pass `--column location`. The output still uses `postcode` for the cleaned value. Missing or duplicate headers, conflicting output column names, and rows with the wrong number of fields stop the run before any lookup or output write. Bad postcode values in otherwise well-formed rows still get a note instead of stopping the run.

Use `--cache-max-age-days 30` to re-fetch and replace answers older than 30 days, including cached "not found" answers. With no age limit, entries never expire. `--fresh` bypasses the cache for that run and does not update it.

Live runs send uncached or expired postcodes to postcodes.io, so use the tool only for postcodes you are allowed to share with that service.

To see how good the input data was, pass `--summary quality.md` on a run, or point `quality.py` at any enriched CSV afterwards:

```bash
python postcodes.py data/sample_postcodes.csv outputs/enriched.csv --summary outputs/quality.md
python quality.py outputs/enriched_sample.csv --out outputs/quality_sample.md
```

The report counts enriched, not-found and invalid rows overall and per postcode district (the outward code, like SW1A), and flags any district with at least 5 rows where more than 30% failed, so a systematic problem - a wrong column, a stale extract - shows up as a named flag instead of hiding in a file-wide average. `outputs/quality_sample.md` is the real report for the sample: 12 rows, 10 enriched, no flags. A flag is a prompt to look, not proof the data is wrong: brand-new postcodes can be missing from postcodes.io.

The standalone summary checks the enriched CSV header even if there are no data rows. It rejects broken CSV records or inconsistent postcode, `found` and `note` values before writing a report. Use separate files for the input, enriched output, summary and active SQLite cache. The commands reject matching paths, symlinks and hard links that point to the same file. Existing output files at separate paths can still be replaced.

## Add English deprivation figures

Postcode geography answers "where"; for a lot of analysis the next question is "how deprived is that area". `--deprivation` adds the English Indices of Deprivation 2025 figures for the row's LSOA: the overall decile and rank, plus the income and employment deciles. Decile 1 is the most deprived 10% in England.

The published file is about 10 MB, so the repo ships the loader rather than a copy. Build the lookup once:

```bash
curl -L -o /tmp/iod2025.csv \
  'https://assets.publishing.service.gov.uk/media/691ded56d140bbbaa59a2a7d/File_7_IoD2025_All_Ranks_Scores_Deciles_Population_Denominators.csv'
python deprivation.py --build /tmp/iod2025.csv      # writes data/imd2025_lsoa.csv.gz (about 320 KB, git-ignored)
python deprivation.py --show E01004736              # check one LSOA
```

Then add the columns to a run:

```bash
python postcodes.py data/sample_postcodes.csv outputs/enriched.csv --deprivation
```

The sample run above, with `--deprivation`, reported 6 matched, 4 outside England and 2 with no LSOA, and these are its English rows:

| Postcode | LSOA code | IMD decile | IMD rank | Income decile |
| --- | --- | ---: | ---: | ---: |
| SW1A 1AA | E01004736 | 8 | 24,593 | 10 |
| M1 1AE | E01034129 | 5 | 15,371 | 10 |
| B33 8TH | E01009513 | 1 | 1,994 | 1 |
| L1 8JQ | E01033756 | 5 | 13,793 | 6 |
| LS1 4DY | E01033016 | 6 | 19,971 | 9 |
| OX1 2JD | E01028521 | 9 | 27,249 | 10 |

Two things worth knowing. The indices cover England only, so Scottish, Welsh and Northern Irish rows keep blank deprivation columns and are counted separately rather than being given a wrong figure. And postcodes.io returns the LSOA **name** in `lsoa`; the code needed for this join is in `codes.lsoa`, which is why the output now carries an extra `lsoa_code` column. Without that column the join silently matched nothing, which the first end-to-end run showed as "0 matched, 10 outside England" for a sample that is mostly English.

The build validates the published file as it goes: it rejects a non-English LSOA code, a duplicate, a decile outside 1-10, and a rank that is not a whole number, so a wrong or partial download fails loudly instead of producing a lookup full of holes. `python deprivation.py` on its own reports how many LSOAs the lookup holds.

## Sample output

```
12 rows: 10 enriched, 1 not found, 1 invalid format
  Scotland: 2
  North West: 2
  London: 1
  Wales: 1
  Northern Ireland: 1
  West Midlands: 1
  Yorkshire and The Humber: 1
  South East: 1
wrote outputs/enriched_sample.csv
```

`outputs/enriched_sample.csv` is the real output of that run: the Houses of Parliament row gains Westminster / St James's ward / Cities of London and Westminster constituency and its coordinates; the `london` row comes back `found=no, note=invalid postcode format`.

## How it works

`postcodes.py` is the whole tool:

1. `normalize` applies the UK postcode shape (outward code, space, inward code) case-insensitively. Shape only; existence is the API's job.
2. `fetch_batch` posts chunks of up to 100 postcodes to `POST api.postcodes.io/postcodes` and checks that each requested postcode has exactly one matching answer (or an explicit `null` for unknown postcodes).
3. `Cache` is a one-table SQLite wrapper keyed by canonical postcode. A cached `null` is a hit, not a miss - known not-found postcodes are not re-fetched. (That distinction used to be a bug: `get` returned `None` for both, so not-found answers were never really cached. The fix uses a `MISSING` sentinel and has a test.)
4. `enrich` dedupes, serves what it can from the cache, fetches the rest, and returns exactly one row per input row in order.
5. `write_csv` merges the enrichment back onto your input columns.
6. `quality.py` summarises the result: overall and per-district counts, and failure-concentration flags. `postcodes.py --summary` calls it during a run.

## Design decisions (good interview material)

- **Batch, not one call per postcode.** At 100 per request, 10,000 unique uncached postcodes take 100 requests if none need a retry.
- **Cache negatives.** Not-found answers are cached too, otherwise every re-run re-asks about the same bad rows.
- **Keep bad rows.** An enrichment pipeline that silently drops invalid input corrupts downstream joins; here every input row maps to exactly one output row with a reason.
- **Injectable network.** `fetch_batch` takes an `opener` and `enrich` takes a `fetcher`, so tests replay a recorded API response (`tests/fixtures/batch_response.json`, a real response recorded 10 December 2026) and never touch the network.
- **Stdlib HTTP.** Only `pytest` is a dependency; the API calls use `urllib`, so the tool runs anywhere Python 3.10+ runs.
- **Quality is a report, not a verdict.** The summary flags districts with concentrated failures against fixed, documented thresholds (5+ rows, over 30% failed), and the report says why a flag can still be innocent.

## Limits

- postcodes.io is built from ONS and Ordnance Survey releases and updates quarterly; very new postcodes can lag, and ward/constituency names reflect the latest release, not the day a postcode was created.
- The free API has rate limits; the batching above keeps ordinary files well inside them, but this is not the tool for enriching millions of rows.
- Coordinates are the postcode centroid, not the building.

## Ideas to make it yours

Join the enriched file to something you care about (customers, venues, incidents) and aggregate per local authority; add a `--reverse` mode that turns lat/long back into the nearest postcode; or swap the cache for Postgres and run it as a tiny service.

## Assistance and attribution

This project was created with the help of an AI assistant (Instinct), which wrote the code, tests and this README and verified the sample and tests on Linux on the dates above. Say that plainly if asked. Before presenting it, run it, read `postcodes.py` until you can explain each step, change something and see what breaks. Do not claim work you cannot explain.

Data: [postcodes.io](https://postcodes.io) (ONS Postcode Directory, Ordnance Survey; Open Government Licence). Code: yours to licence as you choose.
