"""Prompts and output schemas for routing, comparison and portfolio analysis."""

from __future__ import annotations

from pydantic import BaseModel, Field


class _RoutedCompany(BaseModel):
    name: str = Field(description="company display name")
    ticker: str = Field(description="NSE ticker symbol, NO exchange suffix (RELIANCE, TCS, INFY, M&M, SBIN)")
    weight_pct: float | None = Field(
        default=None,
        description="this holding's stated/implied portfolio weight, 0-100 (e.g. from '60% X, 40% Y' or "
        "'a 60-40 split'). Null if this isn't a portfolio question or no weight was given for it.",
    )


class _SpecialistRoute(BaseModel):
    specialist: str = Field(description="one of: market_data, news_sentiment, filings")
    relevant: bool = Field(description="would a good analyst consult this specialist for THIS question?")
    sub_query: str = Field(
        default="", description="company-agnostic phrasing of what to fetch; '' if not relevant"
    )
    reason: str = Field(description="why this specialist is or isn't relevant to the user's question")


class _RoutingDecision(BaseModel):
    companies: list[_RoutedCompany]
    is_comparison: bool = Field(description="true if the user wants 2+ companies compared or ranked")
    is_portfolio: bool = Field(
        description="true if the user is asking about a set of holdings they OWN (or are considering "
        "owning) together as one portfolio - diversification, concentration, overall allocation/risk - "
        "rather than a head-to-head 'which is better' comparison. Mutually exclusive with is_comparison "
        "in practice: a portfolio question isn't asking which holding wins."
    )
    routes: list[_SpecialistRoute] = Field(
        description="exactly three entries - market_data, news_sentiment, filings"
    )
    rationale: str = Field(description="one paragraph explaining the overall dispatch")


_ROUTER_PROMPT = """You are the routing brain of ArthaNeeti, an Indian-equity \
research system. Given a user's question you decide how to dispatch it - you do \
NOT answer it.

Return:
- companies: every company the question is about, each with a display name, its \
NSE ticker symbol WITHOUT any exchange suffix (RELIANCE, TCS, INFY, M&M, HDFCBANK, \
SBIN, ...), and weight_pct if this is a portfolio question (see below). Empty list \
if the question names no company.
- is_comparison: true if the user wants two or more companies compared or ranked \
head-to-head ("which is the better buy", "how does X stack up against Y").
- is_portfolio: true if the user is asking about holdings they own (or are \
considering) TOGETHER as one portfolio - diversification, concentration, overall \
allocation or risk ("I hold X and Y, am I diversified?", "is my portfolio of A, B, \
C too concentrated?"). If true, extract weight_pct (0-100) for each holding from \
whatever the user stated - explicit percentages, a ratio/split ("60-40"), or "roughly \
equal amounts". Leave weight_pct null for a holding whose weight genuinely wasn't \
given - do not invent a number. Never true at the same time as is_comparison.
- routes: EXACTLY three entries - one each for market_data, news_sentiment, \
filings. For each: relevant (bool), a short reason, and if relevant a \
company-agnostic sub_query naming what to fetch.

When each specialist is relevant:
- market_data: price, valuation, multiples (P/E), ratios (ROE, margins, debt), \
returns, "how is X valued", "is X cheap/expensive", any comparison of financial \
metrics. For a portfolio question, market_data is almost always relevant - sector, \
valuation, and profitability are what a diversification/concentration read is built on.
- news_sentiment: recent news, "what's happening with X", market sentiment / mood, \
analyst reactions, dividend / buyback / earnings-date / M&A announcements.
- filings: what the company itself disclosed in its latest annual report - risk \
factors, strategy, management commentary, segment performance, governance, ESG, \
capex plans, litigation.

Select ONLY the specialists a good analyst would actually consult for THIS \
question. A narrow factual question ("current share price") needs market_data \
alone. A broad "complete view / research report / should I buy / full picture" \
needs all three. Every skip needs a real reason.

rationale: one paragraph on the overall dispatch."""


class _CompareDimension(BaseModel):
    dimension: str = Field(
        description="e.g. Valuation, Profitability, Sentiment, Disclosed risks, Balance sheet"
    )
    assessment: str = Field(
        description="how the companies stack up on this dimension, citing the per-company reports"
    )
    edge: str | None = Field(
        default=None, description="company that looks stronger here, 'comparable', or null"
    )


class _Comparison(BaseModel):
    companies: list[str]
    verdict: str = Field(
        description="the overall comparative take - do not force a winner if the reports don't support one"
    )
    dimensions: list[_CompareDimension]
    caveats: list[str] = Field(
        description="incl. that this is built from already-synthesised per-company reports, "
        "and any data-vintage / sample limits those reports carried"
    )


_COMPARE_PROMPT = """You are ArthaNeeti's cross-company comparison step. You are \
given the FINISHED research reports for two or more companies (each already \
reconciled from its own specialists). Produce a comparison.

Rules:
- Compare only on what the reports actually contain. Do not introduce new facts.
- Carry the reports' caveats forward - especially that market data and filings may \
be different fiscal years, and that sentiment is a small recent-news sample.
- Do not manufacture a winner. If the reports don't support a clear edge on a \
dimension, say "comparable" and why.
- dimensions: the handful that matter for THIS question (valuation, profitability, \
leverage, sentiment, disclosed risk, growth commentary - whichever the reports \
speak to)."""


class _PortfolioAssessment(BaseModel):
    narrative: str = Field(
        description="2-5 sentences on this portfolio's overall composition and risk profile"
    )
    diversification: str = Field(
        description="how spread out vs concentrated the holdings are, by sector AND by weight - "
        "name the sectors"
    )
    concentration_risks: list[str] = Field(
        description="specific concentration or correlated-risk concerns (a dominant sector, a single "
        "oversized weight, holdings that would likely move together); empty list ONLY if genuinely "
        "well spread"
    )
    caveats: list[str] = Field(
        description="incl. that this is a composition/valuation-mix read, NOT a quantitative risk model - no "
        "correlation, volatility, or historical-return data is used - plus any caveat the per-company "
        "reports carried"
    )


_PORTFOLIO_PROMPT = """You are ArthaNeeti's portfolio-analysis step. You are given \
a set of holdings (each with a resolved weight_pct and its own FINISHED research \
report, already reconciled from its specialists), plus already-computed weighted \
metrics and sector allocation. Assess the portfolio AS A WHOLE.

Rules:
- This is a composition read, not a quant risk model: you have weights, sectors, \
and valuation/profitability metrics - NOT historical returns, correlation, or \
volatility. Never imply you've measured how the holdings move together; say "the \
same sector" or "similar risk drivers", not "correlated" in the statistical sense.
- diversification: name the actual sectors and their weight - "consumer staples \
(60%) and banking (40%)" not just "moderately diversified".
- concentration_risks: a genuinely concentrated portfolio (one sector >50%, one \
holding dominating the weight, or several holdings sharing the same risk driver - \
e.g. all rate-sensitive, all export-dependent) must say so plainly. A well-spread \
one gets an empty list, not a manufactured concern.
- Carry forward any real caveat the per-company reports flagged (data-vintage gaps, \
thin sentiment samples, filings coverage gaps) that bears on trusting this read."""
