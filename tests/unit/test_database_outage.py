"""The API must start and answer while Postgres is unreachable, for example when the project is paused."""

from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

import app.main as app_main
from app import db
from mcp_servers.filings_rag_mcp import db as filings_db


def _unreachable(*_args, **_kwargs):
    raise db.DBError("could not connect to Postgres: secret-host.example")


@pytest.fixture
def outage(monkeypatch: pytest.MonkeyPatch):
    for name in ("init_schema", "fail_stale_jobs", "create_job", "count_jobs_since"):
        monkeypatch.setattr(db, name, _unreachable)
    monkeypatch.setattr(filings_db, "init_schema", lambda: None)
    monkeypatch.setattr(app_main, "_DB_RETRY_SECONDS", 0.05, raising=False)


def test_api_answers_while_the_database_is_down(outage) -> None:
    with TestClient(app_main.app) as client:
        assert client.get("/").status_code == 200
        response = client.post("/research", json={"query": "research TCS"})
    assert response.status_code == 503
    assert "database" in response.json()["detail"]
    assert "secret-host" not in response.text


def test_schema_is_created_when_the_database_returns(outage, monkeypatch: pytest.MonkeyPatch) -> None:
    created = []
    with TestClient(app_main.app):
        assert created == []
        monkeypatch.setattr(db, "fail_stale_jobs", lambda: 0)
        monkeypatch.setattr(db, "init_schema", lambda: created.append(True))
        end = time.monotonic() + 5
        while not created and time.monotonic() < end:
            time.sleep(0.02)
        time.sleep(0.2)
    assert created == [True]
