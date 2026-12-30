"""Vector charts, drawn from the same data as the web dashboard."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

from reportlab.graphics.shapes import Circle, Drawing, Line, Polygon, PolyLine, Rect, String
from reportlab.lib import colors
from reportlab.pdfbase import pdfmetrics

from app.report_pdf.text import _clean, _crore_axis, _num, _sym, fmt_date, fmt_pct
from app.report_pdf.theme import (
    CATEGORICAL,
    CONTENT_W,
    FAINT,
    GRID,
    HALF_W,
    INK,
    MUTED,
    NEGATIVE,
    PANEL,
    POSITIVE,
    RULE,
    SENTIMENT,
    SINGLE,
    SINGLE_FILL,
)


def _nice_ticks(lo: float, hi: float, count: int = 4) -> list[float]:
    if hi == lo:
        pad = abs(hi) * 0.1 or 1
        lo, hi = lo - pad, hi + pad
    raw = (hi - lo) / count
    mag = 10 ** math.floor(math.log10(raw))
    step = next(m * mag for m in (1, 2, 2.5, 5, 10) if (hi - lo) / (m * mag) <= count)
    start = math.floor(lo / step) * step
    end = math.ceil(hi / step) * step
    n = int(round((end - start) / step))
    return [round(start + i * step, 10) for i in range(n + 1)]


def _text(
    d: Drawing,
    x: float,
    y: float,
    s: str,
    size: float = 6.5,
    color=FAINT,
    anchor: str = "start",
    font: str = "Inter",
):
    d.add(String(x, y, _clean(s), fontName=font, fontSize=size, fillColor=color, textAnchor=anchor))


class _Plot:
    """Cartesian frame: horizontal hairline grid and y-axis labels."""

    def __init__(
        self,
        width: float,
        height: float,
        ticks: list[float],
        fmt: Callable[[float], str],
        bottom: float = 14,
        top: float = 6,
        right: float = 4,
    ):
        self.d = Drawing(width, height)
        label_w = max(pdfmetrics.stringWidth(fmt(t), "Inter", 6.5) for t in ticks)
        self.x0, self.x1 = label_w + 6, width - right
        self.y0, self.y1 = bottom, height - top
        self.lo, self.hi = ticks[0], ticks[-1]
        for t in ticks:
            y = self.y(t)
            self.d.add(Line(self.x0, y, self.x1, y, strokeColor=GRID, strokeWidth=0.6))
            _text(self.d, self.x0 - 4, y - 2.3, fmt(t), anchor="end")
        if self.lo < 0 < self.hi:
            self.d.add(Line(self.x0, self.y(0), self.x1, self.y(0), strokeColor=RULE, strokeWidth=0.9))

    def y(self, v: float) -> float:
        return self.y0 + (v - self.lo) / (self.hi - self.lo) * (self.y1 - self.y0)

    def band(self, i: int, n: int) -> tuple[float, float]:
        w = (self.x1 - self.x0) / n
        return self.x0 + i * w, w

    def x_label(self, x: float, s: str):
        _text(self.d, x, self.y0 - 9, s, anchor="middle")


def _bar(d: Drawing, x: float, w: float, y_base: float, y_top: float, color):
    lo, hi = sorted((y_base, y_top))
    d.add(Rect(x, lo, w, max(hi - lo, 0.4), fillColor=color, strokeColor=None, rx=1.2, ry=1.2))


def _legend(items: list[tuple[str, Any]], line: bool = False) -> Drawing:
    height = 10
    x = 0
    d = Drawing(CONTENT_W, height)
    for label, color in items:
        if line:
            d.add(Line(x, 3.5, x + 9, 3.5, strokeColor=color, strokeWidth=2))
            x += 12
        else:
            d.add(Rect(x, 0.8, 6, 6, fillColor=color, strokeColor=None, rx=1, ry=1))
            x += 9
        _text(d, x, 1.2, label, size=7, color=MUTED)
        x += pdfmetrics.stringWidth(_clean(label), "Inter", 7) + 12
    d.width = x
    return d


def _series_line(
    plot: _Plot, xs: list[float], ys: list[float], color, width: float = 1.6, dots: bool = False
):
    pts: list[float] = []
    for x, y in zip(xs, ys, strict=False):
        pts += [x, plot.y(y)]
    if len(pts) >= 4:
        plot.d.add(PolyLine(pts, strokeColor=color, strokeWidth=width, strokeLineJoin=1, strokeLineCap=1))
    if dots:
        for x, y in zip(xs, ys, strict=False):
            plot.d.add(Circle(x, plot.y(y), 2.2, fillColor=color, strokeColor=colors.white, strokeWidth=0.8))


def _month_ticks(dates: list[str], xs: list[float], plot: _Plot, every: int = 2):
    seen = None
    count = 0
    for date, x in zip(dates, xs, strict=False):
        month = str(date)[:7]
        if month != seen:
            if seen is not None and count % every == 0 and x < plot.x1 - 12:
                plot.x_label(x, fmt_date(date, "%b %y"))
            seen = month
            count += 1


def price_chart(
    history: list[dict], currency: str | None, width: float = CONTENT_W, height: float = 150
) -> Drawing | None:
    rows = [r for r in history if _num(r.get("close"))]
    if len(rows) < 2:
        return None
    closes = [r["close"] for r in rows]
    plot = _Plot(width, height, _nice_ticks(min(closes), max(closes)), lambda v: f"{_sym(currency)}{v:,.0f}")
    step = (plot.x1 - plot.x0) / (len(rows) - 1)
    xs = [plot.x0 + i * step for i in range(len(rows))]
    area = [plot.x0, plot.y0]
    for x, c in zip(xs, closes, strict=False):
        area += [x, plot.y(c)]
    area += [xs[-1], plot.y0]
    plot.d.add(Polygon(area, fillColor=SINGLE_FILL, strokeColor=None))
    _series_line(plot, xs, closes, SINGLE, 1.6)
    plot.d.add(
        Circle(xs[-1], plot.y(closes[-1]), 2.4, fillColor=SINGLE, strokeColor=colors.white, strokeWidth=0.8)
    )
    _month_ticks([r["date"] for r in rows], xs, plot)
    return plot.d


def returns_chart(returns: dict, width: float = HALF_W, height: float = 118) -> Drawing | None:
    periods = [p for p in ("1M", "3M", "6M", "1Y") if _num(returns.get(p))]
    if not periods:
        return None
    vals = [returns[p] for p in periods]
    plot = _Plot(
        width, height, _nice_ticks(min(0, *vals) * 1.2, max(0, *vals) * 1.2), lambda v: f"{v:.0f}%", top=12
    )
    for i, (p, v) in enumerate(zip(periods, vals, strict=False)):
        x, w = plot.band(i, len(periods))
        bw = min(18, w * 0.5)
        _bar(plot.d, x + (w - bw) / 2, bw, plot.y(0), plot.y(v), POSITIVE if v >= 0 else NEGATIVE)
        label_y = plot.y(v) + 4 if v >= 0 else plot.y(v) - 10
        _text(plot.d, x + w / 2, label_y, fmt_pct(v, signed=True), size=7, color=INK, anchor="middle")
        plot.x_label(x + w / 2, p)
    return plot.d


def financials_chart(fin: list[dict], width: float = HALF_W, height: float = 118) -> Drawing | None:
    rows = [r for r in fin if _num(r.get("revenue"))]
    if not rows:
        return None
    vals = [r["revenue"] for r in rows] + [r["net_income"] for r in rows if _num(r.get("net_income"))]
    plot = _Plot(width, height, _nice_ticks(min(0, *vals), max(vals)), _crore_axis)
    for i, r in enumerate(rows):
        x, w = plot.band(i, len(rows))
        bw = min(14, w * 0.3)
        cx = x + w / 2
        _bar(plot.d, cx - bw - 1, bw, plot.y(0), plot.y(r["revenue"]), CATEGORICAL[0])
        if _num(r.get("net_income")):
            _bar(plot.d, cx + 1, bw, plot.y(0), plot.y(r["net_income"]), CATEGORICAL[1])
        plot.x_label(cx, f"FY{str(r.get('fiscal_year'))[-2:]}")
    return plot.d


def margin_trend_chart(fin: list[dict], width: float = HALF_W, height: float = 118) -> Drawing | None:
    keys = [k for k in ("operating_margin", "net_margin") if sum(_num(r.get(k)) for r in fin) >= 2]
    if not keys:
        return None
    vals = [r[k] for r in fin for k in keys if _num(r.get(k))]
    plot = _Plot(width, height, _nice_ticks(min(0, *vals), max(vals)), lambda v: f"{v:.0f}%")
    centers = [plot.band(i, len(fin))[0] + plot.band(i, len(fin))[1] / 2 for i in range(len(fin))]
    for i, k in enumerate(keys):
        pts = [(c, r[k]) for c, r in zip(centers, fin, strict=False) if _num(r.get(k))]
        _series_line(plot, [p[0] for p in pts], [p[1] for p in pts], CATEGORICAL[i], 1.6, dots=True)
    for c, r in zip(centers, fin, strict=False):
        plot.x_label(c, f"FY{str(r.get('fiscal_year'))[-2:]}")
    return plot.d


def hbar_chart(
    items: list[tuple[str, float, Any]],
    fmt: Callable[[float], str],
    width: float = HALF_W,
    bar_h: float = 9,
    gap: float = 9,
) -> Drawing | None:
    items = [i for i in items if _num(i[1])]
    if not items:
        return None
    label_w = max(pdfmetrics.stringWidth(_clean(i[0]), "Inter", 7.5) for i in items) + 8
    value_w = max(pdfmetrics.stringWidth(fmt(i[1]), "Inter-SemiBold", 7.5) for i in items) + 6
    height = len(items) * (bar_h + gap) + 2
    d = Drawing(width, height)
    lo = min(0.0, *(i[1] for i in items))
    hi = max(0.0, *(i[1] for i in items))
    span = (hi - lo) or 1e-9
    track = width - label_w - value_w
    zero = label_w + track * (-lo) / span
    for n, (label, value, color) in enumerate(items):
        y = height - (n + 1) * (bar_h + gap) + gap / 2
        _text(d, 0, y + 2, label, size=7.5, color=MUTED)
        d.add(Rect(label_w, y, track, bar_h, fillColor=PANEL, strokeColor=None, rx=1.5, ry=1.5))
        end = label_w + track * (value - lo) / span
        left, right = sorted((zero, end))
        d.add(Rect(left, y, max(right - left, 0.6), bar_h, fillColor=color, strokeColor=None, rx=1.5, ry=1.5))
    if lo < 0 < hi:
        d.add(Line(zero, 0, zero, height - 2, strokeColor=FAINT, strokeWidth=0.6))
    for n, (_, value, _) in enumerate(items):
        y = height - (n + 1) * (bar_h + gap) + gap / 2
        _text(d, width, y + 2, fmt(value), size=7.5, color=INK, anchor="end", font="Inter-SemiBold")
    return d


def relative_chart(
    series: list[dict], tickers: list[str], width: float = CONTENT_W, height: float = 160
) -> Drawing | None:
    if len(series) < 2:
        return None
    vals = [row[t] for row in series for t in tickers if _num(row.get(t))]
    plot = _Plot(width, height, _nice_ticks(min(vals), max(vals)), lambda v: f"{v:.0f}")
    plot.d.add(
        Line(
            plot.x0,
            plot.y(100),
            plot.x1,
            plot.y(100),
            strokeColor=FAINT,
            strokeWidth=0.7,
            strokeDashArray=[2, 2],
        )
    )
    step = (plot.x1 - plot.x0) / (len(series) - 1)
    xs = [plot.x0 + i * step for i in range(len(series))]
    for i, t in enumerate(tickers):
        pts = [(x, row[t]) for x, row in zip(xs, series, strict=False) if _num(row.get(t))]
        _series_line(plot, [p[0] for p in pts], [p[1] for p in pts], CATEGORICAL[i % 6], 1.6)
    _month_ticks([r["date"] for r in series], xs, plot)
    return plot.d


def sentiment_bar(breakdown: dict, width: float = CONTENT_W, height: float = 12) -> Drawing | None:
    order = ["positive", "neutral", "negative"]
    total = sum(breakdown.get(k) or 0 for k in order)
    if not total:
        return None
    d = Drawing(width, height)
    x = 0.0
    for k in order:
        n = breakdown.get(k) or 0
        if not n:
            continue
        w = width * n / total
        d.add(Rect(x, 0, w - 1.2, height, fillColor=SENTIMENT[k], strokeColor=None))
        x += w
    return d
