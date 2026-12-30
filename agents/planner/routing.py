"""First node: which companies, which specialists, and why the others are skipped."""

from __future__ import annotations

import asyncio

from agents import _base, filings_agent
from agents._base import DEFAULT_MODEL
from agents.planner.prompts import _ROUTER_PROMPT, _RoutingDecision
from agents.planner.state import SPECIALISTS, PlannerState, _emit

_DEFAULT_SUBQ = {
    "market_data": "current price, valuation multiples and key ratios (ROE, margins, leverage)",
    "news_sentiment": "recent news and current market sentiment",
    "filings": "key risks, strategy and performance disclosed in the latest annual report",
}

# NSE large-caps that never need a yfinance round-trip to confirm. The 10 filings
# companies plus common index names.
_KNOWN_NSE = frozenset(
    {
        "RELIANCE",
        "TCS",
        "M&M",
        "HDFCBANK",
        "ICICIBANK",
        "INFY",
        "LT",
        "BHARTIARTL",
        "HINDUNILVR",
        "SUNPHARMA",
        "SBIN",
        "ITC",
        "KOTAKBANK",
        "AXISBANK",
        "BAJFINANCE",
        "BAJAJFINSV",
        "ASIANPAINT",
        "MARUTI",
        "HCLTECH",
        "WIPRO",
        "TECHM",
        "TITAN",
        "NESTLEIND",
        "ULTRACEMCO",
        "NTPC",
        "POWERGRID",
        "ONGC",
        "COALINDIA",
        "TATAMOTORS",
        "TATASTEEL",
        "JSWSTEEL",
        "ADANIENT",
        "ADANIPORTS",
        "GRASIM",
        "HINDALCO",
        "DRREDDY",
        "CIPLA",
        "DIVISLAB",
        "BRITANNIA",
        "EICHERMOT",
        "HEROMOTOCO",
        "BAJAJ-AUTO",
        "SHREECEM",
        "BPCL",
        "IOC",
        "GAIL",
        "DMART",
        "PIDILITIND",
        "DABUR",
        "GODREJCP",
    }
)


def _norm_ticker(sym: str) -> str:
    t = (sym or "").strip().upper()
    for suf in (".NS", ".BO"):
        if t.endswith(suf):
            t = t[: -len(suf)]
    return t


async def _validate_ticker(base: str) -> tuple[bool, str]:
    """(resolvable, note). Known large-caps pass without a lookup; anything else
    gets one lightweight yfinance existence check."""
    if not base:
        return False, "routing proposed no ticker"
    if base in _KNOWN_NSE:
        return True, "known NSE large-cap (no lookup needed)"

    def _check() -> float | None:
        try:
            import yfinance as yf

            fi = yf.Ticker(f"{base}.NS").fast_info
            for key in ("last_price", "lastPrice", "previous_close", "previousClose"):
                try:
                    v = fi[key]
                except Exception:  # noqa: BLE001
                    v = getattr(fi, key, None)
                if isinstance(v, (int, float)) and v > 0:
                    return float(v)
        except Exception:  # noqa: BLE001 - yfinance throws a grab-bag
            return None
        return None

    try:
        price = await asyncio.wait_for(asyncio.to_thread(_check), timeout=20.0)
    except (TimeoutError, Exception):  # noqa: BLE001
        price = None
    if price:
        return True, f"confirmed on yfinance (last/prev price {price})"
    return False, f"'{base}.NS' returned no market data from yfinance"


