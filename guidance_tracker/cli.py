"""Command line.

  python -m guidance_tracker update            # every company in coverage.json
  python -m guidance_tracker update MSFT BE    # just these
  python -m guidance_tracker add NVDA          # add to coverage and analyze its latest call
  python -m guidance_tracker search "MSFT 10-K"               # search all SEC filings
  python -m guidance_tracker search "capex" --forms 8-K --since 2026-01-01
  python -m guidance_tracker transcripts COST BE GOOGL        # index earnings-call transcripts (needs FMP_API_KEY)
  python -m guidance_tracker run ...           # one-off run on local files (see README)
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .extract import DEFAULT_MODEL


def cmd_update(a):
    from .update import add_company, load_coverage, update_company
    wanted = {t.upper().strip(",") for t in a.tickers if t.strip(",")}
    for t in sorted(wanted - {c["ticker"] for c in load_coverage()}):
        print(f"{t}: not covered yet, adding it")
        add_company(t)  # tickers searched on the site are added automatically
    cov = load_coverage()
    targets = [c for c in cov if not wanted or c["ticker"] in wanted]
    from .edgar import SECThrottled
    failures = 0
    for c in targets:
        try:
            print(update_company(c, force=a.force, model=a.model))
        except SECThrottled as e:  # not our bug; the next scheduled run gets a fresh runner IP
            print(f"{c['ticker']}: SKIPPED - {e}")
        except Exception as e:  # keep going so one bad company doesn't block the rest
            failures += 1
            print(f"{c['ticker']}: FAILED - {e}")
    if failures == len(targets) and targets:
        sys.exit(1)


def cmd_add(a):
    from .update import add_company, update_company
    for t in a.tickers:
        entry = add_company(t)
        print(f"{entry['ticker']}: in coverage as {entry['company']}")
        print(update_company(entry, force=a.force, model=a.model))


def cmd_search(a):
    from . import edgar
    from .search import parse_query, search_filings
    parsed = parse_query(a.query)
    ticker = parsed["ticker"]
    forms = [f.strip().upper() for f in a.forms.split(",")] if a.forms else (parsed["forms"] or None)
    ciks = [c.strip() for c in a.ciks.split(",")] if a.ciks else None
    if ticker and not ciks:
        try:
            ciks = [str(edgar.lookup(ticker)["cik"])]
        except ValueError as e:
            sys.exit(str(e))
    results = search_filings(parsed["text"], forms=forms, since=a.since or parsed["since"],
                              until=a.until or parsed["until"], ciks=ciks, page=a.page,
                              fetch_snippets=not a.no_snippets)
    if a.out:
        Path(a.out).write_text(json.dumps({
            "query": a.query, "forms": forms, "since": a.since or parsed["since"],
            "until": a.until or parsed["until"], "ciks": ciks, "page": a.page, "results": results,
        }, indent=2) + "\n")
        print(f"{len(results)} results -> {a.out}")
        return
    if not results:
        print("No filings matched.")
        return
    print(f"{'TICKER':7} {'FORM':8} {'FILED':10} COMPANY")
    for r in results:
        print(f"{r['ticker'] or '':7} {r['form'] or '':8} {r['filed'] or '':10} {r['company']}")
        if r["snippet"]:
            print(f"    …{r['snippet']}…")
        print(f"    {r['doc_url']}")


def cmd_transcripts(a):
    from . import index
    for ticker in a.tickers:
        ticker = ticker.upper()
        was_ingested = index.is_ingested(ticker)
        added = index.ingest(ticker, force=a.force)
        if added:
            print(f"{ticker}: indexed {added} transcript(s)")
        elif was_ingested and not a.force:
            print(f"{ticker}: already indexed (use --force to re-ingest)")
        else:
            print(f"{ticker}: no transcripts found on FMP")


def cmd_ask(a):
    from . import edgar
    from .query import run_query
    known_tickers = {row["ticker"].upper() for row in edgar._tickers().values()}
    result = run_query(a.query, known_tickers=known_tickers, llm_fallback=not a.no_llm_fallback)
    if a.out:
        Path(a.out).write_text(json.dumps(result, indent=2, default=str) + "\n")
        print(f"query -> {a.out}")
        return
    parsed = result["parsed"]
    print(f"intent={parsed['intent']} tickers={parsed['tickers']} forms={parsed['forms']}")
    for c in result["latest_calls"]:
        filing = c.get("filing")
        print(f"{c['ticker']}: 8-K {filing['filing_date'] if filing else '(none)'}"
              f" {('error: ' + c['filing_error']) if c.get('filing_error') else ''}")
        t = c.get("transcript")
        print(f"    transcript: {t['quarter'] + ' ' + (t['source_url'] or '') if t else 'not indexed'}")
    for r in result["filings"]:
        print(f"[filing] {r['ticker'] or ''} {r['form']} {r['filed']} {r['company']}")
    for h in result["transcripts"]:
        print(f"[call]   {h['ticker']} {h['quarter']} …{h['snippet']}…")


def cmd_run(a):
    from .brief import render
    from .extract import extract_with_llm, load_fixture
    from .validate import validate
    sources = {}
    if a.press_release:
        sources["press_release"] = Path(a.press_release).read_text(encoding="utf-8")
    if a.transcript:
        sources["transcript"] = Path(a.transcript).read_text(encoding="utf-8")
    if not sources:
        sys.exit("Give at least one of --press-release or --transcript")
    ex = load_fixture(Path(a.extraction)) if a.extraction else \
        extract_with_llm(sources, a.company or a.ticker, a.ticker, a.quarter, a.model)
    v = validate(ex, sources, model=None if a.extraction else a.model)
    for k, p in render(v, Path(a.out)).items():
        print(f"{k:5} -> {p}")
    c = v.counts()
    print(f"{c['verified']}/{c['total']} verified, {c['rejected']} rejected")


def main(argv=None):
    p = argparse.ArgumentParser(prog="guidance_tracker")
    sub = p.add_subparsers(dest="cmd", required=True)

    u = sub.add_parser("update", help="Analyze any new earnings calls for covered companies")
    u.add_argument("tickers", nargs="*")
    u.add_argument("--force", action="store_true", help="Re-analyze even if the latest call is on the site")
    u.add_argument("--model", default=DEFAULT_MODEL)
    u.set_defaults(func=cmd_update)

    ad = sub.add_parser("add", help="Add tickers to coverage and analyze their latest call")
    ad.add_argument("tickers", nargs="+")
    ad.add_argument("--force", action="store_true")
    ad.add_argument("--model", default=DEFAULT_MODEL)
    ad.set_defaults(func=cmd_add)

    s = sub.add_parser("search", help="Search SEC filings across every US public company")
    s.add_argument("query", help='e.g. "MSFT 10-K", "NVDA 8-K since 2026-01-01", or a free-text phrase')
    s.add_argument("--forms", help="Comma-separated form types, e.g. 8-K,10-K")
    s.add_argument("--since", help="YYYY-MM-DD")
    s.add_argument("--until", help="YYYY-MM-DD")
    s.add_argument("--ciks", help="Comma-separated CIKs to restrict to")
    s.add_argument("--page", type=int, default=0)
    s.add_argument("--no-snippets", action="store_true", help="Skip fetching match snippets (faster)")
    s.add_argument("--out", help="Write JSON results to this file instead of printing a table")
    s.set_defaults(func=cmd_search)

    t = sub.add_parser("transcripts", help="Index earnings-call transcripts for search (needs FMP_API_KEY)")
    t.add_argument("tickers", nargs="+")
    t.add_argument("--force", action="store_true", help="Re-ingest even if already indexed")
    t.set_defaults(func=cmd_transcripts)

    k = sub.add_parser("ask", help="Natural-language search over filings and earnings calls")
    k.add_argument("query", help='e.g. "most recent earnings calls for COST, BE, and GOOGL"')
    k.add_argument("--no-llm-fallback", action="store_true", help="Never use the cheap-LLM fallback")
    k.add_argument("--out", help="Write JSON results to this file instead of printing")
    k.set_defaults(func=cmd_ask)

    r = sub.add_parser("run", help="One-off: analyze local files and write a one-page brief")
    r.add_argument("ticker")
    r.add_argument("--quarter", required=True)
    r.add_argument("--company")
    r.add_argument("--press-release")
    r.add_argument("--transcript")
    r.add_argument("--extraction", help="Saved extraction JSON instead of calling the LLM")
    r.add_argument("--model", default=DEFAULT_MODEL)
    r.add_argument("--out", default="briefs")
    r.set_defaults(func=cmd_run)

    a = p.parse_args(argv)
    a.func(a)


if __name__ == "__main__":
    main()
