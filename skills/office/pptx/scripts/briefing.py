# -*- coding: utf-8 -*-
"""Editable 16:9 briefing layouts with native PowerPoint objects."""

from lxml import etree
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt
from slides import save

FONT_NAME = "微软雅黑"
# Reserved picture area on image_evidence slides: below the title and above
# the source label, left of the observation column.
IMAGE_BOX = (0.8, 1.65, 7.1, 4.7)

NAVY = "102C43"
TEAL = "007572"
WHITE = "FFFFFF"
THEMES = {
    "business": {
        "background": NAVY,
        "accent": TEAL,
        "title": WHITE,
        "subtitle": "D8E9EE",
    },
    "analysis": {
        "background": "F0F6F8",
        "accent": "287271",
        "title": NAVY,
        "subtitle": "466176",
    },
}


def presentation(theme="business"):
    if theme not in THEMES:
        raise ValueError(f"未知主题: {theme}")
    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(13.333), Inches(7.5)
    deck.office_theme = theme
    return deck


def _apply_font(font, size=None, color=None, bold=None):
    """Apply size, color, weight and explicit East Asian typefaces."""
    font.name = FONT_NAME
    if size is not None:
        font.size = Pt(size)
    if bold is not None:
        font.bold = bold
    if color is not None:
        font.color.rgb = RGBColor.from_string(color)
    rPr = font._rPr
    for tag in ("a:ea", "a:cs"):
        element = rPr.find(qn(tag))
        if element is None:
            element = etree.SubElement(rPr, qn(tag))
        element.set("typeface", FONT_NAME)


def label(slide, name, text, rect, size, color=NAVY, bold=False):
    box = slide.shapes.add_textbox(*(Inches(n) for n in rect))
    box.name = name
    frame = box.text_frame
    frame.word_wrap = True
    frame.auto_size = None
    frame.margin_left = frame.margin_right = 0
    frame.text = text
    for paragraph in frame.paragraphs:
        _apply_font(paragraph.font, size, color, bold)
        for run in paragraph.runs:
            _apply_font(run.font, size, color, bold)


def cover(deck, title, subtitle, period):
    palette = THEMES[deck.office_theme]
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = RGBColor.from_string(palette["background"])
    period_color = (
        "79DBCB" if deck.office_theme == "business" else palette["accent"]
    )
    label(slide, "报告周期", period, (0.9, 0.8, 11.5, 0.6), 18, period_color)
    label(
        slide,
        "主标题",
        title,
        (0.9, 2.4, 11.5, 1.9),
        46,
        palette["title"],
        True,
    )
    label(
        slide,
        "副标题",
        subtitle,
        (0.9, 5, 11.5, 1.3),
        22,
        palette["subtitle"],
    )


def comparison(deck, title, series, pairs, note):
    accent = THEMES[deck.office_theme]["accent"]
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    label(slide, "结论", title, (0.8, 0.45, 11.7, 0.85), 32, bold=True)
    label(slide, "指标", series, (0.8, 1.5, 11.7, 0.5), 17, accent)
    data = CategoryChartData()
    data.categories = [name for name, value in pairs]
    data.add_series(series, [value for name, value in pairs])
    chart = slide.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED,
        Inches(0.8),
        Inches(2.25),
        Inches(11.6),
        Inches(3.8),
        data,
    ).chart
    chart.has_legend = False
    _apply_font(chart.font, 15)
    chart.value_axis.visible = False
    chart.value_axis.has_major_gridlines = False
    plot = chart.plots[0]
    plot.has_data_labels = True
    plot.data_labels.position = XL_LABEL_POSITION.OUTSIDE_END
    fill = chart.series[0].format.fill
    fill.solid()
    fill.fore_color.rgb = RGBColor.from_string(accent)
    label(slide, "口径", note, (0.8, 6.55, 11.7, 0.6), 15, "466176")


def trend(deck, title, series, pairs, note):
    accent = THEMES[deck.office_theme]["accent"]
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    label(slide, "结论", title, (0.8, 0.45, 11.7, 0.85), 32, bold=True)
    label(slide, "指标", series, (0.8, 1.5, 11.7, 0.5), 17, accent)
    data = CategoryChartData()
    data.categories = [name for name, value in pairs]
    data.add_series(series, [value for name, value in pairs])
    chart = slide.shapes.add_chart(
        XL_CHART_TYPE.LINE,
        Inches(0.8),
        Inches(2.25),
        Inches(11.6),
        Inches(3.8),
        data,
    ).chart
    chart.has_legend = False
    _apply_font(chart.font, 15)
    chart.value_axis.has_major_gridlines = True
    plot = chart.plots[0]
    plot.has_data_labels = True
    plot.data_labels.position = XL_LABEL_POSITION.ABOVE
    line = chart.series[0].format.line
    line.color.rgb = RGBColor.from_string(accent)
    line.width = Pt(3)
    label(slide, "口径", note, (0.8, 6.55, 11.7, 0.6), 15, "466176")
    return slide


