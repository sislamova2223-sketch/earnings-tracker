from guidance_tracker.search import (build_query_params, cik_ticker_map, is_earnings_release,
                                      parse_hit, parse_query, search_filings, snippet_from_text)

TICKER_ROWS = {
    "0": {"cik_str": 789019, "ticker": "MSFT", "title": "MICROSOFT CORP"},
    "1": {"cik_str": 1045810, "ticker": "NVDA", "title": "NVIDIA CORP"},
}

HIT_FIXTURE = {
    "_index": "edgar_file",
    "_id": "0001193125-26-323660:msft-20260630.htm",
    "_score": 3.08,
    "_source": {
        "ciks": ["0000789019"],
        "period_ending": "2026-06-30",
        "display_names": ["MICROSOFT CORP  (MSFT)  (CIK 0000789019)"],
        "root_forms": ["10-K"],
        "file_date": "2026-07-29",
        "form": "10-K",
        "adsh": "0001193125-26-323660",
        "items": [],
    },
}


# ---------- query-building ----------
def test_build_query_params_minimal():
    assert build_query_params("capex") == {"q": "capex"}


def test_build_query_params_forms_and_ciks():
    p = build_query_params("capex", forms=["8-K", "10-K"], ciks=["789019"])
    assert p["forms"] == "8-K,10-K"
    # efts.sec.gov returns 0 hits for an unpadded CIK -- it must be zero-padded to 10 digits
    assert p["ciks"] == "0000789019"


def test_build_query_params_pads_multiple_ciks():
    assert build_query_params("capex", ciks=["789019", 1045810])["ciks"] == "0000789019,0001045810"


def test_build_query_params_date_range():
    p = build_query_params("capex", since="2026-01-01", until="2026-06-01")
    assert p["dateRange"] == "custom"
    assert p["startdt"] == "2026-01-01"
    assert p["enddt"] == "2026-06-01"


def test_build_query_params_only_since_still_sets_date_range():
    p = build_query_params("capex", since="2026-01-01")
    assert p["dateRange"] == "custom" and p["startdt"] == "2026-01-01" and "enddt" not in p


def test_build_query_params_pagination():
    assert build_query_params("capex", page=2)["from"] == 200
    assert "from" not in build_query_params("capex", page=0)


# ---------- response-parsing from a fixture ----------
def test_parse_hit_fields():
    tickers = cik_ticker_map(TICKER_ROWS)
    r = parse_hit(HIT_FIXTURE, tickers)
    assert r["company"] == "MICROSOFT CORP"
    assert r["cik"] == 789019
    assert r["ticker"] == "MSFT"
    assert r["form"] == "10-K"
    assert r["filed"] == "2026-07-29"
    assert r["accession"] == "0001193125-26-323660"
    assert r["doc_url"] == ("https://www.sec.gov/Archives/edgar/data/789019/"
                             "000119312526323660/msft-20260630.htm")
    assert r["filing_index_url"] == ("https://www.sec.gov/Archives/edgar/data/789019/"
                                      "000119312526323660/0001193125-26-323660-index.htm")


def test_parse_hit_unknown_ticker_is_none():
    r = parse_hit(HIT_FIXTURE, cik_ticker_map({}))
    assert r["ticker"] is None and r["cik"] == 789019


# ---------- "Analyze this call" routing (Phase 4): is this filing an earnings release? ----------
def test_is_earnings_release_true_for_8k_with_item_202():
    assert is_earnings_release({"form": "8-K", "items": ["2.02", "9.01"]}) is True


def test_is_earnings_release_false_for_8k_without_item_202():
    assert is_earnings_release({"form": "8-K", "items": ["8.01", "9.01"]}) is False


def test_is_earnings_release_false_for_non_8k_form():
    assert is_earnings_release({"form": "10-K", "items": ["2.02"]}) is False


def test_is_earnings_release_false_when_items_missing():
    assert is_earnings_release({"form": "8-K"}) is False


