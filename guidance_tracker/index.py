"""On-demand, permanent-once-ingested SQLite FTS5 index of earnings-call transcripts, for search
only (see STATUS.md, Phase 0, for the size/growth note on committing this file).

Copyright boundary: `search_transcripts()` can only ever return a short snippet built by SQLite
FTS5's own snippet() function (hard-capped at SNIPPET_WORDS tokens) plus a source_url -- the full
transcript `body` column is never selected by any query outside this module, so no caller, CLI
output, or committed JSON can leak full transcript text.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

from . import transcripts_fmp as fmp

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "docs" / "data" / "transcripts.db"
SNIPPET_WORDS = 25  # hard copyright cap: FTS5's snippet() max_tokens, 1..64 per SQLite's own limit


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute("CREATE VIRTUAL TABLE IF NOT EXISTS transcripts USING fts5("
                 "ticker, company, cik, quarter, call_date, speaker, body, source_url)")
    conn.execute("CREATE TABLE IF NOT EXISTS ingested (ticker TEXT PRIMARY KEY, ingested_at TEXT)")
    return conn


def is_ingested(ticker: str, db_path: Path = DB_PATH) -> bool:
    conn = _connect(db_path)
    try:
        return conn.execute("SELECT 1 FROM ingested WHERE ticker = ?", (ticker.upper(),)).fetchone() is not None
    finally:
        conn.close()


def _source_url(ticker: str, year: int, quarter: int) -> str:
    return f"https://financialmodelingprep.com/stable/earning-call-transcript?symbol={ticker}&year={year}&quarter={quarter}"


def ingest(ticker: str, company: str = "", cik: int | None = None, *, force: bool = False,
           db_path: Path = DB_PATH, now: str = "", dates_get=None, transcript_get=None) -> int:
    """Pull every transcript FMP has for ticker and index it. Returns rows added.

    On-demand and permanent: once a ticker has been ingested it's skipped on later calls unless
    force=True. dates_get/transcript_get replace fmp.transcript_dates/fmp.transcript entirely, so
    tests can inject a fake FMP client (no network, no key) -- see test_transcripts_fmp.py for
    tests of the real client's HTTP/retry/auth behavior.
    """
    ticker = ticker.upper()
    dates_get = dates_get or fmp.transcript_dates
    transcript_get = transcript_get or fmp.transcript
    if is_ingested(ticker, db_path) and not force:
        return 0
    conn = _connect(db_path)
    try:
        added = 0
        for d in dates_get(ticker):
            year, quarter = d.get("fiscalYear", d.get("year")), d.get("quarter")
            if year is None or quarter is None:
                continue
            year, quarter = int(year), int(quarter)
            label = f"Q{quarter} {year}"
            t = transcript_get(ticker, year, quarter)
            if not t or not t.get("content"):
                continue
            conn.execute("DELETE FROM transcripts WHERE ticker = ? AND quarter = ?", (ticker, label))
            conn.execute(
                "INSERT INTO transcripts (ticker, company, cik, quarter, call_date, speaker, body, source_url) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (ticker, company, str(cik or ""), label, t.get("date", ""), None, t["content"],
                 _source_url(ticker, year, quarter)))
            added += 1
        conn.execute("INSERT OR REPLACE INTO ingested (ticker, ingested_at) VALUES (?, ?)", (ticker, now))
        conn.commit()
        return added
    finally:
        conn.close()


def latest_transcript(ticker: str, db_path: Path = DB_PATH) -> dict | None:
    """Metadata for the most recent indexed call for ticker -- no snippet needed since there's
    no search query to snippet against, but still never the body column."""
    if not Path(db_path).exists():
        return None
    conn = _connect(db_path)
    try:
        row = conn.execute(
            "SELECT ticker, company, quarter, call_date, source_url FROM transcripts "
            "WHERE ticker = ? ORDER BY call_date DESC LIMIT 1", (ticker.upper(),)).fetchone()
        if not row:
            return None
        return {"ticker": row[0], "company": row[1], "quarter": row[2], "call_date": row[3],
                "source_url": row[4]}
    finally:
        conn.close()


def search_transcripts(query: str, tickers: list[str] | None = None, limit: int = 20,
                        db_path: Path = DB_PATH) -> list[dict]:
    """Search indexed transcripts. Every hit has a <=SNIPPET_WORDS-word snippet and a source_url --
    never the full transcript text (the `body` column is never selected here)."""
    if not Path(db_path).exists():
        return []
    conn = _connect(db_path)
    try:
        escaped = query.replace('"', '""').strip()
        if not escaped:
            return []
        fts_query = f'"{escaped}"'
        sql = ("SELECT ticker, company, quarter, call_date, source_url, "
               "snippet(transcripts, 6, '', '', ' ... ', ?) AS snip "
               "FROM transcripts WHERE transcripts MATCH ?")
        params = [min(SNIPPET_WORDS, 64), fts_query]
        if tickers:
            placeholders = ",".join("?" for _ in tickers)
            sql += f" AND ticker IN ({placeholders})"
            params.extend(t.upper() for t in tickers)
        sql += " LIMIT ?"
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        return [{"ticker": r[0], "company": r[1], "quarter": r[2], "call_date": r[3],
                  "source_url": r[4], "snippet": r[5]} for r in rows]
    finally:
        conn.close()
