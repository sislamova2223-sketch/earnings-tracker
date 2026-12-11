"""Natural-language query routing: one search box over SEC filings (Phase 1) and
earnings-call transcripts (Phase 2).

Deterministic first: extract tickers, form types, intent words and date ranges with
regex, then route:
  - "most recent earnings call for X, Y, Z" -> latest 8-K Item 2.02 + latest transcript per ticker
  - a form type mentioned, no call/transcript word -> search_filings only
  - "transcript"/"call" mentioned (without "latest/recent") -> search_transcripts only
  - neither signal -> both, interleaved and labeled (the "unified" vision)

A cheap-LLM fallback only runs when the deterministic parse finds nothing at all to route
on, and only within LLM_RUN_CAP_USD (default $2.00) -- see _llm_fallback_parse.
"""
from __future__ import annotations

import os
import re

from . import edgar, index
from .search import KNOWN_FORMS, _FORM_ALIASES, extract_date_range, search_filings  # noqa: F401 (KNOWN_FORMS re-exported)
from .index import latest_transcript, search_transcripts

def _llm_run_cap_usd() -> float:
    return float(os.environ.get("LLM_RUN_CAP_USD") or 2.00)

INTENT_LATEST_CALL = "latest_call"
INTENT_FILING = "filing"
INTENT_TRANSCRIPT = "transcript"
INTENT_UNIFIED = "unified"

_LATEST_WORDS = re.compile(r"\b(most recent|latest|recent)\b", re.I)
_CALL_WORDS = re.compile(r"\b(earnings calls?|calls?|transcripts?)\b", re.I)

_STOPWORDS = {"SINCE", "AFTER", "UNTIL", "BEFORE", "FOR", "THE", "AND", "OR", "A", "AN",
              "MOST", "RECENT", "LATEST", "EARNINGS", "CALL", "CALLS", "TRANSCRIPT",
              "TRANSCRIPTS", "GUIDANCE", "FILING", "FILINGS", "THIS", "WEEK", "LAST", "OF"}
_TICKER_TOKEN = re.compile(r"^[A-Za-z]{1,5}(?:\.[A-Za-z])?$")

# Conservative price-per-million-tokens table for the LLM fallback's cost-cap check
# (as of the current pricing page; unknown models use the highest known price so the
# cap is never silently bypassed by under-estimating cost).
_MODEL_PRICES_PER_MTOK = {
    "claude-haiku-4-5": (1.00, 5.00),
    "claude-sonnet-5": (3.00, 15.00),
    "claude-sonnet-5-5": (3.00, 15.00),  # matches extract.DEFAULT_MODEL's literal string
    "claude-opus-5": (5.00, 25.00),
}
_FALLBACK_MAX_TOKENS = 200  # the classification reply is tiny


def _extract_tickers(text: str, known_tickers: set[str] | None) -> tuple[list[str], str]:
    """Pull comma/and-separated ticker-shaped tokens out of text. With known_tickers (the real
    SEC ticker set), a candidate is accepted only if it's actually a ticker. Without it (parse()
    called offline with no validation set), an ALL-CAPS token is accepted as a heuristic."""
    tickers: list[str] = []
    remaining_words = []
    for raw in text.split():
        stripped = raw.strip(",.;:")
        if not _TICKER_TOKEN.match(stripped):
            remaining_words.append(raw)
            continue
        candidate = stripped.upper()
        if candidate in _STOPWORDS:
            remaining_words.append(raw)
            continue
        is_ticker = (candidate in known_tickers) if known_tickers is not None else \
            (stripped.isupper() and len(stripped) > 1)
        if is_ticker and candidate not in tickers:
            tickers.append(candidate)
        else:
            remaining_words.append(raw)
    return tickers, " ".join(remaining_words)


def _strip_stopwords(text: str) -> str:
    """Drop connective/intent filler words (for, and, most recent, earnings calls, ...) that
    carry no search value once tickers/forms/dates are already pulled out -- otherwise they leak
    into the free-text phrase handed to EDGAR full-text search or the transcript FTS query."""
    kept = [w for w in text.split() if w.strip(",.;:").upper() not in _STOPWORDS]
    return " ".join(kept)


def _extract_forms(text: str) -> tuple[list[str], str]:
    forms: list[str] = []
    remaining = []
    for word in text.split():
        key = re.sub(r"[-\s]", "", word.strip(",.;:")).upper()
        if key in _FORM_ALIASES:
            if _FORM_ALIASES[key] not in forms:
                forms.append(_FORM_ALIASES[key])
        else:
            remaining.append(word)
    return forms, " ".join(remaining)


def parse(text: str, known_tickers: set[str] | None = None) -> dict:
    """Deterministic NL parse: tickers, form types, since/until dates, and an intent.
    known_tickers, when given, is the real SEC ticker set (uppercase strings) to validate
    candidates against -- pass edgar-derived tickers in production; tests can pass a fixture."""
    dates = extract_date_range(text)
    remaining = dates["text"]
    tickers, remaining = _extract_tickers(remaining, known_tickers)
    forms, remaining = _extract_forms(remaining)
    remaining = _strip_stopwords(remaining).strip()

    has_latest = bool(_LATEST_WORDS.search(text))
    has_call_word = bool(_CALL_WORDS.search(text))
    if has_latest and has_call_word:
        intent = INTENT_LATEST_CALL
    elif forms and not has_call_word:
        intent = INTENT_FILING
    elif has_call_word:
        intent = INTENT_TRANSCRIPT
    else:
        intent = INTENT_UNIFIED

    return {"tickers": tickers, "forms": forms, "since": dates["since"], "until": dates["until"],
            "intent": intent, "text": remaining}


