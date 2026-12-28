# -*- coding: utf-8 -*-
"""Inspect slides or fill a page-specific list of text shapes."""

import argparse
import difflib
import json
import math
import os
import re
import tempfile
from datetime import datetime, timedelta
from io import BytesIO
from math import cos, radians, sin
from pathlib import Path
from zipfile import BadZipFile

from lxml.etree import XMLSyntaxError
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE
from pptx.exc import InvalidXmlError, PackageNotFoundError
from pptx.oxml.ns import qn


def walk(shapes):
    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from walk(shape.shapes)
        else:
            yield shape


def compose(outer, inner):
    """Compose two affine matrices (a, b, c, d, e, f): outer(inner(point))."""
    a1, b1, c1, d1, e1, f1 = outer
    a2, b2, c2, d2, e2, f2 = inner
    return (
        a1 * a2 + b1 * c2,
        a1 * b2 + b1 * d2,
        c1 * a2 + d1 * c2,
        c1 * b2 + d1 * d2,
        a1 * e2 + b1 * f2 + e1,
        c1 * e2 + d1 * f2 + f1,
    )


def rotation_matrix(center_x, center_y, rotation):
    """Rotate clockwise around (center_x, center_y)."""
    angle = radians(rotation)
    cos_angle = cos(angle)
    sin_angle = sin(angle)
    return (
        cos_angle,
        -sin_angle,
        sin_angle,
        cos_angle,
        center_x - cos_angle * center_x + sin_angle * center_y,
        center_y - sin_angle * center_x - cos_angle * center_y,
    )


def attribute_value(element, name):
    """Read an XML attribute, treating missing required attrs as absent."""
    if element is None:
        return None
    try:
        return getattr(element, name, None)
    except (InvalidXmlError, ValueError, TypeError):
        return None


def number(element, name):
    value = attribute_value(element, name)
    return 0 if value is None else value


def first_number(value, fallback):
    if value is not None:
        return value
    return 0 if fallback is None else fallback


def axis_transform(offset, extent, child_offset, child_extent, flipped):
    if child_extent > 0:
        scale = extent / child_extent
        flip_extent = child_extent
    else:
        scale = 1
        flip_extent = extent
    if flipped:
        return -scale, offset + (child_offset + flip_extent) * scale
    return scale, offset - child_offset * scale


def shape_rotation(shape):
    """Return effective clockwise rotation, including placeholder inheritance."""
    element = getattr(shape, "_element", None)
    xfrm = getattr(element, "xfrm", None) if element is not None else None
    if xfrm is not None and xfrm.get("rot") is not None:
        try:
            return getattr(shape, "rotation", 0) or 0
        except (InvalidXmlError, ValueError, TypeError):
            return 0
    if xfrm is not None:
        # An xfrm without an explicit rot attribute inherits placeholder rotation.
        base = getattr(shape, "_base_placeholder", None)
        return 0 if base is None else shape_rotation(base)
    try:
        rotation = getattr(shape, "rotation", 0) or 0
    except (InvalidXmlError, ValueError, TypeError):
        rotation = 0
    if rotation:
        return rotation
    base = getattr(shape, "_base_placeholder", None)
    if base is None:
        return 0
    return shape_rotation(base)


def group_matrix(transform):
    """Map group child coordinates into the group's parent coordinate space."""
    if transform is None:
        return None
    off = getattr(transform, "off", None)
    ext = getattr(transform, "ext", None)
    ch_off = getattr(transform, "chOff", None)
    ch_ext = getattr(transform, "chExt", None)
    off_x = number(off, "x")
    off_y = number(off, "y")
    ch_off_x = number(ch_off, "x")
    ch_off_y = number(ch_off, "y")
    ch_ext_cx = attribute_value(ch_ext, "cx")
    ch_ext_cy = attribute_value(ch_ext, "cy")
    ext_cx = first_number(attribute_value(ext, "cx"), ch_ext_cx)
    ext_cy = first_number(attribute_value(ext, "cy"), ch_ext_cy)
    ch_ext_cx = first_number(ch_ext_cx, ext_cx)
    ch_ext_cy = first_number(ch_ext_cy, ext_cy)
    a, e = axis_transform(
        off_x,
        ext_cx,
        ch_off_x,
        ch_ext_cx,
        bool(attribute_value(transform, "flipH")),
    )
    d, f = axis_transform(
        off_y,
        ext_cy,
        ch_off_y,
        ch_ext_cy,
        bool(attribute_value(transform, "flipV")),
    )
    matrix = (a, 0, 0, d, e, f)
    # python-pptx exposes rot in degrees; positive values rotate clockwise.
    rotation = attribute_value(transform, "rot") or 0
    if rotation:
        matrix = compose(
            rotation_matrix(
                off_x + ext_cx / 2,
                off_y + ext_cy / 2,
                rotation,
            ),
            matrix,
        )
    return matrix


def transform_box(matrix, left, top, width, height):
    """Return the axis-aligned bounding box of a box after transformation."""
    a, b, c, d, e, f = matrix
    xs = []
    ys = []
    for x, y in (
        (left, top),
        (left + width, top),
        (left, top + height),
        (left + width, top + height),
    ):
        xs.append(a * x + b * y + e)
        ys.append(c * x + d * y + f)
    # EMU coordinates are integers; rounding removes floating-point drift.
    min_x, max_x = round(min(xs)), round(max(xs))
    min_y, max_y = round(min(ys)), round(max(ys))
    return min_x, min_y, max_x - min_x, max_y - min_y


def walk_with_geometry(
    shapes,
    scale_x=1,
    scale_y=1,
    offset_x=0,
    offset_y=0,
):
    """Yield leaf shapes with coordinates transformed into slide space."""
    for shape, left, top, width, height, _segment in walk_with_matrix(
        shapes,
        (scale_x, 0, 0, scale_y, offset_x, offset_y),
    ):
        yield shape, left, top, width, height


def walk_with_geometry_and_segments(shapes):
    """Yield leaf shapes with transformed geometry and connector segments."""
    yield from walk_with_matrix(shapes, (1, 0, 0, 1, 0, 0))


def transform_point(matrix, x, y):
    a, b, c, d, e, f = matrix
    return (
        round(a * x + b * y + e),
        round(c * x + d * y + f),
    )


def transform_segment(matrix, begin_x, begin_y, end_x, end_y):
    x1, y1 = transform_point(matrix, begin_x, begin_y)
    x2, y2 = transform_point(matrix, end_x, end_y)
    return x1, y1, x2, y2


