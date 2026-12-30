"""State passed between the graph nodes, progress reporting and concurrency."""

from __future__ import annotations

import contextvars
import operator
import os
from collections.abc import Callable
from typing import Annotated, Any, TypedDict


def _concurrency(multi: bool = False) -> int:
    """Specialist agents allowed to run at once. PLANNER_MAX_CONCURRENCY wins;
    otherwise 2 for one company and 1 for several, since a multi-company run
    fans out to up to six agents sharing one free-tier Groq budget."""
    env = os.environ.get("PLANNER_MAX_CONCURRENCY")
    if env is not None:
        return max(1, int(env))
    return 1 if multi else 2


# Progress callback for the current plan() call (a ContextVar so concurrent runs
# stay isolated). Nodes push state fragments through it; failures are ignored.
_progress_cb: contextvars.ContextVar[Callable[[dict], None] | None] = contextvars.ContextVar(
    "planner_progress_cb", default=None
)


def _emit(**fields: Any) -> None:
    cb = _progress_cb.get()
    if cb is None:
        return
    try:
        cb(fields)
    except Exception:  # noqa: BLE001 - progress reporting must never break the graph
        pass


def _deep(status: dict) -> dict:
    """Snapshot the 2-level specialist_status dict so a later mutation can't race
    a callback that hasn't finished with it."""
    return {t: dict(per) for t, per in status.items()}


SPECIALISTS = ("market_data", "news_sentiment", "filings")


class PlannerState(TypedDict, total=False):
    query: str
    model_name: str
    # routing
    routing: dict
    companies: list[dict]
    mode: str  # "single" | "multi" | "none"
    plan: dict  # {ticker: {specialist: sub_query}}
    routing_trace: list[str]
    # execution
    specialist_outputs: dict  # {ticker: {specialist: output_dict}}
    specialist_status: dict  # {ticker: {specialist: "ok" | "error: ..."}}
    reports: dict  # {ticker: synthesis report}
    comparison: dict
    portfolio: dict
    # transparency
    graph_path: Annotated[list[str], operator.add]
    errors: Annotated[list[str], operator.add]
    final: dict
