import pytest

from guidance_tracker import transcripts_fmp as fmp


@pytest.fixture(autouse=True)
def fmp_key(monkeypatch):
    monkeypatch.setenv("FMP_API_KEY", "test-key-not-real")  # offline test, never a real credential
    monkeypatch.setattr(fmp.time, "sleep", lambda s: None)  # skip real retry/backoff delays


class _Resp:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text

    def json(self):
        return self._payload

    def raise_for_status(self):
        pass


def test_missing_api_key_raises(monkeypatch):
    monkeypatch.delenv("FMP_API_KEY", raising=False)
    with pytest.raises(fmp.FMPError, match="FMP_API_KEY"):
        fmp.transcript_dates("AAPL", get=lambda *a, **k: _Resp(payload=[]))


def test_transcript_dates_parses_fixture():
    rows = [{"quarter": 3, "fiscalYear": 2026, "date": "2026-10-28"}]
    got = fmp.transcript_dates("AAPL", get=lambda *a, **k: _Resp(payload=rows))
    assert got == rows


def test_transcript_returns_first_row():
    row = {"symbol": "AAPL", "quarter": 3, "year": 2026, "date": "2026-10-28", "content": "Operator: ..."}
    got = fmp.transcript("AAPL", 2026, 3, get=lambda *a, **k: _Resp(payload=[row]))
    assert got == row


def test_transcript_returns_none_when_empty():
    assert fmp.transcript("AAPL", 2026, 3, get=lambda *a, **k: _Resp(payload=[])) is None


def test_latest_transcripts_parses_list():
    rows = [{"symbol": "AAPL"}, {"symbol": "MSFT"}]
    got = fmp.latest_transcripts(limit=2, get=lambda *a, **k: _Resp(payload=rows))
    assert got == rows


def test_invalid_key_response_raises():
    def get(*a, **k):
        return _Resp(status_code=401, text='{"Error Message":"Invalid API KEY"}')
    with pytest.raises(fmp.FMPError, match="401"):
        fmp.transcript_dates("AAPL", get=get)


def test_rate_limit_retries_then_succeeds():
    calls = {"n": 0}

    def get(*a, **k):
        calls["n"] += 1
        if calls["n"] < 2:
            return _Resp(status_code=429, text="rate limited")
        return _Resp(payload=[{"symbol": "AAPL"}])

    got = fmp.latest_transcripts(get=get)
    assert got == [{"symbol": "AAPL"}]
    assert calls["n"] == 2


def test_rate_limit_gives_up_after_retries():
    with pytest.raises(fmp.FMPError, match="rate-limit"):
        fmp.latest_transcripts(get=lambda *a, **k: _Resp(status_code=429, text="rate limited"))
