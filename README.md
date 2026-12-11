# uk-postcode-enricher

A small command-line tool that takes a CSV of UK postcodes and adds the geography: country, region, local authority, ward, Westminster constituency and coordinates. It validates and tidies each postcode first, looks the valid ones up against the free [postcodes.io](https://postcodes.io) API (no key needed) in batches of 100, and caches every answer in a local SQLite database so re-running costs no API calls.

Built to practise the kind of plumbing data work actually involves: cleaning messy input, calling an API politely (batching, retries, caching), and failing gracefully when data is bad rather than dropping it.

## What it does

- Normalises postcodes to canonical form (`sw1a1aa` -> `SW1A 1AA`) and rejects shapes that cannot be UK postcodes.
- Looks up the valid ones in batches of 100 per API call, with a retry on network failure.
- Caches every answer, including "not found", in `postcodes_cache.db` (SQLite). A second run of the same file makes no network calls at all.
- Writes one output row per input row, keeping your own columns. Bad rows are kept and marked (`found=no`, with a note), never silently dropped.

## Run it on a Mac

```
git clone https://github.com/haresh-karanam/uk-postcode-enricher.git
cd uk-postcode-enricher
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python postcodes.py data/sample_postcodes.csv outputs/enriched.csv
```

The sample file has 12 postcodes (including one that is not a postcode and one that is well-shaped but does not exist), so the first real run makes exactly one API call. Run the same command again and it answers entirely from the cache.

```
python -m pytest -q     # 17 tests, offline, a couple of seconds
```

Every run behind this README was done by the AI assistant on Linux with Python 3.10 on 10 December 2026 (sample run against the live API) and 11 December 2026 (17 offline tests after adding CSV checks). It has not been run on a Mac, so if a step fails there, the error message is the lead to follow.

To use a different input column, pass `--column location`. The output still uses `postcode` for the cleaned value. Missing or duplicate headers, conflicting output column names, and rows with the wrong number of fields stop the run before any lookup or output write. Bad postcode values in otherwise well-formed rows still get a note instead of stopping the run.

Live runs send uncached postcodes to postcodes.io, so use the tool only for postcodes you are allowed to share with that service.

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
2. `fetch_batch` posts chunks of up to 100 postcodes to `POST api.postcodes.io/postcodes` and maps each query to its result (or `null` for unknown postcodes).
3. `Cache` is a one-table SQLite wrapper keyed by canonical postcode. A cached `null` is a hit, not a miss - known not-found postcodes are not re-fetched. (That distinction used to be a bug: `get` returned `None` for both, so not-found answers were never really cached. The fix uses a `MISSING` sentinel and has a test.)
4. `enrich` dedupes, serves what it can from the cache, fetches the rest, and returns exactly one row per input row in order.
5. `write_csv` merges the enrichment back onto your input columns.

## Design decisions (good interview material)

- **Batch, not one call per postcode.** The API allows 100 per request, so a 10,000-row file is 100 calls, not 10,000. Rate limits stop being a concern for files this size.
- **Cache negatives.** Not-found answers are cached too, otherwise every re-run re-asks about the same bad rows.
- **Keep bad rows.** An enrichment pipeline that silently drops invalid input corrupts downstream joins; here every input row maps to exactly one output row with a reason.
- **Injectable network.** `fetch_batch` takes an `opener` and `enrich` takes a `fetcher`, so tests replay a recorded API response (`tests/fixtures/batch_response.json`, a real response recorded 10 December 2026) and never touch the network.
- **Stdlib HTTP.** Only `pytest` is a dependency; the API calls use `urllib`, so the tool runs anywhere Python 3.10+ runs.

## Limits

- postcodes.io is built from ONS and Ordnance Survey releases and updates quarterly; very new postcodes can lag, and ward/constituency names reflect the latest release, not the day a postcode was created.
- The free API has rate limits; the batching above keeps ordinary files well inside them, but this is not the tool for enriching millions of rows.
- Coordinates are the postcode centroid, not the building.

## Ideas to make it yours

Join the enriched file to something you care about (customers, venues, incidents) and aggregate per local authority; add a `--reverse` mode that turns lat/long back into the nearest postcode; or swap the cache for Postgres and run it as a tiny service.

## Assistance and attribution

This project was created with the help of an AI assistant (Instinct), which wrote the code, tests and this README and ran and verified every result quoted here (on 10 December 2026, on Linux). Say that plainly if asked. Before presenting it, run it, read `postcodes.py` until you can explain each step, change something and see what breaks. Do not claim work you cannot explain.

Data: [postcodes.io](https://postcodes.io) (ONS Postcode Directory, Ordnance Survey; Open Government Licence). Code: yours to licence as you choose.
