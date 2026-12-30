"""The sections of a report, each returned as a list of flowables."""

from __future__ import annotations

import re

from reportlab.lib.units import mm
from reportlab.platypus import CondPageBreak, KeepTogether, Spacer, Table, TableStyle

from app.report_pdf.charts import (
    _legend,
    financials_chart,
    hbar_chart,
    margin_trend_chart,
    price_chart,
    relative_chart,
    returns_chart,
    sentiment_bar,
)
from app.report_pdf.layout import (
    _data_table,
    _describe_source,
    _figure,
    _figure_row,
    _join_source_fragments,
    _kpi_grid,
    _Rule,
)
from app.report_pdf.text import (
    P,
    _bullets,
    _num,
    _paragraphs,
    _plain,
    fmt_date,
    fmt_money,
    fmt_pct,
    fmt_price,
    fmt_unit,
    fmt_x,
)
from app.report_pdf.theme import (
    _LEGACY_UNAVAILABLE,
    CATEGORICAL,
    CONTENT_W,
    GUTTER,
    RULE,
    SENTIMENT,
    SINGLE,
    SPECIALIST_LABEL,
)


def _company_name(ticker: str, report: dict, pack: dict | None) -> str:
    if pack and pack.get("name"):
        return pack["name"]
    names = (report or {}).get("companies") or []
    name = names[0] if names else ticker
    return re.sub(r"\s*\([A-Z0-9&.\-]+\)\s*$", "", name) or ticker


def _kpis(pack: dict) -> list[tuple[str, str]]:
    k = pack.get("kpis") or {}
    cur = pack.get("currency")
    lo, hi = k.get("week52_low"), k.get("week52_high")
    week52 = f"{lo:,.0f} – {hi:,.0f}" if _num(lo) and _num(hi) else "—"
    return [
        ("Share price", fmt_price(k.get("price"), cur)),
        ("Market cap", fmt_money(k.get("market_cap"), cur)),
        ("P/E (TTM)", fmt_x(k.get("pe_ratio"))),
        ("Forward P/E", fmt_x(k.get("forward_pe"))),
        ("EPS (TTM)", fmt_price(k.get("eps_ttm"), cur)),
        ("Dividend yield", fmt_pct(k.get("dividend_yield_pct"), digits=2)),
        ("52-week range", week52),
        ("Return on equity", fmt_pct(k.get("roe"))),
        ("Return on assets", fmt_pct(k.get("roa"))),
        ("Debt to equity", fmt_x(k.get("debt_to_equity"), 2)),
        ("Current ratio", fmt_x(k.get("current_ratio"), 2)),
        ("1-year return", fmt_pct((pack.get("returns") or {}).get("1Y"), signed=True)),
    ]


def _company_charts(pack: dict) -> list:
    story: list = []
    cur = pack.get("currency")
    history = pack.get("price_history") or []
    fin = pack.get("financials") or []
    k = pack.get("kpis") or {}

    if history:
        closes = [r["close"] for r in history if _num(r.get("close"))]
        sub = f"Daily close, {fmt_date(history[0].get('date'))} to {fmt_date(history[-1].get('date'))}"
        if _num(k.get("week52_low")) and _num(k.get("week52_high")):
            sub += (
                f"  ·  52-week range {fmt_price(k['week52_low'], cur)} – {fmt_price(k['week52_high'], cur)}"
            )
        elif closes:
            sub += f"  ·  last {fmt_price(closes[-1], cur)}"
        story += _figure_row(_figure("Share price", sub, price_chart(history, cur)), None)

    growth = None
    revs = [r for r in fin if _num(r.get("revenue")) and r["revenue"] > 0]
    if len(revs) >= 2:
        growth = ((revs[-1]["revenue"] / revs[0]["revenue"]) ** (1 / (len(revs) - 1)) - 1) * 100
    story += _figure_row(
        _figure(
            "Price returns",
            "Change in share price over each period",
            returns_chart(pack.get("returns") or {}),
        ),
        _figure(
            "Revenue and net profit",
            "₹ crore, annual" + (f"  ·  revenue CAGR {fmt_pct(growth)}" if growth is not None else ""),
            financials_chart(fin),
            _legend([("Revenue", CATEGORICAL[0]), ("Net profit", CATEGORICAL[1])]),
        ),
    )

    m = pack.get("margins") or {}
    profile = [
        (label, m.get(key), SINGLE)
        for key, label in (
            ("gross", "Gross"),
            ("ebitda", "EBITDA"),
            ("operating", "Operating"),
            ("net", "Net"),
        )
    ]
    story += _figure_row(
        _figure(
            "Margin trend",
            "Share of revenue, annual",
            margin_trend_chart(fin),
            _legend([("Operating margin", CATEGORICAL[0]), ("Net margin", CATEGORICAL[1])], line=True),
        ),
        _figure("Profitability", "Latest reported margins", hbar_chart(profile, fmt_pct)),
    )

    senti = pack.get("sentiment")
    if senti and senti.get("breakdown"):
        story += _sentiment_block(senti)
    return story


