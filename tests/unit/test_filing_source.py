"""A report added by a visitor is labelled wherever it is cited."""

from __future__ import annotations

import asyncio

import pytest

from agents import filings_agent, synthesis_agent

LABEL = "uploaded by a visitor"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("filings (FY2024-25, p.12)", f"filings (FY2024-25, p.12, {LABEL})"),
        ("filings p.12", f"filings p.12 ({LABEL})"),
        ("filings", f"filings ({LABEL})"),
        ("market_data (as_of 2026-01-01)", "market_data (as_of 2026-01-01)"),
    ],
)
def test_only_annual_report_citations_are_labelled(source: str, expected: str) -> None:
    assert synthesis_agent._mark_filing_source(source, LABEL) == expected
    assert synthesis_agent._mark_filing_source(source, None) == source


def _synthesize(monkeypatch, filing_source: str | None) -> dict:
    call = {"tool": "search_filing", "args": {}, "result": {"ticker": "ITC", "filing_source": filing_source}}
    filings = {
        "ticker": "ITC",
        "summary": "s",
        "findings": ["f"],
        "caveats": [],
        "provenance": filings_agent._collect_provenance([call]),
    }

    async def fake(*_args):
        return synthesis_agent._SynthesisReport.model_construct(
            companies=["ITC"],
            executive_summary="s",
            market_data_section="",
            news_sentiment_section="",
            filings_section="f",
            conflicts_flagged=[],
            overall_caveats=["c"],
            missing_data=[],
            key_claims=[
                synthesis_agent._SynthesisReport.model_fields["key_claims"]
                .annotation.__args__[0]
                .model_construct(claim="Risk", sources="filings (p.12), market_data", caveat=None)
            ],
        )

    monkeypatch.setattr(synthesis_agent, "_run_synthesis", fake)
    monkeypatch.setattr(synthesis_agent._base, "make_model", lambda *a, **k: None)
    return asyncio.run(synthesis_agent.synthesize("q", {"filings": filings}))


def test_visitor_report_is_marked_in_the_finished_report(monkeypatch) -> None:
    report = _synthesize(monkeypatch, LABEL)
    assert report["sources_by_claim"]["Risk"]["sources"] == [f"filings (p.12, {LABEL})", "market_data"]
    assert any(LABEL in c for c in report["overall_caveats"])


def test_seeded_report_is_not_marked(monkeypatch) -> None:
    report = _synthesize(monkeypatch, None)
    assert report["sources_by_claim"]["Risk"]["sources"] == ["filings (p.12)", "market_data"]
    assert report["overall_caveats"] == ["c"]
