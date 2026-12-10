# Status — Docs: search + transcripts

Final deliverable for the "search all of EDGAR + transcripts" assignment. All feature work shipped
in Phases 0–4 (merged to `main`); this phase documents it.

## What shipped

- **README** — new "Search all of EDGAR + transcripts" section: what filing search, transcript
  search, and the NL query box do, example queries (including the three the assignment named),
  and the scope/cost boundaries each phase upheld (free + universal filing search, snippet-only
  transcripts, LLM-fallback-only-as-last-resort-and-cost-capped, owner-token-gated live site
  search). "Setup" gained the `FMP_API_KEY` secret step and the `LLM_RUN_CAP_USD` variable.
  "Project layout" lists `search.py`, `transcripts_fmp.py`, `index.py`, `query.py`. "Limitations"
  gained two entries: live search is owner-gated on the site (not the CLI), and
  `docs/data/transcripts.db` grows with usage.

## How to verify

```
pip install -r requirements.txt
python -m pytest -q   # 69 passed, no network, no keys (unchanged by this docs-only phase)
```

Read `README.md`'s new section and check it against the live CLI output quoted in Phases 1–4's
STATUS.md history (preserved in each phase's merged PR description) — every example command in
the README was actually run against live SEC data while building the corresponding phase.

## Summary of all 5 phases (for the record)

| Phase | PR | What |
|---|---|---|
| 0 | #2 | Recon: EDGAR CORS blocked, efts.sec.gov params, FMP endpoints, FTS5 decision |
| 1 | #3 | `search.py` — EDGAR full-text filing search, CLI, site panel |
| 2 | #4 | `transcripts_fmp.py` + `index.py` — snippet-only transcript index |
| 3 | #5 | `query.py` — NL routing, unified search box, LLM fallback with cost cap |
| 4 | #6 | "Analyze this call" wired onto earnings-call search results |
| docs | this PR | README |

Global rules upheld throughout, verifiable in the code itself, not just by assertion:
- Every sec.gov request goes through `edgar.py`'s shared session — `search.py` imports and reuses
  `edgar._get`/`edgar._tickers`/`edgar.ARCHIVE_URL`, never a new `requests` call to sec.gov.
- No committed keys; `transcripts_fmp.py` fails loudly (`FMPError`) if `FMP_API_KEY` is unset.
- `index.search_transcripts()` never selects the `body` column — copyright boundary enforced at
  the SQL layer, not by convention; every returned snippet is bounded by `SNIPPET_WORDS=25` via
  SQLite FTS5's own `snippet()`.
- The LLM fallback in `query.py` only runs on an empty deterministic parse, estimates its own
  upper-bound cost before calling, and refuses (logging why) above `LLM_RUN_CAP_USD`.
- `pytest -q` passes with no network and no keys at every phase (69 tests now, 0 at the daily-
  pipeline baseline this assignment started from) — every new test file uses the same injected-
  fetcher/fixture style already established in `tests/test_pipeline.py` and `tests/test_validate.py`.
- The daily BE/MSFT/GOOGL `update.yml` Action was never edited across all 5 phases.
- No push to `main` outside of merging each phase's own PR; `main` was never force-pushed.
