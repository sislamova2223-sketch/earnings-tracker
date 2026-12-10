# Status — Phase 4: wire analysis on-click

## What shipped

- **`search.is_earnings_release(result)`** (new, `guidance_tracker/search.py`) — the routing
  decision: true only for an 8-K filing result that includes Item 2.02 (Results of Operations).
  `parse_hit` now carries the 8-K item codes (`"items": ["2.02", "9.01"]`, straight from EDGAR's
  own response) so this can be computed without any extra request.
- **Site**: every result the unified search box (Phase 3) can produce that corresponds to an
  actual earnings call now shows an **"Analyze this call"** button:
  - a `latest_calls` entry (always — it's already a per-ticker "latest call" composite),
  - a `filings` hit only when `is_earnings_release` is true for it (an 8-K *without* Item 2.02,
    e.g. an 8-K about an executive change, correctly gets no button),
  - a `transcripts` hit (always — it's a transcript/call hit by construction).

  The button reuses the **existing** `analyzeLive(ticker)` function and the existing
  `[data-analyze]` / `wireAnalyze()` click-wiring that "Analyze any company" already uses — same
  owner-token Action-dispatch flow, same `update.yml`. Nothing new was built for the trigger
  itself; this phase is entirely about *which* search results earn that button. The daily
  BE/MSFT/GOOGL scheduled Action (`update.yml`'s cron trigger) is untouched — the same workflow
  file, unedited, still runs it.
- **Tests** (`tests/test_search.py`, 5 new): `is_earnings_release` for the four cases that matter —
  8-K with Item 2.02 (true), 8-K without it (false), a non-8-K form even if "2.02" somehow
  appears in its items (false — form must be 8-K), and an 8-K with no `items` field at all
  (false, not a crash) — plus a `parse_hit` test confirming the item codes flow through from a
  realistic EDGAR fixture.

## How I verified the site-side wiring

No Node.js is available in this environment, so I could not run a full real-browser click-through
(browser-automation skill needs `node`, which isn't installed here) — saying that plainly rather
than claiming a browser test that didn't happen. What I did verify:

- JS syntax is valid (`new Function(code)` via `osascript -l JavaScript`, the same check used in
  earlier phases).
- The two new pure functions, extracted and run directly in a JS engine: `is_earnings_release`'s
  client-side twin (`isEarningsRelease`) returns `true`/`false` on exactly the same four cases as
  the Python tests above, and `analyzeButton(ticker)` generates the correct
  `<button data-analyze="MSFT">` markup.
- The click wiring itself is not new code: `renderUnifiedResults` calls the pre-existing
  `wireAnalyze()` after inserting its rows, the same pattern `renderHome`/`renderBrief`/
  `renderReport` already use (and that already works in production for "Analyze any company" and
  the coverage cards) — reusing a working mechanism rather than writing a new one.

```
pip install -r requirements.txt
python -m pytest -q   # 69 passed, no network, no keys
```

## Acceptance

"Clicking analyze on an uncovered ticker produces a validated analysis via the existing flow" is
unchanged from before this phase — `analyzeLive()` already does exactly that (Phase 1 of the
original pipeline, well before this assignment). What's new here is that a ticker surfaced by the
*unified search box* now has a button that calls it, for the three result shapes above, gated
correctly to real earnings-call material.

## Next: docs

README update covering the new search + transcript surfaces, `FMP_API_KEY` setup, and the
scope/cost boundaries each phase upheld — the final deliverable for this assignment.
