# -*- coding: utf-8 -*-
"""Editable 16:9 briefing layouts with native PowerPoint objects."""

import argparse
import math
import numbers
import os
import shutil
import sys
import tempfile
import unicodedata
from collections.abc import Mapping, Sequence, Set
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from pathlib import Path

from lxml import etree
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import (
    XL_CHART_TYPE,
    XL_LABEL_POSITION,
    XL_MARKER_STYLE,
)
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.oxml.ns import qn
from pptx.parts.image import Image as PptxImage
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


def _char_units(character):
    if unicodedata.east_asian_width(character) in ("W", "F"):
        return 1.0
    if character == " ":
        return 0.32
    if character in "ilI.,:;'|!":
        return 0.32
    if character.isdigit() or character.isupper():
        return 0.62
    if ord(character) > 127:
        return 0.75
    return 0.56


def _wrap_line_units(text, width_inches, font_size):
    """Estimate wrapped line widths (in em) for mixed Chinese/Latin text."""
    em = max(font_size, 1) / 72.0
    usable = max(0.2, width_inches * 0.96) / em
    lines = []
    for paragraph in str(text).split("\n"):
        if not paragraph:
            lines.append(0.0)
            continue
        current = 0.0
        for character in paragraph:
            char_width = _char_units(character)
            if current > 0 and current + char_width > usable:
                lines.append(current)
                current = char_width
            else:
                current += char_width
        lines.append(current)
    return lines or [0.0]


def _text_height(text, width_inches, font_size):
    lines = _wrap_line_units(text, width_inches, font_size)
    return len(lines) * font_size * 1.35 / 72.0


def _has_orphan_line(text, width_inches, font_size):
    lines = _wrap_line_units(text, width_inches, font_size)
    if len(lines) <= 1:
        return False
    em = max(font_size, 1) / 72.0
    usable = max(0.2, width_inches * 0.96) / em
    return lines[-1] < 0.22 * usable


def _orphan_severity(text, width_inches, font_size):
    """Return a positive score when the last wrapped line is too short."""
    lines = _wrap_line_units(text, width_inches, font_size)
    if len(lines) <= 1:
        return 0.0
    em = max(font_size, 1) / 72.0
    usable = max(0.2, width_inches * 0.96) / em
    ratio = lines[-1] / usable
    return max(0.0, 0.22 - ratio)


def _valid_xml_text(value):
    return all(
        character in "\t\n\r"
        or 0x20 <= ord(character) <= 0xD7FF
        or 0xE000 <= ord(character) <= 0xFFFD
        or 0x10000 <= ord(character) <= 0x10FFFF
        for character in value
    )


def _require_text(value, field_name):
    if not isinstance(value, str):
        raise ValueError(f"{field_name}必须是字符串")
    if not _valid_xml_text(value):
        raise ValueError(f"{field_name}包含无法写入演示文稿的控制字符")
    return value


def _require_path(value, field_name):
    if not isinstance(value, (str, os.PathLike)):
        raise ValueError(f"{field_name}必须是字符串或路径对象")
    return value


def _title_bottom(title, width=11.7, size=32, top=0.45, min_height=0.85):
    lines = len(_wrap_line_units(str(title), width, size))
    height = max(min_height, lines * size * 1.35 / 72.0 + 0.05)
    return top + height


TITLE_TOP = 0.45
TITLE_WIDTH = 11.7
TITLE_MIN_HEIGHT = 0.85
TITLE_MIN_SIZE = 12


def _fit_title(
    title,
    max_bottom,
    top=TITLE_TOP,
    width=TITLE_WIDTH,
    max_size=32,
    min_size=TITLE_MIN_SIZE,
    min_height=TITLE_MIN_HEIGHT,
):
    """Fit a title above content, preferring non-orphan wrapped lines."""
    _require_text(title, "标题")
    available_height = max_bottom - top
    best = None
    best_severity = None
    for candidate_size in range(max_size, min_size - 1, -1):
        text_height = _text_height(title, width, candidate_size)
        height = max(min_height, round(text_height + 0.05, 6))
        bottom = top + height
        if bottom > max_bottom + 1e-9:
            continue
        severity = _orphan_severity(title, width, candidate_size)
        if severity <= 0:
            return candidate_size, height, bottom
        if best is None or severity < best_severity - 1e-9:
            best = (candidate_size, height, bottom)
            best_severity = severity
    if best is not None:
        return best
    required_height = max(
        min_height,
        _text_height(title, width, min_size) + 0.05,
    )
    raise ValueError(
        "结论标题过长，无法在保留内容区域的情况下完整显示"
        f"（需要标题高度 {required_height:.2f} 英寸，"
        f"上限 {max(0.0, available_height):.2f} 英寸），"
        "请缩短标题或拆分为多页",
    )


_CHART_CONTAINERS = (Mapping, Set, Sequence, bytes, bytearray, memoryview)


def _is_bool_like(value):
    """Return True for Python and numpy-like boolean scalars."""
    if isinstance(value, bool):
        return True
    return getattr(getattr(value, "dtype", None), "kind", None) == "b"


def _is_chart_container(value):
    """Reject mappings, collections and array-like containers (not strings)."""
    if isinstance(value, str):
        return False
    return isinstance(value, _CHART_CONTAINERS) or hasattr(value, "__len__")


def _is_complex_number(value):
    """Return True for built-in, numpy-like and custom complex numbers."""
    if isinstance(value, complex):
        return True
    return isinstance(value, numbers.Complex) and not isinstance(
        value,
        numbers.Real,
    )


