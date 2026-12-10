"""Full-text search across every US public company's SEC filings (10-K, 8-K, 10-Q, ...).

efts.sec.gov (EDGAR full-text search) has no CORS headers, so a browser can't call it directly
(confirmed in STATUS.md, Phase 0) -- this always runs server-side, through edgar.py's shared
session (SEC_USER_AGENT, rate limiting, backoff). No new raw HTTP to sec.gov.

efts.sec.gov never returns a text snippet (it explicitly excludes doc_text from the response), so
a short snippet is built here by fetching the matched filing document and locating the query text
in it -- this costs one extra sec.gov request per snippet, bounded by MAX_SNIPPET_FETCHES.
"""
from __future__ import annotations

import re
from urllib.parse import urlencode

from . import edgar

EFTS_URL = "https://efts.sec.gov/LATEST/search-index"
SNIPPET_WORDS = 25  # words of context either side of the match
MAX_SNIPPET_FETCHES = 10  # cap extra document fetches per search() call

KNOWN_FORMS = ["10-K", "10-Q", "8-K", "20-F", "6-K", "11-K", "S-1", "S-3", "S-4", "DEF 14A"]
_FORM_ALIASES = {re.sub(r"[-\s]", "", f).upper(): f for f in KNOWN_FORMS}
_DATE_STOPWORDS = {"SINCE", "AFTER", "UNTIL", "BEFORE", "FILED", "FILING", "FILINGS"}


def build_query_params(query: str, forms: list[str] | None = None, since=None, until=None,
                        ciks: list[str] | None = None, page: int = 0) -> dict:
    """The exact query-string params efts.sec.gov expects (see STATUS.md, Phase 0)."""
    params = {"q": query}
    if forms:
        params["forms"] = ",".join(forms)
    if ciks:
        params["ciks"] = ",".join(f"{int(c):010d}" for c in ciks)  # efts.sec.gov needs zero-padded CIKs
    if since or until:
        params["dateRange"] = "custom"
        if since:
            params["startdt"] = str(since)
        if until:
            params["enddt"] = str(until)
    if page:
        params["from"] = page * 100
    return params


def cik_ticker_map(ticker_rows: dict) -> dict[int, dict]:
    """edgar._tickers() returns {index: {"cik_str": ..., "ticker": ..., "title": ...}}; key it by CIK."""
    return {int(row["cik_str"]): row for row in ticker_rows.values()}


def _company_name(src: dict) -> str:
    # e.g. "MICROSOFT CORP  (MSFT)  (CIK 0000789019)" -> "MICROSOFT CORP"
    return (src.get("display_names") or [""])[0].split(" (")[0].strip()


def parse_hit(hit: dict, tickers: dict[int, dict]) -> dict:
    """One efts.sec.gov hit -> our result shape. Pure; no network."""
    src = hit["_source"]
    cik_str = (src.get("ciks") or [None])[0]
    cik = int(cik_str) if cik_str else None
    accession = src["adsh"]
    filename = hit["_id"].split(":", 1)[1]
    base = edgar.ARCHIVE_URL.format(cik=cik, acc=accession.replace("-", "")) if cik else None
    row = tickers.get(cik) if cik else None
    return {
        "company": _company_name(src),
        "cik": cik,
        "ticker": row["ticker"] if row else None,
        "form": src.get("form"),
        "filed": src.get("file_date"),
        "accession": accession,
        "items": src.get("items") or [],  # 8-K item numbers, e.g. ["2.02", "9.01"]
        "snippet": "",
        "doc_url": (base + filename) if base else None,
        "filing_index_url": (base + f"{accession}-index.htm") if base else None,
    }


def is_earnings_release(result: dict) -> bool:
    """True for an 8-K that includes Item 2.02 (Results of Operations) -- the filing type
    "Analyze this call" wiring (Phase 4) hangs off of."""
    return result.get("form") == "8-K" and "2.02" in (result.get("items") or [])