def _sentiment_block(senti: dict) -> list:
    b = senti["breakdown"]
    total = sum(b.get(k) or 0 for k in ("positive", "neutral", "negative"))
    sub = f"{total} recent article{'s' if total != 1 else ''}"
    if senti.get("as_of"):
        sub += f"  ·  as of {fmt_date(senti['as_of'])}"
    legend = _legend(
        [(f"{k.capitalize()} ({b.get(k) or 0})", SENTIMENT[k]) for k in ("positive", "neutral", "negative")]
    )
    parts = _figure("News sentiment", sub, sentiment_bar(b), legend) or []
    articles = (senti.get("articles") or [])[:6]
    if articles:
        rows = [
            [
                (a.get("label") or "neutral").capitalize(),
                a.get("title") or "",
                fmt_date(a.get("published_date")),
            ]
            for a in articles
        ]
        parts += [
            Spacer(1, 8),
            _data_table(["Tone", "Headline", "Published"], rows, [20 * mm, CONTENT_W - 48 * mm, 28 * mm]),
        ]
    return [KeepTogether(parts), Spacer(1, 14)] if parts else []


def _analysis(report: dict) -> list:
    story: list = []
    raw = report.get("sections") or {}
    unavailable = dict(report.get("unavailable") or {})
    sections = {}
    for key in [*SPECIALIST_LABEL, *(k for k in raw if k not in SPECIALIST_LABEL)]:
        text = raw.get(key)
        if not text:
            continue
        if _LEGACY_UNAVAILABLE.match(text):
            unavailable.setdefault(key, "This source could not be retrieved during this run.")
        else:
            sections[key] = text
    if sections:
        story.append(P("Analysis", "h2"))
        for key, text in sections.items():
            paras = _paragraphs(text)
            story.append(KeepTogether([P(SPECIALIST_LABEL.get(key, key), "h3"), *paras[:1]]))
            story += paras[1:]
    missing = [
        f"{SPECIALIST_LABEL.get(k, k)}: {v}"
        for k, v in unavailable.items()
        if v != "Not part of this analysis."
    ]
    if missing:
        story += [P("Not included in this report", "h3"), *_bullets(missing)]
    return story


def _conflicts(conflicts: list) -> list:
    if not conflicts:
        return []
    story: list = [
        P("Conflicting signals", "h2"),
        P("Where sources disagreed, both positions are shown with how the report weighed them.", "small"),
        Spacer(1, 4),
    ]
    label_w = 30 * mm
    for c in conflicts:
        rows = [
            [
                P(_plain(c.get("specialist_a") or "Source A").capitalize(), "cell_head"),
                P(c.get("position_a"), "cell"),
            ],
            [
                P(_plain(c.get("specialist_b") or "Source B").capitalize(), "cell_head"),
                P(c.get("position_b"), "cell"),
            ],
            [P("Assessment", "cell_head"), P(c.get("assessment"), "cell")],
        ]
        t = Table(rows, colWidths=[label_w, CONTENT_W - label_w])
        t.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LINEBELOW", (0, 0), (-1, -2), 0.4, RULE),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ]
            )
        )
        story.append(KeepTogether([P(c.get("topic"), "h3"), t, Spacer(1, 6)]))
    return story


def _evidence(sources_by_claim: dict) -> list:
    if not sources_by_claim:
        return []
    story: list = [P("Key findings and sources", "h2")]
    rows = []
    for n, (claim, meta) in enumerate(sources_by_claim.items(), 1):
        meta = meta or {}
        cites = (
            "; ".join(_describe_source(s) for s in _join_source_fragments(meta.get("sources") or []))
            or "Unattributed"
        )
        body = [P(claim, "cell"), P(f"Source: {cites}", "note")]
        if meta.get("caveat"):
            body.append(P(f"Note: {meta['caveat']}", "note"))
        rows.append([P(str(n), "cell_muted"), body])
    t = Table(rows, colWidths=[8 * mm, CONTENT_W - 8 * mm])
    t.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LINEBELOW", (0, 0), (-1, -2), 0.4, RULE),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.append(t)
    return story


