"""Limits on the public endpoints: client address, follow-ups, uploads, /status."""

from __future__ import annotations

import asyncio
import importlib
import uuid

import httpx
import pytest

import app.main as app_main

JOB = str(uuid.uuid4())
LIMIT_VARS = (
    "MAX_DAILY_JOBS",
    "MAX_DAILY_FOLLOWUPS",
    "IP_THROTTLE_PER_MINUTE",
    "CORS_ALLOWED_ORIGINS",
    "TRUSTED_PROXY_COUNT",
    "CLIENT_IP_HEADER",
    "ADMIN_TOKEN",
)


@pytest.fixture
def load_main(monkeypatch: pytest.MonkeyPatch):
    def _load(**env: str):
        for key in LIMIT_VARS:
            monkeypatch.delenv(key, raising=False)
        for key, value in env.items():
            monkeypatch.setenv(key, value)
        return importlib.reload(app_main)

    yield _load
    monkeypatch.undo()
    importlib.reload(app_main)


def call(main, method: str, path: str, **kwargs) -> httpx.Response:
    async def _go():
        transport = httpx.ASGITransport(app=main.app, client=("10.0.0.9", 1234))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.request(method, path, **kwargs)

    return asyncio.run(_go())


# ---------------------------------------------------------------- follow-ups


def _fake_ask(calls: list):
    async def ask(job_id: str, query: str) -> dict:
        calls.append(query)
        return {"sufficient_data": True, "answer": "ok", "caveat": None}

    return ask


def test_followups_are_throttled_per_client(load_main, monkeypatch) -> None:
    main = load_main(IP_THROTTLE_PER_MINUTE="2")
    calls: list = []
    monkeypatch.setattr(main.followups, "ask", _fake_ask(calls))
    monkeypatch.setattr(main.db, "count_followups_since", lambda _cutoff: 0, raising=False)
    codes = [
        call(main, "POST", f"/research/{JOB}/followups", json={"query": "what was its ROE?"}).status_code
        for _ in range(3)
    ]
    assert codes == [200, 200, 429]
    assert len(calls) == 2


def test_followups_have_a_daily_cap(load_main, monkeypatch) -> None:
    main = load_main(MAX_DAILY_FOLLOWUPS="5")
    calls: list = []
    monkeypatch.setattr(main.followups, "ask", _fake_ask(calls))
    monkeypatch.setattr(main.db, "count_followups_since", lambda _cutoff: 5, raising=False)
    res = call(main, "POST", f"/research/{JOB}/followups", json={"query": "what was its ROE?"})
    assert res.status_code == 429
    assert calls == []


# ---------------------------------------------------------------- client address


def _throttled_codes(main, monkeypatch, headers: list[dict]) -> list[int]:
    monkeypatch.setattr(main.followups, "ask", _fake_ask([]))
    monkeypatch.setattr(main.db, "count_followups_since", lambda _cutoff: 0, raising=False)
    return [
        call(main, "POST", f"/research/{JOB}/followups", json={"query": "x"}, headers=h).status_code
        for h in headers
    ]


def test_forged_forwarded_for_does_not_reset_the_throttle(load_main, monkeypatch) -> None:
    main = load_main(IP_THROTTLE_PER_MINUTE="1")
    headers = [
        {"X-Forwarded-For": "1.1.1.1, 203.0.113.7"},
        {"X-Forwarded-For": "2.2.2.2, 203.0.113.7"},
        {"X-Forwarded-For": "198.51.100.4"},
    ]
    assert _throttled_codes(main, monkeypatch, headers) == [200, 429, 200]


def test_proxy_count_picks_the_entry_from_the_right(load_main, monkeypatch) -> None:
    main = load_main(IP_THROTTLE_PER_MINUTE="1", TRUSTED_PROXY_COUNT="2")
    headers = [
        {"X-Forwarded-For": "1.1.1.1, 203.0.113.7, 104.22.17.40"},
        {"X-Forwarded-For": "2.2.2.2, 203.0.113.7, 104.22.17.41"},
        {"X-Forwarded-For": "198.51.100.4, 104.22.17.40"},
    ]
    assert _throttled_codes(main, monkeypatch, headers) == [200, 429, 200]


