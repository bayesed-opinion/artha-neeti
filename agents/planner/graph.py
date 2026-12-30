"""Final node, graph wiring and the entry points."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

from langgraph.graph import END, START, StateGraph

from agents import _base
from agents._base import DEFAULT_MODEL
from agents.planner.cross_company import _compare_node, _portfolio_node
from agents.planner.routing import _after_route, _route_node
from agents.planner.specialists import _after_synth, _gather_node, _synthesize_node
from agents.planner.state import PlannerState, _progress_cb
from mcp_servers.research_mcp import research

_SIGNAL_ARTICLE_KEYS = ("title", "url", "published_date", "label", "score", "mentions_company")


def _about_company(result: dict, ticker: str) -> bool:
    """Whether an aggregate sentiment result was requested for `ticker`."""
    base = ticker.upper().removesuffix(".NS").removesuffix(".BO")
    expected_name = research._resolve_name(base).lower()
    requested = str(result.get("input") or "").strip()
    if (
        requested.upper().removesuffix(".NS").removesuffix(".BO") == base
        or requested.lower() == expected_name
    ):
        return True
    return str(result.get("company") or "").lower() == expected_name


def _extract_signals(state: PlannerState) -> dict:
    """Structured sentiment per company, lifted from the news specialist's tool
    results so the API can chart it without another LLM call."""
    signals: dict = {}
    for ticker, per in (state.get("specialist_outputs") or {}).items():
        raw = ((per or {}).get("news_sentiment") or {}).get("raw_data") or {}
        # Only a result about this company: the agent may also have looked up a peer.
        agg = next(
            (
                r
                for r in raw.values()
                if isinstance(r, dict) and isinstance(r.get("breakdown"), dict) and _about_company(r, ticker)
            ),
            None,
        )
        if not agg:
            continue
        signals[ticker] = {
            "sentiment": {
                "overall": agg.get("overall"),
                "breakdown": agg.get("breakdown"),
                "breakdown_on_company": agg.get("breakdown_on_company"),
                "article_count": agg.get("article_count"),
                "articles": [
                    {k: a.get(k) for k in _SIGNAL_ARTICLE_KEYS}
                    for a in agg.get("articles") or []
                    if isinstance(a, dict)
                ],
                "as_of": agg.get("as_of"),
            }
        }
    return signals


def _finalize_node(state: PlannerState) -> dict:
    final = {
        "signals": _extract_signals(state),
        "query": state["query"],
        "mode": state.get("mode", "none"),
        "companies": state.get("companies", []),
        "routing": state.get("routing", {}),
        "routing_trace": state.get("routing_trace", []),
        "reports": state.get("reports", {}),
        "comparison": state.get("comparison"),
        "portfolio": state.get("portfolio"),
        "specialist_status": state.get("specialist_status", {}),
        "graph_path": state.get("graph_path", []) + ["finalize"],
        "errors": state.get("errors", []),
        "model": state.get("model_name", DEFAULT_MODEL),
    }
    if state.get("mode") == "none":
        final["note"] = (
            "No NSE-listed company could be identified in this question, so no research was run. "
            "Try naming the company or its NSE ticker."
        )
    return {"final": final, "graph_path": ["finalize"]}


def _build_graph():
    g = StateGraph(PlannerState)
    g.add_node("route", _route_node)
    g.add_node("gather", _gather_node)
    g.add_node("synthesize", _synthesize_node)
    g.add_node("compare", _compare_node)
    g.add_node("portfolio", _portfolio_node)
    g.add_node("finalize", _finalize_node)

    g.add_edge(START, "route")
    g.add_conditional_edges("route", _after_route, {"gather": "gather", "finalize": "finalize"})
    g.add_edge("gather", "synthesize")
    g.add_conditional_edges(
        "synthesize", _after_synth, {"compare": "compare", "portfolio": "portfolio", "finalize": "finalize"}
    )
    g.add_edge("compare", "finalize")
    g.add_edge("portfolio", "finalize")
    g.add_edge("finalize", END)
    return g.compile()


_GRAPH = _build_graph()


async def plan(
    query: str,
    *,
    model_name: str = DEFAULT_MODEL,
    on_progress: Callable[[dict], None] | None = None,
) -> dict:
    """Run the pipeline and return the final report.

    ``on_progress`` receives state fragments as the graph advances: routing when
    it lands, then ``specialist_status`` as each specialist moves.
    """
    if not query or not query.strip():
        return {"query": query, "error": "query is empty."}
    token = _progress_cb.set(on_progress) if on_progress is not None else None
    try:
        state = await _GRAPH.ainvoke(
            {"query": query.strip(), "model_name": model_name, "graph_path": [], "errors": []},
            config={"recursion_limit": 25},
        )
    except BaseException as exc:  # noqa: BLE001
        return {"query": query, "error": _base.describe_error(exc)}
    finally:
        if token is not None:
            _progress_cb.reset(token)
    return state.get("final") or {"query": query, "error": "planner produced no final report"}


def plan_sync(query: str, *, model_name: str = DEFAULT_MODEL) -> dict:
    """Blocking wrapper around :func:`plan`."""
    return asyncio.run(plan(query, model_name=model_name))
