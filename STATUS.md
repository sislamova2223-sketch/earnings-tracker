# Status — Phase 3: NL query bar unifying filings + transcripts

## What shipped

- **`guidance_tracker/query.py`** — deterministic-first NL routing:
  - `parse(text, known_tickers=None)` extracts tickers, form types, "since/after"/"until/before"
    dates, and an intent (`latest_call` / `filing` / `transcript` / `unified`), all with plain
    regex — no network. With `known_tickers` (the real SEC ticker set) it validates candidates
    properly; without it, it falls back to an ALL-CAPS heuristic for quick offline use.
  - `run_query(text, ...)` routes to `search_filings` (Phase 1) and/or `search_transcripts`
    (Phase 2). `"most recent earnings call(s) for X, Y, Z"` composes, per ticker, the latest 8-K
    Item 2.02 (reusing `edgar.latest_earnings_8k` — not duplicated) with the latest *indexed*
    transcript, triggering an on-demand `index.ingest()` first if the ticker hasn't been indexed
    yet (exactly the "on-demand + cache" behavior Phase 2 described and deferred to this phase).
  - An **optional cheap-LLM fallback** (`_llm_fallback_parse`) only runs when the deterministic
    parse found nothing at all to route on. It estimates the call's upper-bound cost from the
    configured model's published per-token price before calling, and refuses outright — logging
    why, not silently — if even that estimate would exceed `LLM_RUN_CAP_USD` (default $2.00, read
    fresh per call, not cached at import). A fallback failure (missing key, rate limit, etc.)
    never breaks the surrounding query; it's caught and logged.
  - Factored `extract_date_range()` out of Phase 1's `search.py` so both the CLI's small
    shorthand parser and this phase's fuller one share one date grammar instead of duplicating it.
- **`index.latest_transcript(ticker)`** (new) — metadata for a ticker's most recent indexed call
  (no query to snippet against, so no snippet; still never the `body` column).
- **CLI**: `python -m guidance_tracker ask "<query>"` — the three example queries from the
  assignment all route and print correctly; `--out file.json` for machine-readable output,
  `--no-llm-fallback` to force deterministic-only.
- **Site**: the Phase 1 filing-search panel became the single unified search box the assignment
  envisioned — one text input, results interleaved and labeled (`latest call` / `filing` /
  `call`), still routed through the owner-token Action-dispatch flow per the Phase 0 CORS
  finding. `search.yml` now runs `ask` instead of `search`, so one Action covers the whole
  unified query instead of needing a second workflow.
- **Tests** (`tests/test_query.py`, 15 new): the three required parse cases verbatim from the
  assignment (multi-ticker + "most recent calls", ticker+form, and a multi-ticker + date-range
  case), plus free-text/no-signal intent coverage, the offline ticker heuristic, `run_query`
  orchestration for all three intents with fully injected fakes, and the LLM-fallback cost-cap
  behavior (skipped-with-log above the cap, never invoked when the deterministic parse already
  found something).

## A real bug caught while wiring this up

`LLM_RUN_CAP_USD` was read into a module-level constant at import time — so setting the env var
in a workflow or test after the module was already imported would silently have no effect. Fixed
by reading `os.environ` fresh inside the cost-check call; caught by a test that sets the env var
via `monkeypatch` and expects the cap to apply.

## How to verify

```
pip install -r requirements.txt
python -m pytest -q   # 64 passed, no network, no keys
export SEC_USER_AGENT="Your Name you@example.com"
python -m guidance_tracker ask "most recent earnings calls for COST, BE, and GOOGL"
python -m guidance_tracker ask "MSFT 10-K"
python -m guidance_tracker ask "8-K filings since 2026-01-01 for NVDA and MSFT"
```
All three ran live against real SEC EDGAR data while building this phase (shown in the PR
description) and route and resolve correctly. The two filing-shaped queries return real filings
with working links; the "most recent calls" query correctly fetches each ticker's latest 8-K and
reports "not indexed" for the transcript half, since no `FMP_API_KEY` is configured yet (Phase 2's
same open item) — that's a real, honest result, not a stub.

Site: open `docs/index.html` — the unified panel renders for everyone; with an owner token, a
query dispatches `search.yml` (now running `ask`) and renders the labeled, interleaved results
once the run completes.

## Next: Phase 4

Wire "Analyze this call" on-click for any 8-K Item 2.02 / earnings-call result surfaced by this
unified search, reusing the existing owner-token update-pipeline trigger — no change to the daily
BE/MSFT/GOOGL Action.