def test_forwarded_for_is_ignored_without_a_proxy(load_main, monkeypatch) -> None:
    main = load_main(IP_THROTTLE_PER_MINUTE="1", TRUSTED_PROXY_COUNT="0")
    headers = [{"X-Forwarded-For": "1.1.1.1"}, {"X-Forwarded-For": "2.2.2.2"}]
    assert _throttled_codes(main, monkeypatch, headers) == [200, 429]


def test_named_client_header_wins_over_forwarded_for(load_main, monkeypatch) -> None:
    main = load_main(IP_THROTTLE_PER_MINUTE="1", CLIENT_IP_HEADER="CF-Connecting-IP")
    headers = [
        {"CF-Connecting-IP": "203.0.113.7", "X-Forwarded-For": "1.1.1.1, 104.22.17.40"},
        {"CF-Connecting-IP": "203.0.113.7", "X-Forwarded-For": "2.2.2.2, 104.22.17.41"},
        {"CF-Connecting-IP": "198.51.100.4", "X-Forwarded-For": "2.2.2.2, 104.22.17.41"},
    ]
    assert _throttled_codes(main, monkeypatch, headers) == [200, 429, 200]


def test_idle_addresses_are_forgotten(load_main, monkeypatch) -> None:
    main = load_main(IP_THROTTLE_PER_MINUTE="5")
    clock = [1_000.0]
    monkeypatch.setattr(main.time, "monotonic", lambda: clock[0])
    for n in range(50):
        _throttled_codes(main, monkeypatch, [{"X-Forwarded-For": f"203.0.113.{n}"}])
    assert len(main._ip_hits) == 50
    clock[0] += main._THROTTLE_WINDOW_S + 1
    _throttled_codes(main, monkeypatch, [{"X-Forwarded-For": "198.51.100.4"}])
    assert list(main._ip_hits) == ["198.51.100.4"]


# ---------------------------------------------------------------- uploads


@pytest.fixture
def uploads(load_main, monkeypatch):
    """main with the database, the store and the indexing job replaced; yields
    (main, recorder) where recorder lists the jobs that were started."""

    def _make(existing: tuple[str, ...] = (), **env: str):
        main = load_main(**{"IP_THROTTLE_PER_MINUTE": "100", **env})
        started: list[dict] = []

        async def run(job_id, *args, **kwargs):
            started.append(kwargs)

        monkeypatch.setattr(main.filings, "has_filing", lambda t: t in existing, raising=False)
        monkeypatch.setattr(main.filings, "run_upload_job", run)
        monkeypatch.setattr(main.filings, "run_fetch_job", run)
        monkeypatch.setattr(main.filings, "save_upload", lambda content, job_id, ticker: "saved.pdf")
        monkeypatch.setattr(main.db, "create_upload_job", lambda **kw: JOB)
        monkeypatch.setattr(main.db, "count_jobs_since", lambda _cutoff: 3)
        return main, started

    yield _make


def _upload(main, content: bytes, ticker: str = "ITC", headers: dict | None = None) -> httpx.Response:
    return call(
        main,
        "POST",
        "/filings/upload",
        data={"ticker": ticker},
        headers=headers or {},
        files={"file": ("report.pdf", content, "application/pdf")},
    )


def test_upload_accepts_a_pdf(uploads) -> None:
    main, started = uploads()
    assert _upload(main, b"%PDF-1.7 body").status_code == 202
    assert len(started) == 1


def test_upload_over_the_limit_is_stopped_while_reading(uploads, monkeypatch) -> None:
    main, started = uploads()
    monkeypatch.setattr(main.filings, "MAX_UPLOAD_BYTES", 2 * 1024 * 1024)
    sent = 0

    async def body():
        nonlocal sent
        yield (
            b'--b\r\nContent-Disposition: form-data; name="ticker"\r\n\r\nITC\r\n--b\r\n'
            b'Content-Disposition: form-data; name="file"; filename="r.pdf"\r\n'
            b"Content-Type: application/pdf\r\n\r\n%PDF-"
        )
        for _ in range(64):
            sent += 1
            yield b"0" * (1024 * 1024)
        yield b"\r\n--b--\r\n"

    res = call(
        main,
        "POST",
        "/filings/upload",
        content=body(),
        headers={"Content-Type": "multipart/form-data; boundary=b"},
    )
    assert res.status_code == 413
    assert sent < 10
    assert started == []