def key_metrics(deck, title, metrics, note):
    if not 1 <= len(metrics) <= 4:
        raise ValueError("关键指标页支持 1 至 4 项指标")
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    label(slide, "结论", title, (0.8, 0.45, 11.7, 0.85), 32, bold=True)
    count = len(metrics)
    width = (11.6 - 0.3 * (count - 1)) / count
    for index, (value, name, unit) in enumerate(metrics):
        left = 0.8 + index * (width + 0.3)
        label(
            slide,
            f"指标数值{index + 1}",
            f"{value} {unit}",
            (left, 2.2, width, 1),
            30,
            TEAL,
            True,
        )
        label(
            slide,
            f"指标名称{index + 1}",
            name,
            (left, 3.35, width, 0.8),
            19,
        )
    label(slide, "来源口径", note, (0.8, 6.55, 11.7, 0.6), 15, "466176")
    return slide


def options(deck, title, alternatives, note):
    if not 1 <= len(alternatives) <= 3:
        raise ValueError("方案对照页支持 1 至 3 个方案")
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    label(slide, "结论", title, (0.8, 0.45, 11.7, 0.85), 32, bold=True)
    for index, (name, cost, benefit, condition) in enumerate(alternatives):
        left = 0.8 + index * 3.95
        box = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            Inches(left),
            Inches(2),
            Inches(3.65),
            Inches(3.8),
        )
        box.fill.solid()
        box.fill.fore_color.rgb = RGBColor.from_string("F0F6F8")
        box.line.color.rgb = RGBColor.from_string("D5E2E8")
        label(
            slide,
            f"方案{index + 1}名称",
            name,
            (left + 0.2, 2.25, 3.25, 0.55),
            23,
            TEAL,
            True,
        )
        label(
            slide,
            f"方案{index + 1}成本",
            f"成本：{cost}",
            (left + 0.2, 3.1, 3.25, 0.6),
            18,
        )
        label(
            slide,
            f"方案{index + 1}收益",
            f"收益：{benefit}",
            (left + 0.2, 4, 3.25, 0.8),
            18,
        )
        label(
            slide,
            f"方案{index + 1}条件",
            f"条件：{condition}",
            (left + 0.2, 5, 3.25, 0.65),
            16,
        )
    label(slide, "比较口径", note, (0.8, 6.55, 11.7, 0.6), 15, "466176")
    return slide


def milestones(deck, title, steps, note):
    if not 1 <= len(steps) <= 5:
        raise ValueError("里程碑页支持 1 至 5 个步骤")
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    label(slide, "结论", title, (0.8, 0.45, 11.7, 0.85), 32, bold=True)
    count = len(steps)
    gap = 0.32
    width = min(2.8, (11.6 - gap * (count - 1)) / count)
    card_top, card_height = 2.15, 3.25
    title_size = 16 if count >= 5 else (17 if count == 4 else 18)
    meta_size = 12 if count >= 5 else 13
    positions = []
    for index, (name, date, owner) in enumerate(steps):
        left = 0.8 + index * (width + gap)
        shape = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            Inches(left),
            Inches(card_top),
            Inches(width),
            Inches(card_height),
        )
        shape.fill.solid()
        shape.fill.fore_color.rgb = RGBColor.from_string("E5F3F1")
        shape.line.color.rgb = RGBColor.from_string(TEAL)
        label(
            slide,
            f"步骤{index + 1}",
            name,
            (left + 0.14, card_top + 0.21, width - 0.28, 1.75),
            title_size,
            NAVY,
            True,
        )
        label(
            slide,
            f"时间{index + 1}",
            f"{date} / {owner}",
            (left + 0.14, card_top + 2.13, width - 0.28, 0.9),
            meta_size,
            "466176",
        )
        positions.append(left)
    for index in range(count - 1):
        begin_x = positions[index] + width + 0.03
        end_x = positions[index + 1] - 0.03
        mid_y = card_top + card_height / 2
        connector = slide.shapes.add_connector(
            MSO_CONNECTOR.STRAIGHT,
            Inches(begin_x),
            Inches(mid_y),
            Inches(end_x),
            Inches(mid_y),
        )
        connector.name = f"连接线{index + 1}"
        connector.line.color.rgb = RGBColor.from_string(TEAL)
        connector.line.width = Pt(1.5)
        tail = etree.SubElement(
            connector.line._get_or_add_ln(),
            qn("a:tailEnd"),
        )
        tail.set("type", "triangle")
        tail.set("w", "med")
        tail.set("len", "med")
    label(slide, "来源口径", note, (0.8, 6.55, 11.7, 0.6), 15, "466176")
    return slide


