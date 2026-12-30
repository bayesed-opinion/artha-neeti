"""Turns report values into text for a reader: cleaned prose, numbers and dates."""

from __future__ import annotations

import math
import re
from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import Any
from xml.sax.saxutils import escape

from reportlab.platypus import Paragraph

from app.report_pdf.theme import _CHAR_FALLBACK, _GLYPHS, _ISO_TS_RE, _LLM_QUOTA_RE, _SNAKE_RE, _TOOL_RE, S


def _clean(text: Any) -> str:
    if text is None:
        return ""
    out = []
    for ch in str(text):
        if ch in _CHAR_FALLBACK:
            out.append(_CHAR_FALLBACK[ch])
        elif ord(ch) in _GLYPHS or ch in "\n\t":
            out.append(ch)
    return "".join(out)


def _plain(text: Any) -> str:
    """Internal identifiers and timestamps in model prose, in reader terms:
    "(news_sentiment, as_of 2026-09-21T08:30:00Z)" -> "(news sentiment, as of 21 Sep 2026)"."""
    if text is None:
        return ""
    out = _LLM_QUOTA_RE.sub("usage limit", str(text).replace(chr(0x2011), "-"))
    out = _ISO_TS_RE.sub(lambda m: fmt_date(m.group(0)), out)
    out = _TOOL_RE.sub(lambda m: m.group(1), out)
    return _SNAKE_RE.sub(lambda m: m.group(0).replace("_", " "), out)


def _t(text: Any) -> str:
    """Paragraph-safe markup for plain text."""
    return escape(_clean(_plain(text)))


def P(text: Any, style: str = "body") -> Paragraph:
    return Paragraph(_t(text), S[style])


def _paragraphs(text: Any, style: str = "body") -> list[Paragraph]:
    parts = [p.strip() for p in re.split(r"\n\s*\n", _clean(_plain(text))) if p.strip()]
    return [Paragraph(escape(p).replace("\n", "<br/>"), S[style]) for p in parts]


def _bullets(items: list, style: str = "bullet") -> list[Paragraph]:
    return [Paragraph(_t(i), S[style], bulletText="•") for i in items if i]


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _sym(currency: str | None) -> str:
    return "₹" if not currency or currency == "INR" else f"{currency} "


def fmt_money(v: Any, currency: str | None = "INR") -> str:
    if not _num(v):
        return "—"
    if not currency or currency == "INR":
        if abs(v) >= 1e12:
            return f"₹{v / 1e12:.2f}L Cr"
        if abs(v) >= 1e7:
            return f"₹{v / 1e7:,.0f} Cr"
    return f"{_sym(currency)}{v:,.0f}"


def fmt_price(v: Any, currency: str | None = "INR") -> str:
    return f"{_sym(currency)}{v:,.2f}" if _num(v) else "—"


def fmt_pct(v: Any, signed: bool = False, digits: int = 1) -> str:
    if not _num(v):
        return "—"
    return f"{'+' if signed and v > 0 else ''}{v:.{digits}f}%"


def fmt_x(v: Any, digits: int = 1) -> str:
    return f"{v:.{digits}f}x" if _num(v) else "—"


def fmt_unit(v: Any, unit: str | None) -> str:
    if unit == "%":
        return fmt_pct(v)
    if unit == "x":
        return fmt_x(v)
    return f"{v:,.2f}" if _num(v) else "—"


def fmt_date(value: Any, pattern: str = "%d %b %Y") -> str:
    if not value:
        return ""
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        # News sources often send RFC 2822 dates ("Tue, 01 Sep 2026 04:16:37 GMT").
        try:
            parsed = parsedate_to_datetime(str(value))
        except (TypeError, ValueError):
            return str(value)
    return parsed.strftime(pattern).lstrip("0")


def _crore_axis(v: float) -> str:
    c = v / 1e7
    return f"{c / 1e5:.1f}L" if abs(c) >= 1e5 else f"{c:,.0f}"
