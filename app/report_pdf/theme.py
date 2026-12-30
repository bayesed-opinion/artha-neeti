"""Fonts, colours, page geometry and paragraph styles of the PDF."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

_ASSETS = Path(__file__).resolve().parents[2] / "assets"

_FONT_FILES = {
    "Inter": "Inter-Regular.ttf",
    "Inter-SemiBold": "Inter-SemiBold.ttf",
    "Inter-Bold": "Inter-Bold.ttf",
    "Serif": "SourceSerif4-SemiBold.ttf",
}
for _name, _file in _FONT_FILES.items():
    pdfmetrics.registerFont(TTFont(_name, str(_ASSETS / "fonts" / _file)))
pdfmetrics.registerFontFamily(
    "Inter", normal="Inter", bold="Inter-Bold", italic="Inter", boldItalic="Inter-Bold"
)

_GLYPHS = set(pdfmetrics.getFont("Inter").face.charToGlyph)
_CHAR_FALLBACK = {"\u2011": "-", "\u2010": "-", "\u2009": " ", "\u202f": " ", "\u00a0": " ", "\u200b": ""}

INK = colors.HexColor("#0c1626")
MUTED = colors.HexColor("#4b5568")
FAINT = colors.HexColor("#7f8898")
RULE = colors.HexColor("#dfe2e7")
GRID = colors.HexColor("#eceef1")
PANEL = colors.HexColor("#f5f6f8")
BRAND = colors.HexColor("#9a6b1f")
SINGLE = colors.HexColor("#b8842f")
SINGLE_FILL = colors.Color(184 / 255, 132 / 255, 47 / 255, alpha=0.13)
POSITIVE = colors.HexColor("#1e7a4c")
NEGATIVE = colors.HexColor("#b23a3a")
NEUTRAL = colors.HexColor("#9aa1ad")
CATEGORICAL = [colors.HexColor(c) for c in ("#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300")]
SENTIMENT = {"positive": POSITIVE, "neutral": NEUTRAL, "negative": NEGATIVE}

SPECIALIST_LABEL = {
    "market_data": "Market data",
    "news_sentiment": "News & sentiment",
    "filings": "Annual report",
}

# Reports saved before failures moved to report["unavailable"] carry the error in the section text.
_LEGACY_UNAVAILABLE = re.compile(r"not available", re.IGNORECASE)
_LLM_QUOTA_RE = re.compile(r"\bLLM (?:quota|rate)(?: limit)?\b", re.IGNORECASE)
_TOOL_RE = re.compile(r"\bget_([a-z0-9_]+)\b")
_SNAKE_RE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
_ISO_TS_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})?)?\b")

PAGE_W, PAGE_H = A4
MARGIN_X = 18 * mm
CONTENT_W = PAGE_W - 2 * MARGIN_X
FIRST_TOP = 40 * mm
LATER_TOP = 24 * mm
BOTTOM = 20 * mm
GUTTER = 6 * mm
HALF_W = (CONTENT_W - GUTTER) / 2


def _style(name: str, **kw: Any) -> ParagraphStyle:
    base = {"fontName": "Inter", "fontSize": 9.5, "leading": 14, "textColor": INK}
    base.update(kw)
    return ParagraphStyle(name, **base)


S = {
    "body": _style("body", spaceAfter=6),
    "lead": _style("lead", fontSize=10.5, leading=16, spaceAfter=8),
    "title": _style("title", fontName="Serif", fontSize=24, leading=29, spaceAfter=4),
    "h1": _style("h1", fontName="Serif", fontSize=19, leading=23, spaceAfter=2),
    "h2": _style(
        "h2", keepWithNext=1, fontName="Serif", fontSize=13.5, leading=17, spaceBefore=12, spaceAfter=6
    ),
    "h3": _style(
        "h3", keepWithNext=1, fontName="Inter-SemiBold", fontSize=10, leading=14, spaceBefore=6, spaceAfter=3
    ),
    "kicker": _style(
        "kicker",
        keepWithNext=1,
        fontName="Inter-SemiBold",
        fontSize=7.5,
        leading=10,
        textColor=BRAND,
        spaceAfter=4,
    ),
    "meta": _style("meta", fontSize=8.5, leading=12, textColor=MUTED),
    "small": _style("small", fontSize=8, leading=11, textColor=MUTED),
    "caption": _style("caption", fontSize=7.5, leading=10, textColor=FAINT),
    "chart_title": _style("chart_title", keepWithNext=1, fontName="Inter-SemiBold", fontSize=9, leading=12),
    "chart_sub": _style("chart_sub", keepWithNext=1, fontSize=7.5, leading=10, textColor=FAINT, spaceAfter=4),
    "cell": _style("cell", fontSize=8.5, leading=12),
    "cell_muted": _style("cell_muted", fontSize=8.5, leading=12, textColor=MUTED),
    "cell_head": _style("cell_head", fontName="Inter-SemiBold", fontSize=7.5, leading=10, textColor=MUTED),
    "cell_head_right": _style(
        "cell_head_right",
        fontName="Inter-SemiBold",
        fontSize=7.5,
        leading=10,
        textColor=MUTED,
        alignment=TA_RIGHT,
    ),
    "cell_right": _style("cell_right", fontSize=8.5, leading=12, alignment=TA_RIGHT),
    "kpi_label": _style("kpi_label", fontSize=7, leading=9, textColor=FAINT),
    "kpi_value": _style("kpi_value", fontName="Inter-SemiBold", fontSize=10.5, leading=14),
    "bullet": _style("bullet", leftIndent=10, bulletIndent=0, spaceAfter=3),
    "note": _style("note", fontSize=8, leading=11.5, textColor=MUTED, spaceAfter=2),
}