def _finite_number(value):
    """Return a finite float for numeric values, excluding booleans."""
    if (
        _is_bool_like(value)
        or _is_chart_container(value)
        or _is_complex_number(value)
    ):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _is_chart_number(value):
    """Whether value is a real numeric scalar, including non-finite gaps."""
    if (
        _is_bool_like(value)
        or _is_chart_container(value)
        or _is_complex_number(value)
    ):
        return False
    if isinstance(value, (int, float, Decimal, numbers.Real)):
        return True
    try:
        float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return True


def _raw_sequence(value, message):
    """Materialize a top-level sequence, rejecting mappings/sets/strings."""
    if isinstance(value, (Mapping, Set, str, bytes, bytearray)):
        raise ValueError(message)
    try:
        return list(value)
    except TypeError as exc:
        raise ValueError(message) from exc


def _require_item_fields(item, item_name, count, field_description):
    if not isinstance(item, (tuple, list)):
        raise ValueError(
            f"{item_name}必须是包含{field_description}的元组或列表",
        )
    if len(item) != count:
        raise ValueError(f"{item_name}必须包含{field_description}")
    return item


def _valid_chart_category(value):
    if _is_bool_like(value):
        return False
    if isinstance(value, str):
        return _valid_xml_text(value)
    if isinstance(value, datetime):
        return value.tzinfo is None
    if isinstance(value, date):
        return True
    return _finite_number(value) is not None


def _validate_chart_pairs(pairs):
    raw_pairs = _raw_sequence(
        pairs,
        "图表数据必须是 (分类, 数值) 序列",
    )
    if not raw_pairs:
        raise ValueError("图表数据不能为空")
    items = []
    numeric_count = 0
    for index, pair in enumerate(raw_pairs, 1):
        item_name = f"第 {index} 项图表数据"
        _require_item_fields(pair, item_name, 2, "分类和数值")
        name, value = pair
        if _is_bool_like(name):
            raise ValueError(f"{item_name}的分类不能是布尔值")
        if not _valid_chart_category(name):
            raise ValueError(
                f"{item_name}的分类必须是字符串、有限数值或日期",
            )
        if value is not None:
            if _is_bool_like(value):
                raise ValueError(f"{item_name}的数值不能是布尔值")
            if not isinstance(value, str) and not _is_chart_number(value):
                raise ValueError(
                    f"{item_name}的数值必须是有限数字或空值",
                )
        if _finite_number(value) is not None:
            numeric_count += 1
        items.append((name, value))
    if not numeric_count:
        raise ValueError("图表数据至少需要一个有效数值")
    return items


def _clean_number(value):
    rounded = round(float(value), 10)
    return 0.0 if rounded == 0 else rounded


def _nice_step(raw_step):
    if raw_step <= 0:
        return 1.0
    exponent = math.floor(math.log10(raw_step))
    fraction = raw_step / (10**exponent)
    if fraction <= 1:
        nice = 1
    elif fraction <= 2:
        nice = 2
    elif fraction <= 5:
        nice = 5
    else:
        nice = 10
    return nice * (10**exponent)


def _chart_values(pairs):
    return [_finite_number(value) for _, value in pairs]


def _numeric_values(pairs):
    return [number for number in _chart_values(pairs) if number is not None]


def _column_axis_scale(values):
    data_min, data_max = min(values), max(values)
    if data_min >= 0:
        minimum = 0.0
        target_max = data_max * 1.12 if data_max > 0 else 1.0
        unit = _nice_step(target_max / 6.0)
        maximum = math.ceil(target_max / unit) * unit
        if maximum <= minimum:
            maximum = minimum + unit
        return 0.0, _clean_number(maximum), _clean_number(unit)
    span = max(data_max - data_min, abs(data_max), 1e-9)
    target_min = data_min - span * 0.12
    target_max = max(data_max + span * 0.12, 0.0)
    unit = _nice_step((target_max - target_min) / 6.0)
    minimum = math.floor(target_min / unit) * unit
    maximum = math.ceil(target_max / unit) * unit
    if maximum <= minimum:
        maximum = minimum + unit
    return (
        _clean_number(minimum),
        _clean_number(maximum),
        _clean_number(unit),
    )


def _line_axis_scale(values):
    data_min, data_max = min(values), max(values)
    if data_min == data_max:
        delta = abs(data_min) * 0.1 or 1.0
        data_min -= delta
        data_max += delta
    span = data_max - data_min
    target_min = data_min - span * 0.12
    target_max = data_max + span * 0.12
    if data_min >= 0:
        target_min = max(0.0, target_min)
    unit = _nice_step((target_max - target_min) / 6.0)
    minimum = math.floor(target_min / unit) * unit
    maximum = math.ceil(target_max / unit) * unit
    if data_min >= 0 > minimum:
        minimum = 0.0
    if maximum <= minimum:
        maximum = minimum + unit
    return (
        _clean_number(minimum),
        _clean_number(maximum),
        _clean_number(unit),
    )


def _configure_axis(chart, minimum, maximum, unit):
    axis = chart.value_axis
    axis.minimum_scale = minimum
    axis.maximum_scale = maximum
    axis.major_unit = unit


def cover(deck, title, subtitle, period):
    _require_text(title, "主标题")
    _require_text(subtitle, "副标题")
    _require_text(period, "报告周期")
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