def _limitations(caveats: list, missing: list) -> list:
    items = [_plain(i) for i in list(caveats or []) + list(missing or []) if i]
    return [P("Limitations", "h2"), *_bullets(items)] if items else []


def _sector_line(pack: dict | None) -> str:
    return " · ".join(x for x in ((pack or {}).get("sector"), (pack or {}).get("industry")) if x)


def _company_section(ticker: str, report: dict, pack: dict | None, heading: bool = True) -> list:
    name = _company_name(ticker, report, pack)
    story: list = []
    if heading:
        story += [
            P((_sector_line(pack) or "Company report").upper(), "kicker"),
            P(f"{name} ({ticker})", "h1"),
            _Rule(space=5),
        ]

    if not isinstance(report, dict) or report.get("error"):
        story.append(P("This company's analysis could not be completed in this run.", "body"))
        return story

    if report.get("executive_summary"):
        story += _paragraphs(report["executive_summary"], "lead")
    if pack:
        story += [Spacer(1, 4), _kpi_grid(_kpis(pack)), Spacer(1, 14)]
        story += _company_charts(pack)
    story += _analysis(report)
    story += _conflicts(report.get("conflicts_flagged") or [])
    story += _evidence(report.get("sources_by_claim") or {})
    story += _limitations(report.get("overall_caveats"), report.get("missing_data"))
    return story


def _comparison_section(comparison: dict, visuals: dict, tickers: list[str], names: dict[str, str]) -> list:
    story: list = []
    if comparison.get("verdict"):
        story += _paragraphs(comparison["verdict"], "lead")
    vc = (visuals or {}).get("comparison") or {}
    rel = vc.get("relative_performance") or []
    if rel:
        legend = _legend([(names.get(t, t), CATEGORICAL[i % 6]) for i, t in enumerate(tickers)], line=True)
        story += _figure_row(
            _figure(
                "Relative performance",
                f"Share price rebased to 100 on {fmt_date(rel[0].get('date'))}",
                relative_chart(rel, tickers),
                legend,
            ),
            None,
        )
    metrics = [m for m in vc.get("metrics") or [] if any(_num(v) for v in (m.get("values") or {}).values())]
    if metrics:
        story += [
            P("Key metrics side by side", "chart_title"),
            P("Each metric on its own scale", "chart_sub"),
            _legend([(t, CATEGORICAL[i % 6]) for i, t in enumerate(tickers)]),
            Spacer(1, 6),
        ]
        cols = 3
        cell_w = (CONTENT_W - GUTTER * (cols - 1)) / cols
        cells = []
        for m in metrics:
            items = [(t, (m.get("values") or {}).get(t), CATEGORICAL[i % 6]) for i, t in enumerate(tickers)]
            unit = m.get("unit")
            chart = hbar_chart(items, lambda v, u=unit: fmt_unit(v, u), width=cell_w, bar_h=7, gap=6)
            cells.append(
                [P(m.get("label"), "cell_head"), Spacer(1, 3), chart]
                if chart
                else [P(m.get("label"), "cell_head")]
            )
        grid = [
            cells[i : i + cols] + [[Spacer(1, 1)]] * (cols - len(cells[i : i + cols]))
            for i in range(0, len(cells), cols)
        ]
        t = Table(grid, colWidths=[cell_w + GUTTER * (cols - 1) / cols] * cols)
        t.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (-1, -1), GUTTER * (cols - 1) / cols),
                    ("TOPPADDING", (0, 0), (-1, -1), 0),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
                ]
            )
        )
        story += [t, Spacer(1, 6)]
    dims = comparison.get("dimensions") or []
    if dims:
        rows = [[d.get("dimension") or "", d.get("assessment") or "", d.get("edge") or "Even"] for d in dims]
        story += [
            P("Assessment by dimension", "h2"),
            _data_table(["Dimension", "Assessment", "Edge"], rows, [30 * mm, CONTENT_W - 62 * mm, 32 * mm]),
        ]
    if comparison.get("caveats"):
        story += [P("Comparison caveats", "h3"), *_bullets(comparison["caveats"])]
    return story


