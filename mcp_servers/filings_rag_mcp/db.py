"""Postgres / pgvector access for filings-rag-mcp.

Uses psycopg2 directly (the ``pgvector`` python helper isn't a project dependency).
Embeddings are passed to/from Postgres as the pgvector text literal ``'[a,b,c]'``.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from typing import Any

import psycopg2
import psycopg2.extras

from . import config

_SCHEMA_SQL = f"""
CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE IF NOT EXISTS {config.CHUNKS_TABLE} (
    id                       bigserial PRIMARY KEY,
    ticker                   text    NOT NULL,
    company                  text,
    filename                 text    NOT NULL,
    fiscal_year              text,
    page_number              int     NOT NULL,
    chunk_index              int     NOT NULL,
    text                     text    NOT NULL,
    token_count              int,
    numeric_density          real,
    may_contain_tabular_data boolean NOT NULL DEFAULT false,
    embedding                vector({config.EMBED_DIM}),
    created_at               timestamptz NOT NULL DEFAULT now(),
    UNIQUE (filename, chunk_index)
);

CREATE INDEX IF NOT EXISTS {config.CHUNKS_TABLE}_ticker_idx
    ON {config.CHUNKS_TABLE} (ticker);

CREATE INDEX IF NOT EXISTS {config.CHUNKS_TABLE}_embedding_idx
    ON {config.CHUNKS_TABLE} USING hnsw (embedding vector_cosine_ops);

CREATE TABLE IF NOT EXISTS {config.INGESTIONS_TABLE} (
    filename     text PRIMARY KEY,
    ticker       text,
    company      text,
    fiscal_year  text,
    pages        int,
    chunks       int,
    tabular_chunks int,
    embed_model  text,
    embed_dim    int,
    ingested_at  timestamptz NOT NULL DEFAULT now(),
    source       text                    -- visitor | web | admin; null for the seeded reports
);
ALTER TABLE {config.INGESTIONS_TABLE} ADD COLUMN IF NOT EXISTS source text;
-- Reports added through the API before the column existed are known by their file names.
UPDATE {config.INGESTIONS_TABLE}
   SET source = CASE WHEN filename ~ '_UPLOAD_' THEN 'visitor' ELSE 'web' END
 WHERE source IS NULL AND filename ~ '_(UPLOAD|FETCH)_[0-9a-f-]{{36}}[.]pdf$';
"""

# How a report that is not part of the seeded set is described next to a citation.
SOURCE_LABELS = {"visitor": "uploaded by a visitor", "web": "found on the web"}


class DBError(RuntimeError):
    pass


@contextmanager
def connect() -> Iterator[psycopg2.extensions.connection]:
    if not config.DATABASE_URL:
        raise DBError("DATABASE_URL is not set (checked the environment and the project .env).")
    try:
        conn = psycopg2.connect(config.DATABASE_URL, connect_timeout=20)
    except psycopg2.Error as exc:  # pragma: no cover - network
        raise DBError(f"Could not connect to Postgres: {exc}") from exc
    try:
        yield conn
    finally:
        conn.close()


def to_vector_literal(values: Sequence[float]) -> str:
    """[0.1, 0.2] -> '[0.1,0.2]' (pgvector's text input format)."""
    return "[" + ",".join(f"{v:.7g}" for v in values) + "]"


def init_schema() -> None:
    with connect() as conn, conn.cursor() as cur:
        cur.execute(_SCHEMA_SQL)
        conn.commit()


# --------------------------------------------------------------------------- #
# ingestion-side helpers
# --------------------------------------------------------------------------- #
def ingestion_status() -> dict[str, dict[str, Any]]:
    """filename -> row from filing_ingestions (completed ingestions only)."""
    with connect() as conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(f"SELECT * FROM {config.INGESTIONS_TABLE}")
        return {r["filename"]: dict(r) for r in cur.fetchall()}


def chunk_counts_by_filename() -> dict[str, int]:
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT filename, count(*) FROM {config.CHUNKS_TABLE} GROUP BY filename"
        )
        return {row[0]: row[1] for row in cur.fetchall()}


def delete_filing(filename: str) -> int:
    with connect() as conn, conn.cursor() as cur:
        cur.execute(f"DELETE FROM {config.CHUNKS_TABLE} WHERE filename = %s", (filename,))
        cur.execute(f"DELETE FROM {config.INGESTIONS_TABLE} WHERE filename = %s", (filename,))
        deleted = cur.rowcount
        conn.commit()
        return deleted


def has_filing(ticker: str) -> bool:
    """Whether a completed ingestion exists for this ticker."""
    with connect() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT EXISTS (SELECT 1 FROM {config.INGESTIONS_TABLE} WHERE ticker = %s)", (ticker,))
        return cur.fetchone()[0]


def delete_unfinished(ticker: str) -> int:
    """Remove a ticker's chunks whose file never finished ingesting."""
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            f"""DELETE FROM {config.CHUNKS_TABLE} c
                WHERE c.ticker = %s AND NOT EXISTS (
                    SELECT 1 FROM {config.INGESTIONS_TABLE} i WHERE i.filename = c.filename)""",
            (ticker,),
        )
        conn.commit()
        return cur.rowcount


