"""The Planner: a LangGraph pipeline from a question to a finished report.

    START -> route -> gather -> synthesize -> [compare | portfolio] -> finalize -> END

- route: one LLM call resolves the companies (NSE tickers), the mode (single,
  comparison or portfolio) and which specialists each company needs, with a
  reason for every skip. Annual-report analysis is only routed for companies
  whose report is indexed.
- gather: runs the selected specialists with bounded concurrency.
- synthesize: one synthesis call per company over whatever came back.
- compare / portfolio: multi-company only; one structured call over the
  finished per-company reports (portfolio metrics are computed in code).
- finalize: assembles the report, routing rationale and sentiment signals.

Each company gets a complete report of its own before any cross-company step,
so conflicts and caveats stay attributed to the company they belong to.

    from agents.planner import plan_sync
    report = plan_sync("give me a complete research view on TCS")
"""

from agents._base import DEFAULT_MODEL
from agents.planner.cross_company import _extract_field
from agents.planner.graph import _extract_signals, plan, plan_sync
from agents.planner.routing import _route_node

__all__ = ["DEFAULT_MODEL", "plan", "plan_sync", "_extract_field", "_extract_signals", "_route_node"]
