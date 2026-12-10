# Status — Phase 2: FMP transcript index

## What shipped

- **`guidance_tracker/transcripts_fmp.py`** — a thin client for FMP's three transcript endpoints
  (`earning-call-transcript-dates`, `earning-call-transcript`, `earning-call-transcript-latest`),
  confirmed live against FMP's own docs in Phase 0. `FMP_API_KEY` is read from the environment and
  the client fails loudly (`FMPError`) if it's missing, rather than silently skipping transcripts.
  Requests are paced conservatively (0.25s between calls — well under FMP's lowest paid-tier limit
  of 300 req/min) with retry/backoff on `429`, the same shape as `edgar.py`'s SEC client, and a
  clear error on `401`/`402`/`403` in case transcript data specifically is gated above whatever plan
  is in use.
- **`guidance_tracker/index.py`** — a SQLite FTS5 index at `docs/data/transcripts.db` with columns
  `(ticker, company, cik, quarter, call_date, speaker, body, source_url)`. `ingest(ticker)` pulls
  every available transcript for a ticker via FMP and stores the full text *locally, for search
  only*. On-demand and permanent: a ticker that's already been ingested (even if FMP had nothing to
  index) is skipped on later calls unless `force=True`, so nothing re-hits FMP on every search.
  `search_transcripts(query, tickers=None, limit=20)` is the only way out of this database, and it
  is built so the full `body` column can **never** leave it: the query only ever selects a snippet
  from SQLite FTS5's own `snippet()` function, hard-capped at `SNIPPET_WORDS=25` tokens, plus
  `source_url` — no caller, CLI output, or committed JSON can leak full transcript text, because
  nothing in this module ever selects `body` for output.
- **`source_url`**: FMP's transcript response has no canonical external URL for a given call (it's
  `{symbol, quarter, year, date, content}`, confirmed via FMP's own docs), so `source_url` points to
  the exact FMP `stable/earning-call-transcript?symbol=...&year=...&quarter=...` endpoint the text
  came from — a real, correct, dereferenceable source, rather than a guessed third-party publisher
  URL that might not exist for an arbitrary ticker.
- **CLI**: `python -m guidance_tracker transcripts COST BE GOOGL [--force]` ingests each ticker and
  reports rows indexed / already-indexed / none-found. Transcript *search* isn't wired into the CLI
  yet — per the assignment, that's explicitly Phase 3's job (`query.py` routing to
  `search_transcripts`), so it isn't duplicated here.
- **Tests** (`tests/test_transcripts_fmp.py` + `tests/test_index.py`, 18 new tests, all offline):
  FMP client response parsing from fixtures, the missing-key failure, retry-then-succeed and
  give-up-after-retries on `429`, ingest adding rows and becoming permanent, idempotency (a second
  `ingest()` call never touches the fake FMP client again), ticker filtering, and — the specific
  copyright-boundary tests the assignment calls for — `"body" not in hit` on every search result,
  and the snippet word count never exceeding `SNIPPET_WORDS`.

## A scope note: no site change in this phase

The assignment lists "Site: transcript hits show snippet + link out only" under Phase 2, but also
says transcript search itself "integrates in Phase 3." Read together, that line is the *constraint*
on how a transcript hit must ever be rendered (snippet + link, never full text) — which is enforced
here at the data layer (`search_transcripts` never returns `body`) — not a mandate to add site UI
for a feature the CLI doesn't expose yet. There's nothing for the site to call: `query.py` (Phase 3)
is what will route a query to `search_transcripts` and render its hits. Building a transcript-search
UI now, with no way to reach it, would be scope creep ahead of the phase that owns it. Flagging this
interpretation explicitly in case it's not what was intended.

## How to verify

```
pip install -r requirements.txt
python -m pytest -q   # 51 passed (33 from Phases 0-1 + 18 new), no network, no keys
```

The missing-key path is real, not just mocked:
```
python -m guidance_tracker transcripts AAPL
# FMP_API_KEY is not set. Add it as a GitHub repository secret (or export it locally) -- see README.
```

**Not yet verified live** — this needs a real `FMP_API_KEY`, which only the account owner can
create (the assignment calls for a student-plan key as a new GitHub secret). Once it's set:
```
export FMP_API_KEY="..."
python -m guidance_tracker transcripts COST BE GOOGL
python -c "from guidance_tracker.index import search_transcripts; import json; print(json.dumps(search_transcripts('guidance'), indent=2))"
ls -la docs/data/transcripts.db   # confirm it's a reasonable size, not full of raw transcript text leaking elsewhere
git status                       # only transcripts.db changes -- no other file should ever contain full transcript text
```
That covers the full Phase 2 acceptance criterion (ingest the three tickers, search a phrase, get
snippets with working source links, confirm nothing else got full text committed). Saying this
plainly rather than claiming it's done: the offline test suite exercises the same code paths with
realistic fixtures, but hasn't touched FMP's real API or real transcript text.

## Next: Phase 3

`guidance_tracker/query.py` — deterministic NL parsing (tickers, form types, intent words, date
ranges) routing to `search_filings` (Phase 1) and `search_transcripts` (this phase), plus the
unified search box on the site that was deferred from Phase 2 above.
