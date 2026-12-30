"""Background jobs that add a company's annual report to the filings index,
either from an uploaded PDF or one found on the web.

Both paths end in ``ingest_file`` (the same chunk, embed and store pipeline the
seeded corpus uses), run in a worker thread with progress written to the job
row for the client to poll.
"""

from __future__ import annotations

import asyncio
import logging
import re
from pathlib import Path

from fastapi import UploadFile

from agents.filings_agent import invalidate_ticker_cache
from app import db
from mcp_servers.filings_rag_mcp import db as filings_db
from mcp_servers.filings_rag_mcp.embeddings import EmbeddingQuotaError
from mcp_servers.filings_rag_mcp.fetch import FetchError, fetch_filing_pdf
from mcp_servers.filings_rag_mcp.ingest import ingest_file

log = logging.getLogger("arthaneeti.filings")

UPLOAD_DIR = Path(__file__).resolve().parents[1] / "data" / "uploads"
MAX_UPLOAD_BYTES = 40 * 1024 * 1024  # 40MB - generous for a single annual report
_READ_SIZE = 1024 * 1024

# Tickers being indexed by this process, so two jobs never write the same company.
_indexing: set[str] = set()


class UploadError(ValueError):
    """A bad request (not our fault to retry) - bad file type, too large, bad ticker."""


class TooLargeError(UploadError):
    pass


def normalize_ticker(raw: str) -> str:
    t = (raw or "").strip().upper()
    for suf in (".NS", ".BO"):
        if t.endswith(suf):
            t = t[: -len(suf)]
    return t


QUOTA_MESSAGE = (
    "Today's indexing limit was reached before this report finished. "
    "Please try again tomorrow; indexing will start from the beginning."
)
FAILED_MESSAGE = "This annual report couldn't be added. Please try again."
NO_TEXT_MESSAGE = "This PDF has no readable text; it may be a scanned document."
NOT_FOUND_MESSAGE = (
    "We couldn't find a verifiable annual report for this company online. "
    "Try uploading the PDF instead."
)


def validate_ticker(ticker: str) -> str:
    norm = normalize_ticker(ticker)
    if not norm or not re.fullmatch(r"[A-Z0-9&.\-]{1,20}", norm):
        raise UploadError("Enter the company's NSE symbol, for example RELIANCE or M&M.")
    return norm


async def read_pdf(file: UploadFile) -> bytes:
    """The uploaded file, read piece by piece. Raises UploadError with a
    client-facing message if it is not a PDF or is over the size limit."""
    content = bytearray()
    while piece := await file.read(_READ_SIZE):
        if not content and not piece.startswith(b"%PDF-"):
            raise UploadError("Only PDF files can be added.")
        content += piece
        if len(content) > MAX_UPLOAD_BYTES:
            raise TooLargeError(f"The file is over the {MAX_UPLOAD_BYTES / 2**20:.0f} MB limit.")
    if not content:
        raise UploadError("The file is empty.")
    return bytes(content)


def has_filing(ticker: str) -> bool:
    """Whether a complete annual report is indexed for this company."""
    return filings_db.has_filing(ticker)


def claim(ticker: str) -> bool:
    """Reserve a ticker for one indexing job; False if it is already reserved."""
    if ticker in _indexing:
        return False
    _indexing.add(ticker)
    return True


def release(ticker: str) -> None:
    _indexing.discard(ticker)


def _save_pdf(content: bytes, job_id: str, ticker: str, tag: str) -> Path:
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    # job_id in the filename guarantees uniqueness across concurrent/duplicate
    # jobs for the same ticker - ingest_file's DB identity key is the filename.
    dest = UPLOAD_DIR / f"{ticker}_{tag}_{job_id}.pdf"
    dest.write_bytes(content)
    return dest


def save_upload(content: bytes, job_id: str, ticker: str) -> Path:
    return _save_pdf(content, job_id, ticker, "UPLOAD")


