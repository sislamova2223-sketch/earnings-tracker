from guidance_tracker import index

DATES = [{"quarter": 3, "fiscalYear": 2026, "date": "2026-10-28"}]
LONG_BODY = ("Good morning everyone and thank you for joining us today. " * 20 +
             "Azure capex guidance for next year remains elevated as we scale AI capacity. " +
             "Thank you and we will now take questions from analysts on the line. " * 20)


def _fake_dates_get(rows=DATES):
    return lambda ticker, get=None: rows


def _fake_transcript_get(body=LONG_BODY):
    return lambda ticker, year, quarter, get=None: {
        "symbol": ticker, "quarter": quarter, "year": year, "date": "2026-10-28", "content": body,
    }


def _ingest(tmp_path, ticker="GOOGL", **kw):
    db_path = tmp_path / "transcripts.db"
    added = index.ingest(ticker, company="Alphabet", cik=1652044, db_path=db_path,
                          dates_get=_fake_dates_get(), transcript_get=_fake_transcript_get(), **kw)
    return db_path, added


def test_ingest_adds_rows_and_marks_permanent(tmp_path):
    db_path, added = _ingest(tmp_path)
    assert added == 1
    assert index.is_ingested("GOOGL", db_path) is True


def test_ingest_is_idempotent_without_force(tmp_path):
    db_path, _ = _ingest(tmp_path)
    calls = {"n": 0}

    def dates_get(ticker, get=None):
        calls["n"] += 1
        return DATES

    added = index.ingest("GOOGL", db_path=db_path, dates_get=dates_get, transcript_get=_fake_transcript_get())
    assert added == 0
    assert calls["n"] == 0  # already ingested -- never even called FMP again


def test_ingest_force_reingests(tmp_path):
    db_path, _ = _ingest(tmp_path)
    added = index.ingest("GOOGL", db_path=db_path, force=True, dates_get=_fake_dates_get(),
                          transcript_get=_fake_transcript_get())
    assert added == 1


def test_ingest_skips_rows_with_no_content(tmp_path):
    db_path = tmp_path / "transcripts.db"
    added = index.ingest("GOOGL", db_path=db_path, dates_get=_fake_dates_get(),
                          transcript_get=lambda ticker, year, quarter, get=None: None)
    assert added == 0
    assert index.is_ingested("GOOGL", db_path) is True  # still marked -- avoids retrying every search


# ---------- search_transcripts: snippet only, never the full body ----------
def test_search_returns_snippet_not_full_body(tmp_path):
    db_path, _ = _ingest(tmp_path)
    hits = index.search_transcripts("azure capex", db_path=db_path)
    assert len(hits) == 1
    hit = hits[0]
    assert "body" not in hit
    assert hit["ticker"] == "GOOGL"
    assert hit["source_url"].startswith("https://financialmodelingprep.com/")
    assert "azure capex" in hit["snippet"].lower()
    assert len(LONG_BODY) > len(hit["snippet"]) * 3  # snippet is far shorter than the full transcript


def test_search_snippet_length_cap_enforced(tmp_path):
    db_path, _ = _ingest(tmp_path)
    hits = index.search_transcripts("azure capex", db_path=db_path)
    words = [w for w in hits[0]["snippet"].replace("...", " ").split() if w]
    assert len(words) <= index.SNIPPET_WORDS


def test_search_filters_by_ticker(tmp_path):
    db_path = tmp_path / "transcripts.db"
    index.ingest("GOOGL", db_path=db_path, dates_get=_fake_dates_get(), transcript_get=_fake_transcript_get())
    index.ingest("MSFT", db_path=db_path, dates_get=_fake_dates_get(), transcript_get=_fake_transcript_get())
    assert len(index.search_transcripts("azure capex", db_path=db_path)) == 2
    only_msft = index.search_transcripts("azure capex", tickers=["MSFT"], db_path=db_path)
    assert len(only_msft) == 1 and only_msft[0]["ticker"] == "MSFT"


def test_search_no_match_returns_empty(tmp_path):
    db_path, _ = _ingest(tmp_path)
    assert index.search_transcripts("something not in the transcript at all", db_path=db_path) == []


def test_search_on_nonexistent_db_returns_empty(tmp_path):
    assert index.search_transcripts("azure", db_path=tmp_path / "does_not_exist.db") == []


def test_search_empty_query_returns_empty(tmp_path):
    db_path, _ = _ingest(tmp_path)
    assert index.search_transcripts("   ", db_path=db_path) == []
