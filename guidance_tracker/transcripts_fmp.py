"""Client for Financial Modeling Prep's earnings call transcript endpoints.

Three endpoints (confirmed live against FMP's docs/API in Phase 0 recon):
  earning-call-transcript-dates  symbol             -> which (year, quarter) calls exist
  earning-call-transcript        symbol, year, qtr   -> one transcript's full text
  earning-call-transcript-latest limit, page         -> newest transcripts across all symbols

FMP_API_KEY must be set -- this fails loudly rather than silently skipping transcripts. Requests
are paced conservatively (FMP's own lowest paid rate limit is 300 req/min; see STATUS.md) with
retry/backoff on 429, the same shape as edgar.py's SEC client.
"""
from __future__ import annotations

import os
import time

import requests

BASE_URL = "https://financialmodelingprep.com/stable"
RETRY_WAITS = (5, 15, 30)  # seconds
REQUEST_GAP = 0.25  # seconds between requests -- well under FMP's lowest paid-tier rate limit


class FMPError(RuntimeError):
    """FMP refused the request: missing/invalid key, plan doesn't include this data, or still
    rate-limited after retrying."""


def _api_key() -> str:
    key = os.environ.get("FMP_API_KEY")
    if not key:
        raise FMPError("FMP_API_KEY is not set. Add it as a GitHub repository secret "
                        "(or export it locally) -- see README.")
    return key


def _get(path: str, params: dict, get=None) -> list | dict:
    get = get or requests.get
    params = {**params, "apikey": _api_key()}
    for wait in (*RETRY_WAITS, None):
        time.sleep(REQUEST_GAP)
        r = get(f"{BASE_URL}/{path}", params=params, timeout=30)
        if r.status_code == 429:
            if wait is None:
                raise FMPError(f"FMP is still rate-limiting this client after retrying ({path})")
            time.sleep(wait)
            continue
        if r.status_code in (401, 402, 403):
            raise FMPError(f"FMP refused {path} ({r.status_code}): {r.text[:200]}")
        r.raise_for_status()
        return r.json()


def transcript_dates(symbol: str, get=None) -> list[dict]:
    """[{"quarter": 3, "fiscalYear": 2026, "date": "..."}], newest first -- which calls exist."""
    data = _get("earning-call-transcript-dates", {"symbol": symbol.upper()}, get=get)
    return data if isinstance(data, list) else []


def transcript(symbol: str, year: int, quarter: int, get=None) -> dict | None:
    """One transcript: {"symbol", "quarter", "year", "date", "content"} (content is the full text)."""
    data = _get("earning-call-transcript", {"symbol": symbol.upper(), "year": year, "quarter": quarter}, get=get)
    rows = data if isinstance(data, list) else []
    return rows[0] if rows else None


def latest_transcripts(limit: int = 100, page: int = 0, get=None) -> list[dict]:
    """Newest transcripts across every symbol FMP has, not limited to any ticker."""
    data = _get("earning-call-transcript-latest", {"limit": limit, "page": page}, get=get)
    return data if isinstance(data, list) else []