def connector_segment(shape, matrix):
    """Return the straight chord between a connector's endpoints."""
    try:
        begin_x, begin_y = shape.begin_x, shape.begin_y
        end_x, end_y = shape.end_x, shape.end_y
    except (AttributeError, InvalidXmlError, ValueError, TypeError):
        return None
    if None in (begin_x, begin_y, end_x, end_y):
        return None
    return transform_segment(matrix, begin_x, begin_y, end_x, end_y)


CONNECTOR_ADJUSTMENT_DEFAULTS = {
    "bentConnector3": {"adj1": 50000},
    "bentConnector4": {"adj1": 50000, "adj2": 50000},
    "bentConnector5": {"adj1": 50000, "adj2": 50000, "adj3": 50000},
    "curvedConnector3": {"adj1": 50000},
    "curvedConnector4": {"adj1": 50000, "adj2": 50000},
    "curvedConnector5": {"adj1": 50000, "adj2": 50000, "adj3": 50000},
}

CURVE_SAMPLE_STEPS = 32


def boolean_attribute(element, name):
    value = attribute_value(element, name)
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "on")
    return bool(value)


def connector_adjustment(prst_geom, name, default):
    av_lst = prst_geom.find(qn("a:avLst"))
    if av_lst is None:
        return default
    for guide in av_lst.findall(qn("a:gd")):
        if guide.get("name") != name:
            continue
        parts = (guide.get("fmla") or "").split()
        if len(parts) == 2 and parts[0] == "val":
            try:
                return int(parts[1])
            except ValueError:
                return default
        return default
    return default


def connector_preset(element):
    sp_pr = getattr(element, "spPr", None)
    if sp_pr is None and element is not None:
        sp_pr = element.find(qn("p:spPr"))
    prst_geom = getattr(sp_pr, "prstGeom", None)
    if prst_geom is None and sp_pr is not None:
        prst_geom = sp_pr.find(qn("a:prstGeom"))
    if prst_geom is None:
        return None, {}
    preset = prst_geom.get("prst")
    if not isinstance(preset, str) or not preset:
        return None, {}
    defaults = CONNECTOR_ADJUSTMENT_DEFAULTS.get(preset, {})
    adjustments = {
        name: connector_adjustment(prst_geom, name, default)
        for name, default in defaults.items()
    }
    return preset, adjustments


def cubic_bezier_points(start, control1, control2, end, steps):
    points = []
    for index in range(1, steps + 1):
        t = index / steps
        remaining = 1.0 - t
        remaining2 = remaining * remaining
        t2 = t * t
        points.append(
            (
                remaining2 * remaining * start[0]
                + 3 * remaining2 * t * control1[0]
                + 3 * remaining * t2 * control2[0]
                + t2 * t * end[0],
                remaining2 * remaining * start[1]
                + 3 * remaining2 * t * control1[1]
                + 3 * remaining * t2 * control2[1]
                + t2 * t * end[1],
            ),
        )
    return points


def bent_connector_path(preset, adjustments, w, h):
    if preset == "bentConnector2":
        return [(0.0, 0.0), (w, 0.0), (w, h)]
    if preset == "bentConnector3":
        x1 = w * adjustments["adj1"] / 100000.0
        return [(0.0, 0.0), (x1, 0.0), (x1, h), (w, h)]
    if preset == "bentConnector4":
        x1 = w * adjustments["adj1"] / 100000.0
        y2 = h * adjustments["adj2"] / 100000.0
        return [(0.0, 0.0), (x1, 0.0), (x1, y2), (w, y2), (w, h)]
    if preset == "bentConnector5":
        x1 = w * adjustments["adj1"] / 100000.0
        x3 = w * adjustments["adj3"] / 100000.0
        y2 = h * adjustments["adj2"] / 100000.0
        return [
            (0.0, 0.0),
            (x1, 0.0),
            (x1, y2),
            (x3, y2),
            (x3, h),
            (w, h),
        ]
    return None


def curved_connector2_path(w, h):
    return [(0.0, 0.0)] + cubic_bezier_points(
        (0.0, 0.0),
        (w / 2.0, 0.0),
        (w, h / 2.0),
        (w, h),
        CURVE_SAMPLE_STEPS,
    )


def curved_connector3_path(adjustments, w, h):
    x2 = w * adjustments["adj1"] / 100000.0
    x1 = x2 / 2.0
    x3 = (w + x2) / 2.0
    y3 = h * 3.0 / 4.0
    return (
        [(0.0, 0.0)]
        + cubic_bezier_points(
            (0.0, 0.0),
            (x1, 0.0),
            (x2, h / 4.0),
            (x2, h / 2.0),
            CURVE_SAMPLE_STEPS,
        )
        + cubic_bezier_points(
            (x2, h / 2.0),
            (x2, y3),
            (x3, h),
            (w, h),
            CURVE_SAMPLE_STEPS,
        )
    )


def curved_connector4_path(adjustments, w, h):
    x2 = w * adjustments["adj1"] / 100000.0
    x1 = x2 / 2.0
    x3 = (w + x2) / 2.0
    x4 = (x2 + x3) / 2.0
    x5 = (x3 + w) / 2.0
    y4 = h * adjustments["adj2"] / 100000.0
    y1 = y4 / 2.0
    y2 = y1 / 2.0
    y3 = (y1 + y4) / 2.0
    y5 = (h + y4) / 2.0
    return (
        [(0.0, 0.0)]
        + cubic_bezier_points(
            (0.0, 0.0),
            (x1, 0.0),
            (x2, y2),
            (x2, y1),
            CURVE_SAMPLE_STEPS,
        )
        + cubic_bezier_points(
            (x2, y1),
            (x2, y3),
            (x4, y4),
            (x3, y4),
            CURVE_SAMPLE_STEPS,
        )
        + cubic_bezier_points(
            (x3, y4),
            (x5, y4),
            (w, y5),
            (w, h),
            CURVE_SAMPLE_STEPS,
        )
    )


