"""Page templates, title and the rendering entry point."""

from __future__ import annotations

import io
from datetime import UTC, datetime
from typing import Any

from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen import canvas as pdfcanvas
from reportlab.platypus import BaseDocTemplate, Frame, NextPageTemplate, PageBreak, PageTemplate, Spacer

from app.report_pdf.layout import _Rule
from app.report_pdf.sections import (
    _about,
    _company_name,
    _company_section,
    _comparison_section,
    _portfolio_section,
    _sector_line,
)
from app.report_pdf.text import P, _clean, _paragraphs
from app.report_pdf.theme import (
    _ASSETS,
    BOTTOM,
    CONTENT_W,
    FAINT,
    FIRST_TOP,
    INK,
    LATER_TOP,
    MARGIN_X,
    MUTED,
    PAGE_H,
    PAGE_W,
    RULE,
)

_NO_COMPANY_NOTE = (
    "No NSE-listed company could be identified in this question, so no research was run. "
    "Try naming the company or its NSE ticker."
)


def _report_kind(report: dict) -> str:
    if report.get("portfolio"):
        return "Portfolio review"
    if report.get("comparison"):
        return "Company comparison"
    if report.get("mode") == "multi":
        return "Multi-company report"
    if report.get("mode") == "single":
        return "Company report"
    return "Research report"


def _title(report: dict, names: dict[str, str]) -> str:
    tickers = list((report.get("reports") or {}).keys())
    if report.get("portfolio"):
        return "Portfolio review: " + ", ".join(tickers)
    if len(tickers) == 1:
        return f"{names.get(tickers[0], tickers[0])} ({tickers[0]})"
    if tickers:
        return " vs ".join(names.get(t, t) for t in tickers)
    return "Research report"


class _NumberedCanvas(pdfcanvas.Canvas):
    """Defers page output so each footer can print the total page count."""

    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self._pages: list[dict] = []

    def showPage(self):
        self._pages.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        total = len(self._pages)
        for state in self._pages:
            self.__dict__.update(state)
            self.setFont("Inter", 7.5)
            self.setFillColor(FAINT)
            self.drawRightString(PAGE_W - MARGIN_X, 11 * mm, f"Page {self._pageNumber} of {total}")
            super().showPage()
        super().save()


