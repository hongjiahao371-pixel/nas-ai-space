from __future__ import annotations

import html
import io
from typing import Any


def review_report_row(row: dict[str, Any]) -> list[str | int | float]:
    return [
        row["title"], row["file_name"] or "", row["version_number"] or "",
        "" if row["time_start"] is None else row["time_start"],
        "" if row["time_end"] is None else row["time_end"],
        row["body"], row["author"],
        "外部可见" if row["visibility"] == "external" else "团队内部",
        "是" if row["resolved"] else "否", row["created_at"],
    ]


REVIEW_COLUMNS = ["素材", "文件", "版本", "开始秒", "结束秒", "意见", "作者", "可见范围", "已解决", "创建时间"]


def review_workbook(rows: list[dict[str, Any]]) -> bytes:
    from xlsxwriter import Workbook

    output = io.BytesIO()
    with Workbook(output, {"in_memory": True, "strings_to_formulas": False, "strings_to_urls": False}) as workbook:
        sheet = workbook.add_worksheet("审阅清单")
        heading = workbook.add_format({"bold": True, "bg_color": "#18304A", "font_color": "#FFFFFF"})
        wrapped = workbook.add_format({"text_wrap": True, "valign": "top"})
        sheet.write_row(0, 0, REVIEW_COLUMNS, heading)
        for index, row in enumerate(rows, 1):
            sheet.write_row(index, 0, review_report_row(row), wrapped)
        for index, width in enumerate((25, 27, 9, 10, 10, 60, 18, 14, 10, 26)):
            sheet.set_column(index, index, width)
        sheet.freeze_panes(1, 0)
        sheet.autofilter(0, 0, len(rows), len(REVIEW_COLUMNS) - 1)
    return output.getvalue()


def review_pdf(project_name: str, rows: list[dict[str, Any]]) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    output = io.BytesIO()
    pdfmetrics.registerFont(UnicodeCIDFont("STSong-Light"))
    body = ParagraphStyle("ReviewBody", fontName="STSong-Light", fontSize=11, leading=17, wordWrap="CJK")
    muted = ParagraphStyle("ReviewMeta", parent=body, textColor=colors.HexColor("#405570"), fontSize=9)
    title = ParagraphStyle("ReviewTitle", parent=body, fontSize=20, leading=26)
    story = [Paragraph(html.escape(f"{project_name} · 审阅清单"), title), Spacer(1, 17)]
    for row in rows:
        item, file, version, start, end, comment, author, visibility, resolved, created = review_report_row(row)
        times = f" · {start}s" if start != "" else ""
        if end != "":
            times += f"–{end}s"
        heading = f"{item}" + (f" · V{version} · {file}" if version else "") + times
        story.extend([
            Paragraph(html.escape(heading), body),
            Paragraph(html.escape(f"{author} · {visibility} · {'已解决' if resolved == '是' else '待处理'} · {created}"), muted),
            Paragraph(html.escape(str(comment)).replace("\n", "<br/>"), body),
            Spacer(1, 12),
        ])
    if not rows:
        story.append(Paragraph("当前范围没有审阅意见。", body))
    SimpleDocTemplate(output, pagesize=A4, title=project_name).build(story)
    return output.getvalue()
