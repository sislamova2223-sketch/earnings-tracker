# Status — Phase 0: Recon

No feature code in this phase, as scoped. Findings below decide how Phase 1 (filing search) and
Phase 2 (transcript index) get built.

## 1. Can a browser call EDGAR full-text search directly? No — blocked by CORS.

Tested `https://efts.sec.gov/LATEST/search-index` with a browser-style `Origin` header:

- A plain `GET` with `Origin: https://sislamova2223-sketch.github.io` returns `200` with a valid
  JSON body, but **no `Access-Control-Allow-Origin` header** anywhere in the response. A real
  browser `fetch()` from a GitHub Pages origin would receive this as a CORS failure (opaque/blocked
  response, not readable by JS) even though the request itself succeeds over the wire.
- An `OPTIONS` preflight (`Access-Control-Request-Method: GET`) is rejected outright with `403` by
  Akamai's bot-protection layer in front of `efts.sec.gov`, before CORS is even relevant.

**Decision: Phase 1 search runs server-side in Python**, following the fallback the assignment
anticipated: `guidance_tracker/search.py` built on `edgar.py`'s existing `_session()`/`_get()`
(shared User-Agent, rate limiting, backoff — no new raw HTTP to sec.gov). The CLI
(`python -m guidance_tracker search ...`) gets full, free, unauthenticated access for anyone
running it locally. On the static site, live filing search for visitors has the same shape as the
existing "Analyze any company" feature: it needs the owner's GitHub token and goes through a
workflow-dispatch + poll + fetch-result cycle, because GitHub Pages has no server to call Python
on a visitor's behalf. This is a real scope limitation worth flagging now — anonymous site visitors
will not get free-text live EDGAR search without it going through the owner-token flow, same as
live analysis today. Documenting this clearly rather than quietly shipping a feature that only half-works
for non-owners.

## 2. EDGAR full-text search: confirmed query params (empirical, against the live API)

Base: `https://efts.sec.gov/LATEST/search-index`

| param | example | notes |
|---|---|---|
| `q` | `"capital expenditures"` | phrase query if quoted; URL-encode |
| `forms` | `10-K` or `8-K` | comma-separated form types, filters `root_forms` |
| `ciks` | `0000789019` | zero-padded 10-digit CIK, comma-separated for multiple |
| `dateRange` | `custom` | triggers `startdt`/`enddt` range filter |
| `startdt` / `enddt` | `2026-01-01` / `2026-12-01` | ISO dates, inclusive range on `file_date` |
| `from` | `10` | pagination offset; confirmed by testing `from=10` and seeing it echoed in `query.from` |

Response shape: `hits.hits[]._source` has `ciks`, `display_names` (`"MICROSOFT CORP  (MSFT)  (CIK ...)"`),
`form`, `root_forms`, `adsh` (accession, dashed), `file_date`, `period_ending`, `items` (8-K item
numbers, e.g. `"2.02"`). Default page size is 100 (`size:100` in the echoed query), no `size` param
was needed to get that — worth confirming a `size` override is actually honored before relying on it
in Phase 1. Full text search's own historical coverage starts in 2001; nothing before that will match.
`https://www.sec.gov/search-filings/edgar-full-text-search` (the human-facing docs page) 404'd when
fetched directly — likely a client-rendered route — so params above are grounded in the live API
responses, not that page.

CIK↔ticker mapping: reuse `edgar.py`'s `_tickers()` (backed by `company_tickers.json`, already
cached via `lru_cache`) — no new mapping needed for Phase 1.

## 3. FMP transcript endpoints — confirmed via live docs pages (no API key needed to read docs)

All under `https://financialmodelingprep.com/stable/`:

| endpoint | params | purpose |
|---|---|---|
| `earning-call-transcript-dates` | `symbol*` | which (year, quarter) transcripts exist for a ticker |
| `earning-call-transcript` | `symbol*`, `year*`, `quarter*`, `limit` | fetch one transcript's full text |
| `earning-call-transcript-latest` | `limit` (max 100), `page` | newest transcripts across all symbols |

All three gave `{"Error Message":"Invalid API KEY..."}` when hit with no key — confirms the routes
exist and are live; actual field names in a successful response (and whether "student plan" grants
access to all three, since none of these doc pages list a plan-restriction table the way some other
FMP endpoints do) can't be confirmed until `FMP_API_KEY` is set as a repo secret. Phase 2 needs to
handle a 402/403 "upgrade required" response explicitly with a clear error, not a silent failure, in
case transcript content specifically is gated above the student tier even though the routes are open.

Rate limits (per FMP's current pricing page, not plan-specific to "student"): Starter 300 req/min,
Premium 750 req/min, Basic/free 250 calls/day. `transcripts_fmp.py` in Phase 2 should default to a
conservative rate (comparable to `edgar.py`'s "stay under 10 req/s" pattern) with backoff on 429,
rather than assuming the higher tiers.

## 4. SQLite FTS5 for the transcript index: committed under `docs/data/`

`docs/data/` is already tracked in this repo (`docs/data/calls/*.json`, `docs/data/index.json`) and
is *not* matched by the `.gitignore` rule `/data/` (that pattern is anchored at repo root and only
ignores a top-level `data/` directory — `docs/data/` is a different path and stays tracked). Decision:
put the FTS5 database at `docs/data/transcripts.db`, committed like the rest of `docs/data/`.

Size/limits to watch, since ingestion is on-demand-and-permanent (every ticker ever searched stays
indexed forever):
- A typical earnings-call transcript is roughly 15,000–30,000 words of plain text (~100–200 KB).
  FTS5's own index typically adds something in the same order of magnitude as the source text, so a
  reasonable estimate is **~0.3–0.6 MB per transcript** once indexed, before compression.
- GitHub warns at 50 MB per file and hard-blocks commits over 100 MB (without Git LFS). At the
  initial scope (COST, BE, GOOGL — a handful of tickers, a few quarters each) this is nowhere close.
  If usage grows to hundreds of tickers over years, the single-file db could approach the 50 MB
  warning threshold — not a Phase 2 blocker, but worth a periodic-size check or a future split/LFS
  plan rather than discovering it as a failed push later.
- Per the copyright rule, only `search_transcripts()` snippets (≤25 words) and `source_url` ever
  leave the database; the full indexed text in `transcripts.db` is for search only and is never
  served verbatim through the CLI, the site, or any other committed JSON.

## How to verify this phase

No code changes. `pytest -q` still passes (unchanged — see the existing `tests/`). The curl probes
above are reproducible directly:
```
curl -s -D - -o /dev/null -H "Origin: https://sislamova2223-sketch.github.io" \
  "https://efts.sec.gov/LATEST/search-index?q=test"   # no Access-Control-Allow-Origin header
curl -s "https://financialmodelingprep.com/stable/earning-call-transcript-dates?symbol=AAPL"  # Invalid API KEY, confirms route
```

## Next: Phase 1

`guidance_tracker/search.py` with `search_filings(query, forms=None, since=None, until=None, ciks=None, page)`
built on `edgar.py`, a `search` CLI subcommand, and — given the CORS finding above — a site-side
search box wired through the existing owner-token Action-dispatch flow rather than a direct browser
call to EDGAR.