def curved_connector5_path(adjustments, w, h):
    x3 = w * adjustments["adj1"] / 100000.0
    x6 = w * adjustments["adj3"] / 100000.0
    x1 = (x3 + x6) / 2.0
    x2 = x3 / 2.0
    x4 = (x3 + x1) / 2.0
    x5 = (x6 + x1) / 2.0
    x7 = (x6 + w) / 2.0
    y4 = h * adjustments["adj2"] / 100000.0
    y1 = y4 / 2.0
    y2 = y1 / 2.0
    y3 = (y1 + y4) / 2.0
    y5 = (h + y4) / 2.0
    y6 = (y5 + y4) / 2.0
    y7 = (y5 + h) / 2.0
    return (
        [(0.0, 0.0)]
        + cubic_bezier_points(
            (0.0, 0.0),
            (x2, 0.0),
            (x3, y2),
            (x3, y1),
            CURVE_SAMPLE_STEPS,
        )
        + cubic_bezier_points(
            (x3, y1),
            (x3, y3),
            (x4, y4),
            (x1, y4),
            CURVE_SAMPLE_STEPS,
        )
        + cubic_bezier_points(
            (x1, y4),
            (x5, y4),
            (x6, y6),
            (x6, y5),
            CURVE_SAMPLE_STEPS,
        )
        + cubic_bezier_points(
            (x6, y5),
            (x6, y7),
            (x7, h),
            (w, h),
            CURVE_SAMPLE_STEPS,
        )
    )


def connector_local_path(preset, adjustments, width, height):
    """Return a connector preset's path in local box coordinates (EMU)."""
    w = float(width)
    h = float(height)
    if preset in ("straightConnector1", "line"):
        return [(0.0, 0.0), (w, h)]
    if preset == "lineInv":
        return [(0.0, h), (w, 0.0)]
    if preset.startswith("bentConnector"):
        return bent_connector_path(preset, adjustments, w, h)
    if preset == "curvedConnector2":
        return curved_connector2_path(w, h)
    if preset == "curvedConnector3":
        return curved_connector3_path(adjustments, w, h)
    if preset == "curvedConnector4":
        return curved_connector4_path(adjustments, w, h)
    if preset == "curvedConnector5":
        return curved_connector5_path(adjustments, w, h)
    return None


def connector_segments(shape, matrix):
    """Return a connector's slide-space path as line segments.

    Bent and curved presets are expanded with their OOXML geometry and
    adjustment values, honoring xfrm flips, rotation and group transforms.
    Unrecognized presets fall back to the endpoint chord instead of the
    bounding box so routed connectors do not produce obvious false positives.
    """
    element = getattr(shape, "_element", None)
    xfrm = getattr(element, "xfrm", None)
    if xfrm is None:
        sp_pr = getattr(element, "spPr", None)
        xfrm = getattr(sp_pr, "xfrm", None) if sp_pr is not None else None
    flip_h = boolean_attribute(xfrm, "flipH")
    flip_v = boolean_attribute(xfrm, "flipV")
    try:
        left = shape.left
        top = shape.top
        width = shape.width
        height = shape.height
    except (AttributeError, InvalidXmlError, ValueError, TypeError):
        left = top = width = height = None
    if None not in (left, top, width, height):
        preset, adjustments = connector_preset(element)
        if preset is not None:
            local_path = connector_local_path(
                preset,
                adjustments,
                width,
                height,
            )
            if local_path is not None:
                points = []
                for px, py in local_path:
                    if flip_h:
                        px = width - px
                    if flip_v:
                        py = height - py
                    points.append(
                        transform_point(matrix, left + px, top + py),
                    )
                return [
                    (
                        points[index][0],
                        points[index][1],
                        points[index + 1][0],
                        points[index + 1][1],
                    )
                    for index in range(len(points) - 1)
                ]
    segment = connector_segment(shape, matrix)
    return None if segment is None else [segment]


def walk_with_matrix(shapes, matrix):
    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            child_matrix = group_matrix(getattr(shape._element, "xfrm", None))
            child_matrix = (
                matrix
                if child_matrix is None
                else compose(matrix, child_matrix)
            )
            yield from walk_with_matrix(shape.shapes, child_matrix)
            continue
        try:
            left, top = shape.left, shape.top
            width, height = shape.width, shape.height
        except (InvalidXmlError, ValueError, TypeError):
            yield shape, None, None, None, None, None
            continue
        if None in (left, top, width, height):
            yield shape, None, None, None, None, None
            continue
        rotation = shape_rotation(shape)
        shape_matrix = matrix
        if rotation:
            shape_matrix = compose(
                matrix,
                rotation_matrix(
                    left + width / 2,
                    top + height / 2,
                    rotation,
                ),
            )
        left, top, width, height = transform_box(
            shape_matrix,
            left,
            top,
            width,
            height,
        )
        segment = None
        if is_connector_shape(shape):
            segment = connector_segments(shape, shape_matrix)
        yield shape, left, top, width, height, segment


def element_local_name(element):
    tag = getattr(element, "tag", "") if element is not None else ""
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def shape_type_name(shape):
    try:
        shape_type = shape.shape_type
    except (InvalidXmlError, ValueError, TypeError, NotImplementedError):
        return None
    if shape_type is None:
        return None
    name = getattr(shape_type, "name", None)
    if isinstance(name, str):
        return name
    text = str(shape_type).strip()
    return text.split(" ", 1)[0] if text else None


def _has_custom_geometry(shape):
    element = getattr(shape, "_element", None)
    if element_local_name(element) != "sp":
        return False
    sp_pr = element.find(qn("p:spPr"))
    return sp_pr is not None and sp_pr.find(qn("a:custGeom")) is not None


def auto_shape_type_name(shape):
    element = getattr(shape, "_element", None)
    if element_local_name(element) != "sp":
        return None
    if _has_custom_geometry(shape):
        return "FREEFORM"
    try:
        auto_shape_type = shape.auto_shape_type
    except (
        AttributeError,
        InvalidXmlError,
        ValueError,
        TypeError,
        NotImplementedError,
    ):
        return None
    if auto_shape_type is None:
        return None
    name = getattr(auto_shape_type, "name", None)
    if isinstance(name, str):
        return name
    text = str(auto_shape_type).strip()
    return text.split(" ", 1)[0] if text else None


_CACHE_VALUE_TAGS = ("numCache", "numLit", "strCache", "strLit")
_MULTI_LEVEL_CACHE_TAGS = ("multiLvlStrCache", "multiLvlStrLit")
_DATE_FORMAT_TOKEN = re.compile(
    r"(?<![A-Za-z])"
    r"(?:yyyy|yy|y|mmmm|mmm|mm|m|dddd|ddd|dd|d|hh|h|ss|s)"
    r"(?![A-Za-z])",
    re.IGNORECASE,
)


def _cache_pt_count(cache):
    count_element = cache.find(qn("c:ptCount"))
    if count_element is None:
        return None
    try:
        count = int(count_element.get("val"))
    except (TypeError, ValueError):
        return None
    return max(count, 0)


