"""Building blocks shared by the sections: rules, figures, tables, source lines."""

from __future__ import annotations

import re

from reportlab.graphics.shapes import Drawing
from reportlab.platypus import Flowable, KeepTogether, Paragraph, Spacer, Table, TableStyle

from app.report_pdf.text import P, _t, fmt_date
from app.report_pdf.theme import _ISO_TS_RE, CONTENT_W, GUTTER, HALF_W, INK, PANEL, RULE, SPECIALIST_LABEL, S


class _Rule(Flowable):
    def __init__(self, width: float = CONTENT_W, color=RULE, thickness: float = 0.6, space: float = 6):
        super().__init__()
        self.width, self.color, self.thickness, self.space = width, color, thickness, space

    def wrap(self, *_):
        return self.width, self.space * 2

    def draw(self):
        self.canv.setStrokeColor(self.color)
        self.canv.setLineWidth(self.thickness)
        self.canv.line(0, self.space, self.width, self.space)


def _figure(
    title: str, subtitle: str | None, drawing: Drawing | None, legend: Drawing | None = None
) -> list | None:
    if drawing is None:
        return None
    parts: list = [P(title, "chart_title")]
    if subtitle:
        parts.append(P(subtitle, "chart_sub"))
    if legend is not None:
        parts += [legend, Spacer(1, 5)]
    parts.append(drawing)
    return parts


def _figure_row(left: list | None, right: list | None) -> list:
    if left and right:
        t = Table([[left, right]], colWidths=[HALF_W + GUTTER / 2, HALF_W + GUTTER / 2])
        t.setStyle(
            TableStyle(
                [
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 0),
                    ("RIGHTPADDING", (0, 0), (0, 0), GUTTER / 2),
                    ("LEFTPADDING", (1, 0), (1, 0), GUTTER / 2),
                    ("RIGHTPADDING", (1, 0), (1, 0), 0),
                    ("TOPPADDING", (0, 0), (-1, -1), 0),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
                ]
            )
        )
        return [KeepTogether([t]), Spacer(1, 14)]
    one = left or right
    return [KeepTogether(one), Spacer(1, 14)] if one else []


def _data_table(header: list[str], rows: list[list], widths: list[float], right_cols: tuple = ()) -> Table:
    data = [
        [
            Paragraph(_t(h), S["cell_head_right" if i in right_cols else "cell_head"])
            for i, h in enumerate(header)
        ]
    ]
    for row in rows:
        data.append(
            [
                c
                if isinstance(c, Flowable)
                else Paragraph(_t(c), S["cell_right" if i in right_cols else "cell"])
                for i, c in enumerate(row)
            ]
        )
    t = Table(data, colWidths=widths, repeatRows=1)
    t.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LINEBELOW", (0, 0), (-1, 0), 0.8, INK),
                ("LINEBELOW", (0, 1), (-1, -1), 0.4, RULE),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ("LEFTPADDING", (0, 0), (0, -1), 0),
            ]
        )
    )
    return t


def _kpi_grid(cells: list[tuple[str, str]], columns: int = 6) -> Table:
    rows = []
    for i in range(0, len(cells), columns):
        chunk = cells[i : i + columns]
        chunk += [("", "")] * (columns - len(chunk))
        rows.append(
            [
                [Paragraph(_t(label), S["kpi_label"]), Paragraph(_t(value), S["kpi_value"])]
                for label, value in chunk
            ]
        )
    t = Table(rows, colWidths=[CONTENT_W / columns] * columns)
    t.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BACKGROUND", (0, 0), (-1, -1), PANEL),
                ("LINEBELOW", (0, 0), (-1, -2), 0.4, RULE),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
            ]
        )
    )
    return t


def _join_source_fragments(sources: list[str]) -> list[str]:
    out: list[str] = []
    for part in sources:
        if out and out[-1].count("(") > out[-1].count(")"):
            out[-1] = f"{out[-1]}, {part}"
        else:
            out.append(part)
    return out


def _describe_source(source: str) -> str:
    key = re.split(r"[\s(,]", source, maxsplit=1)[0]
    detail = source[len(key) :].strip(" ,()").replace("as_of", "as of").strip()
    detail = _ISO_TS_RE.sub(lambda m: fmt_date(m.group(0)), detail)
    label = SPECIALIST_LABEL.get(key, key.replace("_", " ").capitalize())
    return f"{label}, {detail}" if detail else label
