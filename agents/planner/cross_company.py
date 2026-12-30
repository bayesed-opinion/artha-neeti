"""Nodes for several companies: comparison, and portfolio metrics and assessment."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from agents import _base
from agents._base import DEFAULT_MODEL
from agents.planner.prompts import _COMPARE_PROMPT, _PORTFOLIO_PROMPT, _Comparison, _PortfolioAssessment
from agents.planner.state import PlannerState
from mcp_servers.market_data_mcp import market_data as md

log = logging.getLogger(__name__)


async def _compare_node(state: PlannerState) -> dict:
    model_name = state.get("model_name", DEFAULT_MODEL)
    names = {c["ticker"]: c["name"] for c in state.get("companies", [])}
    reports: dict = state.get("reports", {})

    digest = []
    for ticker, r in reports.items():
        if "error" in r:
            continue
        digest.append(
            {
                "company": names.get(ticker, ticker),
                "ticker": ticker,
                "executive_summary": r.get("executive_summary"),
                "claims": list(r.get("sources_by_claim", {}).keys()),
                "conflicts_flagged": r.get("conflicts_flagged"),
                "overall_caveats": r.get("overall_caveats"),
                "sections": r.get("sections"),
            }
        )
    if len(digest) < 2:
        return {"graph_path": ["compare: skipped (fewer than 2 usable reports)"]}

    model = _base.make_model(model_name)
    try:
        comp: _Comparison = await model.with_structured_output(_Comparison).ainvoke(
            [
                _base.SystemMessage(_COMPARE_PROMPT),
                _base.HumanMessage(
                    f"ORIGINAL USER QUERY:\n{state['query']}\n\n"
                    f"PER-COMPANY REPORTS (JSON):\n{_base.prompt_json(digest)}"
                ),
            ]
        )
    except Exception as exc:  # noqa: BLE001 - the per-company reports still stand
        log.warning("comparison step failed: %s", _base.describe_error(exc))
        return {
            "errors": [f"comparison: {_base.describe_error(exc)}"],
            "graph_path": ["compare: failed, per-company reports kept"],
        }
    if isinstance(comp, dict):
        comp = _Comparison(**comp)
    return {
        "comparison": {
            "companies": comp.companies,
            "verdict": comp.verdict,
            "dimensions": [d.model_dump() for d in comp.dimensions],
            "caveats": comp.caveats,
        },
        "graph_path": [f"compare: {len(digest)} reports, {len(comp.dimensions)} dimensions"],
    }


def _extract_field(raw_data: dict | None, key: str, types: tuple, ticker: str | None = None) -> Any:
    """First top-level `key` across one specialist's tool results. With `ticker`,
    results about another company are skipped: the agent may look up a peer, and
    raw_data keeps only the last call per tool."""
    want = md.normalize_ticker(ticker) if ticker else None
    for result in (raw_data or {}).values():
        if not isinstance(result, dict) or not isinstance(result.get(key), types):
            continue
        if want and result.get("ticker") and str(result["ticker"]).upper() != want:
            continue
        return result[key]
    return None


def _fetch_metrics(ticker: str) -> dict:
    """Fundamentals and ratios straight from the market-data functions (no LLM)."""
    out = {}
    for name, fn in (("fundamentals", md.get_fundamentals), ("ratios", md.get_ratios)):
        try:
            out[name] = fn(ticker)
        except Exception:  # noqa: BLE001 - a missing metric is reported, not fatal
            log.warning("portfolio: %s(%s) failed", name, ticker, exc_info=True)
    return out


def _weighted_avg(rows: list[dict], weight_key: str, value_key: str) -> float | None:
    pts = [(r[weight_key], r[value_key]) for r in rows if isinstance(r.get(value_key), (int, float))]
    wsum = sum(w for w, _ in pts)
    return round(sum(w * v for w, v in pts) / wsum, 2) if wsum else None


async def _portfolio_node(state: PlannerState) -> dict:
    model_name = state.get("model_name", DEFAULT_MODEL)
    reports: dict = state.get("reports", {})
    specialist_outputs: dict = state.get("specialist_outputs", {})
    companies = {c["ticker"]: c for c in state.get("companies", [])}

    holdings = [
        {
            "ticker": t,
            "name": companies.get(t, {}).get("name", t),
            "weight_pct": companies.get(t, {}).get("weight_pct"),
        }
        for t in reports
        if "error" not in reports[t] and companies.get(t, {}).get("weight_pct") is not None
    ]
    if len(holdings) < 2:
        return {"graph_path": ["portfolio: skipped (fewer than 2 weighted, usable holdings)"]}

    metrics_missing: list[str] = []
    fields = (
        ("sector", (str,)),
        ("pe_ratio", (int, float)),
        ("roe", (int, float)),
        ("dividend_yield_pct", (int, float)),
    )
    for h in holdings:
        md_raw = ((specialist_outputs.get(h["ticker"]) or {}).get("market_data") or {}).get("raw_data")
        values = {key: _extract_field(md_raw, key, types, h["ticker"]) for key, types in fields}
        if any(v is None for v in values.values()):
            direct = await asyncio.to_thread(_fetch_metrics, h["ticker"])
            for key, types in fields:
                if values[key] is None:
                    values[key] = _extract_field(direct, key, types, h["ticker"])
        h["sector"], h["pe_ratio"], h["dividend_yield_pct"] = (
            values["sector"],
            values["pe_ratio"],
            values["dividend_yield_pct"],
        )
        # get_ratios reports roe as a fraction; dividend_yield_pct is already a percentage.
        h["roe"] = round(values["roe"] * 100, 2) if values["roe"] is not None else None
        if all(values[k] is None for k in ("pe_ratio", "roe", "dividend_yield_pct")):
            metrics_missing.append(h["ticker"])

    sector_allocation: dict[str, float] = {}
    for h in holdings:
        if h["sector"]:
            sector_allocation[h["sector"]] = round(sector_allocation.get(h["sector"], 0) + h["weight_pct"], 2)

    computed = {
        "holdings": [
            {
                "ticker": h["ticker"],
                "name": h["name"],
                "weight_pct": h["weight_pct"],
                "sector": h["sector"],
                "pe_ratio": h["pe_ratio"],
                "roe": h["roe"],
                "dividend_yield_pct": h["dividend_yield_pct"],
            }
            for h in holdings
        ],
        "weighted_pe_ratio": _weighted_avg(holdings, "weight_pct", "pe_ratio"),
        "weighted_roe": _weighted_avg(holdings, "weight_pct", "roe"),
        "weighted_dividend_yield_pct": _weighted_avg(holdings, "weight_pct", "dividend_yield_pct"),
        "sector_allocation_pct": sector_allocation,
        "metrics_unavailable_for": metrics_missing,
    }

    digest = [
        {
            "ticker": h["ticker"],
            "weight_pct": h["weight_pct"],
            "executive_summary": reports[h["ticker"]].get("executive_summary"),
            "overall_caveats": reports[h["ticker"]].get("overall_caveats"),
            "conflicts_flagged": reports[h["ticker"]].get("conflicts_flagged"),
        }
        for h in holdings
    ]

    model = _base.make_model(model_name)
    try:
        assessment: _PortfolioAssessment = await model.with_structured_output(_PortfolioAssessment).ainvoke(
            [
                _base.SystemMessage(_PORTFOLIO_PROMPT),
                _base.HumanMessage(
                    f"ORIGINAL USER QUERY:\n{state['query']}\n\n"
                    "COMPUTED WEIGHTED METRICS + SECTOR ALLOCATION (JSON):\n"
                    f"{_base.prompt_json(computed)}\n\n"
                    f"PER-HOLDING REPORTS (JSON):\n{_base.prompt_json(digest)}"
                ),
            ]
        )
    except Exception as exc:  # noqa: BLE001 - the computed metrics still stand
        log.warning("portfolio assessment failed: %s", _base.describe_error(exc))
        return {
            "portfolio": {
                **computed,
                "narrative": None,
                "diversification": None,
                "concentration_risks": [],
                "caveats": [
                    "The written portfolio assessment could not be generated in this run; "
                    "the weights, metrics and sector allocation above are complete."
                ],
            },
            "errors": [f"portfolio: {_base.describe_error(exc)}"],
            "graph_path": ["portfolio: metrics computed, written assessment failed"],
        }
    if isinstance(assessment, dict):
        assessment = _PortfolioAssessment(**assessment)

    return {
        "portfolio": {
            **computed,
            "narrative": assessment.narrative,
            "diversification": assessment.diversification,
            "concentration_risks": assessment.concentration_risks,
            "caveats": assessment.caveats,
        },
        "graph_path": [
            f"portfolio: {len(holdings)} holdings, "
            f"{len(sector_allocation)} sector(s), {len(assessment.concentration_risks)} concern(s)"
        ],
    }
