"""PDF export of a finished research report.

Laid out with reportlab Platypus. Charts are vector drawings built from
``report["visuals"]`` (the same chart data the web dashboard uses), and the
Inter / Source Serif 4 fonts are embedded so rupee signs and typographic
punctuation render exactly as they do on screen.
"""

from app.report_pdf.document import render_report_pdf

__all__ = ["render_report_pdf"]