def test_upload_with_a_large_declared_length_is_refused(uploads, monkeypatch) -> None:
    main, started = uploads()
    monkeypatch.setattr(main.filings, "MAX_UPLOAD_BYTES", 1024 * 1024)
    assert _upload(main, b"%PDF-" + b"0" * (3 * 1024 * 1024)).status_code == 413
    assert started == []


def test_upload_must_start_like_a_pdf(uploads) -> None:
    main, started = uploads()
    assert _upload(main, b"MZ not a pdf").status_code == 400
    assert _upload(main, b"").status_code == 400
    assert started == []


def test_visitor_cannot_replace_an_existing_report(uploads) -> None:
    main, started = uploads(existing=("TCS",), ADMIN_TOKEN="s3cret")
    assert _upload(main, b"%PDF-1.7", ticker="tcs.ns").status_code == 409
    assert _upload(main, b"%PDF-1.7", ticker="TCS", headers={"X-Admin-Token": "wrong"}).status_code == 403
    assert call(main, "POST", "/filings/fetch", json={"ticker": "TCS"}).status_code == 409
    assert started == []


def test_owner_can_replace_an_existing_report(uploads) -> None:
    main, started = uploads(existing=("TCS",), ADMIN_TOKEN="s3cret")
    res = _upload(main, b"%PDF-1.7", ticker="TCS", headers={"X-Admin-Token": "s3cret"})
    assert res.status_code == 202
    assert started[0]["replace"] is True
    assert started[0]["source"] == "admin"


def test_empty_admin_token_never_matches(uploads) -> None:
    main, _ = uploads(existing=("TCS",))
    assert _upload(main, b"%PDF-1.7", ticker="TCS", headers={"X-Admin-Token": ""}).status_code in (403, 409)


def test_one_indexing_job_per_company_at_a_time(uploads, monkeypatch) -> None:
    main, _ = uploads()
    main.filings.claim("ITC")
    try:
        assert _upload(main, b"%PDF-1.7", ticker="ITC").status_code == 409
    finally:
        main.filings.release("ITC")


def test_filing_jobs_count_against_the_daily_cap(uploads) -> None:
    main, started = uploads(MAX_DAILY_JOBS="3")
    assert _upload(main, b"%PDF-1.7").status_code == 429
    assert call(main, "POST", "/filings/fetch", json={"ticker": "ITC"}).status_code == 429
    assert started == []


# ---------------------------------------------------------------- /status


def _bucket(day_remaining: int, tokens: int | None = None) -> dict:
    return {"day_remaining": day_remaining, "day_tokens_remaining": tokens, "limits": {"rpd": 950}}


@pytest.mark.parametrize(
    ("buckets", "expected"),
    [
        ({}, "available"),
        ({"groq:a": _bucket(10, 5000)}, "available"),
        ({"groq:a": _bucket(0, 5000), "groq:b": _bucket(4, 5000)}, "available"),
        ({"groq:a": _bucket(0, 5000), "generate:b": _bucket(4)}, "busy"),
        ({"groq:a": _bucket(10, 0)}, "busy"),
    ],
)
def test_status_hides_quota_numbers(load_main, monkeypatch, buckets, expected) -> None:
    main = load_main()
    monkeypatch.setattr(main.rl, "snapshot", lambda: buckets)
    assert call(main, "GET", "/status").json() == {"status": expected}


def test_status_is_busy_once_the_daily_cap_is_reached(load_main, monkeypatch) -> None:
    main = load_main(MAX_DAILY_JOBS="3")
    monkeypatch.setattr(main.rl, "snapshot", dict)
    monkeypatch.setattr(main.db, "count_jobs_since", lambda _cutoff: 3)
    assert call(main, "GET", "/status").json() == {"status": "busy"}