def _chart_layout(
    title,
    width=11.7,
    max_size=32,
    min_size=12,
    min_chart_height=2.4,
    preferred_bottom=6.05,
    max_bottom=6.35,
):
    """Fit a conclusion title and the chart below it above the note label."""
    _require_text(title, "结论标题")
    top = 0.45
    label_gap = 0.12
    chart_gap = 0.75
    min_height = 0.8
    max_title_bottom = max_bottom - min_height - chart_gap - label_gap
    fallback = None
    fallback_severity = None
    chosen = None
    for candidate_size in range(max_size, min_size - 1, -1):
        candidate_bottom = _title_bottom(
            title,
            width=width,
            size=candidate_size,
        )
        label_top = max(1.5, candidate_bottom + label_gap)
        available = preferred_bottom - (label_top + chart_gap)
        if available < min_chart_height:
            continue
        severity = _orphan_severity(title, width, candidate_size)
        if severity <= 0:
            chosen = (candidate_size, candidate_bottom)
            break
        if fallback is None or severity < fallback_severity - 1e-9:
            fallback = (candidate_size, candidate_bottom)
            fallback_severity = severity
    if chosen is None:
        chosen = fallback
    if chosen is None:
        title_size = min_size
        title_bottom = _title_bottom(title, width=width, size=title_size)
    else:
        title_size, title_bottom = chosen
    required_title_height = _text_height(title, width, title_size) + 0.05
    required_title_bottom = top + max(0.85, required_title_height)
    if required_title_bottom > max_title_bottom + 1e-9:
        raise ValueError(
            "结论标题过长，无法在保留图表区域的情况下完整显示"
            f"（需要标题高度 {required_title_bottom - top:.2f} 英寸，"
            f"上限 {max_title_bottom - top:.2f} 英寸），"
            "请缩短标题或拆分为多页",
        )
    title_bottom = max(title_bottom, required_title_bottom)
    title_height = max(0.85, round(title_bottom - top, 6))
    title_bottom = top + title_height
    label_top = max(1.5, title_bottom + label_gap)
    chart_top = min(label_top + chart_gap, max_bottom - min_height)
    chart_height = preferred_bottom - chart_top
    if chart_height < min_height:
        chart_height = max_bottom - chart_top
    chart_height = max(min_height, min(chart_height, max_bottom - chart_top))
    if chart_height + 1e-9 < min_chart_height:
        raise ValueError(
            "结论标题过长，无法在保留最小图表区域的情况下完整显示"
            f"（图表高度 {max(0.0, chart_height):.2f} 英寸，"
            f"至少需要 {min_chart_height:.2f} 英寸），"
            "请缩短标题或拆分为多页",
        )
    return title_size, title_height, label_top, chart_top, chart_height


def comparison(deck, title, series, pairs, note):
    _require_text(title, "结论标题")
    _require_text(series, "图表系列名称")
    _require_text(note, "口径说明")
    accent = THEMES[deck.office_theme]["accent"]
    items = _validate_chart_pairs(pairs)
    title_size, title_height, label_top, chart_top, chart_height = (
        _chart_layout(title)
    )
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    label(
        slide,
        "结论",
        title,
        (0.8, 0.45, 11.7, title_height),
        title_size,
        bold=True,
    )
    label(slide, "指标", series, (0.8, label_top, 11.7, 0.5), 17, accent)
    data = CategoryChartData()
    data.categories = [name for name, value in items]
    values = _chart_values(items)
    data.add_series(series, values)
    chart = slide.shapes.add_chart(
        XL_CHART_TYPE.COLUMN_CLUSTERED,
        Inches(0.8),
        Inches(chart_top),
        Inches(11.6),
        Inches(chart_height),
        data,
    ).chart
    chart.has_legend = False
    chart.has_title = False
    _apply_font(chart.font, 15)
    chart.value_axis.visible = False
    chart.value_axis.has_major_gridlines = False
    numeric_values = [number for number in values if number is not None]
    if numeric_values:
        minimum, maximum, unit = _column_axis_scale(numeric_values)
        _configure_axis(chart, minimum, maximum, unit)
    plot = chart.plots[0]
    plot.gap_width = 80
    plot.has_data_labels = True
    plot.data_labels.position = XL_LABEL_POSITION.OUTSIDE_END
    fill = chart.series[0].format.fill
    fill.solid()
    fill.fore_color.rgb = RGBColor.from_string(accent)
    label(slide, "口径", note, (0.8, 6.55, 11.7, 0.6), 15, "466176")


def trend(deck, title, series, pairs, note):
    _require_text(title, "结论标题")
    _require_text(series, "图表系列名称")
    _require_text(note, "口径说明")
    accent = THEMES[deck.office_theme]["accent"]
    items = _validate_chart_pairs(pairs)
    title_size, title_height, label_top, chart_top, chart_height = (
        _chart_layout(title)
    )
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    label(
        slide,
        "结论",
        title,
        (0.8, 0.45, 11.7, title_height),
        title_size,
        bold=True,
    )
    label(slide, "指标", series, (0.8, label_top, 11.7, 0.5), 17, accent)
    data = CategoryChartData()
    data.categories = [name for name, value in items]
    values = _chart_values(items)
    data.add_series(series, values)
    chart = slide.shapes.add_chart(
        XL_CHART_TYPE.LINE,
        Inches(0.8),
        Inches(chart_top),
        Inches(11.6),
        Inches(chart_height),
        data,
    ).chart
    chart.has_legend = False
    chart.has_title = False
    _apply_font(chart.font, 15)
    chart.value_axis.has_major_gridlines = True
    numeric_values = [number for number in values if number is not None]
    if numeric_values:
        minimum, maximum, unit = _line_axis_scale(numeric_values)
        _configure_axis(chart, minimum, maximum, unit)
    plot = chart.plots[0]
    plot.has_data_labels = True
    plot.data_labels.position = XL_LABEL_POSITION.ABOVE
    plot.data_labels.font.size = Pt(14)
    series_object = chart.series[0]
    marker = series_object.marker
    marker.style = XL_MARKER_STYLE.CIRCLE
    marker.size = 8
    marker.format.fill.solid()
    marker.format.fill.fore_color.rgb = RGBColor.from_string(accent)
    line = series_object.format.line
    line.color.rgb = RGBColor.from_string(accent)
    line.width = Pt(3)
    label(slide, "口径", note, (0.8, 6.55, 11.7, 0.6), 15, "466176")
    return slide