def test_parse_hit_exposes_8k_items_for_analyze_routing():
    hit = dict(HIT_FIXTURE)
    hit["_source"] = {**HIT_FIXTURE["_source"], "form": "8-K", "items": ["2.02", "9.01"]}
    r = parse_hit(hit, cik_ticker_map(TICKER_ROWS))
    assert is_earnings_release(r) is True


# ---------- CIK<->ticker mapping ----------
def test_cik_ticker_map():
    m = cik_ticker_map(TICKER_ROWS)
    assert m[789019]["ticker"] == "MSFT"
    assert m[1045810]["ticker"] == "NVDA"


# ---------- snippet extraction (pure, no network) ----------
def test_snippet_from_text_finds_match_with_context():
    text = "word " * 40 + "azure capex guidance was raised this quarter" + " word" * 40
    s = snippet_from_text(text, "azure capex guidance", words=3)
    assert "azure capex guidance" in s
    assert len(s.split()) <= 3 + 3 + 3 + 2


def test_snippet_from_text_no_match_is_empty():
    assert snippet_from_text("nothing relevant here", "azure capex") == ""


# ---------- CLI-level shorthand query parsing ----------
def test_parse_query_ticker_and_form():
    p = parse_query("MSFT 10-K")
    assert p == {"ticker": "MSFT", "forms": ["10-K"], "since": None, "until": None, "text": ""}


def test_parse_query_ticker_form_and_since():
    p = parse_query("NVDA 8-K since 2026-01-01")
    assert p["ticker"] == "NVDA"
    assert p["forms"] == ["8-K"]
    assert p["since"] == "2026-01-01"
    assert p["text"] == ""


def test_parse_query_form_without_dash():
    assert parse_query("MSFT 10K")["forms"] == ["10-K"]


def test_parse_query_free_text_only():
    p = parse_query("capital expenditures")
    assert p["ticker"] is None and p["forms"] == [] and p["text"] == "capital expenditures"


# ---------- search_filings orchestration, fully injected (no network, no keys) ----------
class _FakeResponse:
    def __init__(self, data):
        self._data = data

    def json(self):
        return self._data


def test_search_filings_builds_results_from_injected_fetchers():
    calls = {"efts": [], "doc": []}

    def efts_get(url):
        calls["efts"].append(url)
        return _FakeResponse({"hits": {"hits": [HIT_FIXTURE]}})

    def doc_get(url):
        calls["doc"].append(url)

        class R:
            text = "<p>Azure capex guidance was raised this quarter.</p>"
        return R()

    results = search_filings("azure capex", ciks=["789019"], efts_get=efts_get, doc_get=doc_get,
                              tickers=cik_ticker_map(TICKER_ROWS))
    assert len(results) == 1
    assert results[0]["ticker"] == "MSFT"
    assert "azure capex" in results[0]["snippet"].lower()
    assert len(calls["efts"]) == 1 and len(calls["doc"]) == 1
    assert "ciks=0000789019" in calls["efts"][0]


def test_search_filings_skips_snippets_when_disabled():
    def efts_get(url):
        return _FakeResponse({"hits": {"hits": [HIT_FIXTURE]}})

    def doc_get(url):
        raise AssertionError("should not fetch a document when fetch_snippets=False")

    results = search_filings("azure capex", efts_get=efts_get, doc_get=doc_get,
                              fetch_snippets=False, tickers=cik_ticker_map(TICKER_ROWS))
    assert results[0]["snippet"] == ""


def test_search_filings_snippet_fetch_failure_does_not_break_result():
    def efts_get(url):
        return _FakeResponse({"hits": {"hits": [HIT_FIXTURE]}})

    def doc_get(url):
        raise RuntimeError("network down")

    results = search_filings("azure capex", efts_get=efts_get, doc_get=doc_get,
                              tickers=cik_ticker_map(TICKER_ROWS))
    assert results[0]["snippet"] == "" and results[0]["doc_url"]
