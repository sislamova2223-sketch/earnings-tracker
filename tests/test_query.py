from guidance_tracker import query

KNOWN_TICKERS = {"COST", "BE", "GOOGL", "MSFT", "NVDA"}


# ---------- the three required acceptance parses ----------
def test_parse_most_recent_earnings_calls_for_three_tickers():
    p = query.parse("most recent earnings calls for COST, BE, and GOOGL", KNOWN_TICKERS)
    assert p["tickers"] == ["COST", "BE", "GOOGL"]
    assert p["intent"] == query.INTENT_LATEST_CALL


def test_parse_ticker_and_form():
    p = query.parse("MSFT 10-K", KNOWN_TICKERS)
    assert p["tickers"] == ["MSFT"]
    assert p["forms"] == ["10-K"]
    assert p["intent"] == query.INTENT_FILING


def test_parse_multi_ticker_and_date_case():
    p = query.parse("8-K filings since 2026-01-01 for NVDA and MSFT", KNOWN_TICKERS)
    assert set(p["tickers"]) == {"NVDA", "MSFT"}
    assert p["forms"] == ["8-K"]
    assert p["since"] == "2026-01-01"
    assert p["intent"] == query.INTENT_FILING


# ---------- additional parse coverage ----------
def test_parse_free_text_transcript_intent():
    p = query.parse("what did NVDA say about capex on the call", KNOWN_TICKERS)
    assert p["tickers"] == ["NVDA"]
    assert p["intent"] == query.INTENT_TRANSCRIPT


def test_parse_no_signal_is_unified():
    p = query.parse("capital expenditures", KNOWN_TICKERS)
    assert p["tickers"] == [] and p["forms"] == []
    assert p["intent"] == query.INTENT_UNIFIED


def test_parse_without_known_tickers_uses_allcaps_heuristic():
    p = query.parse("MSFT 10-K")  # no known_tickers -> offline heuristic
    assert p["tickers"] == ["MSFT"]


def test_parse_rejects_lowercase_or_unknown_as_ticker():
    p = query.parse("most recent earnings call for apple", KNOWN_TICKERS)
    assert p["tickers"] == []


def test_parse_strips_connective_filler_from_remaining_text():
    # Caught live: "most recent earnings calls for COST, BE, and GOOGL" left "for and" in
    # parsed["text"] -- harmless for latest_call (text is unused there) but would leak into
    # the free-text query for filing/transcript/unified intents.
    p = query.parse("most recent earnings calls for COST, BE, and GOOGL", KNOWN_TICKERS)
    assert p["text"] == ""


# ---------- run_query orchestration, fully injected (no network, no keys) ----------
def test_run_query_latest_call_composes_filing_and_transcript():
    def latest_8k_fn(cik):
        return {"accession": "0001", "filing_date": "2026-10-28"}

    def ticker_lookup_fn(ticker):
        return {"cik": 1234}

    def latest_transcript_fn(ticker):
        return {"ticker": ticker, "quarter": "Q3 2026", "source_url": "https://x"}

    result = query.run_query(
        "most recent earnings calls for COST, BE, and GOOGL", known_tickers=KNOWN_TICKERS,
        llm_fallback=False, latest_8k_fn=latest_8k_fn, ticker_lookup_fn=ticker_lookup_fn,
        latest_transcript_fn=latest_transcript_fn, is_ingested_fn=lambda t: True)
    assert len(result["latest_calls"]) == 3
    assert result["latest_calls"][0]["ticker"] == "COST"
    assert result["latest_calls"][0]["filing"]["filing_date"] == "2026-10-28"
    assert result["latest_calls"][0]["transcript"]["quarter"] == "Q3 2026"


def test_run_query_filing_intent_routes_to_search_filings():
    calls = {}

    def search_filings_fn(text, forms=None, since=None, until=None, ciks=None):
        calls["args"] = (text, forms, since, until, ciks)
        return [{"ticker": "MSFT", "form": "10-K", "filed": "2026-07-29", "company": "MICROSOFT"}]

    def ticker_lookup_fn(ticker):
        return {"cik": 789019}

    result = query.run_query("MSFT 10-K", known_tickers=KNOWN_TICKERS, llm_fallback=False,
                              search_filings_fn=search_filings_fn, ticker_lookup_fn=ticker_lookup_fn)
    assert result["filings"][0]["form"] == "10-K"
    assert calls["args"][1] == ["10-K"]
    assert calls["args"][4] == ["789019"]


def test_run_query_transcript_intent_ingests_then_searches():
    ingested = {"n": 0}

    def is_ingested_fn(ticker):
        return False

    def ingest_fn(ticker):
        ingested["n"] += 1

    def search_transcripts_fn(q, tickers=None):
        return [{"ticker": "NVDA", "quarter": "Q3 2026", "snippet": "capex is elevated"}]

    result = query.run_query("what did NVDA say about capex on the call", known_tickers=KNOWN_TICKERS,
                              llm_fallback=False, is_ingested_fn=is_ingested_fn, ingest_fn=ingest_fn,
                              search_transcripts_fn=search_transcripts_fn)
    assert ingested["n"] == 1
    assert result["transcripts"][0]["snippet"] == "capex is elevated"


def test_run_query_unified_intent_returns_both():
    def search_filings_fn(text, forms=None, since=None, until=None, ciks=None):
        return [{"ticker": None, "form": "8-K", "filed": "2026-01-01", "company": "X"}]

    def search_transcripts_fn(q, tickers=None):
        return [{"ticker": "X", "quarter": "Q1 2026", "snippet": "..."}]

    result = query.run_query("capital expenditures", known_tickers=KNOWN_TICKERS, llm_fallback=False,
                              search_filings_fn=search_filings_fn, search_transcripts_fn=search_transcripts_fn,
                              is_ingested_fn=lambda t: True)
    assert len(result["filings"]) == 1
    assert len(result["transcripts"]) == 1


# ---------- LLM fallback cost cap ----------
def test_llm_fallback_skipped_when_estimated_cost_exceeds_cap(monkeypatch, capsys):
    monkeypatch.setenv("LLM_RUN_CAP_USD", "0.0000001")  # any real call blows this cap
    result = query._llm_fallback_parse("some ambiguous query")
    assert result is None
    assert "exceed" in capsys.readouterr().out


def test_llm_fallback_never_called_when_deterministic_parse_found_something():
    def search_filings_fn(text, forms=None, since=None, until=None, ciks=None):
        return []

    called = {"n": 0}

    def fake_llm_fallback(*a, **kw):
        called["n"] += 1
        return None

    import guidance_tracker.query as qmod
    orig = qmod._llm_fallback_parse
    qmod._llm_fallback_parse = fake_llm_fallback
    try:
        qmod.run_query("MSFT 10-K", known_tickers=KNOWN_TICKERS,
                       search_filings_fn=search_filings_fn, ticker_lookup_fn=lambda t: {"cik": 1})
    finally:
        qmod._llm_fallback_parse = orig
    assert called["n"] == 0