async def _route_node(state: PlannerState) -> dict:
    query = state["query"]
    model_name = state.get("model_name", DEFAULT_MODEL)
    model = _base.make_model(model_name)

    decision: _RoutingDecision = await model.with_structured_output(_RoutingDecision).ainvoke(
        [_base.SystemMessage(_ROUTER_PROMPT), _base.HumanMessage(query)]
    )
    if isinstance(decision, dict):
        decision = _RoutingDecision(**decision)

    # Read fresh each route call (not a module-level import) so a filing
    # uploaded/auto-fetched mid-session is in scope without a restart.
    INGESTED_TICKERS = filings_agent.ingested_tickers()
    routes = {r.specialist: r for r in decision.routes if r.specialist in SPECIALISTS}
    trace: list[str] = [f"routing query: {query!r}", f"LLM rationale: {decision.rationale}"]

    companies_out: list[dict] = []
    plan: dict[str, dict[str, str]] = {}
    for rc in decision.companies:
        base = _norm_ticker(rc.ticker)
        resolvable, note = await _validate_ticker(base)
        in_corpus = base in INGESTED_TICKERS
        # The same decision the trace lines narrate, kept structured for the UI.
        specialist_decisions: list[dict] = []
        companies_out.append(
            {
                "name": rc.name,
                "ticker": base,
                "nse_symbol": f"{base}.NS" if base else None,
                "resolvable": resolvable,
                "resolution_note": note,
                "in_filings_corpus": in_corpus,
                "specialists": specialist_decisions,
                "weight_pct": rc.weight_pct,
            }
        )
        trace.append(
            f"company {rc.name!r} -> {base}.NS: "
            f"{'RESOLVABLE' if resolvable else 'NOT resolvable'} ({note}); "
            f"{'in' if in_corpus else 'NOT in'} filings corpus"
        )
        if not resolvable and not in_corpus:
            trace.append(f"  -> {rc.name}: no usable data source (no ticker, no filing) - dropped")
            continue

        per: dict[str, str] = {}
        for sp in SPECIALISTS:
            r = routes.get(sp)
            if r is None or not r.relevant:
                reason = r.reason if r else "no route returned"
                specialist_decisions.append({"specialist": sp, "selected": False, "reason": reason})
                trace.append(f"  -> {base}: skip {sp} - {reason}")
                continue
            if sp == "market_data" and not resolvable:
                reason = "ticker not resolvable on yfinance"
                specialist_decisions.append({"specialist": sp, "selected": False, "reason": reason})
                trace.append(f"  -> {base}: skip market_data - {reason}")
                continue
            if sp == "filings" and not in_corpus:
                reason = (
                    f"not one of the {len(INGESTED_TICKERS)} ingested annual reports "
                    f"({', '.join(INGESTED_TICKERS)})"
                )
                specialist_decisions.append({"specialist": sp, "selected": False, "reason": reason})
                trace.append(f"  -> {base}: skip filings - {reason}")
                continue
            per[sp] = (r.sub_query or "").strip() or _DEFAULT_SUBQ[sp]
            specialist_decisions.append({"specialist": sp, "selected": True, "reason": r.reason})
            trace.append(f"  -> {base}: call {sp} - {r.reason}")
        if per:
            plan[base] = per
        else:
            trace.append(f"  -> {base}: no applicable specialists, nothing to run")

    mode = "multi" if len(plan) >= 2 else ("single" if len(plan) == 1 else "none")
    selected = sorted({sp for per in plan.values() for sp in per})

    weights_note: str | None = None
    if decision.is_portfolio and mode == "multi":
        # Only holdings that actually made it into the plan count toward
        # portfolio weight - a dropped/unresolvable company isn't part of it.
        held = [c for c in companies_out if c["ticker"] in plan]
        given = [c["weight_pct"] for c in held if c["weight_pct"] is not None]
        if len(given) == len(held) and sum(given) > 0:
            total = sum(given)
            for c in held:
                c["weight_pct"] = round(c["weight_pct"] / total * 100, 2)
            weights_note = f"weights as given, normalized to sum to 100 (raw sum was {total:.1f})"
        else:
            # Any missing weight -> equal-weight the whole set, rather than mix
            # given and defaulted values (which would misrepresent the mix).
            eq = round(100 / len(held), 2)
            for c in held:
                c["weight_pct"] = eq
            weights_note = (
                "not fully specified - treated as equal-weighted"
                if given
                else "not specified - treated as equal-weighted"
            )
        weights_desc = ", ".join(f"{c['ticker']}={c['weight_pct']}%" for c in held)
        trace.append(f"portfolio weights: {weights_note} ({weights_desc})")

    skipped: list[dict] = []
    for sp in SPECIALISTS:
        if sp in selected:
            continue
        r = routes.get(sp)
        if r is None:
            skipped.append({"specialist": sp, "reason": "router returned no route for it"})
        elif not r.relevant:
            skipped.append({"specialist": sp, "reason": r.reason or "not relevant to this query"})
        else:  # relevant, but filtered for every company
            why = []
            if sp == "filings":
                bad = [c["ticker"] for c in companies_out if not c["in_filings_corpus"]]
                if bad:
                    why.append(f"none of {bad} are in the {len(INGESTED_TICKERS)}-company filings corpus")
            if sp == "market_data":
                bad = [c["ticker"] for c in companies_out if not c["resolvable"]]
                if bad:
                    why.append(f"tickers not resolvable on yfinance: {bad}")
            skipped.append({"specialist": sp, "reason": "; ".join(why) or "filtered out during routing"})

    routing = {
        "companies_identified": [
            {
                k: c[k]
                for k in (
                    "name",
                    "ticker",
                    "resolvable",
                    "resolution_note",
                    "in_filings_corpus",
                    "specialists",
                    "weight_pct",
                )
            }
            for c in companies_out
        ],
        "is_comparison": decision.is_comparison,
        "is_portfolio": decision.is_portfolio,
        "weights_note": weights_note,
        "mode": mode,
        "specialists_selected": selected,
        "specialists_skipped": skipped,
        "sub_queries": plan,
        "rationale": decision.rationale,
    }
    note = f"route: {len(companies_out)} company(ies), mode={mode}, specialists={selected or 'none'}"
    # push routing out immediately - the frontend shows the decision before the
    # (slow) specialist phase even starts.
    _emit(routing=routing, routing_trace=trace, companies=companies_out, mode=mode)
    return {
        "routing": routing,
        "companies": companies_out,
        "mode": mode,
        "plan": plan,
        "routing_trace": trace,
        "graph_path": [note],
    }


def _after_route(state: PlannerState) -> str:
    return "gather" if state.get("plan") else "finalize"