def snippet_from_text(text: str, query: str, words: int = SNIPPET_WORDS) -> str:
    """<=~2*words+len(query) word window around the first match of query in text. Pure; no network."""
    needle = [w.lower() for w in re.sub(r'^"|"$', "", query).split() if w]
    if not needle:
        return ""
    toks = text.split()
    low = [w.lower() for w in toks]
    for i in range(len(low) - len(needle) + 1):
        if low[i:i + len(needle)] == needle:
            start, end = max(0, i - words), min(len(toks), i + len(needle) + words)
            return " ".join(toks[start:end])
    return ""


def extract_date_range(text: str) -> dict:
    """Pull a "since/after YYYY-MM-DD" and/or "until/before YYYY-MM-DD" out of free text.
    Returns {"since", "until", "text"} (text has the matched phrases removed). Shared by
    parse_query here and query.py's fuller NL parser, so the date grammar lives in one place."""
    remaining = text
    since = until = None
    m = re.search(r"\b(?:since|after)\s+(\d{4}-\d{2}-\d{2})\b", remaining, re.I)
    if m:
        since = m.group(1)
        remaining = remaining[:m.start()] + remaining[m.end():]
    m = re.search(r"\b(?:until|before)\s+(\d{4}-\d{2}-\d{2})\b", remaining, re.I)
    if m:
        until = m.group(1)
        remaining = remaining[:m.start()] + remaining[m.end():]
    return {"since": since, "until": until, "text": remaining}


def parse_query(text: str) -> dict:
    """Pull a leading ticker, form type(s) and since/until dates out of a short free-text query,
    e.g. "MSFT 10-K" or "NVDA 8-K since 2026-01-01". Deterministic, no network, no validation
    against the real ticker list (the caller resolves and validates the ticker via edgar.lookup).
    Phase 3's query.py does the fuller multi-ticker / intent-word version of this for the NL bar;
    this is the small subset Phase 1's CLI needs for its own acceptance cases."""
    dates = extract_date_range(text)
    remaining, since, until = dates["text"], dates["since"], dates["until"]

    forms = []
    words = remaining.split()
    kept = []
    for w in words:
        key = re.sub(r"[-\s]", "", w).upper()
        if key in _FORM_ALIASES and _FORM_ALIASES[key] not in forms:
            forms.append(_FORM_ALIASES[key])
        else:
            kept.append(w)
    words = kept

    ticker = None
    kept = []
    for w in words:
        if ticker is None and re.fullmatch(r"[A-Za-z]{1,6}(\.[A-Za-z])?", w) and w.upper() not in _DATE_STOPWORDS:
            ticker = w.upper()
        else:
            kept.append(w)

    return {"ticker": ticker, "forms": forms, "since": since, "until": until, "text": " ".join(kept).strip()}


def search_filings(query: str, forms: list[str] | None = None, since=None, until=None,
                    ciks: list[str] | None = None, page: int = 0, *, fetch_snippets: bool = True,
                    max_snippet_fetches: int = MAX_SNIPPET_FETCHES, efts_get=None, doc_get=None,
                    tickers: dict[int, dict] | None = None) -> list[dict]:
    """Search all US public companies' SEC filings via EDGAR full-text search.

    forms: form types, e.g. ["10-K", "8-K"]. since/until: "YYYY-MM-DD" or a date. ciks: restrict to
    these CIKs. page: 0-based page of 100 results. efts_get/doc_get/tickers let tests inject fakes
    (no network, no keys) instead of edgar.py's real SEC session.
    """
    efts_get = efts_get or edgar._get
    doc_get = doc_get or efts_get
    if tickers is None:
        tickers = cik_ticker_map(edgar._tickers())

    url = f"{EFTS_URL}?{urlencode(build_query_params(query, forms, since, until, ciks, page))}"
    data = efts_get(url).json()

    results = []
    for i, hit in enumerate(data.get("hits", {}).get("hits", [])):
        result = parse_hit(hit, tickers)
        if fetch_snippets and query.strip() and i < max_snippet_fetches and result["doc_url"]:
            try:
                text = edgar.html_to_text(doc_get(result["doc_url"]).text)
                result["snippet"] = snippet_from_text(text, query)
            except Exception:
                pass  # snippet is best-effort; the filing link always works regardless
        results.append(result)
    return results