def _cache_points(cache):
    points = {}
    max_index = -1
    fallback_index = 0
    for point in cache.findall(qn("c:pt")):
        index_text = point.get("idx")
        try:
            index = (
                int(index_text) if index_text is not None else fallback_index
            )
        except (TypeError, ValueError):
            index = fallback_index
        fallback_index += 1
        if index < 0:
            index = fallback_index - 1
        value_element = point.find(qn("c:v"))
        raw = value_element.text if value_element is not None else None
        points[index] = raw
        max_index = max(max_index, index)
    return points, max_index


def _parse_numeric_value(raw):
    if raw is None:
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        # Error strings such as #N/A or #DIV/0! stay readable and JSON-safe.
        return raw
    return value if math.isfinite(value) else raw


def _parse_cache_values(cache, numeric):
    points, max_index = _cache_points(cache)
    count = _cache_pt_count(cache)
    length = max(max_index + 1, count if count is not None else 0)
    if length <= 0:
        return []
    if numeric:
        return [
            _parse_numeric_value(points[index]) if index in points else None
            for index in range(length)
        ]
    return [
        points[index] if points.get(index) is not None else ""
        for index in range(length)
    ]


def cached_data_values(source):
    """Read cached point values from a chart numRef/numLit/strRef/strLit."""
    if source is None:
        return None
    for container_name in _CACHE_VALUE_TAGS:
        cache = source.find(".//" + qn("c:" + container_name))
        if cache is not None:
            return _parse_cache_values(
                cache,
                container_name.startswith("num"),
            )
    return None


def _is_date_format(format_code):
    if not isinstance(format_code, str) or not format_code:
        return False
    cleaned = re.sub(r'"[^"]*"', " ", format_code)
    cleaned = re.sub(r"\[[^\]]*\]", " ", cleaned)
    cleaned = re.sub(r"\\.", " ", cleaned)
    cleaned = re.sub(r"[_*].", " ", cleaned)
    return bool(_DATE_FORMAT_TOKEN.search(cleaned))


def _excel_serial_to_iso(serial, date1904=False):
    if (
        isinstance(serial, bool)
        or not isinstance(serial, (int, float))
        or not math.isfinite(serial)
    ):
        return None
    try:
        if date1904:
            base = datetime(1904, 1, 1)
        elif serial < 60:
            base = datetime(1899, 12, 31)
        else:
            # Excel's 1900 date system counts the fictitious 1900-02-29.
            base = datetime(1899, 12, 30)
        result = base + timedelta(seconds=int(round(serial * 86400)))
    except (OverflowError, ValueError):
        return None
    if result.hour or result.minute or result.second:
        return (
            f"{result.year:04d}-{result.month:02d}-{result.day:02d}"
            f"T{result.hour:02d}:{result.minute:02d}:{result.second:02d}"
        )
    return f"{result.year:04d}-{result.month:02d}-{result.day:02d}"


def _multi_level_categories(cache):
    levels = cache.findall(qn("c:lvl"))
    if not levels:
        return []
    level_maps = []
    max_index = -1
    for level in levels:
        points, level_max = _cache_points(level)
        level_maps.append(points)
        max_index = max(max_index, level_max)
    count = _cache_pt_count(cache)
    length = max(max_index + 1, count if count is not None else 0)
    if length <= 0:
        return []
    # Levels are stored leaf-first; flatten from outermost to leaf.
    root_to_leaf = list(reversed(level_maps))
    leaf_map = root_to_leaf[-1]
    outer_items = []
    for mapping in root_to_leaf[:-1]:
        outer_items.append(
            sorted(
                (index, raw if raw is not None else "")
                for index, raw in mapping.items()
            ),
        )
    categories = []
    for index in range(length):
        parts = []
        for items in outer_items:
            if not items:
                continue
            chosen = items[0][1]
            for point_index, text in items:
                if point_index <= index:
                    chosen = text
                else:
                    break
            if chosen:
                parts.append(chosen)
        leaf_text = leaf_map.get(index)
        if leaf_text:
            parts.append(leaf_text)
        categories.append(" / ".join(parts))
    return categories


def _category_cache(cat, date1904=False):
    if cat is None:
        return None
    for tag in _MULTI_LEVEL_CACHE_TAGS:
        cache = cat.find(".//" + qn("c:" + tag))
        if cache is not None:
            return _multi_level_categories(cache)
    cache = None
    numeric = False
    for container_name in _CACHE_VALUE_TAGS:
        cache = cat.find(".//" + qn("c:" + container_name))
        if cache is not None:
            numeric = container_name.startswith("num")
            break
    if cache is None:
        return None
    points, max_index = _cache_points(cache)
    count = _cache_pt_count(cache)
    length = max(max_index + 1, count if count is not None else 0)
    if length <= 0:
        return []
    format_element = cache.find(qn("c:formatCode"))
    format_code = format_element.text if format_element is not None else None
    is_date = numeric and _is_date_format(format_code)
    categories = []
    for index in range(length):
        raw = points.get(index)
        if raw is None or (numeric and not raw.strip()):
            categories.append("")
            continue
        if is_date:
            parsed = _parse_numeric_value(raw)
            if isinstance(parsed, (int, float)) and not isinstance(
                parsed,
                bool,
            ):
                converted = _excel_serial_to_iso(parsed, date1904)
                categories.append(converted if converted is not None else raw)
                continue
        categories.append(raw)
    return categories


def _chart_series_elements(chart):
    chart_space = getattr(chart, "_chartSpace", None)
    if chart_space is None:
        return []
    try:
        plot_area = chart_space.chart.plotArea
    except (AttributeError, InvalidXmlError, ValueError, TypeError):
        plot_area = None
    if plot_area is not None:
        try:
            return list(plot_area.iter_sers())
        except (
            AttributeError,
            InvalidXmlError,
            KeyError,
            TypeError,
            ValueError,
        ):
            pass
    try:
        return list(chart_space.findall(".//" + qn("c:ser")))
    except (AttributeError, TypeError):
        return []


def _chart_date1904(chart):
    chart_space = getattr(chart, "_chartSpace", None)
    if chart_space is None:
        return False
    try:
        return bool(chart_space.date_1904)
    except (AttributeError, InvalidXmlError, TypeError, ValueError):
        element = chart_space.find(qn("c:date1904"))
        if element is None:
            return False
        return element.get("val", "0") in ("1", "true", "True")


def _series_name(ser):
    tx = ser.find(qn("c:tx"))
    if tx is None:
        return ""
    for point in tx.findall(".//" + qn("c:pt")):
        value_element = point.find(qn("c:v"))
        if value_element is not None and value_element.text is not None:
            return value_element.text
    return ""