async def _ingest_and_finish(
    job_id: str, pdf_path: Path, *, ticker: str, company: str | None, fiscal_year: str | None,
    replace: bool, source: str,
) -> None:
    """Index the PDF. With `replace`, the company's earlier report is removed,
    but only once the new one is complete."""
    def progress(embedded: int, total: int) -> None:
        try:
            db.update_upload_job(
                job_id, status="running", chunks_done=embedded, chunks_total=total, detail=None
            )
        except Exception:  # noqa: BLE001 - a failed progress write must not kill the run
            log.exception("progress write failed for filing job %s", job_id)

    def do_ingest() -> dict:
        filings_db.delete_unfinished(ticker)  # left behind by an interrupted job
        result = ingest_file(
            pdf_path,
            ticker=ticker,
            company=company or ticker,
            fiscal_year=fiscal_year,
            source=source,
            progress_cb=progress,
            log=lambda msg: log.info("[%s] %s", job_id, msg),
        )
        if replace and not result.get("skipped"):
            filings_db.delete_other_filings(ticker, keep=pdf_path.name)
        return result

    def discard_partial() -> None:
        try:
            filings_db.delete_unfinished(ticker)
        except Exception:  # noqa: BLE001 - the next job for this ticker cleans up instead
            log.exception("could not remove the partial index of filing job %s", job_id)

    try:
        db.update_upload_job(job_id, status="running", detail="Reading and indexing the report…")
        result = await asyncio.to_thread(do_ingest)
    except EmbeddingQuotaError as exc:
        log.warning("filing job %s stopped on embedding quota: %s", job_id, exc)
        await asyncio.to_thread(discard_partial)
        db.update_upload_job(job_id, status="error", error=QUOTA_MESSAGE)
        return
    except BaseException:  # noqa: BLE001 - last line for this job
        log.exception("filing job %s crashed", job_id)
        await asyncio.to_thread(discard_partial)
        db.update_upload_job(job_id, status="error", error=FAILED_MESSAGE)
        return

    if result.get("skipped"):
        db.update_upload_job(job_id, status="error", error=NO_TEXT_MESSAGE)
        return

    db.update_upload_job(job_id, status="done", chunks=result["chunks"], chunks_done=result["chunks"])
    invalidate_ticker_cache()


async def run_upload_job(
    job_id: str, pdf_path: Path, *, ticker: str, company: str | None, fiscal_year: str | None,
    replace: bool = False, source: str = "visitor",
) -> None:
    try:
        await _ingest_and_finish(
            job_id, pdf_path, ticker=ticker, company=company, fiscal_year=fiscal_year,
            replace=replace, source=source,
        )
    finally:
        release(ticker)


async def run_fetch_job(
    job_id: str, *, ticker: str, company: str | None, fiscal_year: str | None, replace: bool = False
) -> None:
    """Search the web for a downloadable annual-report PDF and ingest it -
    same tail as an upload, just a different source for the PDF bytes."""
    try:
        await _fetch_and_ingest(
            job_id, ticker=ticker, company=company, fiscal_year=fiscal_year, replace=replace
        )
    finally:
        release(ticker)


async def _fetch_and_ingest(
    job_id: str, *, ticker: str, company: str | None, fiscal_year: str | None, replace: bool
) -> None:

    def do_fetch():
        return fetch_filing_pdf(company or ticker, fiscal_year, max_bytes=MAX_UPLOAD_BYTES)

    try:
        db.update_upload_job(job_id, status="running", detail="Searching for the annual report…")
        content, hit = await asyncio.to_thread(do_fetch)
    except FetchError as exc:
        log.info("fetch job %s: %s", job_id, exc)
        db.update_upload_job(job_id, status="error", error=NOT_FOUND_MESSAGE)
        return
    except BaseException:  # noqa: BLE001 - last line for this job
        log.exception("fetch job %s crashed while searching/downloading", job_id)
        db.update_upload_job(job_id, status="error", error=NOT_FOUND_MESSAGE)
        return

    db.update_upload_job(job_id, source_url=hit["url"], detail="Found the report. Indexing it…")
    pdf_path = await asyncio.to_thread(_save_pdf, content, job_id, ticker, "FETCH")
    await _ingest_and_finish(
        job_id, pdf_path, ticker=ticker, company=company, fiscal_year=fiscal_year,
        replace=replace, source="web",
    )