def action(deck, title, items, note):
    if not 1 <= len(items) <= 5:
        raise ValueError("行动页支持 1 至 5 项行动")
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    label(slide, "行动标题", title, (0.8, 0.45, 11.7, 0.85), 32, bold=True)
    for index, (task, owner, date, acceptance) in enumerate(items):
        top = 1.65 + index * 0.88
        label(
            slide,
            f"行动{index + 1}",
            task,
            (0.9, top, 5.4, 0.5),
            19,
            NAVY,
            True,
        )
        label(
            slide,
            f"负责人时间{index + 1}",
            f"{owner} / {date}",
            (6.5, top, 2.4, 0.5),
            16,
            TEAL,
        )
        label(
            slide,
            f"验收条件{index + 1}",
            acceptance,
            (9, top, 3.1, 0.55),
            15,
            "466176",
        )
    label(slide, "来源口径", note, (0.8, 6.55, 11.7, 0.6), 15, "466176")
    return slide


def chapter(deck, title, subtitle):
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    label(slide, "章节标题", title, (0.9, 2.5, 11.5, 1.1), 38, TEAL, True)
    label(slide, "章节说明", subtitle, (0.9, 3.8, 11.5, 0.8), 22, "466176")
    return slide


def image_evidence(deck, title, image_path, observation, source):
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    label(slide, "证据标题", title, (0.8, 0.45, 11.7, 0.85), 32, bold=True)
    left, top, box_width, box_height = IMAGE_BOX
    box_left, box_top = Inches(left), Inches(top)
    box_w, box_h = Inches(box_width), Inches(box_height)
    picture = slide.shapes.add_picture(
        image_path,
        box_left,
        box_top,
        width=box_w,
    )
    picture.name = "证据图片"
    # Preserve the source aspect ratio and fit the whole image inside the
    # reserved region, centered, so any aspect ratio stays on the slide and
    # clear of the title, observation and source labels.
    image_w, image_h = picture.width, picture.height
    if image_w and image_h:
        scale = min(box_w / image_w, box_h / image_h)
        fitted_w = int(round(image_w * scale))
        fitted_h = int(round(image_h * scale))
        picture.width = fitted_w
        picture.height = fitted_h
        picture.left = int(box_left + (box_w - fitted_w) // 2)
        picture.top = int(box_top + (box_h - fitted_h) // 2)
    label(slide, "观察要点", observation, (8.25, 1.8, 4.1, 2.5), 20, TEAL)
    label(slide, "图片来源", source, (0.8, 6.55, 11.7, 0.6), 15, "466176")
    return slide


if __name__ == "__main__":
    deck = presentation()
    cover(
        deck,
        "网点服务质量回顾",
        "从业务受理到办结的时间变化",
        "示例数据    /    第二季度",
    )
    comparison(
        deck,
        "平均办理时间缩短了 4 分钟",
        "单笔平均办理时长（分钟）",
        [("四月", 12), ("五月", 10), ("六月", 8)],
        "示例数据，按月统计已办结业务。",
    )
    chapter(deck, "试点结果", "三个网点 / 四月至六月")
    trend(
        deck,
        "四月至六月，单笔办理时间缩短 4 分钟",
        "单笔平均办理时长（分钟）",
        [("四月", 12), ("五月", 10), ("六月", 8)],
        "示例数据，按月统计已办结业务。",
    )
    key_metrics(
        deck,
        "试点稳定运行",
        [("96%", "按期办结率", ""), ("8", "平均时长", "分钟")],
        "示例数据 / 六月",
    )
    options(
        deck,
        "按三个阶段扩大试点",
        [
            ("维持", "低", "风险小", "继续观察"),
            ("扩大", "中", "覆盖更快", "补充培训"),
        ],
        "按人力投入与覆盖速度比较",
    )
    milestones(
        deck,
        "下一阶段安排",
        [
            ("复核数据", "12月20日", "王明"),
            ("确认方案", "12月23日", "待确认"),
            ("发布安排", "12月25日", "项目组"),
        ],
        "计划日期，负责人待确认处保留待确认",
    )
    action(
        deck,
        "本周行动",
        [("核对办结口径", "王明", "12月20日", "三网点数据一致")],
        "试点安排",
    )
    save(deck, "汇报.pptx")
    analysis = presentation("analysis")
    cover(analysis, "月度服务分析", "单笔办理时长持续下降", "第二季度")
    trend(
        analysis,
        "四月至六月缩短 4 分钟",
        "单笔平均办理时长（分钟）",
        [("四月", 12), ("五月", 10), ("六月", 8)],
        "示例数据，按月统计已办结业务。",
    )
    save(analysis, "数据分析示例.pptx")