def _print_image(name: str, height_px: int) -> ImageReader:
    with Image.open(_ASSETS / "brand" / name) as im:
        im = im.convert("RGBA")
        im.thumbnail((im.width * height_px // im.height, height_px), Image.LANCZOS)
        out = io.BytesIO()
        im.save(out, "PNG", optimize=True)
    out.seek(0)
    return ImageReader(out)


_MARK = _print_image("mark.png", 240)
_WORDMARK = _print_image("wordmark.png", 120)


def _draw_brand(c: pdfcanvas.Canvas, x: float, y: float, height: float, with_wordmark: bool = True) -> float:
    mark = _MARK
    mw, mh = mark.getSize()
    w = height * mw / mh
    c.drawImage(mark, x, y, width=w, height=height, mask="auto")
    x += w + height * 0.25
    if with_wordmark:
        word = _WORDMARK
        ww, wh = word.getSize()
        wh_target = height * 0.52
        c.drawImage(
            word, x, y + (height - wh_target) / 2, width=wh_target * ww / wh, height=wh_target, mask="auto"
        )
        x += wh_target * ww / wh
    return x


def _build_doc(buf: io.BytesIO, title: str, subject: str, generated: str) -> BaseDocTemplate:
    doc = BaseDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=MARGIN_X,
        rightMargin=MARGIN_X,
        topMargin=LATER_TOP,
        bottomMargin=BOTTOM,
        title=_clean(title),
        author="ArthaNeeti",
        subject=_clean(subject),
        creator="ArthaNeeti",
    )

    def footer(c: pdfcanvas.Canvas):
        c.setStrokeColor(RULE)
        c.setLineWidth(0.5)
        c.line(MARGIN_X, 15 * mm, PAGE_W - MARGIN_X, 15 * mm)
        c.setFont("Inter", 7.5)
        c.setFillColor(FAINT)
        c.drawString(MARGIN_X, 11 * mm, f"ArthaNeeti  ·  {generated}  ·  Not investment advice")

    def first_page(c: pdfcanvas.Canvas, _doc):
        c.saveState()
        top = PAGE_H - 14 * mm
        _draw_brand(c, MARGIN_X, top - 11 * mm, 11 * mm)
        c.setFont("Inter-SemiBold", 8)
        c.setFillColor(INK)
        c.drawRightString(PAGE_W - MARGIN_X, top - 4 * mm, "Equity Research")
        c.setFont("Inter", 8)
        c.setFillColor(MUTED)
        c.drawRightString(PAGE_W - MARGIN_X, top - 8.5 * mm, generated)
        c.setStrokeColor(INK)
        c.setLineWidth(0.8)
        c.line(MARGIN_X, top - 15 * mm, PAGE_W - MARGIN_X, top - 15 * mm)
        footer(c)
        c.restoreState()

    def later_page(c: pdfcanvas.Canvas, _doc):
        c.saveState()
        top = PAGE_H - 10 * mm
        _draw_brand(c, MARGIN_X, top - 5.5 * mm, 5.5 * mm, with_wordmark=False)
        c.setFont("Inter-SemiBold", 7.5)
        c.setFillColor(INK)
        c.drawString(MARGIN_X + 8 * mm, top - 3.6 * mm, "ArthaNeeti")
        c.setFont("Inter", 7.5)
        c.setFillColor(MUTED)
        label = _clean(title)
        max_w = CONTENT_W - 40 * mm
        while pdfmetrics.stringWidth(label, "Inter", 7.5) > max_w and len(label) > 4:
            label = label[:-2]
        c.drawRightString(
            PAGE_W - MARGIN_X, top - 3.6 * mm, label if label == _clean(title) else label.rstrip() + "…"
        )
        c.setStrokeColor(RULE)
        c.setLineWidth(0.5)
        c.line(MARGIN_X, top - 7.5 * mm, PAGE_W - MARGIN_X, top - 7.5 * mm)
        footer(c)
        c.restoreState()

    frame_h_first = PAGE_H - FIRST_TOP - BOTTOM
    frame_h_later = PAGE_H - LATER_TOP - BOTTOM
    doc.addPageTemplates(
        [
            PageTemplate(
                "first",
                [Frame(MARGIN_X, BOTTOM, CONTENT_W, frame_h_first, 0, 0, 0, 0, id="f1")],
                onPage=first_page,
            ),
            PageTemplate(
                "later",
                [Frame(MARGIN_X, BOTTOM, CONTENT_W, frame_h_later, 0, 0, 0, 0, id="f2")],
                onPage=later_page,
            ),
        ]
    )
    return doc


def render_report_pdf(report: dict) -> bytes:
    generated = datetime.now(UTC).strftime("%d %B %Y").lstrip("0")
    visuals = report.get("visuals") or {}
    packs = visuals.get("companies") or {}
    reports = report.get("reports") or {}
    tickers = list(reports.keys())
    names = {t: _company_name(t, reports.get(t) or {}, packs.get(t)) for t in tickers}
    title = _title(report, names)

    single = len(tickers) == 1 and not report.get("portfolio") and not report.get("comparison")
    kicker = _report_kind(report)
    if single and _sector_line(packs.get(tickers[0])):
        kicker += " · " + _sector_line(packs.get(tickers[0]))
    story: list = [NextPageTemplate("later"), P(kicker.upper(), "kicker"), P(title, "title")]
    if report.get("query"):
        story.append(P(f"Research question: “{_clean(report['query']).strip()}”", "meta"))
    story += [Spacer(1, 6), _Rule(space=5)]

    if report.get("mode") in (None, "none") or not reports:
        story += _paragraphs(_NO_COMPANY_NOTE, "lead")
    else:
        lead_section = False
        if report.get("portfolio"):
            story += _portfolio_section(report["portfolio"], visuals, names)
            lead_section = True
        elif report.get("comparison"):
            story += _comparison_section(report["comparison"], visuals, tickers, names)
            lead_section = True
        for i, t in enumerate(tickers):
            if lead_section or i > 0:
                story.append(PageBreak())
            story += _company_section(t, reports[t], packs.get(t), heading=not single)

    story += _about(generated, visuals.get("as_of"))

    buf = io.BytesIO()
    doc = _build_doc(buf, title, report.get("query") or title, generated)
    doc.build(story, canvasmaker=_NumberedCanvas)
    return buf.getvalue()
