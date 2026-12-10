# Status — Phase 1: EDGAR filing search

Phase 0's recon (findings now in the PR history / `git log`, since each phase's STATUS.md reflects
the latest shipped phase) decided this runs server-side in Python, since `efts.sec.gov` has no CORS
headers for a browser to call it directly.

## What shipped

- **`guidance_tracker/search.py`** — `search_filings(query, forms=None, since=None, until=None,
  ciks=None, page=0, ...)` searches every US public company's SEC filings via EDGAR full-text
  search, built entirely on `edgar.py`'s shared session (`SEC_USER_AGENT`, rate limiting, backoff —
  no new raw HTTP to sec.gov). Each hit becomes `{company, cik, ticker, form, filed, accession,
  snippet, doc_url, filing_index_url}`. CIK→ticker uses `edgar.py`'s existing cached ticker list.
  `efts.sec.gov` never returns match text (it explicitly excludes `doc_text` from its response), so
  `snippet` is built by fetching the matched document and locating the query text in it — one extra
  sec.gov request per result, capped at `MAX_SNIPPET_FETCHES=10` per search, with `fetch_snippets=False`
  to skip it entirely.
- **Found and fixed a real bug during manual verification**: `efts.sec.gov`'s `ciks` param silently
  returns zero hits for an unpadded CIK (`789019`) — it requires the zero-padded 10-digit form
  (`0000789019`). `build_query_params` now always pads. Caught because the two acceptance-criteria
  queries below returned nothing until this was fixed; there's a regression test for it
  (`test_build_query_params_pads_multiple_ciks`).
- **CLI**: `python -m guidance_tracker search "<q>" [--forms 8-K,10-K] [--since YYYY-MM-DD]
  [--until YYYY-MM-DD] [--ciks ...] [--page N] [--no-snippets] [--out file.json]`. The positional
  query gets a small deterministic shorthand parse (`parse_query`) that pulls a leading ticker,
  form type(s), and "since/after/until/before YYYY-MM-DD" out of free text — e.g. `"MSFT 10-K"` or
  `"NVDA 8-K since 2026-01-01"` — then resolves the ticker to a CIK via `edgar.lookup` and searches
  with the rest as free text. This is intentionally the small subset Phase 1's own CLI needs;
  Phase 3's `query.py` will own the fuller multi-ticker / intent-word NL parsing and can build on
  (not duplicate) this.
- **Site**: a new "Search SEC filings (all companies)" panel on the home view, clearly separate
  from the existing company/call search box. Per the CORS finding, it only works for the owner
  (same gating as "Analyze any company"): it dispatches a new `search.yml` Action, polls the run,
  then reads back `docs/data/search_result.json` — the same dispatch→poll→fetch shape
  `analyzeLive()` already uses for live analysis, reusing its `gh()`/token helpers. `search.yml`
  writes to that one shared, overwritten scratch file (not a growing dataset) via
  `python -m guidance_tracker search ... --out docs/data/search_result.json`, then commits it, the
  same bot-commit pattern `update.yml` already uses. Visitors without the owner token see a plain
  explanation of why, instead of a feature that silently does nothing.
- **Tests** (`tests/test_search.py`, 19 new tests): query-building (`build_query_params`, including
  the CIK-padding bug above), response-parsing from a fixture (`parse_hit`, `cik_ticker_map`),
  snippet extraction as a pure function, the CLI shorthand parser (`parse_query`), and
  `search_filings` orchestration with fully injected fetchers — no network, no keys, matching the
  existing fixture-based style in `tests/test_pipeline.py` / `tests/test_validate.py`.

## How to verify

```
pip install -r requirements.txt
python -m pytest -q                              # 33 passed (14 existing + 19 new), no network/keys
```

Live CLI check (needs `SEC_USER_AGENT`, no API key):
```
export SEC_USER_AGENT="Your Name you@example.com"
python -m guidance_tracker search "MSFT 10-K" --no-snippets
python -m guidance_tracker search "NVDA 8-K since 2026-01-01"
python -m guidance_tracker search "capital expenditures" --forms 10-K --ciks 789019
```
Both acceptance-case queries return real, current filings with working `doc_url` links; the third
shows a real snippet of surrounding text pulled from the filing itself.

Site: open `docs/index.html` locally (or the deployed Pages site) — the new panel renders for
everyone; with an owner token saved in *Owner settings*, "Search filings" dispatches `search.yml`
and renders results with form badges, dates and snippets once the run completes.

## Known limitation, by design (see Phase 0)

Anonymous site visitors get the existing company/call search only. Free-text EDGAR search from the
site is owner-token-gated, same boundary as live analysis today, because GitHub Pages has no server
to run Python on a visitor's behalf and `efts.sec.gov` blocks direct browser calls. The CLI has no
such limit — it's free and unauthenticated for anyone running it locally.

## Next: Phase 2

`guidance_tracker/transcripts_fmp.py` + `guidance_tracker/index.py` (SQLite FTS5, snippet-only
output, on-demand-and-permanent ingestion) using `FMP_API_KEY`.