def _series_values(ser):
    for tag in ("c:val", "c:yVal"):
        source = ser.find(qn(tag))
        if source is None:
            continue
        values = cached_data_values(source)
        return [] if values is None else values
    return []


def _x_cache_values(source, date1904=False):
    if source is None:
        return None
    for container_name in _CACHE_VALUE_TAGS:
        cache = source.find(".//" + qn("c:" + container_name))
        if cache is None:
            continue
        numeric = container_name.startswith("num")
        values = _parse_cache_values(cache, numeric)
        if numeric:
            format_element = cache.find(qn("c:formatCode"))
            format_code = (
                format_element.text if format_element is not None else None
            )
            if _is_date_format(format_code):
                converted = []
                for value in values:
                    if isinstance(value, (int, float)) and not isinstance(
                        value,
                        bool,
                    ):
                        iso = _excel_serial_to_iso(value, date1904)
                        converted.append(iso if iso is not None else value)
                    else:
                        converted.append(value)
                values = converted
        return values
    return None


def scatter_x_values(series, date1904=False):
    element = getattr(series, "_element", None)
    if element is None:
        element = series
    if element is None or not hasattr(element, "find"):
        return None
    x_value = element.find(qn("c:xVal"))
    if x_value is None:
        return None
    return _x_cache_values(x_value, date1904)


def chart_contents(chart):
    series_elements = _chart_series_elements(chart)
    date1904 = _chart_date1904(chart)
    categories = []
    if series_elements:
        cat_element = series_elements[0].find(qn("c:cat"))
        parsed = _category_cache(cat_element, date1904)
        if parsed is not None:
            categories = parsed
    series_rows = []
    x_values = None
    for ser in series_elements:
        row = {"name": _series_name(ser), "values": _series_values(ser)}
        series_x = scatter_x_values(ser, date1904)
        if series_x is not None:
            row["x_values"] = series_x
            if x_values is None:
                x_values = series_x
        series_rows.append(row)
    result = {"categories": categories, "series": series_rows}
    if x_values is not None:
        result["x_values"] = x_values
    return result


def contents(deck):
    for page, slide in enumerate(deck.slides, 1):
        for shape, left, top, width, height in walk_with_geometry(
            slide.shapes,
        ):
            is_empty_autoshape = (
                shape.has_text_frame
                and not (shape.text or "").strip()
                and auto_shape_type_name(shape) is not None
            )
            if shape.has_text_frame and not is_empty_autoshape:
                yield {
                    "page": page,
                    "id": shape.shape_id,
                    "name": shape.name,
                    "type": "text",
                    "left": left,
                    "top": top,
                    "width": width,
                    "height": height,
                    "text": shape.text,
                }
            elif shape.has_table:
                yield {
                    "page": page,
                    "id": shape.shape_id,
                    "name": shape.name,
                    "type": "table",
                    "left": left,
                    "top": top,
                    "width": width,
                    "height": height,
                    "text": [
                        [cell.text for cell in row.cells]
                        for row in shape.table.rows
                    ],
                }
            elif shape.has_chart:
                chart = shape.chart
                entry = {
                    "page": page,
                    "id": shape.shape_id,
                    "name": shape.name,
                    "type": "chart",
                    "left": left,
                    "top": top,
                    "width": width,
                    "height": height,
                }
                entry.update(chart_contents(chart))
                yield entry
            else:
                local_name = element_local_name(
                    getattr(shape, "_element", None),
                )
                type_name = shape_type_name(shape)
                try:
                    shape_type = shape.shape_type
                except (
                    InvalidXmlError,
                    ValueError,
                    TypeError,
                    NotImplementedError,
                ):
                    shape_type = None
                media_type = None
                element = getattr(shape, "_element", None)
                if local_name == "pic" and element is not None:
                    for node in element.iter():
                        if element_local_name(node) in (
                            "videoFile",
                            "audioFile",
                            "quickTimeFile",
                            "media",
                        ):
                            media_type = "MEDIA"
                            break
                is_media = (
                    shape_type
                    in (MSO_SHAPE_TYPE.MEDIA, MSO_SHAPE_TYPE.WEB_VIDEO)
                    or type_name in ("MEDIA", "WEB_VIDEO")
                    or media_type is not None
                )
                if is_media:
                    entry_type = "shape"
                elif shape_type in (
                    MSO_SHAPE_TYPE.PICTURE,
                    MSO_SHAPE_TYPE.LINKED_PICTURE,
                ) or local_name == "pic":
                    entry_type = "picture"
                elif (
                    local_name == "cxnSp" or shape_type == MSO_SHAPE_TYPE.LINE
                ):
                    entry_type = "connector"
                else:
                    entry_type = "shape"
                if entry_type == "picture":
                    shape_type_value = "PICTURE"
                else:
                    shape_type_value = (
                        auto_shape_type_name(shape)
                        or media_type
                        or type_name
                        or local_name
                        or "UNKNOWN"
                    )
                entry = {
                    "page": page,
                    "id": shape.shape_id,
                    "name": shape.name,
                    "type": entry_type,
                    "left": left,
                    "top": top,
                    "width": width,
                    "height": height,
                    "shape_type": shape_type_value,
                }
                yield entry


def is_text_shape(shape):
    return bool(getattr(shape, "has_text_frame", False)) and bool(
        (shape.text or "").strip(),
    )


def is_connector_shape(shape):
    local_name = element_local_name(getattr(shape, "_element", None))
    if local_name == "cxnSp":
        return True
    try:
        return shape.shape_type == MSO_SHAPE_TYPE.LINE
    except (
        InvalidXmlError,
        ValueError,
        TypeError,
        NotImplementedError,
    ):
        return False


BACKGROUND_CARD_SHAPES = frozenset({"RECTANGLE", "ROUNDED_RECTANGLE"})