def key_metrics(  # pylint: disable=too-many-statements
    deck,
    title,
    metrics,
    note,
):
    _require_text(title, "结论标题")
    _require_text(note, "口径说明")
    raw_metrics = _raw_sequence(
        metrics,
        "关键指标必须是 (数值, 名称, 单位) 序列",
    )
    if not 1 <= len(raw_metrics) <= 4:
        raise ValueError("关键指标页支持 1 至 4 项指标")
    items = []
    for index, item in enumerate(raw_metrics, 1):
        _require_item_fields(
            item,
            f"第 {index} 项指标",
            3,
            "数值、名称和单位",
        )
        value, name, unit = item
        items.append((value, name, unit))
    count = len(items)
    gap = 0.5 if count <= 2 else 0.3
    if count <= 2:
        width = min(4.8, (11.6 - gap * (count - 1)) / count)
    else:
        width = (11.6 - gap * (count - 1)) / count
    total_width = count * width + gap * (count - 1)
    start_left = (13.333 - total_width) / 2
    columns = []
    for value, name, unit in items:
        unit_text = "" if unit is None else str(unit).strip()
        value_text = f"{value} {unit_text}" if unit_text else str(value)
        value_size = 30
        while (
            value_size > 20
            and len(_wrap_line_units(value_text, width, value_size)) > 1
        ):
            value_size -= 1
        value_height = _text_height(value_text, width, value_size) + 0.05
        value_box_height = max(1.0, value_height)
        name_text = str(name)
        name_size = 19
        while (
            name_size > 13 and _text_height(name_text, width, name_size) > 2.4
        ):
            name_size -= 1
        name_height = max(
            0.8,
            _text_height(name_text, width, name_size) + 0.05,
        )
        columns.append(
            (
                value_text,
                value_size,
                value_box_height,
                name_text,
                name_size,
                name_height,
            ),
        )
    max_column_height = max(
        value_box_height + 0.15 + name_height
        for _, _, value_box_height, _, _, name_height in columns
    )
    max_title_bottom = 6.4 - 0.25 - max_column_height
    if max_title_bottom < TITLE_TOP + TITLE_MIN_HEIGHT - 1e-9:
        raise ValueError(
            "关键指标内容过长，无法在保留标题区域的情况下完整显示，"
            "请精简内容或拆分为多页",
        )
    title_size, title_height, title_bottom = _fit_title(
        title,
        max_bottom=max_title_bottom,
    )
    value_top = max(2.2, title_bottom + 0.25)
    content_bottom = max(
        max(3.35, value_top + value_box_height + 0.15) + name_height
        for _, _, value_box_height, _, _, name_height in columns
    )
    if content_bottom > 6.4 + 1e-9:
        raise ValueError(
            "关键指标内容过长，无法在保留标题区域的情况下完整显示，"
            "请精简内容或拆分为多页",
        )
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    label(
        slide,
        "结论",
        title,
        (0.8, 0.45, 11.7, title_height),
        title_size,
        bold=True,
    )
    for index, (
        value_text,
        value_size,
        value_box_height,
        name_text,
        name_size,
        name_height,
    ) in enumerate(columns):
        left = start_left + index * (width + gap)
        label(
            slide,
            f"指标数值{index + 1}",
            value_text,
            (left, value_top, width, value_box_height),
            value_size,
            TEAL,
            True,
        )
        name_top = max(3.35, value_top + value_box_height + 0.15)
        label(
            slide,
            f"指标名称{index + 1}",
            name_text,
            (left, name_top, width, name_height),
            name_size,
        )
    label(slide, "来源口径", note, (0.8, 6.55, 11.7, 0.6), 15, "466176")
    return slide


def _option_metrics(
    alternatives,
    body_size,
    inner_width,
    name_size,
    header_gap,
    section_gap,
):
    condition_size = body_size - 1 if body_size > 13 else body_size
    name_lines = 1
    cost_lines = benefit_lines = condition_lines = 1
    orphan = False
    orphan_severity = 0.0
    for name, cost, benefit, condition in alternatives:
        name_lines = max(
            name_lines,
            len(_wrap_line_units(str(name), inner_width, name_size)),
        )
        texts = (
            (f"成本：{cost}", body_size, "cost"),
            (f"收益：{benefit}", body_size, "benefit"),
            (f"条件：{condition}", condition_size, "condition"),
        )
        for text, size, key in texts:
            lines = len(_wrap_line_units(text, inner_width, size))
            if key == "cost":
                cost_lines = max(cost_lines, lines)
            elif key == "benefit":
                benefit_lines = max(benefit_lines, lines)
            else:
                condition_lines = max(condition_lines, lines)
            severity = _orphan_severity(text, inner_width, size)
            if severity > 0:
                orphan = True
                orphan_severity = max(orphan_severity, severity)
    name_height = name_lines * name_size * 1.35 / 72.0 + 0.05
    cost_height = cost_lines * body_size * 1.35 / 72.0 + 0.05
    benefit_height = benefit_lines * body_size * 1.35 / 72.0 + 0.05
    condition_height = condition_lines * condition_size * 1.35 / 72.0 + 0.05
    content_height = (
        name_height
        + header_gap
        + cost_height
        + benefit_height
        + condition_height
        + section_gap * 2
    )
    return {
        "body_size": body_size,
        "condition_size": condition_size,
        "name_lines": name_lines,
        "cost_lines": cost_lines,
        "benefit_lines": benefit_lines,
        "condition_lines": condition_lines,
        "name_height": name_height,
        "cost_height": cost_height,
        "benefit_height": benefit_height,
        "condition_height": condition_height,
        "content_height": content_height,
        "orphan": orphan,
        "orphan_severity": orphan_severity,
    }


