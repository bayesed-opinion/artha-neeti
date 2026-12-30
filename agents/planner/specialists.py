"""Nodes that run the specialist agents and merge their output per company."""

from __future__ import annotations

import asyncio

from agents import _base, filings_agent, market_data_agent, news_sentiment_agent, synthesis_agent
from agents._base import DEFAULT_MODEL
from agents.planner.state import PlannerState, _concurrency, _deep, _emit

_RUNNERS = {
    "market_data": market_data_agent.run,
    "news_sentiment": news_sentiment_agent.run,
    "filings": filings_agent.run,
}


async def _gather_node(state: PlannerState) -> dict:
    plan: dict = state["plan"]
    model_name = state.get("model_name", DEFAULT_MODEL)
    names = {c["ticker"]: c["name"] for c in state.get("companies", [])}
    n = _concurrency(multi=len(plan) >= 2)
    sem = asyncio.Semaphore(n)

    outputs: dict[str, dict] = {}
    # seed every planned (company, specialist) cell as 'pending' and push it, so a
    # polling client sees the shape up front and each cell then flips to ok/error.
    status: dict[str, dict] = {t: {sp: "pending" for sp in per} for t, per in plan.items()}
    _emit(specialist_status=_deep(status))

    async def _one(ticker: str, specialist: str, sub_query: str) -> None:
        company = names.get(ticker, ticker)
        full_q = f"{company} ({ticker}.NS): {sub_query}"

        def stage(msg: str) -> None:
            # Per-step status text while the specialist runs ("calling get_quote...").
            status[ticker][specialist] = msg
            _emit(specialist_status=_deep(status))

        async with sem:
            try:
                out = await _RUNNERS[specialist](full_q, model_name=model_name, on_stage=stage)
            except BaseException as exc:  # noqa: BLE001
                flat = _base.flatten_exc(exc)
                head = flat[0] if flat else exc
                out = {"error": f"{type(head).__name__}: {head}", "query": full_q}
        outputs.setdefault(ticker, {})[specialist] = out
        status[ticker][specialist] = (
            "ok" if isinstance(out, dict) and "error" not in out else f"error: {str(out.get('error'))[:140]}"
        )
        _emit(specialist_status=_deep(status))

    tasks = [_one(t, sp, q) for t, per in plan.items() for sp, q in per.items()]
    await asyncio.gather(*tasks)

    ok = sum(1 for per in status.values() for v in per.values() if v == "ok")
    total = sum(len(per) for per in status.values())
    return {
        "specialist_outputs": outputs,
        "specialist_status": status,
        "graph_path": [f"gather: {ok}/{total} specialist calls ok (concurrency={n})"],
    }


async def _synthesize_node(state: PlannerState) -> dict:
    model_name = state.get("model_name", DEFAULT_MODEL)
    names = {c["ticker"]: c["name"] for c in state.get("companies", [])}
    outputs: dict = state.get("specialist_outputs", {})
    sem = asyncio.Semaphore(_concurrency(multi=len(outputs) >= 2))
    reports: dict[str, dict] = {}

    async def _one(ticker: str, specialist_outputs: dict) -> None:
        company = names.get(ticker, ticker)
        sq = (
            f"Give an overall research view on {company}: reconcile its fundamentals, "
            f"recent sentiment and disclosed risks into one picture, surfacing any tension."
        )
        async with sem:
            try:
                reports[ticker] = await synthesis_agent.synthesize(
                    sq, specialist_outputs, model_name=model_name
                )
            except BaseException as exc:  # noqa: BLE001 - synthesize has its own guard; this is belt-and-suspenders
                flat = _base.flatten_exc(exc)
                head = flat[0] if flat else exc
                reports[ticker] = {"query": sq, "error": f"{type(head).__name__}: {head}"}

    await asyncio.gather(*(_one(t, o) for t, o in outputs.items()))
    ok = sum(1 for r in reports.values() if "error" not in r)
    return {"reports": reports, "graph_path": [f"synthesize: {ok}/{len(reports)} per-company reports built"]}


def _after_synth(state: PlannerState) -> str:
    good = [t for t, r in state.get("reports", {}).items() if "error" not in r]
    if state.get("mode") == "multi" and len(good) >= 2:
        return "portfolio" if state.get("routing", {}).get("is_portfolio") else "compare"
    return "finalize"
