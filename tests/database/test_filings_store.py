"""SQL that decides which annual report is used, run on a real database.

Needs an empty PostgreSQL database with pgvector, given in TEST_DATABASE_URL.
Every table in it is dropped. Skipped when the variable is not set.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from datetime import UTC, datetime, timedelta

import psycopg2
import pytest

from app import db as jobs_db
from app import filings
from mcp_servers.filings_rag_mcp import config, retrieval
from mcp_servers.filings_rag_mcp import db as store

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL is not set")

OLD_INGESTIONS = f"""
CREATE TABLE {config.INGESTIONS_TABLE} (
    filename text PRIMARY KEY, ticker text, company text, fiscal_year text, pages int, chunks int,
    tabular_chunks int, embed_model text, embed_dim int, ingested_at timestamptz NOT NULL DEFAULT now()
)"""


def sql(statement: str, *params):
    conn = psycopg2.connect(URL)
    try:
        with conn, conn.cursor() as cur:
            cur.execute(statement, params or None)
            return cur.fetchall() if cur.description else None
    finally:
        conn.close()


@pytest.fixture
def database(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setattr(config, "DATABASE_URL", URL)
    sql(f"""DROP TABLE IF EXISTS {config.CHUNKS_TABLE}, {config.INGESTIONS_TABLE},
            followup_turns, research_jobs, filing_upload_jobs CASCADE""")


def add_report(filename: str, ticker: str, source: str | None = None, *, finished: bool = True) -> None:
    chunk = {
        "ticker": ticker,
        "company": ticker,
        "filename": filename,
        "fiscal_year": "2024-25",
        "page_number": 12,
        "chunk_index": 0,
        "text": f"text of {filename}",
        "token_count": 3,
        "numeric_density": 0.0,
        "may_contain_tabular_data": False,
        "embedding": [0.1] * config.EMBED_DIM,
    }
    with store.connect() as conn:
        store.insert_chunk_batch(conn, [chunk])
        if finished:
            store.record_ingestion(
                conn,
                {
                    "filename": filename,
                    "ticker": ticker,
                    "company": ticker,
                    "fiscal_year": "2024-25",
                    "pages": 1,
                    "chunks": 1,
                    "tabular_chunks": 0,
                    "embed_model": "m",
                    "embed_dim": config.EMBED_DIM,
                    "source": source,
                },
            )


def files(ticker: str) -> list[str]:
    return [
        r[0] for r in sql(f"SELECT filename FROM {config.CHUNKS_TABLE} WHERE ticker = %s ORDER BY 1", ticker)
    ]


def test_existing_tables_are_upgraded(database) -> None:
    sql(OLD_INGESTIONS)
    job = uuid.uuid4()
    names = ("TCS_2025.pdf", f"ITC_UPLOAD_{job}.pdf", f"WIPRO_FETCH_{job}.pdf")
    for name in names:
        sql(
            f"INSERT INTO {config.INGESTIONS_TABLE} (filename, ticker) VALUES (%s, %s)",
            name,
            name.split("_")[0],
        )
    store.init_schema()
    store.init_schema()  # runs at every start
    assert [store.source_label(t) for t in ("TCS", "ITC", "WIPRO")] == [
        None,
        "uploaded by a visitor",
        "found on the web",
    ]


def test_unfinished_reports_do_not_count_and_are_removed(database) -> None:
    store.init_schema()
    add_report("a.pdf", "ITC", finished=False)
    add_report("b.pdf", "TCS")
    assert not store.has_filing("ITC")
    assert store.has_filing("TCS")
    store.delete_unfinished("ITC")
    store.delete_unfinished("TCS")
    assert files("ITC") == []
    assert files("TCS") == ["b.pdf"]


def _run_job(monkeypatch, *, replace: bool, fail: bool = False) -> None:
    def ingest(pdf_path, *, ticker, source, **_):
        add_report(pdf_path.name, ticker, source, finished=not fail)
        if fail:
            raise RuntimeError("stopped halfway")
        return {"chunks": 1, "skipped": False}

    monkeypatch.setattr(filings, "ingest_file", ingest)
    jobs_db.init_schema()
    job = jobs_db.create_upload_job(ticker="TCS", company=None, fiscal_year=None, filename="new.pdf")
    filings.claim("TCS")
    asyncio.run(
        filings.run_upload_job(
            job,
            filings.Path("new.pdf"),
            ticker="TCS",
            company=None,
            fiscal_year=None,
            replace=replace,
            source="admin",
        )
    )
    assert jobs_db.get_upload_job(job)["status"] == ("error" if fail else "done")
    assert filings.claim("TCS"), "the ticker must be free again"
    filings.release("TCS")


def test_replacing_removes_the_old_report(database, monkeypatch) -> None:
    store.init_schema()
    add_report("old.pdf", "TCS")
    add_report("other.pdf", "ITC")
    _run_job(monkeypatch, replace=True)
    assert files("TCS") == ["new.pdf"]
    assert files("ITC") == ["other.pdf"]


def test_a_failed_replacement_keeps_the_old_report(database, monkeypatch) -> None:
    store.init_schema()
    add_report("old.pdf", "TCS")
    _run_job(monkeypatch, replace=True, fail=True)
    assert files("TCS") == ["old.pdf"]
    assert store.has_filing("TCS")


def test_search_results_say_where_the_report_came_from(database, monkeypatch) -> None:
    store.init_schema()
    monkeypatch.setattr(retrieval, "embed_query", lambda _q: [0.1] * config.EMBED_DIM)
    add_report("a.pdf", "ITC", "visitor")
    add_report("b.pdf", "TCS")
    assert retrieval.search_filing("risks", "ITC")["filing_source"] == "uploaded by a visitor"
    assert retrieval.search_filing("risks", "TCS")["filing_source"] is None


def test_daily_counts(database) -> None:
    jobs_db.init_schema()
    job = jobs_db.create_job("a question")
    jobs_db.create_upload_job(ticker="ITC", company=None, fiscal_year=None, filename="a.pdf")
    jobs_db.create_followup_turn(conversation_id=job, job_id=job, query="q", sufficient_data=True, answer="a")
    now = datetime.now(UTC)
    assert jobs_db.count_jobs_since(now - timedelta(hours=1)) == 2
    assert jobs_db.count_jobs_since(now + timedelta(hours=1)) == 0
    assert jobs_db.count_followups_since(now - timedelta(hours=1)) == 1