def is_non_text_content_shape(shape):
    """Return True for content objects such as pictures, media, tables or charts."""
    if is_text_shape(shape):
        return False
    if getattr(shape, "has_text_frame", False):
        geometry_name = auto_shape_type_name(shape)
        if geometry_name is not None:
            return geometry_name not in BACKGROUND_CARD_SHAPES
        return False
    if getattr(shape, "has_table", False) or getattr(
        shape,
        "has_chart",
        False,
    ):
        return True
    element = getattr(shape, "_element", None)
    tag = getattr(element, "tag", "") if element is not None else ""
    local_name = tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""
    if local_name in (
        "pic",
        "cxnSp",
        "graphicFrame",
        "oleObj",
        "contentPart",
    ):
        return True
    try:
        shape_type = shape.shape_type
    except (
        InvalidXmlError,
        ValueError,
        TypeError,
        NotImplementedError,
    ):
        return False
    return shape_type in {
        MSO_SHAPE_TYPE.PICTURE,
        MSO_SHAPE_TYPE.LINKED_PICTURE,
        MSO_SHAPE_TYPE.MEDIA,
        MSO_SHAPE_TYPE.WEB_VIDEO,
        MSO_SHAPE_TYPE.CHART,
        MSO_SHAPE_TYPE.TABLE,
        MSO_SHAPE_TYPE.DIAGRAM,
        MSO_SHAPE_TYPE.IGX_GRAPHIC,
        MSO_SHAPE_TYPE.EMBEDDED_OLE_OBJECT,
        MSO_SHAPE_TYPE.LINKED_OLE_OBJECT,
        MSO_SHAPE_TYPE.LINE,
    }


def segment_intersects_rect(x1, y1, x2, y2, left, top, width, height):
    """Return True when the line segment intersects the axis-aligned rectangle."""
    right = left + width
    bottom = top + height
    dx = x2 - x1
    dy = y2 - y1
    t0, t1 = 0.0, 1.0
    for p, q in (
        (-dx, x1 - left),
        (dx, right - x1),
        (-dy, y1 - top),
        (dy, bottom - y1),
    ):
        if p == 0:
            if q < 0:
                return False
            continue
        ratio = q / p
        if p < 0:
            if ratio > t1:
                return False
            if ratio > t0:
                t0 = ratio
        else:
            if ratio < t0:
                return False
            if ratio < t1:
                t1 = ratio
    return t0 <= t1


def has_text_overlap(first, second, overlap_width, overlap_height):
    return (
        overlap_width > 0
        and overlap_height > 0
        and is_text_shape(first)
        and is_text_shape(second)
    )


def has_text_content_overlap(first, second):
    (
        first_shape,
        first_left,
        first_top,
        first_width,
        first_height,
        first_segment,
    ) = first
    (
        second_shape,
        second_left,
        second_top,
        second_width,
        second_height,
        second_segment,
    ) = second
    if is_text_shape(first_shape) and is_non_text_content_shape(second_shape):
        text_rect = (first_left, first_top, first_width, first_height)
        content_shape = second_shape
        content_segment = second_segment
    elif is_text_shape(second_shape) and is_non_text_content_shape(
        first_shape,
    ):
        text_rect = (second_left, second_top, second_width, second_height)
        content_shape = first_shape
        content_segment = first_segment
    else:
        return False
    if is_connector_shape(content_shape) and content_segment is not None:
        segments = content_segment
        if len(segments) == 4 and all(
            isinstance(value, (int, float)) for value in segments
        ):
            segments = [tuple(segments)]
        return any(
            segment_intersects_rect(*segment, *text_rect)
            for segment in segments
        )
    overlap_width = min(
        first_left + first_width,
        second_left + second_width,
    ) - max(first_left, second_left)
    overlap_height = min(
        first_top + first_height,
        second_top + second_height,
    ) - max(first_top, second_top)
    return overlap_width > 0 and overlap_height > 0


def _file_mode_from_umask():
    current_umask = os.umask(0)
    os.umask(current_umask)
    return 0o666 & ~current_umask


def save(deck, output):
    output = Path(output)
    if output.suffix.lower() != ".pptx":
        raise ValueError(f"输出文件必须使用 .pptx 后缀: {output}")
    data = BytesIO()
    deck.save(data)
    check = Presentation(data)
    if len(check.slides) != len(deck.slides) or list(contents(check)) != list(
        contents(deck),
    ):
        raise ValueError("幻灯片回读不一致")
    parent = output.parent if str(output.parent) else Path(".")
    if not parent.exists() or not parent.is_dir():
        raise FileNotFoundError(f"输出目录不存在: {parent}")
    if output.exists() or output.is_symlink():
        raise FileExistsError(f"输出文件已存在: {output}")
    write_message = f"无法写入输出文件: {output}（目录不可写或权限不足）"
    temporary = None
    failure = None
    try:
        try:
            with tempfile.NamedTemporaryFile(
                dir=parent,
                prefix=f".{output.name}.",
                suffix=".tmp",
                delete=False,
            ) as target:
                temporary = Path(target.name)
                target.write(data.getvalue())
                target.flush()
                os.fsync(target.fileno())
            os.chmod(temporary, _file_mode_from_umask())
            try:
                os.link(temporary, output)
            except FileExistsError:
                failure = FileExistsError(f"输出文件已存在: {output}")
                raise failure from None
            except FileNotFoundError:
                failure = FileNotFoundError(f"输出目录不存在: {parent}")
                raise failure from None
        except FileExistsError:
            failure = FileExistsError(f"输出文件已存在: {output}")
            raise failure from None
        except FileNotFoundError:
            failure = FileNotFoundError(f"输出目录不存在: {parent}")
            raise failure from None
        except OSError:
            failure = OSError(write_message)
            raise failure from None
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                if failure is None:
                    raise OSError(write_message) from None


# SequenceMatcher is quadratic on repetitive text with autojunk disabled.
# Keep the matched middle short enough that even periodic anti-matches stay
# well below interactive latency; longer middle regions fall back to the
# change-boundary run style so edits stay responsive.
MAX_SEQUENCE_MATCH_MIDDLE = 128


def remove_run(run):
    """Remove an emptied run unless it carries non-text content."""
    element = run._r
    if any(
        child.tag.rsplit("}", 1)[-1] not in ("rPr", "t") for child in element
    ):
        run.text = ""
        return
    parent = element.getparent()
    if parent is not None:
        parent.remove(element)


def _same_character_class(first, second):
    """Return True for numeric boundary continuations such as digit after digit."""
    return first.isdigit() and second.isdigit()


def _run_owner_at(owners, empty_at, position, inserted="", source=None):
    """Pick the run owning text inserted or replaced at a boundary.

    Zero-length runs anchored at the edit boundary take precedence, in run
    order, so their formatting is not lost when text is inserted into them.
    At a boundary between runs, inserted digits that continue a preceding
    digit inherit the preceding numeric run (for example 100 -> 1000 or
    10% -> 100%); other changes inherit the following run. Appending at the
    end uses the last run.
    """
    boundary_runs = empty_at.get(position)
    if boundary_runs:
        return boundary_runs[0]
    if 0 <= position < len(owners):
        if (
            inserted
            and source
            and 0 < position <= len(source)
            and owners[position - 1] != owners[position]
            and _same_character_class(inserted[0], source[position - 1])
        ):
            return owners[position - 1]
        return owners[position]
    if owners:
        return owners[-1]
    return 0