def options(  # pylint: disable=too-many-statements
    deck,
    title,
    alternatives,
    note,
):
    _require_text(title, "结论标题")
    _require_text(note, "口径说明")
    raw_alternatives = _raw_sequence(
        alternatives,
        "方案对照必须是 (名称, 成本, 收益, 条件) 序列",
    )
    if not 1 <= len(raw_alternatives) <= 3:
        raise ValueError("方案对照页支持 1 至 3 个方案")
    items = []
    for index, item in enumerate(raw_alternatives, 1):
        _require_item_fields(
            item,
            f"第 {index} 个方案",
            4,
            "名称、成本、收益和条件",
        )
        name, cost, benefit, condition = item
        items.append((name, cost, benefit, condition))
    count = len(items)
    if count == 1:
        card_width, gap = 5.2, 0.0
    elif count == 2:
        card_width, gap = 4.8, 0.45
    else:
        gap = 0.35
        card_width = (11.6 - gap * 2) / 3
    total_width = count * card_width + gap * (count - 1)
    start_left = (13.333 - total_width) / 2
    inner_pad = 0.22
    inner_width = card_width - inner_pad * 2
    name_size = 22 if count <= 2 else 20
    section_gap = 0.14
    header_gap = 0.18
    padding = 0.24
    card_bottom = 6.2
    min_metrics = _option_metrics(
        items,
        12,
        inner_width,
        name_size,
        header_gap,
        section_gap,
    )
    min_card_height = min_metrics["content_height"] + padding * 2
    max_title_bottom = card_bottom - min_card_height - 0.2
    if max_title_bottom < TITLE_TOP + TITLE_MIN_HEIGHT - 1e-9:
        raise ValueError(
            "方案内容过长，无法在保留标题区域的情况下完整显示，"
            "请精简文案或拆分为多页",
        )
    title_size, title_height, title_bottom = _fit_title(
        title,
        max_bottom=max_title_bottom,
    )
    card_top = max(1.55, title_bottom + 0.2)
    card_height = card_bottom - card_top
    if card_height + 1e-9 < min_card_height:
        raise ValueError(
            "方案内容过长，无法在卡片中完整显示，请精简文案或拆分为多页",
        )

    chosen = None
    fallback = None
    fallback_severity = None
    for body_size in range(18, 11, -1):
        candidate = _option_metrics(
            items,
            body_size,
            inner_width,
            name_size,
            header_gap,
            section_gap,
        )
        if candidate["content_height"] + padding * 2 <= card_height + 1e-9:
            if not candidate["orphan"]:
                chosen = candidate
                break
            severity = candidate["orphan_severity"]
            if fallback is None:
                fallback = candidate
                fallback_severity = severity
            elif severity < fallback_severity - 1e-9 or (
                abs(severity - fallback_severity) <= 1e-9
                and candidate["body_size"] > fallback["body_size"]
            ):
                fallback = candidate
                fallback_severity = severity
    if chosen is None:
        chosen = fallback
    if chosen is None:
        raise ValueError(
            "方案内容过长，无法在卡片中完整显示，请精简文案或拆分为多页",
        )
    metrics = chosen
    top_offset = max(
        padding,
        (card_height - metrics["content_height"]) / 2.0,
    )
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    label(
        slide,
        "结论",
        title,
        (0.8, 0.45, 11.7, title_height),
        title_size,
        bold=True,
    )
    for index, (name, cost, benefit, condition) in enumerate(items):
        left = start_left + index * (card_width + gap)
        box = slide.shapes.add_shape(
            MSO_SHAPE.ROUNDED_RECTANGLE,
            Inches(left),
            Inches(card_top),
            Inches(card_width),
            Inches(card_height),
        )
        box.fill.solid()
        box.fill.fore_color.rgb = RGBColor.from_string("F0F6F8")
        box.line.color.rgb = RGBColor.from_string("D5E2E8")
        y = card_top + top_offset
        label(
            slide,
            f"方案{index + 1}名称",
            str(name),
            (
                left + inner_pad,
                y,
                inner_width,
                metrics["name_height"],
            ),
            name_size,
            TEAL,
            True,
        )
        y += metrics["name_height"] + header_gap
        sections = (
            (
                f"方案{index + 1}成本",
                f"成本：{cost}",
                metrics["body_size"],
                metrics["cost_height"],
            ),
            (
                f"方案{index + 1}收益",
                f"收益：{benefit}",
                metrics["body_size"],
                metrics["benefit_height"],
            ),
            (
                f"方案{index + 1}条件",
                f"条件：{condition}",
                metrics["condition_size"],
                metrics["condition_height"],
            ),
        )
        for section_index, (box_name, text, size, height) in enumerate(
            sections,
        ):
            label(
                slide,
                box_name,
                text,
                (left + inner_pad, y, inner_width, height),
                size,
            )
            y += height + (section_gap if section_index < 2 else 0)
    label(slide, "比较口径", note, (0.8, 6.55, 11.7, 0.6), 15, "466176")
    return slide