def _portfolio_section(portfolio: dict, visuals: dict, names: dict[str, str]) -> list:
    story: list = []
    if portfolio.get("narrative"):
        story += _paragraphs(portfolio["narrative"], "lead")
    story += [
        Spacer(1, 4),
        _kpi_grid(
            [
                ("Holdings", str(len(portfolio.get("holdings") or []))),
                ("Sectors", str(len(portfolio.get("sector_allocation_pct") or {}))),
                ("Weighted P/E", fmt_x(portfolio.get("weighted_pe_ratio"))),
                ("Weighted ROE", fmt_pct(portfolio.get("weighted_roe"))),
                ("Weighted dividend yield", fmt_pct(portfolio.get("weighted_dividend_yield_pct"), digits=2)),
            ],
            columns=5,
        ),
        Spacer(1, 14),
    ]

    holdings = portfolio.get("holdings") or []
    weights = [
        (h.get("ticker") or "", h.get("weight_pct"), CATEGORICAL[i % 6]) for i, h in enumerate(holdings)
    ]
    sectors = [
        (s, pct, CATEGORICAL[i % 6])
        for i, (s, pct) in enumerate((portfolio.get("sector_allocation_pct") or {}).items())
    ]
    story += _figure_row(
        _figure("Holdings", "Portfolio weight by company", hbar_chart(weights, fmt_pct)),
        _figure("Sector exposure", "Share of the portfolio by sector", hbar_chart(sectors, fmt_pct)),
    )
    if holdings:
        rows = [
            [
                f"{names.get(h.get('ticker'), h.get('name') or '')} ({h.get('ticker')})",
                h.get("sector") or "—",
                fmt_pct(h.get("weight_pct")),
                fmt_x(h.get("pe_ratio")),
                fmt_pct(h.get("roe")),
                fmt_pct(h.get("dividend_yield_pct"), digits=2),
            ]
            for h in holdings
        ]
        story += [
            _data_table(
                ["Company", "Sector", "Weight", "P/E", "ROE", "Div. yield"],
                rows,
                [CONTENT_W - 118 * mm, 38 * mm, 20 * mm, 20 * mm, 20 * mm, 20 * mm],
                right_cols=(2, 3, 4, 5),
            ),
            Spacer(1, 6),
        ]
    vc = (visuals or {}).get("comparison") or {}
    rel = vc.get("relative_performance") or []
    tickers = [h.get("ticker") for h in holdings if h.get("ticker")]
    if rel and tickers:
        legend = _legend([(t, CATEGORICAL[i % 6]) for i, t in enumerate(tickers)], line=True)
        story += [Spacer(1, 8)] + _figure_row(
            _figure(
                "Relative performance",
                f"Share price rebased to 100 on {fmt_date(rel[0].get('date'))}",
                relative_chart(rel, tickers),
                legend,
            ),
            None,
        )
    if portfolio.get("diversification"):
        story += [P("Diversification", "h2"), *_paragraphs(portfolio["diversification"])]
    if portfolio.get("concentration_risks"):
        story += [P("Concentration risks", "h2"), *_bullets(portfolio["concentration_risks"])]
    if portfolio.get("caveats"):
        story += [P("Portfolio caveats", "h3"), *_bullets(portfolio["caveats"])]
    return story


def _about(generated: str, as_of: str | None) -> list:
    text = (
        "This report was prepared by ArthaNeeti from three independent sources: live market data for "
        "NSE-listed companies, recent news coverage scored for sentiment, and the companies' filed annual "
        "reports. Each finding is attributed to its source, and disagreements between sources are shown "
        "rather than averaged away. Market data reflects the time of the run; annual-report figures reflect "
        "the latest filing available, which may cover an earlier period."
    )
    stamp = f"Prepared {generated}." + (
        f" Market data as of {fmt_date(as_of, '%d %b %Y, %H:%M UTC')}." if as_of else ""
    )
    return [
        CondPageBreak(60 * mm),
        P("About this report", "h2"),
        P(text, "small"),
        P(stamp, "small"),
        Spacer(1, 4),
        P(
            "For informational purposes only. This report is not investment advice and should not be "
            "relied on as the sole basis for any investment decision.",
            "small",
        ),
    ]