def _middle_owners(
    owners,
    empty_at,
    middle_start,
    before,
    after,
    source=None,
):
    if not after:
        return []
    if not before:
        owner = _run_owner_at(
            owners,
            empty_at,
            middle_start,
            after[:1],
            source,
        )
        return [owner] * len(after)
    if (
        len(before) > MAX_SEQUENCE_MATCH_MIDDLE
        or len(after) > MAX_SEQUENCE_MATCH_MIDDLE
    ):
        owner = _run_owner_at(
            owners,
            empty_at,
            middle_start,
            after[:1],
            source,
        )
        return [owner] * len(after)
    result = []
    matcher = difflib.SequenceMatcher(None, before, after, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            result.extend(owners[middle_start + i1 : middle_start + i2])
        elif tag in ("replace", "insert"):
            owner = _run_owner_at(
                owners,
                empty_at,
                middle_start + i1,
                after[j1:j2],
                source,
            )
            result.extend([owner] * (j2 - j1))
    return result


def update_runs(runs, after):  # pylint: disable=too-many-statements
    """Replace paragraph text while preserving formatting of unchanged text.

    The longest common prefix and suffix are anchored first and mapped
    directly to their original runs, including repeated text near either
    end. SequenceMatcher only aligns the remaining middle region when both
    sides stay within MAX_SEQUENCE_MATCH_MIDDLE characters (128), keeping
    even periodic inputs fast; longer middle regions use the change-boundary
    run style. Unchanged characters keep the formatting of the run that
    owned them, while inserted or replaced characters inherit the run where
    the change begins, or the adjacent zero-length run at that boundary.
    Originally empty runs are kept when they receive inserted text, remain
    as formatting placeholders, or represent empty formatted runs. When all
    text is cleared, the first run stays empty together with any originally
    empty runs; other cleared non-empty runs are removed.
    """
    before = "".join(run.text for run in runs)
    if not runs:
        if after:
            raise ValueError("没有可更新的文本运行")
        return
    if len(runs) == 1:
        runs[0].text = after
        return
    original_texts = [run.text for run in runs]
    owners = []
    empty_at = {}
    position = 0
    for index, run in enumerate(runs):
        text = run.text
        if text:
            owners.extend([index] * len(text))
            position += len(text)
        else:
            empty_at.setdefault(position, []).append(index)
    if not before:
        owners_for_after = _run_owner_at(owners, empty_at, 0)
        new_owners = [owners_for_after] * len(after)
    else:
        before_length = len(before)
        after_length = len(after)
        prefix = 0
        prefix_limit = min(before_length, after_length)
        while prefix < prefix_limit and before[prefix] == after[prefix]:
            prefix += 1
        suffix = 0
        suffix_limit = min(
            before_length - prefix,
            after_length - prefix,
        )
        while (
            suffix < suffix_limit
            and before[before_length - 1 - suffix]
            == after[after_length - 1 - suffix]
        ):
            suffix += 1
        new_owners = list(owners[:prefix])
        middle_before = before[prefix : before_length - suffix]
        middle_after = after[prefix : after_length - suffix]
        new_owners.extend(
            _middle_owners(
                owners,
                empty_at,
                prefix,
                middle_before,
                middle_after,
                before,
            ),
        )
        new_owners.extend(owners[before_length - suffix :])
        if len(new_owners) != len(after):
            new_owners = [owners[0] if owners else 0] * len(after)
    assigned = [[] for _ in runs]
    for character, owner in zip(after, new_owners):
        assigned[owner].append(character)
    keep_any = any(assigned)
    for index, (run, characters) in enumerate(zip(runs, assigned)):
        text = "".join(characters)
        if text:
            run.text = text
        elif not keep_any:
            if index > 0 and original_texts[index]:
                remove_run(run)
            else:
                run.text = ""
        elif original_texts[index]:
            remove_run(run)
        else:
            run.text = ""


REQUIRED_EDIT_KEYS = ("page", "id", "before", "after")
ALLOWED_EDIT_KEYS = frozenset(REQUIRED_EDIT_KEYS)


def replace(deck, edits):
    if not isinstance(edits, list) or not edits:
        raise ValueError("修改内容必须是非空 JSON 列表")
    targets = {}
    for index, edit in enumerate(edits, 1):
        if not isinstance(edit, dict):
            raise ValueError(f"第 {index} 项修改必须是 JSON 对象")
        missing = [key for key in REQUIRED_EDIT_KEYS if key not in edit]
        if missing:
            raise ValueError(
                f"第 {index} 项修改缺少字段: {', '.join(missing)}",
            )
        unknown = [key for key in edit if key not in ALLOWED_EDIT_KEYS]
        if unknown:
            raise ValueError(
                f"第 {index} 项修改包含未知字段: "
                + ", ".join(str(key) for key in unknown),
            )
        page, number = edit["page"], edit["id"]
        if not isinstance(page, int) or isinstance(page, bool):
            raise ValueError(f"第 {index} 项修改的 page 必须是整数")
        if not isinstance(number, int) or isinstance(number, bool):
            raise ValueError(f"第 {index} 项修改的 id 必须是整数")
        for field in ("before", "after"):
            if not isinstance(edit[field], str):
                raise ValueError(
                    f"第 {index} 项修改的 {field} 必须是字符串",
                )
        if any(
            char != "\t" and (ord(char) < 0x20 or ord(char) == 0x7F)
            for char in edit["after"]
        ):
            raise ValueError(
                f"第 {index} 项修改的 after 不能包含换行或控制字符",
            )
        if not 1 <= page <= len(deck.slides):
            raise ValueError(
                f"第 {index} 项修改的页码越界: {page}"
                f"（共 {len(deck.slides)} 页）",
            )
        if (page, number) in targets:
            raise ValueError(
                f"第 {index} 项修改重复指定目标: 第 {page} 页对象 {number}"
                f"（已在第 {targets[(page, number)]} 项修改中指定）",
            )
        targets[(page, number)] = index
        shapes = list(walk(deck.slides[page - 1].shapes))
        matches = [s for s in shapes if s.shape_id == number]
        if not matches:
            raise ValueError(
                f"第 {index} 项修改在第 {page} 页未找到对象 {number}",
            )
        if len(matches) > 1:
            raise ValueError(
                f"第 {index} 项修改在第 {page} 页匹配到多个对象 {number}",
            )
        shape = matches[0]
        if not shape.has_text_frame:
            raise ValueError(
                f"第 {index} 项修改的对象 {number} 不是文本框（第 {page} 页）",
            )
        if shape.text != edit["before"]:
            raise ValueError(
                f"第 {index} 项修改的原文不匹配: 第 {page} 页对象 {number} "
                f"期望 {edit['before']!r}，实际 {shape.text!r}",
            )
        paragraphs = shape.text_frame.paragraphs
        if len(paragraphs) != 1:
            raise ValueError(
                f"第 {index} 项修改仅支持单段文本框: 第 {page} 页对象 {number}",
            )
        p = paragraphs[0]
        if "".join(run.text for run in p.runs) != shape.text:
            raise ValueError(
                f"第 {index} 项修改的文本包含特殊域或换行: "
                f"第 {page} 页对象 {number}",
            )
        runs = p.runs or (p.add_run(),)
        update_runs(runs, edit["after"])


READ_ERRORS = (
    OSError,
    ValueError,
    KeyError,
    TypeError,
    PackageNotFoundError,
    InvalidXmlError,
    BadZipFile,
    XMLSyntaxError,
    NotImplementedError,
)


def report_overlap(first, second, page_number, emit=print):
    (
        first_shape,
        first_left,
        first_top,
        first_width,
        first_height,
        _first_segment,
    ) = first
    (
        second_shape,
        second_left,
        second_top,
        second_width,
        second_height,
        _second_segment,
    ) = second
    overlap_width = min(
        first_left + first_width,
        second_left + second_width,
    ) - max(first_left, second_left)
    overlap_height = min(
        first_top + first_height,
        second_top + second_height,
    ) - max(first_top, second_top)
    if has_text_overlap(
        first_shape,
        second_shape,
        overlap_width,
        overlap_height,
    ):
        emit(
            json.dumps(
                {
                    "warning": "文本对象几何重叠，请检查是否有意叠放",
                    "page": page_number,
                    "objects": [first_shape.shape_id, second_shape.shape_id],
                },
                ensure_ascii=False,
            ),
        )
        return
    if not has_text_content_overlap(first, second):
        return
    if is_text_shape(first_shape):
        object_ids = [first_shape.shape_id, second_shape.shape_id]
    else:
        object_ids = [second_shape.shape_id, first_shape.shape_id]
    emit(
        json.dumps(
            {
                "warning": "文本对象与其他对象几何重叠，请检查是否有意叠放",
                "page": page_number,
                "objects": object_ids,
            },
            ensure_ascii=False,
        ),
    )


def report_page_warnings(
    slide,
    page_number,
    slide_width,
    slide_height,
    emit=print,
):
    shapes = [
        item
        for item in walk_with_geometry_and_segments(slide.shapes)
        if None not in item[1:5]
    ]
    for shape, left, top, width, height, _segment in shapes:
        if (
            left < 0
            or top < 0
            or left + width > slide_width
            or top + height > slide_height
        ):
            emit(
                json.dumps(
                    {
                        "warning": "对象超出幻灯片画布",
                        "page": page_number,
                        "object": shape.shape_id,
                    },
                    ensure_ascii=False,
                ),
            )
    for index, first in enumerate(shapes):
        for second in shapes[index + 1 :]:
            report_overlap(first, second, page_number, emit)


def load_presentation(parser, input_path):
    """Open a .pptx deck, reporting missing or legacy files in Chinese."""
    path = Path(input_path)
    if path.suffix.lower() == ".ppt":
        parser.error(
            f"无法读取演示文稿: {input_path}"
            "（仅支持 .pptx，请先将旧版 .ppt 另存为 .pptx）",
        )
    if not path.exists():
        parser.error(f"无法读取演示文稿: {input_path}（文件不存在）")
    if not path.is_file():
        parser.error(f"无法读取演示文稿: {input_path}（不是文件）")
    try:
        deck = Presentation(input_path)
        for slide in deck.slides:
            _ = slide.shapes
        return deck
    except READ_ERRORS:
        parser.error(
            f"无法读取演示文稿: {input_path}"
            "（不是有效的 .pptx 文件或文件已损坏；"
            "旧版 .ppt 请先另存为 .pptx）",
        )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("input")
    parser.add_argument("--edits", type=Path)
    parser.add_argument("--out")
    parser.add_argument("--page", type=int)
    args = parser.parse_args()
    deck = load_presentation(parser, args.input)
    try:
        if args.page is not None and not 1 <= args.page <= len(deck.slides):
            parser.error(
                f"页码越界: {args.page}（共 {len(deck.slides)} 页）",
            )
        if args.edits or args.out:
            if not args.edits or not args.out:
                parser.error("请同时提供 --edits 和 --out")
            try:
                edits_text = args.edits.read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError) as exc:
                parser.error(f"无法读取修改文件: {args.edits}（{exc}）")
            try:
                edits = json.loads(edits_text)
            except ValueError as exc:
                parser.error(f"修改文件不是有效 JSON: {exc}")
            try:
                replace(deck, edits)
                save(deck, args.out)
            except (
                KeyError,
                PackageNotFoundError,
                InvalidXmlError,
                BadZipFile,
                XMLSyntaxError,
                NotImplementedError,
            ):
                parser.error(
                    f"无法读取演示文稿: {args.input}"
                    "（不是有效的 .pptx 文件或文件已损坏）",
                )
            except (ValueError, OSError, TypeError) as exc:
                parser.error(str(exc))
            print(args.out, len(deck.slides), "页")
            return
        lines = [
            f"{len(deck.slides)} 页，以下为页码、对象 ID、名称、类型、"
            "几何位置"
            f"（画布 {deck.slide_width}×{deck.slide_height} EMU）和内容",
        ]
        for row in contents(deck):
            if args.page is None or row["page"] == args.page:
                lines.append(json.dumps(row, ensure_ascii=False))
        for page_number, slide in enumerate(deck.slides, 1):
            if args.page is None or page_number == args.page:
                report_page_warnings(
                    slide,
                    page_number,
                    deck.slide_width,
                    deck.slide_height,
                    lines.append,
                )
        print("\n".join(lines))
    except READ_ERRORS:
        parser.error(
            f"无法读取演示文稿: {args.input}"
            "（不是有效的 .pptx 文件或文件已损坏；"
            "旧版 .ppt 请先另存为 .pptx）",
        )


if __name__ == "__main__":
    main()