def _milestone_text_layout(steps, inner_width):
    count = len(steps)
    max_title_size = 20 if count <= 3 else (19 if count == 4 else 18)
    min_title_size = 16 if count <= 3 else 14
    title_size = max_title_size
    for candidate_size in range(max_title_size, min_title_size - 1, -1):
        line_counts = [
            len(_wrap_line_units(str(name), inner_width, candidate_size))
            for name, _, _ in steps
        ]
        orphans = any(
            _has_orphan_line(str(name), inner_width, candidate_size)
            for name, _, _ in steps
        )
        if max(line_counts) <= 2 and not orphans:
            title_size = candidate_size
            break
        title_size = candidate_size
    meta_size = 14
    for candidate_size in (16, 15, 14):
        fits = True
        for _, due_date, owner in steps:
            for line_text in (str(due_date), str(owner)):
                if (
                    len(
                        _wrap_line_units(
                            line_text,
                            inner_width,
                            candidate_size,
                        ),
                    )
                    > 1
                ):
                    fits = False
        if fits:
            meta_size = candidate_size
            break
    title_lines = max(
        len(_wrap_line_units(str(name), inner_width, title_size))
        for name, _, _ in steps
    )
    meta_lines = max(
        len(
            _wrap_line_units(
                f"{date}\n{owner}",
                inner_width,
                meta_size,
            ),
        )
        for _, date, owner in steps
    )
    title_height = title_lines * title_size * 1.35 / 72.0 + 0.05
    meta_height = meta_lines * meta_size * 1.35 / 72.0 + 0.05
    return title_size, meta_size, title_height, meta_height