def _estimate_fallback_cost_usd(model: str, prompt_chars: int) -> float:
    in_price, out_price = _MODEL_PRICES_PER_MTOK.get(model, (5.00, 25.00))
    input_tokens = max(1, prompt_chars // 4)  # ~4 chars/token; rounds up, so it over-estimates
    return (input_tokens / 1_000_000) * in_price + (_FALLBACK_MAX_TOKENS / 1_000_000) * out_price


def _llm_fallback_parse(text: str, model: str | None = None, cap_usd: float | None = None,
                         anthropic_client=None) -> dict | None:
    """Only called when the deterministic parse found nothing to route on. A single cheap
    classification call, refused outright if even its upper-bound cost estimate would exceed
    LLM_RUN_CAP_USD -- logged, not silently skipped."""
    from .extract import DEFAULT_MODEL
    model = model or DEFAULT_MODEL
    cap = _llm_run_cap_usd() if cap_usd is None else cap_usd
    estimated = _estimate_fallback_cost_usd(model, len(text) + 400)  # +400 for the instructions
    if estimated > cap:
        print(f"LLM fallback skipped: estimated ${estimated:.4f} would exceed "
              f"LLM_RUN_CAP_USD=${cap:.2f}")
        return None
    import anthropic
    client = anthropic_client or anthropic.Anthropic()
    tool = {"name": "classify_query", "description": "Classify a search query.",
            "input_schema": {"type": "object", "properties": {
                "tickers": {"type": "array", "items": {"type": "string"}},
                "intent": {"type": "string", "enum": [INTENT_LATEST_CALL, INTENT_FILING,
                                                        INTENT_TRANSCRIPT, INTENT_UNIFIED]},
            }, "required": ["tickers", "intent"]}}
    msg = client.messages.create(
        model=model, max_tokens=_FALLBACK_MAX_TOKENS, tools=[tool],
        tool_choice={"type": "tool", "name": "classify_query"},
        messages=[{"role": "user", "content": f"Classify this search query: {text!r}"}])
    block = next(b for b in msg.content if b.type == "tool_use")
    data = dict(block.input)
    return {"tickers": [t.upper() for t in data.get("tickers", [])], "intent": data.get("intent")}


def run_query(text: str, *, known_tickers: set[str] | None = None, llm_fallback: bool = True,
              search_filings_fn=None, latest_8k_fn=None, latest_transcript_fn=None,
              search_transcripts_fn=None, ingest_fn=None, is_ingested_fn=None,
              ticker_lookup_fn=None) -> dict:
    """Route a free-text query to filings and/or transcripts. Every *_fn lets tests inject
    fakes (no network, no keys)."""
    search_filings_fn = search_filings_fn or search_filings
    latest_8k_fn = latest_8k_fn or edgar.latest_earnings_8k
    ticker_lookup_fn = ticker_lookup_fn or edgar.lookup
    latest_transcript_fn = latest_transcript_fn or latest_transcript
    search_transcripts_fn = search_transcripts_fn or search_transcripts
    ingest_fn = ingest_fn or index.ingest
    is_ingested_fn = is_ingested_fn or index.is_ingested

    parsed = parse(text, known_tickers)
    if not parsed["tickers"] and not parsed["forms"] and not parsed["text"]:
        if llm_fallback:
            try:
                hint = _llm_fallback_parse(text)
            except Exception as e:  # fallback is optional -- never let it break the query
                print(f"LLM fallback failed, continuing without it: {e}")
                hint = None
            if hint:
                parsed["tickers"] = hint["tickers"] or parsed["tickers"]
                parsed["intent"] = hint["intent"] or parsed["intent"]

    result = {"parsed": parsed, "filings": [], "transcripts": [], "latest_calls": []}

    def _ensure_ingested(ticker: str) -> None:
        if not is_ingested_fn(ticker):
            try:
                ingest_fn(ticker)
            except Exception as e:
                result.setdefault("ingest_errors", {})[ticker] = str(e)

    if parsed["intent"] == INTENT_LATEST_CALL:
        for ticker in parsed["tickers"]:
            entry = {"ticker": ticker}
            try:
                info = ticker_lookup_fn(ticker)
                entry["cik"] = info["cik"]
                entry["filing"] = latest_8k_fn(info["cik"])
            except Exception as e:
                entry["filing_error"] = str(e)
            _ensure_ingested(ticker)
            transcript = latest_transcript_fn(ticker)
            if transcript:
                entry["transcript"] = transcript
            result["latest_calls"].append(entry)
        return result

    if parsed["intent"] in (INTENT_FILING, INTENT_UNIFIED):
        ciks = None
        if parsed["tickers"]:
            ciks = []
            for t in parsed["tickers"]:
                try:
                    ciks.append(str(ticker_lookup_fn(t)["cik"]))
                except Exception:
                    pass
        result["filings"] = search_filings_fn(parsed["text"], forms=parsed["forms"] or None,
                                               since=parsed["since"], until=parsed["until"],
                                               ciks=ciks or None)

    if parsed["intent"] in (INTENT_TRANSCRIPT, INTENT_UNIFIED):
        for ticker in parsed["tickers"]:
            _ensure_ingested(ticker)
        query_text = parsed["text"] or " ".join(parsed["tickers"])
        if query_text:
            result["transcripts"] = search_transcripts_fn(query_text, tickers=parsed["tickers"] or None)

    return result