def delete_other_filings(ticker: str, *, keep: str) -> int:
    """Remove every report of a ticker except the file named `keep`."""
    with connect() as conn, conn.cursor() as cur:
        for table in (config.CHUNKS_TABLE, config.INGESTIONS_TABLE):
            cur.execute(f"DELETE FROM {table} WHERE ticker = %s AND filename <> %s", (ticker, keep))
        conn.commit()
        return cur.rowcount


def source_label(ticker: str) -> str | None:
    """Where a report came from, if it is not one of the seeded ones."""
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            f"""SELECT source FROM {config.INGESTIONS_TABLE}
                WHERE ticker = %s ORDER BY ingested_at DESC LIMIT 1""",
            (ticker,),
        )
        row = cur.fetchone()
    return SOURCE_LABELS.get(row[0]) if row else None


def insert_chunk_batch(conn, rows: Iterable[dict[str, Any]]) -> None:
    """Insert a batch of chunk dicts (each already carrying its embedding list)."""
    payload = [
        (
            r["ticker"], r["company"], r["filename"], r["fiscal_year"],
            r["page_number"], r["chunk_index"], r["text"], r["token_count"],
            r["numeric_density"], r["may_contain_tabular_data"],
            to_vector_literal(r["embedding"]),
        )
        for r in rows
    ]
    with conn.cursor() as cur:
        psycopg2.extras.execute_values(
            cur,
            f"""INSERT INTO {config.CHUNKS_TABLE}
                (ticker, company, filename, fiscal_year, page_number, chunk_index,
                 text, token_count, numeric_density, may_contain_tabular_data, embedding)
                VALUES %s
                ON CONFLICT (filename, chunk_index) DO NOTHING""",
            payload,
            template="(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::vector)",
        )
    conn.commit()


def record_ingestion(conn, meta: dict[str, Any]) -> None:
    with conn.cursor() as cur:
        cur.execute(
            f"""INSERT INTO {config.INGESTIONS_TABLE}
                (filename, ticker, company, fiscal_year, pages, chunks, tabular_chunks,
                 embed_model, embed_dim, source)
                VALUES (%(filename)s,%(ticker)s,%(company)s,%(fiscal_year)s,%(pages)s,
                        %(chunks)s,%(tabular_chunks)s,%(embed_model)s,%(embed_dim)s,%(source)s)
                ON CONFLICT (filename) DO UPDATE SET
                    pages=EXCLUDED.pages, chunks=EXCLUDED.chunks,
                    tabular_chunks=EXCLUDED.tabular_chunks,
                    embed_model=EXCLUDED.embed_model, embed_dim=EXCLUDED.embed_dim,
                    source=EXCLUDED.source, ingested_at=now()""",
            meta,
        )
    conn.commit()


# --------------------------------------------------------------------------- #
# query-side helpers
# --------------------------------------------------------------------------- #
def similarity_search(
    query_embedding: Sequence[float],
    ticker: str,
    top_k: int,
    page_range: tuple[int, int] | None = None,
) -> list[dict[str, Any]]:
    """Cosine-similarity search within one ticker's chunks.

    Returns rows ordered best-first with a ``similarity`` in [0, 1]
    (``1 - cosine_distance``).
    """
    vec = to_vector_literal(query_embedding)

    where = ["ticker = %s"]
    where_params: list[Any] = [ticker]
    if page_range is not None:
        where.append("page_number BETWEEN %s AND %s")
        where_params.extend([page_range[0], page_range[1]])

    sql = f"""
        SELECT filename, company, fiscal_year, page_number, chunk_index, text,
               token_count, numeric_density, may_contain_tabular_data,
               1 - (embedding <=> %s::vector) AS similarity
        FROM {config.CHUNKS_TABLE}
        WHERE {' AND '.join(where)}
        ORDER BY embedding <=> %s::vector
        LIMIT %s
    """
    # param order matches the %s left-to-right: SELECT vec, WHERE..., ORDER BY vec, LIMIT
    params = [vec, *where_params, vec, top_k]

    with connect() as conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(sql, params)
        return [dict(r) for r in cur.fetchall()]


def corpus_summary() -> dict[str, Any]:
    with connect() as conn, conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            f"""SELECT ticker, company, count(*) AS chunks,
                       count(*) FILTER (WHERE may_contain_tabular_data) AS tabular_chunks,
                       min(page_number) AS min_page, max(page_number) AS max_page
                FROM {config.CHUNKS_TABLE} GROUP BY ticker, company ORDER BY ticker"""
        )
        by_ticker = [dict(r) for r in cur.fetchall()]
        cur.execute(f"SELECT count(*) AS n FROM {config.CHUNKS_TABLE}")
        total = cur.fetchone()["n"]
    return {"total_chunks": total, "by_ticker": by_ticker}


def available_tickers() -> list[str]:
    with connect() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT DISTINCT ticker FROM {config.CHUNKS_TABLE} ORDER BY ticker")
        return [r[0] for r in cur.fetchall()]


def company_names() -> dict[str, str]:
    """ticker -> display name for every ingested filing, seeded or uploaded -
    the source of truth for GET /companies and the Planner's corpus check."""
    with connect() as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT DISTINCT ticker, company FROM {config.INGESTIONS_TABLE} "
            f"WHERE company IS NOT NULL ORDER BY ticker"
        )
        return {ticker: company for ticker, company in cur.fetchall()}