def milestones(  # pylint: disable=too-many-statements
    deck,
    title,
    steps,
    note,
):
    _require_text(title, "结论标题")
    _require_text(note, "口径说明")
    raw_steps = _raw_sequence(
        steps,
        "里程碑必须是 (步骤, 时间, 负责人) 序列",
    )
    if not 1 <= len(raw_steps) <= 5:
        raise ValueError("里程碑页支持 1 至 5 个步骤")
    items = []
    for index, item in enumerate(raw_steps, 1):
        _require_item_fields(
            item,
            f"第 {index} 个步骤",
            3,
            "步骤、时间和负责人",
        )
        name, date, owner = item
        items.append((name, date, owner))
    count = len(items)
    gap = 0.32
    if count <= 3:
        width = 2.8
        total_width = count * width + (count - 1) * gap
        start_left = (13.333 - total_width) / 2
    else:
        width = (11.6 - gap * (count - 1)) / count
        start_left = 0.8
    inner_pad = 0.16
    inner_width = width - inner_pad * 2
    step_title_size, meta_size, step_title_height, meta_height = (
        _milestone_text_layout(
            items,
            inner_width,
        )
    )
    content_gap = 0.45
    vertical_pad = 0.3
    card_height = max(
        2.2,
        vertical_pad * 2 + step_title_height + content_gap + meta_height,
    )
    content_bottom = 6.45
    max_title_bottom = content_bottom - card_height - 0.15
    if max_title_bottom < TITLE_TOP + TITLE_MIN_HEIGHT - 1e-9:
        raise ValueError(
            "里程碑内容过长，无法在保留标题区域的情况下完整显示，"
            "请精简步骤文字或拆分为多页",
        )
    title_size, title_height, title_bottom = _fit_title(
        title,
        max_bottom=max_title_bottom,
    )
    content_top = max(1.35, title_bottom + 0.15)
    if content_top + card_height > content_bottom + 1e-9:
        raise ValueError(
            "里程碑内容过长，无法在保留标题区域的情况下完整显示，"
            "请精简步骤文字或拆分为多页",
        )
    card_top = content_top + (content_bottom - content_top - card_height) / 2
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    label(
        slide,
        "结论",
        title,
        (0.8, 0.45, 11.7, title_height),
        title_size,
        bold=True,
    )
    positions = []
    for index, (name, date, owner) in enumerate(items):
        left = start_left + index * (width + gap)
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
            str(name),
            (
                left + inner_pad,
                card_top + vertical_pad,
                inner_width,
                step_title_height,
            ),
            step_title_size,
            NAVY,
            True,
        )
        label(
            slide,
            f"时间{index + 1}",
            f"{date}\n{owner}",
            (
                left + inner_pad,
                card_top + card_height - vertical_pad - meta_height,
                inner_width,
                meta_height,
            ),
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


def _action_font_sizes(items, column_widths, row_height):
    for step in range(0, 9):
        task_size = 17 - step
        body_size = 15 - step
        accept_size = 14 - step
        if task_size < 10 or body_size < 9 or accept_size < 9:
            break
        fits = True
        for task, owner, due_date, acceptance in items:
            cells = (
                (str(task), column_widths[0], task_size),
                (str(owner), column_widths[1], body_size),
                (str(due_date), column_widths[2], body_size),
                (str(acceptance), column_widths[3], accept_size),
            )
            for text, width, size in cells:
                if _text_height(text, width, size) > row_height - 0.1:
                    fits = False
                    break
            if not fits:
                break
        if fits:
            return task_size, body_size, accept_size
    return 10, 9, 9


def action(  # pylint: disable=too-many-statements
    deck,
    title,
    items,
    note,
):
    _require_text(title, "结论标题")
    _require_text(note, "口径说明")
    raw_items = _raw_sequence(
        items,
        "行动必须是 (行动, 负责人, 时间, 验收条件) 序列",
    )
    if not 1 <= len(raw_items) <= 5:
        raise ValueError("行动页支持 1 至 5 项行动")
    entries = []
    for index, item in enumerate(raw_items, 1):
        _require_item_fields(
            item,
            f"第 {index} 项行动",
            4,
            "行动、负责人、时间和验收条件",
        )
        task, owner, date, acceptance = item
        entries.append((task, owner, date, acceptance))
    column_widths = (4.1, 2.55, 1.55, 2.65)
    column_gap = 0.25
    column_lefts = []
    x = 0.8
    for column_width in column_widths:
        column_lefts.append(x)
        x += column_width + column_gap
    rows_area_bottom = 6.25
    required_row_height = 0.35
    for task, owner, date, acceptance in entries:
        cells = (
            (str(task), column_widths[0], 10),
            (str(owner), column_widths[1], 9),
            (str(date), column_widths[2], 9),
            (str(acceptance), column_widths[3], 9),
        )
        for text, width, size in cells:
            required_row_height = max(
                required_row_height,
                _text_height(text, width, size) + 0.1,
            )
    if required_row_height > 1.15 + 1e-9:
        raise ValueError(
            "行动内容过长，无法在行动页中完整显示，请精简内容或拆分为多页",
        )
    count = len(entries)
    max_header_top = rows_area_bottom - required_row_height * count - 0.54
    if max_header_top < 1.42 - 1e-9:
        raise ValueError(
            "行动内容过长，无法在保留表头区域的情况下完整显示，"
            "请精简内容或拆分为多页",
        )
    max_title_bottom = max_header_top - 0.12
    if max_title_bottom < TITLE_TOP + TITLE_MIN_HEIGHT - 1e-9:
        raise ValueError(
            "行动内容过长，无法在保留表头区域的情况下完整显示，"
            "请精简内容或拆分为多页",
        )
    title_size, title_height, title_bottom = _fit_title(
        title,
        max_bottom=max_title_bottom,
    )
    header_top = max(1.42, title_bottom + 0.12)
    header_height = 0.34
    header_line_y = header_top + 0.44
    rows_area_top = header_line_y + 0.1
    area_height = rows_area_bottom - rows_area_top
    row_height = min(1.15, area_height / count)
    if row_height + 1e-9 < required_row_height:
        raise ValueError(
            "行动内容过长，无法在行动页中完整显示，请精简内容或拆分为多页",
        )
    block_top = rows_area_top + (area_height - row_height * count) / 2
    task_size, body_size, accept_size = _action_font_sizes(
        entries,
        column_widths,
        row_height,
    )
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    label(
        slide,
        "行动标题",
        title,
        (0.8, 0.45, 11.7, title_height),
        title_size,
        bold=True,
    )
    headers = ("行动", "负责人", "时间", "验收条件")
    for index, header_text in enumerate(headers):
        label(
            slide,
            f"表头{header_text}",
            header_text,
            (
                column_lefts[index],
                header_top,
                column_widths[index],
                header_height,
            ),
            13,
            "466176",
            True,
        )
    header_line = slide.shapes.add_connector(
        MSO_CONNECTOR.STRAIGHT,
        Inches(0.8),
        Inches(header_line_y),
        Inches(12.4),
        Inches(header_line_y),
    )
    header_line.name = "表头分隔线"
    header_line.line.color.rgb = RGBColor.from_string("B8CCD4")
    header_line.line.width = Pt(1)
    for index, (task, owner, date, acceptance) in enumerate(entries):
        row_top = block_top + index * row_height
        if index % 2 == 1:
            background = slide.shapes.add_shape(
                MSO_SHAPE.RECTANGLE,
                Inches(0.8),
                Inches(row_top + 0.03),
                Inches(11.6),
                Inches(row_height - 0.06),
            )
            background.name = f"行动底色{index + 1}"
            background.fill.solid()
            background.fill.fore_color.rgb = RGBColor.from_string("F4F8FA")
            background.line.fill.background()
            try:
                background.shadow.inherit = False
            except (AttributeError, NotImplementedError):
                pass
        cells = (
            (
                f"行动{index + 1}",
                str(task),
                column_widths[0],
                task_size,
                NAVY,
                True,
            ),
            (
                f"负责人{index + 1}",
                str(owner),
                column_widths[1],
                body_size,
                TEAL,
                False,
            ),
            (
                f"时间{index + 1}",
                str(date),
                column_widths[2],
                body_size,
                TEAL,
                False,
            ),
            (
                f"验收条件{index + 1}",
                str(acceptance),
                column_widths[3],
                accept_size,
                "466176",
                False,
            ),
        )
        for cell_index, (name, text, width, size, color, bold) in enumerate(
            cells,
        ):
            height = _text_height(text, width, size) + 0.04
            top = row_top + max(0.04, (row_height - height) / 2)
            label(
                slide,
                name,
                text,
                (column_lefts[cell_index], top, width, height),
                size,
                color,
                bold,
            )
        separator_y = row_top + row_height
        separator = slide.shapes.add_connector(
            MSO_CONNECTOR.STRAIGHT,
            Inches(0.8),
            Inches(separator_y),
            Inches(12.4),
            Inches(separator_y),
        )
        separator.name = f"行分隔线{index + 1}"
        separator.line.color.rgb = RGBColor.from_string("D5E2E8")
        separator.line.width = Pt(0.75)
    label(slide, "来源口径", note, (0.8, 6.55, 11.7, 0.6), 15, "466176")
    return slide


def chapter(deck, title, subtitle):
    _require_text(title, "章节标题")
    _require_text(subtitle, "章节说明")
    title_size, title_height, title_bottom = _fit_title(
        title,
        max_bottom=6.9 - 0.8 - 0.15,
        top=2.5,
        width=11.5,
        max_size=38,
        min_size=14,
        min_height=1.1,
    )
    subtitle_top = max(3.8, title_bottom + 0.15)
    subtitle_height = max(0.8, _text_height(subtitle, 11.5, 22) + 0.05)
    if subtitle_top + subtitle_height > 7.2 + 1e-9:
        raise ValueError(
            "章节说明过长，无法在保留标题区域的情况下完整显示，"
            "请缩短说明或拆分为多页",
        )
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    label(
        slide,
        "章节标题",
        title,
        (0.9, 2.5, 11.5, title_height),
        title_size,
        TEAL,
        True,
    )
    label(
        slide,
        "章节说明",
        subtitle,
        (0.9, subtitle_top, 11.5, subtitle_height),
        22,
        "466176",
    )
    return slide


def image_evidence(deck, title, image_path, observation, source):
    _require_text(title, "证据标题")
    _require_text(observation, "观察要点")
    _require_text(source, "图片来源")
    _require_path(image_path, "图片路径")
    try:
        with open(image_path, "rb") as stream:
            image_data = stream.read()
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"图片文件不存在: {image_path}") from exc
    except OSError as exc:
        raise OSError(f"无法读取图片文件: {image_path}（{exc}）") from exc
    try:
        image = PptxImage.from_blob(image_data)
        if not image.ext or not image.size:
            raise ValueError("empty image")
    except Exception as exc:
        raise ValueError(f"无法识别图片文件: {image_path}") from exc
    title_size, title_height, title_bottom = _fit_title(
        title,
        max_bottom=6.35 - 2.5 - 0.12,
    )
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    label(
        slide,
        "证据标题",
        title,
        (0.8, 0.45, 11.7, title_height),
        title_size,
        bold=True,
    )
    left, top, box_width, box_height = IMAGE_BOX
    top = max(top, title_bottom + 0.12)
    box_height = max(2.5, 6.35 - top)
    box_left, box_top = Inches(left), Inches(top)
    box_w, box_h = Inches(box_width), Inches(box_height)
    picture = slide.shapes.add_picture(
        BytesIO(image_data),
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
    label(
        slide,
        "观察要点",
        observation,
        (8.25, max(1.8, title_bottom + 0.1), 4.1, 2.5),
        20,
        TEAL,
    )
    label(slide, "图片来源", source, (0.8, 6.55, 11.7, 0.6), 15, "466176")
    return slide


def _check_outputs_available(outputs):
    for output in outputs:
        path = Path(output)
        parent = path.parent if str(path.parent) else Path(".")
        if not parent.exists() or not parent.is_dir():
            raise FileNotFoundError(f"输出目录不存在: {parent}")
        if path.exists() or path.is_symlink():
            raise FileExistsError(f"输出文件已存在: {path}")


def _write_error(output):
    return OSError(
        f"无法写入输出文件: {output}（目录不可写或权限不足）",
    )


def _publish_outputs(deck_outputs):
    """Stage every deck, then publish all outputs with rollback on failure."""
    outputs = [(deck, Path(output)) for deck, output in deck_outputs]
    seen = {}
    for _, output in outputs:
        key = os.path.normcase(
            os.path.realpath(os.path.abspath(os.fspath(output))),
        )
        if key in seen:
            raise ValueError(f"输出文件路径重复: {output}")
        seen[key] = output
    _check_outputs_available([output for _, output in outputs])
    stage_dirs = {}
    staged = []
    published = []
    try:
        for deck, output in outputs:
            parent = output.parent if str(output.parent) else Path(".")
            key = os.fspath(parent)
            stage_dir = stage_dirs.get(key)
            if stage_dir is None:
                try:
                    stage_dir = Path(
                        tempfile.mkdtemp(
                            dir=parent,
                            prefix=f".{output.name}.",
                            suffix=".stage",
                        ),
                    )
                except OSError:
                    raise _write_error(output) from None
                stage_dirs[key] = stage_dir
            stage_path = stage_dir / output.name
            try:
                save(deck, stage_path)
            except OSError:
                raise _write_error(output) from None
            staged.append((stage_path, output))
        for stage_path, output in staged:
            try:
                os.link(stage_path, output)
            except FileExistsError as exc:
                raise FileExistsError(f"输出文件已存在: {output}") from exc
            except FileNotFoundError as exc:
                raise FileNotFoundError(
                    f"输出目录不存在: {output.parent or Path('.')}",
                ) from exc
            except OSError:
                raise _write_error(output) from None
            published.append(output)
    except BaseException:
        for output in reversed(published):
            try:
                os.unlink(output)
            except OSError:
                pass
        raise
    finally:
        for stage_dir in stage_dirs.values():
            shutil.rmtree(stage_dir, ignore_errors=True)


def build_demo(out_dir="."):
    output_dir = Path(out_dir)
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
        "按两个方案扩大试点",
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
    analysis = presentation("analysis")
    cover(analysis, "月度服务分析", "单笔办理时长持续下降", "第二季度")
    trend(
        analysis,
        "四月至六月缩短 4 分钟",
        "单笔平均办理时长（分钟）",
        [("四月", 12), ("五月", 10), ("六月", 8)],
        "示例数据，按月统计已办结业务。",
    )
    _publish_outputs(
        (
            (deck, output_dir / "汇报.pptx"),
            (analysis, output_dir / "数据分析示例.pptx"),
        ),
    )


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="生成示例演示文稿（默认写入当前工作目录）",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("."),
        help="输出目录（需已存在，默认为当前工作目录）",
    )
    args = parser.parse_args(argv)
    try:
        build_demo(args.out_dir)
    except (OSError, ValueError) as exc:
        print(f"生成示例失败: {exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
