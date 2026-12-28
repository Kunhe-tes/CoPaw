# -*- coding: utf-8 -*-
"""Inspect a workbook, update cells or append rows to an ordinary range."""

import argparse
import json
import math
import os
import re
import tempfile
import zlib
from copy import copy
from datetime import date, datetime, time, timedelta
from io import BytesIO
from pathlib import Path
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile, LargeZipFile

from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.styles.numbers import is_date_format
from openpyxl.utils import (
    column_index_from_string,
    coordinate_to_tuple,
    get_column_letter,
    range_boundaries,
)
from openpyxl.utils.datetime import to_excel
from openpyxl.utils.exceptions import InvalidFileException
from openpyxl.worksheet.cell_range import CellRange, MultiCellRange

import legacy_xls

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ISO_DATETIME_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?$",
)
_ISO_TIME_RE = re.compile(r"^\d{2}:\d{2}(?::\d{2}(?:\.\d{1,6})?)?$")
_SIMPLE_SUM_RE = re.compile(
    r"=SUM\((\$?[A-Za-z]{1,3}\$?\d+):(\$?[A-Za-z]{1,3}\$?\d+)\)",
    re.I,
)
_REF_PART_RE = re.compile(r"^(\$?[A-Za-z]{1,3})(\$?)(\d+)$", re.I)
_PRINT_CELL_RE = re.compile(r"^(\$?[A-Za-z]{1,3})(\$?)(\d+)$", re.I)
_CELL_RANGE_RE = re.compile(
    r"^\$?[A-Za-z]{1,3}\$?\d+(?::\$?[A-Za-z]{1,3}\$?\d+)?$",
)
_FULL_COLUMN_RE = re.compile(r"^\$?[A-Za-z]{1,3}:\$?[A-Za-z]{1,3}$")
_FULL_ROW_RE = re.compile(r"^\$?(\d+):\$?(\d+)$")
_DEFINED_NAME_RE = re.compile(
    r"^(?:[^\W\d_]|[_\\])[\w.\\]*$",
    re.UNICODE,
)
_MAX_DEFINED_NAME_DEPTH = 16
_CELL_ENDPOINT_SCAN_RE = re.compile(r"\$?[A-Za-z]{1,3}\$?\d+")
_FULL_ROW_RANGE_SCAN_RE = re.compile(r"\$?\d+:\$?\d+")
_FULL_COL_RANGE_SCAN_RE = re.compile(
    r"\$?[A-Za-z]{1,3}:\$?[A-Za-z]{1,3}",
)
_FORMULA_NAME_SCAN_RE = re.compile(
    r"(?:[^\W\d_]|[_\\])[\w.\\]*",
    re.UNICODE,
)
_NUMBER_SCAN_RE = re.compile(
    r"(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?",
)
_ERROR_LITERAL_SCAN_RE = re.compile(
    r"#(?:GETTING_DATA|UNKNOWN!|BLOCKED!|CONNECT!|SPILL!|VALUE!"
    r"|FIELD!|BUSY!|CALC!|DIV/0!|NULL!|NAME\?|NUM!|N/A|REF!)",
    re.IGNORECASE,
)
_NUMERIC_LITERAL_SCAN_RE = re.compile(
    r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?",
)
# openpyxl rounds date/time serials to 1 ms when reading a workbook back.
# Keep the tolerance just under 1 ms so rounding noise is accepted while
# distinct 1 ms values remain distinguishable.
_SERIAL_MATCH_TOLERANCE_DAYS = 0.000999 / 86400.0
_TIME_MATCH_TOLERANCE_SECONDS = _SERIAL_MATCH_TOLERANCE_DAYS * 86400.0


def _strip_implicit_intersection(text):
    text = text.strip()
    while text.startswith("@"):
        text = text[1:].lstrip()
    return text


def _split_sheet_qualifier(operand):
    in_quote = False
    index = 0
    while index < len(operand):
        char = operand[index]
        if char == "'":
            if (
                in_quote
                and index + 1 < len(operand)
                and operand[index + 1] == "'"
            ):
                index += 2
                continue
            in_quote = not in_quote
        elif char == "!" and not in_quote:
            return operand[:index], operand[index + 1 :]
        index += 1
    return None, operand


def _parse_sheet_prefix(prefix):
    if not prefix:
        return None
    parts = []
    index = 0
    length = len(prefix)
    while index < length:
        if prefix[index] == "'":
            index += 1
            buffer = []
            closed = False
            while index < length:
                if prefix[index] == "'":
                    if index + 1 < length and prefix[index + 1] == "'":
                        buffer.append("'")
                        index += 2
                    else:
                        index += 1
                        closed = True
                        break
                else:
                    buffer.append(prefix[index])
                    index += 1
            if not closed:
                return None
            segment = "".join(buffer)
            if ":" in segment:
                pieces = segment.split(":")
                if any(not piece for piece in pieces):
                    return None
                parts.extend(pieces)
            else:
                parts.append(segment)
            if index < length:
                if prefix[index] != ":":
                    return None
                index += 1
                if index == length:
                    return None
        else:
            end = index
            while end < length and prefix[end] != ":":
                if prefix[end] == "'":
                    return None
                end += 1
            segment = prefix[index:end]
            if not segment:
                return None
            parts.append(segment)
            index = end
            if index < length:
                index += 1
                if index == length:
                    return None
    if not parts:
        return None
    if any("[" in part or "]" in part for part in parts):
        return []
    return parts


def _split_unquoted_colon(text):
    parts = []
    in_quote = False
    start = 0
    index = 0
    while index < len(text):
        char = text[index]
        if char == "'":
            if in_quote and index + 1 < len(text) and text[index + 1] == "'":
                index += 2
                continue
            in_quote = not in_quote
        elif char == ":" and not in_quote:
            parts.append(text[start:index])
            start = index + 1
        index += 1
    parts.append(text[start:])
    return parts


def _coordinate_kind(coord):
    if not isinstance(coord, str):
        return "unknown"
    text = _strip_implicit_intersection(coord)
    if not text:
        return "unknown"
    if _FULL_COLUMN_RE.fullmatch(text):
        return "column"
    if _FULL_ROW_RE.fullmatch(text):
        return "row"
    if _CELL_RANGE_RE.fullmatch(text):
        return "cell"
    return "unknown"


def _coordinate_rows(coord):
    if not isinstance(coord, str):
        return None
    text = _strip_implicit_intersection(coord)
    if not text:
        return None
    if _FULL_COLUMN_RE.fullmatch(text):
        try:
            min_col, _, max_col, _ = range_boundaries(
                text.replace("$", "").upper(),
            )
        except (ValueError, TypeError):
            return None
        if not (
            isinstance(min_col, int)
            and isinstance(max_col, int)
            and 1 <= min_col <= 16384
            and 1 <= max_col <= 16384
        ):
            return None
        return (1, 1048576)
    full_row = _FULL_ROW_RE.fullmatch(text)
    if full_row:
        try:
            min_row = int(full_row.group(1))
            max_row = int(full_row.group(2))
        except ValueError:
            return None
        if 1 <= min_row <= max_row <= 1048576:
            return (min_row, max_row)
        return None
    if _CELL_RANGE_RE.fullmatch(text):
        try:
            min_col, min_row, max_col, max_row = range_boundaries(
                text.replace("$", "").upper(),
            )
        except (ValueError, TypeError):
            return None
        if not all(
            isinstance(value, int)
            for value in (min_col, min_row, max_col, max_row)
        ):
            return None
        if not (
            1 <= min_col <= 16384
            and 1 <= max_col <= 16384
            and 1 <= min_row <= 1048576
            and 1 <= max_row <= 1048576
        ):
            return None
        return (min(min_row, max_row), max(min_row, max_row))
    return None


def _lookup_defined_name(defined_names, name):
    if not defined_names or not isinstance(name, str):
        return None
    try:
        if name in defined_names:
            return defined_names[name]
        folded = name.casefold()
        for key in defined_names:
            if isinstance(key, str) and key.casefold() == folded:
                return defined_names[key]
    except Exception:  # pylint: disable=broad-except
        return None
    return None


def _find_sheet_by_title(book, title):
    if book is None or not isinstance(title, str):
        return None
    for sheet in book.worksheets:
        if sheet.title.casefold() == title.casefold():
            return sheet
    return None


def _sheet_title(value):
    if isinstance(value, str):
        return value
    return getattr(value, "title", None)


def _lookup_name_definition(book, scope_title, name):
    scope_sheet = _find_sheet_by_title(book, scope_title)
    if scope_sheet is not None:
        defined_name = _lookup_defined_name(scope_sheet.defined_names, name)
        if defined_name is not None:
            return defined_name, scope_sheet.title
    if book is not None:
        defined_name = _lookup_defined_name(book.defined_names, name)
        if defined_name is not None:
            local_index = getattr(defined_name, "localSheetId", None)
            if isinstance(local_index, int) and 0 <= local_index < len(
                book.worksheets,
            ):
                return defined_name, book.worksheets[local_index].title
            return defined_name, scope_title
    return None, None


def _scan_quoted_formula(text, index, quote):
    length = len(text)
    position = index + 1
    while position < length:
        if text[position] == quote:
            if position + 1 < length and text[position + 1] == quote:
                position += 2
                continue
            return position + 1, True
        position += 1
    return length, False


def _skip_bracket_formula(text, index):
    length = len(text)
    position = index
    depth = 0
    while position < length:
        char = text[position]
        if char == "'":
            position += 2
            continue
        if char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
            if depth <= 0:
                return position + 1
        position += 1
    return length


def _is_formula_word_char(char):
    return char.isalnum() or char in "_.\\$"


def _is_sheet_name_char(char):
    return char.isalnum() or char in "_.[]\\$"


def _scan_sheet_prefix(text, index):
    length = len(text)
    position = index
    segment_started = False
    while position < length:
        char = text[position]
        if char == "'":
            end, closed = _scan_quoted_formula(text, position, "'")
            if not closed:
                return None
            segment_started = True
            position = end
            continue
        if char == "!":
            if not segment_started:
                return None
            return position + 1
        if char == ":":
            if not segment_started:
                return None
            segment_started = False
            position += 1
            continue
        if _is_sheet_name_char(char):
            segment_started = True
            position += 1
            continue
        return None
    return None


def _is_function_call_ahead(text, index):
    return index < len(text) and text[index] == "("


def _scan_reference_base(text, index):
    length = len(text)
    if index >= length:
        return None
    match = _FULL_ROW_RANGE_SCAN_RE.match(text, index)
    if match is not None:
        end = match.end()
        if (
            end >= length or not _is_formula_word_char(text[end])
        ) and not _is_function_call_ahead(text, end):
            return end
    match = _FULL_COL_RANGE_SCAN_RE.match(text, index)
    if match is not None:
        end = match.end()
        if (
            end >= length or not _is_formula_word_char(text[end])
        ) and not _is_function_call_ahead(text, end):
            return end
    match = _CELL_ENDPOINT_SCAN_RE.match(text, index)
    if match is not None:
        end = match.end()
        if (
            end >= length or not _is_formula_word_char(text[end])
        ) and not _is_function_call_ahead(text, end):
            if end < length and text[end] == ":":
                second = _CELL_ENDPOINT_SCAN_RE.match(text, end + 1)
                if second is not None:
                    second_end = second.end()
                    if (
                        second_end >= length
                        or not _is_formula_word_char(text[second_end])
                    ) and not _is_function_call_ahead(text, second_end):
                        return second_end
            return end
    match = _FORMULA_NAME_SCAN_RE.match(text, index)
    if match is not None:
        end = match.end()
        if end < length and _is_formula_word_char(text[end]):
            return None
        if _is_function_call_ahead(text, end):
            return None
        if end < length and text[end] == "[":
            end = _skip_bracket_formula(text, end)
        return end
    return None


def _scan_operand(text, index):
    length = len(text)
    start = index
    position = index
    while position < length and text[position] == "@":
        position += 1
        while position < length and text[position].isspace():
            position += 1
    if position >= length:
        return None
    prefix_end = _scan_sheet_prefix(text, position)
    prefix_found = False
    if prefix_end is not None:
        prefix_found = True
        position = prefix_end
        while position < length and (
            text[position].isspace() or text[position] == "@"
        ):
            position += 1
    base_end = _scan_reference_base(text, position)
    if base_end is None:
        return None
    if not prefix_found:
        base_text = text[position:base_end].strip()
        if base_text.casefold() in ("true", "false"):
            return None
    return base_end, text[start:base_end]


def _scan_formula_operands(formula):
    operands = []
    length = len(formula)
    index = 0
    while index < length:
        char = formula[index]
        if char == '"':
            end, _ = _scan_quoted_formula(formula, index, '"')
            index = max(end, index + 1)
            continue
        if char == "#":
            match = _ERROR_LITERAL_SCAN_RE.match(formula, index)
            index = match.end() if match is not None else index + 1
            continue
        if char in "'@[$_.\\" or char.isalpha() or char.isdigit():
            result = _scan_operand(formula, index)
            if result is not None:
                end, operand = result
                if operand:
                    operands.append(operand)
                index = max(end, index + 1)
                continue
            if char == "'":
                end, _ = _scan_quoted_formula(formula, index, "'")
                index = max(end, index + 1)
            elif char == "[":
                index = max(_skip_bracket_formula(formula, index), index + 1)
            elif char == "@":
                index += 1
            elif char.isdigit() or char == ".":
                match = _NUMBER_SCAN_RE.match(formula, index)
                index = match.end() if match is not None else index + 1
                while index < length and _is_formula_word_char(formula[index]):
                    index += 1
            else:
                token_start = index
                index += 1
                while index < length and _is_formula_word_char(formula[index]):
                    index += 1
                token = formula[token_start:index]
                if (
                    token.upper() == "OFFSET"
                    and index < length
                    and formula[index] == "("
                ):
                    # OFFSET's base is handled by dynamic call analysis; do not
                    # emit it as an independent reference.
                    close = _match_formula_paren(formula, index)
                    index = length if close is None else close + 1
                    continue
                if index < length and formula[index] == "[":
                    index = _skip_bracket_formula(formula, index)
            continue
        index += 1
    return operands


def _fallback_formula_operands(formula):
    if not isinstance(formula, str):
        return []
    return _scan_formula_operands(formula.strip())


def _parse_formula_operands(formula):
    if not isinstance(formula, str):
        return []
    text = formula.strip()
    if not text:
        return []
    try:
        return _scan_formula_operands(text)
    except Exception:  # pylint: disable=broad-except
        return _fallback_formula_operands(text)


def _iter_coordinate_items(
    coord,
    span,
    book,
    context_title,
    seen,
    depth,
):
    if span is None:
        scope_title = context_title
    elif len(span) == 1:
        scope_title = span[0]
    else:
        scope_title = None
    if _DEFINED_NAME_RE.fullmatch(coord):
        defined_name, owner_title = _lookup_name_definition(
            book,
            scope_title,
            coord,
        )
        if defined_name is not None:
            key = ((owner_title or "").casefold(), coord.casefold())
            if depth < _MAX_DEFINED_NAME_DEPTH and key not in seen:
                formula = getattr(defined_name, "attr_text", None)
                if isinstance(formula, str):
                    yield from _iter_formula_items(
                        formula,
                        book,
                        owner_title,
                        seen | {key},
                        depth + 1,
                    )
            return
    yield (
        "ref",
        (
            context_title,
            span,
            _coordinate_rows(coord),
            span is not None,
            _coordinate_kind(coord),
        ),
    )


def _iter_coordinate_refs(
    coord,
    span,
    book,
    context_title,
    seen,
    depth,
):
    for kind, payload in _iter_coordinate_items(
        coord,
        span,
        book,
        context_title,
        seen,
        depth,
    ):
        if kind == "ref":
            yield payload


def _iter_operand_items(operand, book, context_title, seen, depth):
    operand = _strip_implicit_intersection(operand)
    if not operand:
        return
    prefix, rest = _split_sheet_qualifier(operand)
    base_span = None
    if prefix is not None:
        parsed = _parse_sheet_prefix(prefix)
        if not parsed:
            return
        base_span = parsed
    rest = _strip_implicit_intersection(rest)
    parts = _split_unquoted_colon(rest)
    if len(parts) > 1 and any(
        _split_sheet_qualifier(_strip_implicit_intersection(part))[0]
        is not None
        for part in parts[1:]
    ):
        endpoints = parts
    else:
        endpoints = [rest]
    for endpoint in endpoints:
        endpoint = _strip_implicit_intersection(endpoint)
        if not endpoint:
            continue
        endpoint_prefix, endpoint_rest = _split_sheet_qualifier(endpoint)
        span = base_span
        coord = endpoint
        if endpoint_prefix is not None:
            parsed = _parse_sheet_prefix(endpoint_prefix)
            if not parsed:
                continue
            span = parsed
            coord = endpoint_rest
        coord = _strip_implicit_intersection(coord)
        if not coord:
            continue
        yield from _iter_coordinate_items(
            coord,
            span,
            book,
            context_title,
            seen,
            depth,
        )


def _iter_operand_refs(operand, book, context_title, seen, depth):
    for kind, payload in _iter_operand_items(
        operand,
        book,
        context_title,
        seen,
        depth,
    ):
        if kind == "ref":
            yield payload


def _match_formula_paren(text, open_index):
    length = len(text)
    position = open_index
    depth = 0
    while position < length:
        char = text[position]
        if char in "\"'":
            end, closed = _scan_quoted_formula(text, position, char)
            if not closed:
                return None
            position = end
            continue
        if char == "[":
            position = _skip_bracket_formula(text, position)
            continue
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return position
        position += 1
    return None


def _split_formula_args(text, start, end):
    args = []
    argument_start = start
    depth = 0
    position = start
    while position < end:
        char = text[position]
        if char in "\"'":
            quote_end, _ = _scan_quoted_formula(text, position, char)
            position = min(max(quote_end, position + 1), end)
            continue
        if char == "[":
            bracket_end = _skip_bracket_formula(text, position)
            position = min(max(bracket_end, position + 1), end)
            continue
        if char in "({":
            depth += 1
        elif char in ")}":
            if depth > 0:
                depth -= 1
        elif char == "," and depth == 0:
            args.append(text[argument_start:position])
            argument_start = position + 1
        position += 1
    args.append(text[argument_start:end])
    return args


def _parse_formula_string_literal(text):
    if not isinstance(text, str):
        return None
    text = text.strip()
    if not text.startswith('"'):
        return None
    end, closed = _scan_quoted_formula(text, 0, '"')
    if not closed or end != len(text):
        return None
    return text[1:-1].replace('""', '"')


def _parse_numeric_literal(text):
    if not isinstance(text, str):
        return None
    text = text.strip()
    if not text or _NUMERIC_LITERAL_SCAN_RE.fullmatch(text) is None:
        return None
    try:
        value = float(text)
    except (ValueError, OverflowError):
        return None
    if not math.isfinite(value):
        return None
    return value


def _parse_integer_literal(text):
    value = _parse_numeric_literal(text)
    if value is None or not value.is_integer():
        return None
    try:
        return int(value)
    except (ValueError, OverflowError):
        return None


def _coordinate_bounds(coord):
    if not isinstance(coord, str):
        return None
    text = _strip_implicit_intersection(coord)
    if not text:
        return None
    if _FULL_COLUMN_RE.fullmatch(text):
        try:
            min_col, _, max_col, _ = range_boundaries(
                text.replace("$", "").upper(),
            )
        except (ValueError, TypeError):
            return None
        if not (
            isinstance(min_col, int)
            and isinstance(max_col, int)
            and 1 <= min_col <= max_col <= 16384
        ):
            return None
        return (min_col, 1, max_col, 1048576)
    if _FULL_ROW_RE.fullmatch(text):
        match = _FULL_ROW_RE.fullmatch(text)
        try:
            min_row = int(match.group(1))
            max_row = int(match.group(2))
        except (ValueError, TypeError):
            return None
        if not 1 <= min_row <= max_row <= 1048576:
            return None
        return (1, min_row, 16384, max_row)
    if _CELL_RANGE_RE.fullmatch(text):
        try:
            min_col, min_row, max_col, max_row = range_boundaries(
                text.replace("$", "").upper(),
            )
        except (ValueError, TypeError):
            return None
        if not all(
            isinstance(value, int)
            for value in (min_col, min_row, max_col, max_row)
        ):
            return None
        if not (
            1 <= min_col <= max_col <= 16384
            and 1 <= min_row <= max_row <= 1048576
        ):
            return None
        return (min_col, min_row, max_col, max_row)
    return None


def _parse_offset_base(argument):
    if not isinstance(argument, str):
        return None
    text = _strip_implicit_intersection(argument)
    if not text:
        return None
    prefix, rest = _split_sheet_qualifier(text)
    span = None
    if prefix is not None:
        parsed = _parse_sheet_prefix(prefix)
        if not parsed:
            return None
        span = parsed
    rest = _strip_implicit_intersection(rest)
    kind = _coordinate_kind(rest)
    bounds = _coordinate_bounds(rest)
    if bounds is None:
        return None
    return span, bounds, kind


def _parse_offset_dimension(argument):
    if argument is None or not argument.strip():
        return True, None
    value = _parse_integer_literal(argument)
    if value is None or value <= 0:
        return False, None
    return True, value


def _offset_rows(bounds, row_offset, col_offset, height, width):
    min_col, min_row, max_col, max_row = bounds
    if height is None:
        height = max_row - min_row + 1
    if width is None:
        width = max_col - min_col + 1
    if height <= 0 or width <= 0:
        return None
    new_min_col = min_col + col_offset
    new_min_row = min_row + row_offset
    new_max_col = new_min_col + width - 1
    new_max_row = new_min_row + height - 1
    if not (
        1 <= new_min_col <= new_max_col <= 16384
        and 1 <= new_min_row <= new_max_row <= 1048576
    ):
        return None
    return (new_min_row, new_max_row)


def _analyze_dynamic_call_items(
    name,
    args,
    book,
    context_title,
    seen,
    depth,
):
    if name == "INDIRECT":
        if len(args) not in (1, 2):
            yield ("unknown", name)
            return
        literal = _parse_formula_string_literal(args[0])
        if literal is None:
            yield ("unknown", name)
            return
        if len(args) == 2:
            style = args[1].strip()
            if style.upper() != "TRUE" and _parse_numeric_literal(style) != 1:
                # FALSE/0 means R1C1 style; other expressions or numbers
                # cannot be statically confirmed as A1 references.
                yield ("unknown", name)
                return
        if depth >= _MAX_DEFINED_NAME_DEPTH:
            yield ("unknown", name)
            return
        yield from _iter_formula_items(
            literal,
            book,
            context_title,
            seen,
            depth + 1,
        )
        return
    if name == "OFFSET":
        if len(args) < 3 or len(args) > 5:
            yield ("unknown", name)
            return
        base = _parse_offset_base(args[0])
        rows = _parse_integer_literal(args[1])
        cols = _parse_integer_literal(args[2])
        if base is None or rows is None or cols is None:
            yield ("unknown", name)
            return
        height = None
        if len(args) >= 4:
            valid, height = _parse_offset_dimension(args[3])
            if not valid:
                yield ("unknown", name)
                return
        width = None
        if len(args) >= 5:
            valid, width = _parse_offset_dimension(args[4])
            if not valid:
                yield ("unknown", name)
                return
        span, bounds, base_kind = base
        computed = _offset_rows(bounds, rows, cols, height, width)
        if computed is None:
            yield ("unknown", name)
            return
        min_row, max_row = computed
        if base_kind == "column":
            remains_whole_column = (
                height is None
                and rows == 0
                and min_row == 1
                and max_row == 1048576
            )
            kind = "column" if remains_whole_column else "cell"
        elif base_kind == "row":
            min_col, _, max_col, _ = bounds
            width_value = width if width is not None else max_col - min_col + 1
            new_min_col = min_col + cols
            new_max_col = new_min_col + width_value - 1
            remains_whole_row = new_min_col == 1 and new_max_col == 16384
            kind = "row" if remains_whole_row else "cell"
        else:
            kind = "cell"
        yield (
            "ref",
            (
                context_title,
                span,
                (min_row, max_row),
                span is not None,
                kind,
            ),
        )


def _iter_dynamic_call_items(
    formula,
    book,
    context_title,
    seen,
    depth,
):
    if not isinstance(formula, str):
        return
    length = len(formula)
    position = 0
    while position < length:
        char = formula[position]
        if char in "\"'":
            end, _ = _scan_quoted_formula(formula, position, char)
            position = max(end, position + 1)
            continue
        if char == "#":
            match = _ERROR_LITERAL_SCAN_RE.match(formula, position)
            position = match.end() if match is not None else position + 1
            continue
        if char == "[":
            position = max(
                _skip_bracket_formula(formula, position),
                position + 1,
            )
            continue
        if char.isalpha() or char in "_\\":
            match = _FORMULA_NAME_SCAN_RE.match(formula, position)
            if match is None:
                position += 1
                continue
            token = match.group(0)
            end = match.end()
            upper = token.upper()
            if (
                upper in ("INDIRECT", "OFFSET")
                and end < length
                and formula[end] == "("
            ):
                close = _match_formula_paren(formula, end)
                if close is None:
                    yield ("unknown", upper)
                else:
                    args = _split_formula_args(formula, end + 1, close)
                    yield from _analyze_dynamic_call_items(
                        upper,
                        args,
                        book,
                        context_title,
                        seen,
                        depth,
                    )
                position = end
                continue
            position = end
            continue
        if char.isdigit() or char == ".":
            match = _NUMBER_SCAN_RE.match(formula, position)
            if match is not None:
                position = max(match.end(), position + 1)
                while position < length and _is_formula_word_char(
                    formula[position],
                ):
                    position += 1
            else:
                position += 1
            continue
        position += 1


def _iter_formula_items(
    formula,
    book,
    context_title,
    seen=None,
    depth=0,
):
    if depth > _MAX_DEFINED_NAME_DEPTH:
        return
    if seen is None:
        seen = frozenset()
    for operand in _parse_formula_operands(formula):
        yield from _iter_operand_items(
            operand,
            book,
            context_title,
            seen,
            depth,
        )
    yield from _iter_dynamic_call_items(
        formula,
        book,
        context_title,
        seen,
        depth,
    )


def _iter_formula_refs(
    formula,
    book,
    context_title,
    seen=None,
    depth=0,
):
    for kind, payload in _iter_formula_items(
        formula,
        book,
        context_title,
        seen,
        depth,
    ):
        if kind == "ref":
            yield payload


def _formula_has_unresolved_dynamic(
    formula,
    book=None,
    current_sheet=None,
):
    if not isinstance(formula, str) or not formula.strip():
        return False
    context_title = _sheet_title(current_sheet)
    try:
        for kind, _ in _iter_formula_items(formula, book, context_title):
            if kind == "unknown":
                return True
    except Exception:  # pylint: disable=broad-except
        return True
    return False


def _span_includes_sheet(span, sheet_title, book):
    if not span:
        return False
    target = sheet_title.casefold()
    folded = [name.casefold() for name in span]
    if any(name == target for name in folded):
        return True
    if len(folded) == 2 and book is not None:
        order = [sheet.title.casefold() for sheet in book.worksheets]
        if target not in order:
            return False
        try:
            left = order.index(folded[0])
            right = order.index(folded[1])
        except ValueError:
            return False
        if left > right:
            left, right = right, left
        return left <= order.index(target) <= right
    return False


def _ref_matches_target(context_title, span, sheet_title, book):
    if span is None:
        return (
            isinstance(context_title, str)
            and context_title.casefold() == sheet_title.casefold()
        )
    return _span_includes_sheet(span, sheet_title, book)


def _target_ref_is_safe(
    context,
    span,
    rows,
    explicit,
    kind,
    sheet_title,
    book,
    insertion_row,
):
    if not _ref_matches_target(context, span, sheet_title, book):
        return True
    if span is not None and len(span) > 1:
        return False
    if kind in ("column", "row"):
        # Whole-column references to another sheet stay valid and include
        # inserted rows automatically. Whole-row references and same-sheet
        # whole-column references remain blocked.
        return explicit and kind == "column"
    if rows is None:
        return False
    return rows[1] < insertion_row


def _formula_references_sheet(
    formula,
    sheet_title,
    book=None,
    current_sheet=None,
):
    if not isinstance(formula, str) or not formula.strip():
        return False
    context_title = _sheet_title(current_sheet)
    try:
        for kind, payload in _iter_formula_items(
            formula,
            book,
            context_title,
        ):
            if kind == "unknown":
                return True
            context, span, _, _, _ = payload
            if _ref_matches_target(context, span, sheet_title, book):
                return True
    except Exception:  # pylint: disable=broad-except
        return False
    return False


def _formula_references_target_rows(
    formula,
    sheet_title,
    book,
    current_sheet,
    insertion_row,
):
    if not isinstance(formula, str) or not formula.strip():
        return False
    context_title = _sheet_title(current_sheet)
    try:
        for kind, payload in _iter_formula_items(
            formula,
            book,
            context_title,
        ):
            if kind == "unknown":
                return True
            context, span, rows, explicit, ref_kind = payload
            if not _ref_matches_target(context, span, sheet_title, book):
                continue
            if not _target_ref_is_safe(
                context,
                span,
                rows,
                explicit,
                ref_kind,
                sheet_title,
                book,
                insertion_row,
            ):
                return True
    except Exception:  # pylint: disable=broad-except
        return True
    return False


def _formula_references_other_sheet(
    formula,
    sheet_title,
    book=None,
    current_sheet=None,
):
    if not isinstance(formula, str) or not formula.strip():
        return False
    context_title = _sheet_title(current_sheet)
    target_title = sheet_title.casefold()
    try:
        for kind, payload in _iter_formula_items(
            formula,
            book,
            context_title,
        ):
            if kind == "unknown":
                return True
            context, span, _, _, _ = payload
            if span is None:
                if (
                    isinstance(context, str)
                    and context.casefold() != target_title
                ):
                    return True
            elif any(name.casefold() != target_title for name in span):
                return True
    except Exception:  # pylint: disable=broad-except
        return True
    return False


def _chart_references_sheet(
    chart,
    sheet_title,
    book=None,
    current_sheet=None,
):
    try:
        tree = chart.to_tree()
    except Exception:  # pylint: disable=broad-except
        return None
    if tree is None:
        return None
    if hasattr(tree, "getroot"):
        tree = tree.getroot()
    try:
        elements = tree.iter()
    except AttributeError:
        return None
    for element in elements:
        tag = element.tag if isinstance(element.tag, str) else ""
        if tag == "f" or tag.endswith("}f"):
            if _formula_references_sheet(
                element.text,
                sheet_title,
                book=book,
                current_sheet=current_sheet,
            ):
                return True
    return False


def _is_literal_list_validation(validation, attribute, formula):
    validation_type = getattr(validation, "type", None)
    if (
        attribute != "formula1"
        or not isinstance(validation_type, str)
        or validation_type.casefold() != "list"
    ):
        return False
    text = formula.strip()
    if text.startswith('"'):
        return True
    return (
        not text.startswith("=")
        and "," in text
        and not any(char in text for char in "!:$()[]{}\"'")
    )


def _validation_formulas(validation):
    for attribute in ("formula1", "formula2"):
        formula = getattr(validation, attribute, None)
        if not isinstance(formula, str) or not formula.strip():
            continue
        if _is_literal_list_validation(validation, attribute, formula):
            continue
        yield formula


def _conditional_formatting_formulas(conditional):
    for rule in getattr(conditional, "rules", None) or []:
        for attribute in ("formula", "formula1", "formula2"):
            formula = getattr(rule, attribute, None)
            if isinstance(formula, str):
                if formula.strip():
                    yield formula
            elif isinstance(formula, (list, tuple)):
                for item in formula:
                    if isinstance(item, str) and item.strip():
                        yield item


def _span_bottom_row(sheet, row_index, row_off_emu, height_emu):
    if height_emu <= 0:
        return row_index + 1
    default_height = sheet.sheet_format.defaultRowHeight
    if (
        not isinstance(default_height, (int, float))
        or not math.isfinite(default_height)
        or default_height <= 0
    ):
        default_height = 15.0
    current = row_index
    remaining = row_off_emu + height_emu
    while current < 1048576:
        dimension = sheet.row_dimensions.get(current + 1)
        if dimension is not None and bool(getattr(dimension, "hidden", False)):
            height_pt = 0.0
        else:
            height_pt = (
                getattr(dimension, "height", None) if dimension else None
            )
            if (
                not isinstance(height_pt, (int, float))
                or not math.isfinite(height_pt)
                or height_pt < 0
            ):
                height_pt = default_height
        row_emu = height_pt * 12700.0
        if remaining <= row_emu:
            return current + 1
        remaining -= row_emu
        current += 1
    return None


def _image_bottom_row(sheet, image):
    anchor = getattr(image, "anchor", None)
    if isinstance(anchor, str):
        try:
            row, _ = coordinate_to_tuple(anchor)
        except (ValueError, TypeError, UnboundLocalError):
            return None
        height = getattr(image, "height", None)
        if not isinstance(height, (int, float)) or height <= 0:
            return None
        return _span_bottom_row(sheet, row - 1, 0, int(height) * 9525)
    from_marker = getattr(anchor, "_from", None)
    if from_marker is not None and hasattr(from_marker, "row"):
        to_marker = getattr(anchor, "to", None)
        if to_marker is not None and hasattr(to_marker, "row"):
            try:
                from_row = int(from_marker.row) + 1
                to_row = int(to_marker.row) + (
                    1 if int(getattr(to_marker, "rowOff", 0) or 0) > 0 else 0
                )
                return max(from_row, to_row)
            except (TypeError, ValueError):
                return None
        ext = getattr(anchor, "ext", None)
        height_emu = getattr(ext, "cy", None) if ext is not None else None
        if not isinstance(height_emu, (int, float)) or height_emu <= 0:
            height = getattr(image, "height", None)
            if isinstance(height, (int, float)) and height > 0:
                height_emu = int(height) * 9525
            else:
                return None
        row_index = getattr(from_marker, "row", None)
        row_off = getattr(from_marker, "rowOff", 0) or 0
        if not isinstance(row_index, int) or row_index < 0:
            return None
        return _span_bottom_row(
            sheet,
            row_index,
            int(row_off),
            int(height_emu),
        )
    return None


def _ranges_above_total_row(sqref, total_row):
    if sqref is None:
        return False
    ranges = getattr(sqref, "ranges", None)
    if ranges is None:
        try:
            from openpyxl.worksheet.cell_range import MultiCellRange

            ranges = MultiCellRange(str(sqref)).ranges
        except Exception:  # pylint: disable=broad-except
            return False
    ranges = list(ranges)
    if not ranges:
        return False
    for cell_range in ranges:
        try:
            max_row = cell_range.max_row
        except (AttributeError, ValueError, TypeError):
            return False
        if max_row is None or max_row >= total_row:
            return False
    return True


def _validate_defined_names(book, target_sheet, insertion_row):
    for defined_name in book.defined_names.values():
        formula = getattr(defined_name, "attr_text", None)
        if not isinstance(formula, str):
            continue
        if _formula_has_unresolved_dynamic(
            formula,
            book=book,
            current_sheet=target_sheet,
        ):
            raise ValueError(
                "工作簿定义名称包含无法静态确认的动态引用，需先复核引用",
            )
        if _formula_references_target_rows(
            formula,
            target_sheet.title,
            book,
            target_sheet,
            insertion_row,
        ):
            raise ValueError(
                "工作簿定义名称引用了待插入行或其下方，请先复核引用",
            )
    for defined_name in target_sheet.defined_names.values():
        formula = getattr(defined_name, "attr_text", None)
        if not isinstance(formula, str):
            continue
        if _formula_has_unresolved_dynamic(
            formula,
            book=book,
            current_sheet=target_sheet,
        ):
            raise ValueError(
                "目标工作表的局部定义名称包含无法静态确认的动态引用，"
                "需先复核引用",
            )
        if _formula_references_target_rows(
            formula,
            target_sheet.title,
            book,
            target_sheet,
            insertion_row,
        ):
            raise ValueError(
                "目标工作表的局部定义名称引用了待插入行或其下方，"
                "请先复核引用",
            )
    for sheet in book.worksheets:
        if sheet is target_sheet:
            continue
        for defined_name in sheet.defined_names.values():
            formula = getattr(defined_name, "attr_text", None)
            if not isinstance(formula, str):
                continue
            if _formula_has_unresolved_dynamic(
                formula,
                book=book,
                current_sheet=sheet,
            ):
                raise ValueError(
                    f"工作表 {sheet.title} 的局部定义名称包含无法静态确认的"
                    "动态引用，需先复核引用",
                )
            if _formula_references_target_rows(
                formula,
                target_sheet.title,
                book,
                sheet,
                insertion_row,
            ):
                raise ValueError(
                    f"工作表 {sheet.title} 的局部定义名称引用了目标工作表"
                    "待插入行或其下方，请先复核引用",
                )


_LOAD_ERRORS = (
    InvalidFileException,
    BadZipFile,
    LargeZipFile,
    zlib.error,
    NotImplementedError,
    RuntimeError,
    ParseError,
    SyntaxError,
    KeyError,
    ValueError,
    OSError,
    TypeError,
    EOFError,
)


def _load_workbook(path, **kwargs):
    try:
        return load_workbook(path, **kwargs)
    except IndexError as exc:
        raise ValueError(
            f"无法读取工作簿 {path}: 单元格样式或索引超出范围（{exc}）",
        ) from exc
    except AttributeError as exc:
        raise ValueError(
            f"无法读取工作簿 {path}: 图表工作表或关系结构损坏（{exc}）",
        ) from exc
    except _LOAD_ERRORS as exc:
        raise ValueError(f"无法读取工作簿 {path}: {exc}") from exc


def _require_worksheet(book, sheet, action):
    if any(sheet is candidate for candidate in book.worksheets):
        return sheet
    title = getattr(sheet, "title", sheet)
    raise ValueError(
        f"工作表 {title} 不是普通工作表（可能是图表工作表），无法{action}",
    )


def _resolve_worksheet(book, name, action):
    if name is None:
        if not book.worksheets:
            raise ValueError("工作簿中没有普通工作表，无法读取")
        return book.worksheets[0]
    if name not in book.sheetnames:
        raise ValueError(f"工作表不存在: {name}")
    for sheet in book.worksheets:
        if sheet.title == name:
            return sheet
    raise ValueError(
        f"工作表 {name} 不是普通工作表（可能是图表工作表），无法{action}",
    )


def _formula_object_ref_box(formula):
    ref = getattr(formula, "ref", None)
    if not isinstance(ref, str) or not ref.strip():
        return None, None
    ref = ref.strip()
    try:
        left, top, right, bottom = range_boundaries(ref.replace("$", ""))
    except (ValueError, TypeError):
        return None, ref
    if None in (left, top, right, bottom):
        return None, ref
    if left < 1 or top < 1 or right < left or bottom < top:
        return None, ref
    return (left, top, right, bottom), ref


def _formula_object_ref_bounds(formula):
    box, _ = _formula_object_ref_box(formula)
    if box is None:
        return None
    _, top, _, bottom = box
    return top, bottom


def _is_formula_object(value):
    if value is None or isinstance(value, str):
        return False
    return any(
        hasattr(value, name)
        for name in ("text", "ref", "t", "r1", "r2", "dt2D")
    )


def _formula_object_type(formula):
    value = getattr(formula, "t", None)
    if isinstance(value, str) and value:
        return value
    if any(
        hasattr(formula, name)
        for name in ("dt2D", "r1", "r2", "dtr", "del1", "del2")
    ):
        return "dataTable"
    return "array"


def _formula_object_display_text(formula):
    text = _formula_object_text(formula)
    if text is not None:
        return text
    parts = []
    for attribute in ("r1", "r2"):
        value = getattr(formula, attribute, None)
        if isinstance(value, str) and value.strip():
            part = value.strip()
            if part.startswith("="):
                part = part[1:]
            parts.append(part)
    if parts:
        return "=TABLE(" + ",".join(parts) + ")"
    if _formula_object_type(formula) == "dataTable":
        return "=TABLE()"
    return ""


def _formula_object_text(formula):
    text = getattr(formula, "text", None)
    if not isinstance(text, str) or not text.strip():
        return None
    text = text.strip()
    if text == "=":
        return None
    if not text.startswith("="):
        text = "=" + text
    return text


def _formula_object_reference_texts(formula):
    references = []
    text = _formula_object_text(formula)
    if text is not None:
        references.append(text)
    for attribute in ("r1", "r2"):
        value = getattr(formula, attribute, None)
        if isinstance(value, str) and value.strip():
            reference = value.strip()
            if not reference.startswith("="):
                reference = "=" + reference
            references.append(reference)
    return references


def _validate_formula_object(
    book,
    target_sheet,
    sheet,
    cell,
    formula,
    insertion_row,
):
    if sheet is not target_sheet:
        references = _formula_object_reference_texts(formula)
        if not references:
            raise ValueError(
                f"{sheet.title}!{cell.coordinate} 公式无法确认引用内容，"
                "需先复核引用",
            )
        for reference in references:
            if _formula_has_unresolved_dynamic(
                reference,
                book=book,
                current_sheet=sheet,
            ):
                raise ValueError(
                    f"{sheet.title}!{cell.coordinate} 公式包含无法静态确认的"
                    "动态引用，需先复核引用",
                )
            if _formula_references_target_rows(
                reference,
                target_sheet.title,
                book,
                sheet,
                insertion_row,
            ):
                raise ValueError(
                    f"{sheet.title}!{cell.coordinate} 引用了待插入行的"
                    "工作表，无法安全调整",
                )
        return
    bounds = _formula_object_ref_bounds(formula)
    if bounds is None:
        raise ValueError(
            f"{cell.coordinate} 公式无法确认引用范围，需先复核引用",
        )
    _, max_row = bounds
    if cell.row >= insertion_row or max_row >= insertion_row:
        raise ValueError(
            f"待插入行或其下方存在公式 {cell.coordinate}，" "插入会改变其引用",
        )
    text = _formula_object_text(formula)
    if text is None:
        references = _formula_object_reference_texts(formula)
        if not references:
            raise ValueError(
                f"{cell.coordinate} 公式缺少可复核文本或 r1/r2 引用，"
                "需先复核引用",
            )
    else:
        references = [text]
    for reference in references:
        if _formula_has_unresolved_dynamic(
            reference,
            book=book,
            current_sheet=sheet,
        ):
            raise ValueError(
                f"{cell.coordinate} 公式包含无法静态确认的动态引用，"
                "需先复核引用",
            )
        if _formula_references_target_rows(
            reference,
            target_sheet.title,
            book,
            sheet,
            insertion_row,
        ):
            raise ValueError(
                f"{cell.coordinate} 引用了待插入行，无法安全调整",
            )


def _validate_sheet_formulas(
    book,
    target_sheet,
    insertion_row,
    protected_total_row=None,
):
    if protected_total_row is None:
        protected_total_row = insertion_row
    for sheet in book.worksheets:
        for cell in sheet._cells.values():
            if cell.data_type != "f":
                continue
            formula = cell.value
            if not isinstance(formula, str):
                if formula is None:
                    continue
                _validate_formula_object(
                    book,
                    target_sheet,
                    sheet,
                    cell,
                    formula,
                    insertion_row,
                )
                continue
            if sheet is not target_sheet:
                if _formula_has_unresolved_dynamic(
                    formula,
                    book=book,
                    current_sheet=sheet,
                ):
                    raise ValueError(
                        f"{sheet.title}!{cell.coordinate} 公式包含无法静态确认的"
                        "动态引用，需先复核引用",
                    )
                if _formula_references_target_rows(
                    formula,
                    target_sheet.title,
                    book,
                    sheet,
                    insertion_row,
                ):
                    raise ValueError(
                        f"{sheet.title}!{cell.coordinate} 引用了待插入行的"
                        "工作表，无法安全调整",
                    )
                continue
            if cell.row == protected_total_row:
                continue
            if cell.row >= insertion_row:
                raise ValueError(
                    f"待插入行或其下方存在公式 {cell.coordinate}，"
                    "插入会改变其引用",
                )
            if _formula_has_unresolved_dynamic(
                formula,
                book=book,
                current_sheet=sheet,
            ):
                raise ValueError(
                    f"{cell.coordinate} 公式包含无法静态确认的动态引用，"
                    "需先复核引用",
                )
            if _formula_references_target_rows(
                formula,
                target_sheet.title,
                book,
                sheet,
                insertion_row,
            ):
                raise ValueError(
                    f"{cell.coordinate} 引用了待插入行，无法安全调整",
                )


def validate_total_row_insertion(
    book,
    target_sheet,
    insertion_row,
    protected_total_row=None,
    amount=0,
):
    _validate_sheet_formulas(
        book,
        target_sheet,
        insertion_row,
        protected_total_row,
    )

    _validate_defined_names(book, target_sheet, insertion_row)

    total_row = insertion_row

    for sheet in list(book.worksheets) + list(
        getattr(book, "chartsheets", []),
    ):
        for chart in sheet._charts:
            if sheet is target_sheet:
                raise ValueError(
                    f"工作表 {sheet.title} 包含图表，无法确认插入后的系列引用",
                )
            references_target = _chart_references_sheet(
                chart,
                target_sheet.title,
                book=book,
                current_sheet=sheet,
            )
            if references_target is None:
                raise ValueError(
                    f"工作表 {sheet.title} 包含图表，无法复核其引用",
                )
            if references_target:
                raise ValueError(
                    f"工作表 {sheet.title} 的图表引用了待插入行的工作表 "
                    f"{target_sheet.title}，无法确认插入后的系列引用",
                )
    for image in target_sheet._images:
        bottom_row = _image_bottom_row(target_sheet, image)
        if bottom_row is None:
            raise ValueError(
                f"工作表 {target_sheet.title} 包含无法确认位置的图片，"
                "需先复核对象位置",
            )
        if bottom_row >= total_row:
            raise ValueError(
                f"工作表 {target_sheet.title} 的图片位于或跨越待插入行，"
                "无法确认插入后的对象位置",
            )
    for validation in target_sheet.data_validations.dataValidation:
        _validate_sqref_for_insertion(
            getattr(validation, "sqref", None),
            total_row,
            amount,
            target_sheet.title,
            "数据验证",
        )
        for formula in _validation_formulas(validation):
            if _formula_has_unresolved_dynamic(
                formula,
                book=book,
                current_sheet=target_sheet,
            ):
                raise ValueError(
                    f"工作表 {target_sheet.title} 的数据验证规则包含无法静态"
                    "确认的动态引用，需先复核引用",
                )
            if _formula_references_target_rows(
                formula,
                target_sheet.title,
                book,
                target_sheet,
                total_row,
            ):
                raise ValueError(
                    f"工作表 {target_sheet.title} 的数据验证规则引用了"
                    "待插入行或其下方，需先复核引用",
                )
    for conditional in target_sheet.conditional_formatting:
        _validate_sqref_for_insertion(
            getattr(conditional, "sqref", None),
            total_row,
            amount,
            target_sheet.title,
            "条件格式",
        )
        for formula in _conditional_formatting_formulas(conditional):
            if _formula_has_unresolved_dynamic(
                formula,
                book=book,
                current_sheet=target_sheet,
            ):
                raise ValueError(
                    f"工作表 {target_sheet.title} 的条件格式规则包含无法静态"
                    "确认的动态引用，需先复核引用",
                )
            if _formula_references_target_rows(
                formula,
                target_sheet.title,
                book,
                target_sheet,
                total_row,
            ):
                raise ValueError(
                    f"工作表 {target_sheet.title} 的条件格式规则引用了"
                    "待插入行或其下方，需先复核引用",
                )
    for sheet in book.worksheets:
        if sheet is target_sheet:
            continue
        for validation in sheet.data_validations.dataValidation:
            for formula in _validation_formulas(validation):
                if _formula_has_unresolved_dynamic(
                    formula,
                    book=book,
                    current_sheet=sheet,
                ):
                    raise ValueError(
                        f"工作表 {sheet.title} 的数据验证规则包含无法静态"
                        "确认的动态引用，需先复核引用",
                    )
                if _formula_references_sheet(
                    formula,
                    target_sheet.title,
                    book=book,
                    current_sheet=sheet,
                ):
                    raise ValueError(
                        f"工作表 {sheet.title} 的数据验证规则引用了"
                        f"待插入行的工作表 {target_sheet.title}，"
                        "无法确认插入后的引用",
                    )
        for conditional in sheet.conditional_formatting:
            for formula in _conditional_formatting_formulas(conditional):
                if _formula_has_unresolved_dynamic(
                    formula,
                    book=book,
                    current_sheet=sheet,
                ):
                    raise ValueError(
                        f"工作表 {sheet.title} 的条件格式规则包含无法静态"
                        "确认的动态引用，需先复核引用",
                    )
                if _formula_references_sheet(
                    formula,
                    target_sheet.title,
                    book=book,
                    current_sheet=sheet,
                ):
                    raise ValueError(
                        f"工作表 {sheet.title} 的条件格式规则引用了"
                        f"待插入行的工作表 {target_sheet.title}，"
                        "无法确认插入后的引用",
                    )
    for cell_range in target_sheet.merged_cells.ranges:
        if cell_range.min_row < total_row <= cell_range.max_row:
            raise ValueError(
                f"工作表 {target_sheet.title} 的合并单元格 "
                f"{cell_range.coord} 跨越待插入行，无法安全插入",
            )
        if (
            amount > 0
            and cell_range.min_row >= total_row
            and cell_range.max_row + amount > 1048576
        ):
            raise ValueError(
                f"工作表 {target_sheet.title} 的合并单元格 "
                f"{cell_range.coord} 插入后超出工作表有效范围",
            )


def shift_row_dimensions(sheet, start_row, amount):
    if amount <= 0:
        return
    existing = [
        (index, dimension)
        for index, dimension in list(sheet.row_dimensions.items())
        if index >= start_row
    ]
    for index, _ in existing:
        del sheet.row_dimensions[index]
    for index, dimension in sorted(existing, reverse=True):
        cloned = copy(dimension)
        new_index = index + amount
        cloned.index = new_index
        sheet.row_dimensions[new_index] = cloned


def _remove_merged_ranges_for_insert(sheet, insertion_row):
    removed = []
    for cell_range in list(sheet.merged_cells.ranges):
        if cell_range.min_row >= insertion_row:
            removed.append(
                (
                    cell_range.min_col,
                    cell_range.min_row,
                    cell_range.max_col,
                    cell_range.max_row,
                ),
            )
            sheet.merged_cells.remove(cell_range)
    return removed


def _drop_cells_in_ranges(sheet, ranges):
    for min_col, min_row, max_col, max_row in ranges:
        for row in range(min_row, max_row + 1):
            for column in range(min_col, max_col + 1):
                sheet._cells.pop((row, column), None)


def _restore_shifted_merges(sheet, ranges, amount):
    for min_col, min_row, max_col, max_row in sorted(
        ranges,
        key=lambda item: (item[1], item[0]),
    ):
        sheet.merge_cells(
            start_row=min_row + amount,
            start_column=min_col,
            end_row=max_row + amount,
            end_column=max_col,
        )


def shift_merged_ranges_without_insert(sheet, insertion_row, amount):
    if amount <= 0:
        return
    removed = _remove_merged_ranges_for_insert(sheet, insertion_row)
    if not removed:
        return
    _drop_cells_in_ranges(sheet, removed)
    _restore_shifted_merges(sheet, removed, amount)


def copy_previous_row_height(sheet, source_row, target_row):
    source = sheet.row_dimensions.get(source_row)
    if source is None or source.height is None:
        return
    sheet.row_dimensions[target_row].height = source.height


def _parse_freeze_split(value):
    if value is None:
        return 0
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return 0
        try:
            number = float(text)
        except (ValueError, OverflowError):
            return None
    elif isinstance(value, int):
        if value < 0 or value > 1048575:
            return None
        return value
    elif isinstance(value, float):
        number = value
    else:
        return None
    if not math.isfinite(number) or number < 0:
        return None
    if not number.is_integer():
        return None
    if number > 1048575:
        return None
    return int(number)


def _parse_freeze_pane(sheet):
    view = getattr(sheet, "sheet_view", None)
    pane = getattr(view, "pane", None) if view is not None else None
    if view is not None:
        if pane is None or getattr(pane, "state", None) not in (
            "frozen",
            "frozenSplit",
        ):
            return None
    freeze_panes = sheet.freeze_panes
    if freeze_panes is not None:
        if not isinstance(freeze_panes, str):
            return None
        normalized = freeze_panes.strip().replace("$", "").upper()
        if normalized and _REF_PART_RE.fullmatch(normalized):
            try:
                row, column = coordinate_to_tuple(normalized)
            except (ValueError, TypeError, UnboundLocalError, AttributeError):
                row = column = None
            if (
                row is not None
                and 1 <= row <= 1048576
                and 1 <= column <= 16384
            ):
                return row, column
    if pane is None:
        return None
    x_split = _parse_freeze_split(getattr(pane, "xSplit", None))
    y_split = _parse_freeze_split(getattr(pane, "ySplit", None))
    if x_split is None or y_split is None:
        return None
    row = y_split + 1
    column = x_split + 1
    if not (1 <= row <= 1048576 and 1 <= column <= 16384):
        return None
    return row, column


def _freeze_pane_row(sheet):
    parsed = _parse_freeze_pane(sheet)
    if parsed is None:
        return None
    return parsed[0]


def shift_freeze_panes(sheet, start_row, amount):
    if amount <= 0:
        return
    parsed = _parse_freeze_pane(sheet)
    if parsed is None:
        return
    row, column = parsed
    if row <= start_row:
        return
    new_row = row + amount
    if new_row > 1048576:
        raise ValueError(
            f"冻结窗格下移后行号超出工作表有效范围"
            f"（最大受影响行 {new_row}，上限 1048576）",
        )
    coordinate = f"{get_column_letter(column)}{new_row}"
    view = getattr(sheet, "sheet_view", None)
    pane = getattr(view, "pane", None) if view is not None else None
    if pane is None:
        sheet.freeze_panes = coordinate
        return
    pane.topLeftCell = coordinate
    pane.xSplit = column - 1 if column > 1 else None
    pane.ySplit = new_row - 1 if new_row > 1 else None


def _row_dimension_has_layout(dimension):
    return (
        dimension.height is not None
        or bool(dimension.hidden)
        or bool(dimension.outlineLevel)
        or bool(dimension.collapsed)
        or bool(dimension.thickTop)
        or bool(dimension.thickBot)
        or bool(dimension.has_style)
    )


def extend_auto_filter(sheet, last_data_row):
    if not sheet.auto_filter.ref:
        return
    try:
        min_col, min_row, max_col, max_row = range_boundaries(
            sheet.auto_filter.ref,
        )
    except ValueError as exc:
        raise ValueError("自动筛选范围不是单个矩形，无法安全扩展") from exc
    if not all((min_col, min_row, max_col, max_row)):
        raise ValueError("自动筛选范围无效，无法安全扩展")
    sheet.auto_filter.ref = (
        f"{get_column_letter(min_col)}{min_row}:"
        f"{get_column_letter(max_col)}{max(max_row, last_data_row)}"
    )


def _sqref_ranges(sqref):
    if sqref is None:
        return None
    ranges = getattr(sqref, "ranges", None)
    if ranges is not None:
        try:
            candidates = list(ranges)
        except TypeError:
            return None
    elif isinstance(sqref, str):
        candidates = []
        for token in sqref.split():
            try:
                min_col, min_row, max_col, max_row = range_boundaries(token)
            except (ValueError, TypeError):
                return None
            if min_col is None:
                min_col = 1
            if max_col is None:
                max_col = 16384
            if min_row is None:
                min_row = 1
            if max_row is None:
                max_row = 1048576
            try:
                candidates.append(
                    CellRange(
                        min_col=min_col,
                        min_row=min_row,
                        max_col=max_col,
                        max_row=max_row,
                    ),
                )
            except (ValueError, TypeError):
                return None
    else:
        try:
            return _sqref_ranges(str(sqref))
        except Exception:  # pylint: disable=broad-except
            return None
    for cell_range in candidates:
        try:
            min_col = cell_range.min_col
            min_row = cell_range.min_row
            max_col = cell_range.max_col
            max_row = cell_range.max_row
        except (AttributeError, ValueError, TypeError):
            return None
        if not all(
            isinstance(value, int) and not isinstance(value, bool)
            for value in (min_col, min_row, max_col, max_row)
        ):
            return None
        if not (
            1 <= min_col <= max_col <= 16384
            and 1 <= min_row <= max_row <= 1048576
        ):
            return None
    return candidates


def _sqref_rows_after_insertion(cell_range, insertion_row, amount):
    min_row = cell_range.min_row
    max_row = cell_range.max_row
    if min_row == 1 and max_row == 1048576:
        return min_row, max_row
    if max_row < insertion_row - 1:
        return min_row, max_row
    if max_row == insertion_row - 1:
        return min_row, min(max_row + amount, 1048576)
    if min_row >= insertion_row:
        new_min_row = min_row + amount
        new_max_row = max_row + amount
        if new_max_row > 1048576:
            raise ValueError("sqref range exceeds worksheet bounds")
        return new_min_row, new_max_row
    return min_row, min(max_row + amount, 1048576)


def _validate_sqref_for_insertion(
    sqref,
    insertion_row,
    amount,
    sheet_title,
    label,
):
    ranges = _sqref_ranges(sqref)
    if not ranges:
        raise ValueError(
            f"工作表 {sheet_title} 的{label}范围无效，无法安全调整",
        )
    for cell_range in ranges:
        try:
            _sqref_rows_after_insertion(
                cell_range,
                insertion_row,
                amount,
            )
        except ValueError as exc:
            coordinate = getattr(cell_range, "coord", str(cell_range))
            raise ValueError(
                f"工作表 {sheet_title} 的{label}范围 {coordinate} "
                "插入后超出工作表有效范围",
            ) from exc


def _adjust_sqref(sqref, insertion_row, amount):
    ranges = _sqref_ranges(sqref)
    if not ranges:
        return None
    new_ranges = []
    changed = False
    for cell_range in ranges:
        new_min_row, new_max_row = _sqref_rows_after_insertion(
            cell_range,
            insertion_row,
            amount,
        )
        if (
            new_min_row == cell_range.min_row
            and new_max_row == cell_range.max_row
        ):
            new_ranges.append(cell_range)
        else:
            changed = True
            new_ranges.append(
                CellRange(
                    min_col=cell_range.min_col,
                    min_row=new_min_row,
                    max_col=cell_range.max_col,
                    max_row=new_max_row,
                ),
            )
    if not changed:
        return None
    return MultiCellRange(new_ranges)


def extend_data_validations(sheet, insertion_row, amount):
    if amount <= 0 or insertion_row < 1:
        return
    for validation in sheet.data_validations.dataValidation:
        extended = _adjust_sqref(
            getattr(validation, "sqref", None),
            insertion_row,
            amount,
        )
        if extended is not None:
            validation.sqref = extended


def extend_conditional_formatting(sheet, insertion_row, amount):
    if amount <= 0 or insertion_row < 1:
        return
    formatting = sheet.conditional_formatting
    cf_rules = getattr(formatting, "_cf_rules", None)
    if cf_rules is not None:
        updated = []
        changed = False
        for conditional, rules in list(cf_rules.items()):
            extended = _adjust_sqref(
                getattr(conditional, "sqref", None),
                insertion_row,
                amount,
            )
            if extended is not None:
                updated.append((extended, list(rules)))
                changed = True
            else:
                updated.append((conditional.sqref, list(rules)))
        if not changed:
            return
        from openpyxl.formatting.formatting import ConditionalFormatting

        cf_rules.clear()
        for sqref, rules in updated:
            conditional = ConditionalFormatting(sqref)
            conditional.rules = rules
            cf_rules[conditional] = rules
        return
    for conditional in formatting:
        extended = _adjust_sqref(
            getattr(conditional, "sqref", None),
            insertion_row,
            amount,
        )
        if extended is not None:
            conditional.sqref = extended


def _split_print_area_tokens(text):
    tokens = []
    buffer = []
    in_quote = False
    index = 0
    while index < len(text):
        char = text[index]
        if char == "'":
            if in_quote and index + 1 < len(text) and text[index + 1] == "'":
                buffer.append("''")
                index += 2
                continue
            in_quote = not in_quote
            buffer.append(char)
        elif char == "," and not in_quote:
            token = "".join(buffer).strip()
            if token:
                tokens.append(token)
            buffer = []
        else:
            buffer.append(char)
        index += 1
    token = "".join(buffer).strip()
    if token:
        tokens.append(token)
    return tokens


def _extend_print_area_token(
    token,
    target_title,
    insertion_row,
    amount,
):
    prefix, rest = _split_sheet_qualifier(token)
    if prefix is not None:
        parsed = _parse_sheet_prefix(prefix)
        if (
            not parsed
            or len(parsed) != 1
            or parsed[0].casefold() != target_title.casefold()
        ):
            return token
    rest = rest.strip()
    if ":" in rest:
        start_text, end_text = (part.strip() for part in rest.split(":", 1))
    else:
        start_text = end_text = rest
    start_match = _PRINT_CELL_RE.fullmatch(start_text)
    end_match = _PRINT_CELL_RE.fullmatch(end_text)
    if start_match is None or end_match is None:
        return token
    start_col, start_anchor, start_row_text = start_match.groups()
    end_col, end_anchor, end_row_text = end_match.groups()
    start_row = int(start_row_text)
    end_row = int(end_row_text)
    min_row = min(start_row, end_row)
    max_row = max(start_row, end_row)
    if max_row < insertion_row - 1:
        return token
    if min_row >= insertion_row:
        new_min = min(min_row + amount, 1048576)
        new_max = min(max_row + amount, 1048576)
    else:
        new_min = min_row
        new_max = min(max_row + amount, 1048576)
    if start_row <= end_row:
        new_start = f"{start_col}{start_anchor}{new_min}"
        new_end = f"{end_col}{end_anchor}{new_max}"
    else:
        new_start = f"{start_col}{start_anchor}{new_max}"
        new_end = f"{end_col}{end_anchor}{new_min}"
    if ":" not in rest and new_start == new_end:
        new_rest = new_start
    else:
        new_rest = f"{new_start}:{new_end}"
    if prefix is not None:
        return f"{prefix}!{new_rest}"
    return new_rest


def extend_print_area(sheet, insertion_row, amount):
    if amount <= 0:
        return
    raw = sheet.print_area
    if not raw:
        return
    if isinstance(raw, (list, tuple)):
        tokens = [str(token) for token in raw]
    else:
        tokens = _split_print_area_tokens(str(raw))
    new_tokens = [
        _extend_print_area_token(
            token,
            sheet.title,
            insertion_row,
            amount,
        )
        for token in tokens
    ]
    if new_tokens != tokens:
        sheet.print_area = ",".join(new_tokens)


def _parse_sum_ref_row(ref, coordinate, label):
    match = _REF_PART_RE.fullmatch(ref)
    if match is None:
        raise ValueError(f"合计公式{label}无效 {coordinate}")
    col_text, _, row_text = match.groups()
    try:
        column = column_index_from_string(col_text.replace("$", "").upper())
        row = int(row_text)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"合计公式{label}无效 {coordinate}") from exc
    if not (1 <= column <= 16384 and 1 <= row <= 1048576):
        raise ValueError(f"合计公式{label}超出范围 {coordinate}")
    return row


def _extend_sum_formula(formula, new_end_row, coordinate=None):
    match = _SIMPLE_SUM_RE.fullmatch(formula)
    if match is None:
        raise ValueError("合计公式不是可安全扩展的简单 SUM")
    start_ref, end_ref = match.groups()
    label = coordinate if coordinate is not None else formula
    _parse_sum_ref_row(start_ref, label, "起始引用")
    _parse_sum_ref_row(end_ref, label, "结束引用")
    if not 1 <= new_end_row <= 1048576:
        raise ValueError(f"合计公式结束引用超出范围 {label}")
    end_match = _REF_PART_RE.fullmatch(end_ref)
    end_col, end_row_anchor, _ = end_match.groups()
    return f"=SUM({start_ref}:{end_col}{end_row_anchor}{new_end_row})"


def _sheet_table_width(sheet):
    width = None
    for cell in sheet._cells.values():
        if not _is_blank_cell_value(cell.value) or cell.has_style:
            column = cell.column
            if width is None or column > width:
                width = column
    return width


def _parse_date_value(value):
    if not isinstance(value, str) or not _ISO_DATE_RE.fullmatch(value):
        raise ValueError(f"无效日期 {value!r}，需要 YYYY-MM-DD")
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"无效日期 {value!r}，需要 YYYY-MM-DD") from exc


def _parse_datetime_value(value):
    if not isinstance(value, str) or not _ISO_DATETIME_RE.fullmatch(value):
        raise ValueError(
            f"无效日期时间 {value!r}，需要 YYYY-MM-DD HH:MM:SS",
        )
    try:
        return datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(
            f"无效日期时间 {value!r}，需要 YYYY-MM-DD HH:MM:SS",
        ) from exc


def _parse_time_value(value):
    if not isinstance(value, str) or not _ISO_TIME_RE.fullmatch(value):
        raise ValueError(f"无效时间 {value!r}，需要 HH:MM 或 HH:MM:SS")
    try:
        return time.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(
            f"无效时间 {value!r}，需要 HH:MM 或 HH:MM:SS",
        ) from exc


def _maybe_convert_iso(value, cell):
    if _ISO_DATE_RE.fullmatch(value):
        try:
            return date.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"无效日期 {value!r}") from exc
    if _ISO_DATETIME_RE.fullmatch(value):
        try:
            return datetime.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"无效日期时间 {value!r}") from exc
    if _ISO_TIME_RE.fullmatch(value):
        try:
            return time.fromisoformat(value)
        except ValueError as exc:
            raise ValueError(f"无效时间 {value!r}") from exc
    return None


def _set_preserving_number_format(cell, value):
    number_format = cell.number_format
    cell.value = value
    if cell.number_format != number_format:
        cell.number_format = number_format
    return value


def _extract_typed_format(value):
    formats = []
    if "format" in value:
        formats.append(value["format"])
    if "number_format" in value:
        formats.append(value["number_format"])
    if not formats:
        return None
    if len(formats) > 1 and formats[0] != formats[1]:
        raise ValueError("format 与 number_format 不能同时指定不同值")
    fmt = formats[0]
    if not isinstance(fmt, str) or not fmt.strip():
        raise ValueError("format 需要非空字符串")
    return fmt


def _is_general_number_format(number_format):
    if number_format is None:
        return True
    if not isinstance(number_format, str):
        return False
    text = number_format.strip()
    return text == "" or text.casefold() == "general"


def _apply_typed_value(cell, parsed, fmt, default_general_format=None):
    if fmt is not None:
        cell.value = parsed
        cell.number_format = fmt
        return parsed
    if default_general_format is not None and _is_general_number_format(
        cell.number_format,
    ):
        cell.value = parsed
        cell.number_format = default_general_format
        return parsed
    return _set_preserving_number_format(cell, parsed)


def apply_cell_value(cell, value):
    if isinstance(value, dict):
        keys = set(value)
        base_keys = keys - {"format", "number_format"}
        if base_keys == {"formula"}:
            formula = value["formula"]
            if (
                not isinstance(formula, str)
                or not formula.startswith("=")
                or len(formula) < 2
            ):
                raise ValueError("公式需要以 = 开头")
            fmt = _extract_typed_format(value)
            cell.value = formula
            if fmt is not None:
                cell.number_format = fmt
            return formula
        if base_keys == {"date"}:
            fmt = _extract_typed_format(value)
            parsed = _parse_date_value(value["date"])
            return _apply_typed_value(
                cell,
                parsed,
                fmt,
                default_general_format="yyyy-mm-dd",
            )
        if base_keys == {"datetime"}:
            fmt = _extract_typed_format(value)
            parsed = _parse_datetime_value(value["datetime"])
            return _apply_typed_value(
                cell,
                parsed,
                fmt,
                default_general_format="yyyy-mm-dd hh:mm:ss",
            )
        if base_keys == {"time"}:
            fmt = _extract_typed_format(value)
            parsed = _parse_time_value(value["time"])
            return _apply_typed_value(
                cell,
                parsed,
                fmt,
                default_general_format="hh:mm:ss",
            )
        if base_keys == {"text"}:
            text = value["text"]
            if not isinstance(text, str) or text == "":
                raise ValueError("text 需要非空字符串")
            fmt = _extract_typed_format(value)
            cell.value = text
            cell.data_type = "s"
            if fmt is not None:
                cell.number_format = fmt
            return text
        raise ValueError(f"不支持的单元格值对象 {value!r}")
    if value is None or value == "":
        cell.value = None
        return None
    if isinstance(value, str) and is_date_format(cell.number_format):
        converted = _maybe_convert_iso(value, cell)
        if converted is not None:
            return _set_preserving_number_format(cell, converted)
    cell.value = value
    if isinstance(value, str):
        cell.data_type = "s"
    return value


def _serial_for_loaded(value, epoch=None):
    if isinstance(value, timedelta):
        return float(value.total_seconds()) / 86400.0
    if isinstance(value, (datetime, date, time)):
        if epoch is None:
            return to_excel(value)
        return to_excel(value, epoch=epoch)
    return None


def _is_windows_epoch(epoch):
    if epoch is None:
        return True
    if isinstance(epoch, datetime):
        epoch = epoch.date()
    return epoch == date(1899, 12, 30)


def _serial_candidates(value, epoch=None):
    if isinstance(value, timedelta):
        return (_serial_for_loaded(value, epoch),)
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return None
        serial = float(_serial_for_loaded(value, epoch))
        if _is_windows_epoch(epoch) and value.date() == date(1900, 2, 28):
            return (serial, serial + 1.0)
        return (serial,)
    if isinstance(value, date):
        serial = float(_serial_for_loaded(value, epoch))
        if _is_windows_epoch(epoch) and value == date(1900, 2, 28):
            return (serial, serial + 1.0)
        return (serial,)
    if isinstance(value, time):
        return (float(_serial_for_loaded(value, epoch)),)
    return None


def _serial_candidates_match(
    left,
    right,
    epoch=None,
    rel_tol=0.0,
    abs_tol=_SERIAL_MATCH_TOLERANCE_DAYS,
):
    left_candidates = _serial_candidates(left, epoch)
    right_candidates = _serial_candidates(right, epoch)
    if left_candidates is None or right_candidates is None:
        return False
    return any(
        math.isclose(
            left_value,
            right_value,
            rel_tol=rel_tol,
            abs_tol=abs_tol,
        )
        for left_value in left_candidates
        for right_value in right_candidates
    )


def _numeric_matches_temporal(number, temporal, epoch=None):
    candidates = _serial_candidates(temporal, epoch)
    if candidates is None:
        return False
    return any(
        math.isclose(
            float(number),
            candidate,
            rel_tol=0.0,
            abs_tol=_SERIAL_MATCH_TOLERANCE_DAYS,
        )
        for candidate in candidates
    )


def _values_match(expected, actual, epoch=None):
    if expected is None:
        return actual is None
    if actual is None:
        return False
    if isinstance(expected, bool) or isinstance(actual, bool):
        return (
            isinstance(expected, bool)
            and isinstance(actual, bool)
            and expected == actual
        )
    if isinstance(expected, str) or isinstance(actual, str):
        return expected == actual
    temporal_types = (datetime, date, time, timedelta)
    if isinstance(expected, (int, float)) and isinstance(
        actual,
        temporal_types,
    ):
        return _numeric_matches_temporal(expected, actual, epoch)
    if isinstance(actual, (int, float)) and isinstance(
        expected,
        temporal_types,
    ):
        return _numeric_matches_temporal(actual, expected, epoch)
    if isinstance(expected, datetime):
        if isinstance(actual, datetime):
            if expected.tzinfo is None and actual.tzinfo is None:
                return (
                    abs((expected - actual).total_seconds())
                    <= _TIME_MATCH_TOLERANCE_SECONDS
                )
            return expected == actual
        if isinstance(actual, date) and not isinstance(actual, datetime):
            return expected.date() == actual and expected.time() == time(0)
        if isinstance(actual, (time, timedelta)):
            return _serial_candidates_match(
                expected,
                actual,
                epoch,
            )
        return False
    if isinstance(expected, date):
        if isinstance(actual, datetime):
            return actual.time() == time(0) and expected == actual.date()
        if isinstance(actual, date):
            return expected == actual
        if isinstance(actual, (time, timedelta)):
            return _serial_candidates_match(
                expected,
                actual,
                epoch,
            )
        return False
    if isinstance(expected, time):
        if isinstance(actual, time):
            return _serial_candidates_match(
                expected,
                actual,
                epoch,
            )
        if isinstance(actual, (datetime, date, timedelta)):
            return _serial_candidates_match(
                expected,
                actual,
                epoch,
            )
        return False
    if isinstance(expected, timedelta):
        if isinstance(actual, (datetime, date, time)):
            return _serial_candidates_match(
                expected,
                actual,
                epoch,
            )
        if isinstance(actual, timedelta):
            return _serial_candidates_match(
                expected,
                actual,
                epoch,
            )
        return False
    return expected == actual


def _is_formula_cell_value(value, data_type=None):
    if value is None or isinstance(value, str):
        return False
    return data_type == "f" or _is_formula_object(value)


def _worksheet_formula_boxes(sheet):
    boxes = []
    for cell in sheet._cells.values():
        if not _is_formula_cell_value(cell.value, cell.data_type):
            continue
        box, _ = _formula_object_ref_box(cell.value)
        if box is not None:
            boxes.append(box)
    return boxes


def _formula_cell_entries(sheet, bounds):
    left, top, right, bottom = bounds
    entries = {}
    origins = {}
    for (row, column), cell in sorted(sheet._cells.items()):
        value = cell.value
        if not _is_formula_cell_value(value, cell.data_type):
            continue
        box, ref = _formula_object_ref_box(value)
        info = {
            "value": _formula_object_display_text(value),
            "formula_type": _formula_object_type(value),
            "ref": ref,
            "number_format": cell.number_format,
        }
        origins[(row, column)] = info
        if box is None:
            continue
        box_left, box_top, box_right, box_bottom = box
        inner_left = max(box_left, left)
        inner_top = max(box_top, top)
        inner_right = min(box_right, right)
        inner_bottom = min(box_bottom, bottom)
        if inner_left > inner_right or inner_top > inner_bottom:
            continue
        for inner_row in range(inner_top, inner_bottom + 1):
            for inner_col in range(inner_left, inner_right + 1):
                entries.setdefault((inner_row, inner_col), info)
    for (row, column), info in origins.items():
        if left <= column <= right and top <= row <= bottom:
            entries[(row, column)] = info
    return entries


def _resolve_inspect_area(sheet, area):
    explicit = area is not None
    if explicit:
        if not isinstance(area, str) or not area.strip():
            raise ValueError("无效区域，需要 A1:F30 形式的矩形区域")
        area = area.strip()
    else:
        area = sheet.calculate_dimension() or "A1:A1"
    try:
        left, top, right, bottom = range_boundaries(area)
    except (ValueError, TypeError) as exc:
        raise ValueError(
            f"无效区域 {area!r}，需要 A1:F30 形式的矩形区域",
        ) from exc
    if not all(isinstance(value, int) for value in (left, top, right, bottom)):
        raise ValueError(
            f"无效区域 {area!r}，需要 A1:F30 形式的矩形区域",
        )
    if not explicit:
        for (
            box_left,
            box_top,
            box_right,
            box_bottom,
        ) in _worksheet_formula_boxes(
            sheet,
        ):
            left = min(left, box_left)
            top = min(top, box_top)
            right = max(right, box_right)
            bottom = max(bottom, box_bottom)
        area = (
            f"{get_column_letter(left)}{top}:"
            f"{get_column_letter(right)}{bottom}"
        )
    if left > right or top > bottom:
        raise ValueError(
            f"区域 {area} 行列起止顺序颠倒，应为 A1:F30 形式",
        )
    if not (1 <= left <= right <= 16384 and 1 <= top <= bottom <= 1048576):
        raise ValueError(f"区域 {area} 超出工作表范围")
    count = (right - left + 1) * (bottom - top + 1)
    if count > 500:
        if explicit:
            raise ValueError(
                f"区域 {area} 共 {count} 格，超过单次最多 500 格，"
                "请缩小 --area",
            )
        raise ValueError(
            f"工作表 {sheet.title} 已用区域 {area} 共 {count} 格，"
            "超过单次最多 500 格；请使用 --area 指定不超过 500 格的"
            "矩形区域（如 --area A1:J20）",
        )
    return area, (left, top, right, bottom)


def inspect(path, book, sheet, area=None):
    _require_worksheet(book, sheet, "读取")
    cached = _load_workbook(path, data_only=True)[sheet.title]
    lines: list[str] = [
        json.dumps(
            {s.title: s.dimensions for s in book.worksheets},
            ensure_ascii=False,
        )
    ]
    calculation = book.calculation
    lines.append(
        json.dumps(
            {
                "calculation": {
                    "calcMode": getattr(calculation, "calcMode", None),
                    "fullCalcOnLoad": getattr(
                        calculation,
                        "fullCalcOnLoad",
                        None,
                    ),
                    "forceFullCalc": getattr(
                        calculation,
                        "forceFullCalc",
                        None,
                    ),
                },
            },
            ensure_ascii=False,
        )
    )
    area, bounds = _resolve_inspect_area(sheet, area)
    left, top, right, bottom = bounds
    lines.append(f"{sheet.title} {area}")
    formula_entries = _formula_cell_entries(sheet, bounds)
    cached_cells = cached._cells
    for row_number in range(top, bottom + 1):
        for column_number in range(left, right + 1):
            key = (row_number, column_number)
            cell = sheet._cells.get(key)
            info = formula_entries.get(key)
            if info is not None:
                coordinate = (
                    cell.coordinate
                    if cell is not None
                    else f"{get_column_letter(column_number)}{row_number}"
                )
                item = {
                    "cell": coordinate,
                    "value": info["value"],
                    "data_type": "f",
                    "number_format": (
                        cell.number_format
                        if cell is not None
                        else info["number_format"]
                    ),
                }
                ref = info["ref"]
                if ref is not None:
                    item["formula_ref"] = ref
                    if info["formula_type"] == "array":
                        item["array_ref"] = ref
                item["formula_type"] = info["formula_type"]
                cached_cell = cached_cells.get(key)
                item["saved_cache"] = (
                    cached_cell.value if cached_cell is not None else None
                )
                lines.append(
                    json.dumps(item, default=str, ensure_ascii=False),
                )
                continue
            if cell is None or cell.value is None:
                continue
            value = cell.value
            if _is_formula_cell_value(value, cell.data_type):
                item = {
                    "cell": cell.coordinate,
                    "value": _formula_object_display_text(value),
                    "data_type": "f",
                    "number_format": cell.number_format,
                }
                ref = getattr(value, "ref", None)
                if isinstance(ref, str) and ref.strip():
                    ref = ref.strip()
                    item["formula_ref"] = ref
                    if _formula_object_type(value) == "array":
                        item["array_ref"] = ref
                item["formula_type"] = _formula_object_type(value)
                cached_cell = cached_cells.get(key)
                item["saved_cache"] = (
                    cached_cell.value if cached_cell is not None else None
                )
                lines.append(
                    json.dumps(item, default=str, ensure_ascii=False),
                )
                continue
            item = {
                "cell": cell.coordinate,
                "value": value,
                "data_type": cell.data_type,
                "number_format": cell.number_format,
            }
            if cell.data_type == "f":
                cached_cell = cached_cells.get(key)
                item["saved_cache"] = (
                    cached_cell.value if cached_cell is not None else None
                )
            lines.append(
                json.dumps(item, default=str, ensure_ascii=False),
            )
    print("\n".join(lines))


def save(book, output, changes):
    book.calculation.calcMode = "auto"
    book.calculation.fullCalcOnLoad = True
    book.calculation.forceFullCalc = True
    data = BytesIO()
    book.save(data)
    check = load_workbook(data)
    if (
        check.sheetnames != book.sheetnames
        or not check.calculation.fullCalcOnLoad
    ):
        raise ValueError("工作表或重算设置回读失败")
    for title, cells in changes.items():
        for address, value in cells.items():
            if not _values_match(
                value,
                check[title][address].value,
                check.epoch,
            ):
                raise ValueError(f"回读不一致 {title}!{address}")
    output = Path(output)
    if output.suffix.lower() != ".xlsx":
        raise ValueError(f"输出文件必须使用 .xlsx 扩展名: {output}")
    if output.exists() or output.is_symlink():
        if output.is_dir():
            raise FileExistsError(f"输出路径是已存在的目录: {output}")
        raise FileExistsError(f"输出文件已存在，不会覆盖: {output}")
    parent = output.parent
    if not parent.exists():
        raise ValueError(f"输出目录不存在: {parent}")
    if not parent.is_dir():
        raise ValueError(f"输出目录不是目录: {parent}")
    umask = os.umask(0)
    os.umask(umask)
    file_mode = 0o666 & ~umask
    write_message = (
        f"无法写入输出文件: {output}（目录不可写或权限不足）"
    )
    temporary = None
    try:
        try:
            with tempfile.NamedTemporaryFile(
                dir=parent,
                prefix=f".{output.name}.",
                delete=False,
            ) as target:
                temporary = Path(target.name)
                target.write(data.getvalue())
                target.flush()
                os.fsync(target.fileno())
            os.chmod(temporary, file_mode)
        except OSError:
            raise ValueError(write_message) from None
        try:
            os.link(temporary, output)
        except FileExistsError as exc:
            raise FileExistsError(
                f"输出文件已存在，不会覆盖: {output}",
            ) from exc
        except OSError:
            raise ValueError(write_message) from None
    finally:
        if temporary is not None:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass
    print(output, "打开时重算", {k: list(v) for k, v in changes.items()})


_SIMPLE_STRING_FORMULA_RE = re.compile(r'^=\s*"((?:[^"]|"")*)"\s*$')

_TOTAL_LABEL_MARKERS = frozenset(
    {
        "合计",
        "合計",
        "总计",
        "總計",
        "小计",
        "小計",
        "累计",
        "累計",
        "共计",
        "共計",
        "汇总",
        "匯總",
        "彙總",
        "total",
        "subtotal",
        "grandtotal",
        "grandtotalamount",
        "grandtotalsum",
        "totalamount",
        "totalsum",
        "totalvalue",
        "subtotalamount",
        "subtotalsum",
        "subtotalvalue",
        "amounttotal",
        "summe",
        "sum",
    },
)

_TOTAL_LABEL_QUALIFIERS = (
    "总金额",
    "總金額",
    "金额",
    "金額",
    "数量",
    "數量",
    "税额",
    "稅額",
    "总额",
    "總額",
    "价税",
    "價稅",
    "含税",
    "含稅",
    "不含税",
    "不含稅",
)

_TOTAL_LABEL_UNITS = frozenset(
    {
        "元",
        "元整",
        "万元",
        "萬元",
        "万元整",
        "萬元整",
        "千元",
        "亿元",
        "億元",
        "万",
        "萬",
        "亿",
        "億",
        "美元",
        "美金",
        "港元",
        "港币",
        "港幣",
        "欧元",
        "歐元",
        "日元",
        "日圆",
        "日圓",
        "英镑",
        "英鎊",
        "人民币",
        "人民幣",
        "人民币元",
        "人民幣元",
        "人民币万元",
        "人民幣萬元",
        "万元人民币",
        "萬元人民幣",
        "人民币千元",
        "人民幣千元",
        "千元人民币",
        "千元人民幣",
        "人民币亿元",
        "人民幣億元",
        "亿元人民币",
        "億元人民幣",
        "台币",
        "臺幣",
        "新台币",
        "新臺幣",
        "澳元",
        "加元",
        "韩元",
        "韓元",
        "瑞郎",
        "瑞士法郎",
        "rmb",
        "cny",
        "usd",
        "eur",
        "jpy",
        "hkd",
        "gbp",
        "%",
        "％",
        "¥",
        "￥",
        "$",
        "€",
        "£",
    },
)


def _normalize_total_label(value):
    if not isinstance(value, str):
        return None
    if value.startswith("="):
        match = _SIMPLE_STRING_FORMULA_RE.fullmatch(value)
        if match is None:
            return None
        value = match.group(1).replace('""', '"')
    text = value.replace("（", "(").replace("）", ")")
    text = "".join(text.split())
    text = text.strip(":：").strip()
    if not text:
        return None
    return text.casefold()


_TOTAL_LABEL_ANNOTATIONS = frozenset(
    {
        "含税价",
        "含稅價",
        "不含税价",
        "不含稅價",
        "含税金额",
        "含稅金額",
        "不含税金额",
        "不含稅金額",
        "税前",
        "稅前",
        "税后",
        "稅後",
        "未税",
        "未稅",
        "净额",
        "淨額",
        "毛额",
        "毛額",
        "价税合计",
        "價稅合計",
    },
)

_TOTAL_LABEL_UNIT_PREFIXES = (
    "单位",
    "單位",
    "币种",
    "幣種",
    "货币",
    "貨幣",
    "币别",
    "幣別",
    "unit",
    "currency",
    "amountunit",
)


def _is_total_label_annotation_segment(segment):
    segment = segment.strip(":：").strip()
    if not segment:
        return False
    if (
        segment in _TOTAL_LABEL_UNITS
        or segment in _TOTAL_LABEL_QUALIFIERS
        or segment in _TOTAL_LABEL_ANNOTATIONS
        or re.fullmatch(r"[a-z]{1,4}", segment)
    ):
        return True
    for prefix in _TOTAL_LABEL_UNIT_PREFIXES:
        if segment.startswith(prefix):
            rest = segment[len(prefix) :].lstrip(":：=-_ ")
            return bool(rest) and _is_total_label_annotation_segment(rest)
    if segment.endswith("整") and len(segment) > 1:
        return _is_total_label_annotation_segment(segment[:-1])
    return False


def _is_total_label_parenthetical(inner):
    text = "".join(inner.replace("（", "(").replace("）", ")").split())
    text = text.casefold()
    if not text:
        return False
    segments = [
        segment for segment in re.split(r"[,，、;；]+", text) if segment
    ]
    return bool(segments) and all(
        _is_total_label_annotation_segment(segment) for segment in segments
    )


def _strip_total_label_unit(text):
    text = text.replace("（", "(").replace("）", ")")
    while True:
        match = re.fullmatch(r"(.+?)\(([^()]+)\)", text)
        if match is None:
            return text
        base = match.group(1).strip()
        if not base or not _is_total_label_parenthetical(match.group(2)):
            return text
        text = base


_TOTAL_LABEL_SUFFIX_MARKERS = (
    "合计",
    "合計",
    "总计",
    "總計",
    "小计",
    "小計",
    "累计",
    "累計",
    "共计",
    "共計",
    "汇总",
    "匯總",
    "彙總",
)


def _is_total_label(value):
    text = _normalize_total_label(value)
    if text is None:
        return False
    candidate = _strip_total_label_unit(text)
    if candidate in _TOTAL_LABEL_MARKERS:
        return True
    for qualifier in _TOTAL_LABEL_QUALIFIERS:
        if (
            candidate.endswith(qualifier)
            and candidate[: -len(qualifier)] in _TOTAL_LABEL_MARKERS
        ):
            return True
        if (
            candidate.startswith(qualifier)
            and candidate[len(qualifier) :] in _TOTAL_LABEL_MARKERS
        ):
            return True
    for marker in _TOTAL_LABEL_SUFFIX_MARKERS:
        if len(candidate) > len(marker) and candidate.endswith(marker):
            return True
    return False


def _parse_simple_sum_row(reference):
    match = re.search(r"(\d+)$", reference)
    return int(match.group(1)) if match else None


def _is_blank_cell_value(value):
    return value is None or (isinstance(value, str) and not value.strip())


def _first_total_label_column(sheet, row_number, max_column):
    for column in range(1, max_column + 1):
        cell = sheet._cells.get((row_number, column))
        value = cell.value if cell is not None else None
        if _is_blank_cell_value(value):
            continue
        # Only the first meaningful non-empty cell decides whether the row
        # carries a total label; later status/summary columns never do.
        return column if _is_total_label(value) else None
    return None


def _row_total_label_column(sheet, row_number, max_column):
    return _first_total_label_column(sheet, row_number, max_column)


def _detect_total_row(sheet):
    total_rows = []
    populated_rows = sorted({cell.row for cell in sheet._cells.values()})
    max_column = sheet.max_column
    for row_number in populated_rows:
        label_column = _row_total_label_column(
            sheet,
            row_number,
            max_column,
        )
        if label_column is None:
            continue
        label_indexes = {label_column - 1}
        row_values = _row_values(sheet, row_number, max_column)
        formula_values = [
            value
            for index, value in enumerate(row_values)
            if index not in label_indexes
            and isinstance(value, str)
            and value.startswith("=")
        ]
        if not formula_values:
            continue
        sum_formulas = [
            value
            for value in formula_values
            if value.upper().startswith("=SUM(")
        ]
        if (
            not sum_formulas
            or len(sum_formulas) != len(formula_values)
            or not all(
                _SIMPLE_SUM_RE.fullmatch(value) for value in sum_formulas
            )
        ):
            raise ValueError(
                f"第 {row_number} 行合计公式不是可安全扩展的简单 SUM",
            )
        row_level_sums = []
        for formula in sum_formulas:
            match = _SIMPLE_SUM_RE.fullmatch(formula)
            start_row = _parse_simple_sum_row(match.group(1))
            end_row = _parse_simple_sum_row(match.group(2))
            row_level_sums.append(
                start_row == row_number and end_row == row_number,
            )
        if all(row_level_sums):
            # Detail rows may carry a column labelled like a total while
            # summing only cells on their own row (for example a 小计 column
            # using =SUM(B2:C2)). Those are detail formulas, not total rows.
            continue
        total_rows.append(row_number)
    if len(total_rows) > 1:
        raise ValueError("发现多个可能的合计行，无法安全追加")
    return total_rows[0] if total_rows else None


def _row_values(sheet, row_number, max_column):
    values = []
    for column in range(1, max_column + 1):
        cell = sheet._cells.get((row_number, column))
        values.append(cell.value if cell is not None else None)
    return values


def _row_has_nonstring_evidence(values):
    for value in values:
        if _is_blank_cell_value(value):
            continue
        if not isinstance(value, str):
            return True
    return False


def _row_is_string_values(values):
    nonempty = [value for value in values if not _is_blank_cell_value(value)]
    return bool(nonempty) and all(isinstance(value, str) for value in nonempty)


def _row_has_bold_cell(sheet, row_number, max_column):
    for column in range(1, max_column + 1):
        cell = sheet._cells.get((row_number, column))
        if (
            cell is not None
            and cell.has_style
            and cell.font is not None
            and cell.font.bold
        ):
            return True
    return False


def _row_has_fill_cell(sheet, row_number, max_column):
    for column in range(1, max_column + 1):
        cell = sheet._cells.get((row_number, column))
        if cell is None or not cell.has_style:
            continue
        fill = getattr(cell, "fill", None)
        if fill is None:
            continue
        fill_type = getattr(fill, "fill_type", None)
        if fill_type not in (None, "", "none"):
            return True
    return False


def _row_has_border_cell(sheet, row_number, max_column):
    for column in range(1, max_column + 1):
        cell = sheet._cells.get((row_number, column))
        if cell is None or not cell.has_style:
            continue
        border = getattr(cell, "border", None)
        if border is None:
            continue
        if any(
            getattr(getattr(border, side, None), "style", None) is not None
            for side in ("left", "right", "top", "bottom", "diagonal")
        ):
            return True
    return False


def _row_has_height(sheet, row_number):
    dimension = sheet.row_dimensions.get(row_number)
    return dimension is not None and dimension.height is not None


def _row_has_header_style(sheet, row_number, max_column):
    return (
        _row_has_bold_cell(sheet, row_number, max_column)
        or _row_has_fill_cell(sheet, row_number, max_column)
        or _row_has_border_cell(sheet, row_number, max_column)
        or _row_has_height(sheet, row_number)
    )


def _row_has_content(values):
    return any(not _is_blank_cell_value(value) for value in values)


def _row_is_sparse_string_title(values):
    nonempty = [value for value in values if not _is_blank_cell_value(value)]
    return len(nonempty) == 1 and isinstance(nonempty[0], str)


def _row_has_horizontal_merge(sheet, row_number):
    return any(
        merged.min_row <= row_number <= merged.max_row
        and merged.max_col > merged.min_col
        for merged in sheet.merged_cells.ranges
    )


def _row_is_title_like(sheet, row_number, values):
    return _row_is_sparse_string_title(values) and _row_has_horizontal_merge(
        sheet,
        row_number,
    )


def _is_header_like_row(
    sheet,
    row_number,
    values,
    max_column,
    first_row,
    after_title=False,
):
    if not _row_has_content(values):
        return False
    if not _row_has_header_style(sheet, row_number, max_column):
        return False
    if _row_is_string_values(values):
        return True
    # Numeric headers (for example year columns) are accepted only when
    # they also contain a text label and are either the leading content row
    # or directly below a genuine (horizontally merged) title row. Styled
    # numeric detail rows below a header stay details even when bold.
    has_text_label = any(
        isinstance(value, str)
        and not _is_blank_cell_value(value)
        and not value.startswith("=")
        for value in values
    )
    if not has_text_label:
        return False
    return first_row or after_title


def _detail_rows_above(sheet, content_rows, boundary_row):
    """Return rows that carry actual detail content, excluding headers/titles.

    Styling and position drive header/title detection:

    - A leading row with text values and bold/fill/border/height is a
      header/title; multiple styled all-string rows above the detail region
      (including two-row headers and title+header blocks) are all headers.
    - Mixed string/numeric rows (for example year column headers) count as
      a header only in the leading row or directly below a horizontally
      merged sparse title; styled numeric rows elsewhere are details.
    - A lone non-bold bordered all-string row, or a lone non-bold filled
      all-string row without row height, is treated as a detail row
      (preserving no-header single-row detail templates).
    - A lone bold or height-only filled all-string row is a header template.

    Remaining structural ambiguity is inherent to cell styling and stored
    values: a single styled all-string row without bold can also be a
    single-row header; a block of two or more purely styled all-string rows
    with no plain or numeric detail row is treated as a header/title-only
    template and yields no detail source even though it could be text-only
    detail rows.
    """
    rows = [row for row in content_rows if row < boundary_row]
    if not rows:
        return []
    max_column = sheet.max_column
    values_by_row = {row: _row_values(sheet, row, max_column) for row in rows}
    if len(rows) == 1:
        row = rows[0]
        values = values_by_row[row]
        if (
            _row_is_string_values(values)
            and _row_has_header_style(sheet, row, max_column)
            and not _row_has_bold_cell(sheet, row, max_column)
            and (
                not _row_has_height(sheet, row)
                or _row_has_border_cell(sheet, row, max_column)
            )
        ):
            return rows
    header_count = 0
    for index, row in enumerate(rows):
        values = values_by_row[row]
        previous_row = rows[index - 1] if index > 0 else None
        after_title = (
            previous_row is not None
            and header_count == index
            and _row_is_title_like(
                sheet,
                previous_row,
                values_by_row[previous_row],
            )
        )
        if _is_header_like_row(
            sheet,
            row,
            values,
            max_column,
            index == 0,
            after_title=after_title,
        ):
            header_count = index + 1
            continue
        if (
            index == 0
            and _row_is_sparse_string_title(values)
            and len(rows) > 1
            and _is_header_like_row(
                sheet,
                rows[1],
                values_by_row[rows[1]],
                max_column,
                False,
                after_title=_row_is_title_like(sheet, row, values),
            )
        ):
            header_count = 1
            continue
        break
    if header_count == len(rows):
        return []
    return rows[header_count:]


def _check_append_capacity(sheet, insertion_row, amount, shifts_rows):
    max_dimension_row = max(sheet.row_dimensions, default=0)
    max_existing_row = max(
        sheet.max_row,
        max_dimension_row,
        insertion_row - 1,
    )
    if shifts_rows:
        freeze_row = _freeze_pane_row(sheet)
        if freeze_row is not None and freeze_row > insertion_row:
            max_existing_row = max(max_existing_row, freeze_row)
        max_result_row = max_existing_row + amount
    else:
        max_result_row = max(
            max_existing_row,
            insertion_row - 1 + amount,
        )
    if max_result_row > 1048576:
        raise ValueError(
            f"追加后行号超出工作表有效范围"
            f"（最大受影响行 {max_result_row}，上限 1048576）",
        )


def _load_edit_values(path, append):
    option = "--append" if append else "--set"
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError as exc:
        raise ValueError(f"{option} 文件不存在: {path}") from exc
    except IsADirectoryError as exc:
        raise ValueError(f"{option} 路径不是文件: {path}") from exc
    except PermissionError as exc:
        raise ValueError(f"{option} 文件无法读取（权限不足）: {path}") from exc
    except UnicodeDecodeError as exc:
        raise ValueError(
            f"{option} JSON 文件不是有效的 UTF-8: {path}",
        ) from exc
    except OSError as exc:
        raise ValueError(f"{option} 文件无法读取: {path}（{exc}）") from exc
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"{option} JSON 无效: {path}（第 {exc.lineno} 行第 {exc.colno} 列）",
        ) from exc
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{option} JSON 无效: {path}") from exc


def edit(  # pylint: disable=too-many-statements,too-many-nested-blocks
    book,
    sheet,
    path,
    append,
):
    _require_worksheet(book, sheet, "编辑")
    values = _load_edit_values(path, append)
    if append:
        if (
            not isinstance(values, list)
            or not values
            or not all(isinstance(row, list) and row for row in values)
        ):
            raise ValueError("需要非空的二维数组")
        if sheet.tables:
            tables = "、".join(
                f"{name} ({ref})" for name, ref in sheet.tables.items()
            )
            raise ValueError(
                f"工作表包含结构化表格 {tables}，不支持 --append；"
                "可改用 --set 逐格修改",
            )
        append_width = max(len(row) for row in values)
        table_width = _sheet_table_width(sheet)
        if table_width is not None and append_width > table_width:
            raise ValueError(
                f"追加行有 {append_width} 列，超过当前工作表宽度 "
                f"{table_width} 列，请先确认表格列范围",
            )
        content_rows = sorted(
            {
                cell.row
                for cell in sheet._cells.values()
                if not _is_blank_cell_value(cell.value)
            },
        )
        last_content_row = max(content_rows, default=0)
        total_row = _detect_total_row(sheet)
        amount = len(values)
        if total_row is None:
            insertion_row = last_content_row + 1
            _check_append_capacity(
                sheet,
                insertion_row,
                amount,
                shifts_rows=False,
            )
            has_trailing_objects = False
            if sheet.max_row > last_content_row:
                has_trailing_objects = any(
                    not _is_blank_cell_value(cell.value) or cell.has_style
                    for (row_number, _column), cell in sheet._cells.items()
                    if row_number > last_content_row
                )
            if not has_trailing_objects and sheet.row_dimensions:
                if max(sheet.row_dimensions) > last_content_row:
                    has_trailing_objects = any(
                        index > last_content_row
                        and _row_dimension_has_layout(dimension)
                        for index, dimension in sheet.row_dimensions.items()
                    )
            if has_trailing_objects:
                raise ValueError(
                    "明细末尾存在空行样式、行级布局或其他对象，请先确认明细区"
                    "（检查行高、隐藏、行布局）",
                )
            validate_total_row_insertion(
                book,
                sheet,
                insertion_row,
                amount=amount,
            )
            shift_freeze_panes(sheet, insertion_row, amount)
            shift_merged_ranges_without_insert(sheet, insertion_row, amount)
            source_row = max(
                _detail_rows_above(sheet, content_rows, insertion_row),
                default=0,
            )
        else:
            detail_rows = [
                row_number
                for row_number in content_rows
                if row_number < total_row
            ]
            last_detail_row = max(detail_rows, default=0)
            insertion_row = (
                last_detail_row + 1 if last_detail_row > 0 else total_row
            )
            source_row = max(
                _detail_rows_above(sheet, content_rows, total_row),
                default=0,
            )
            _check_append_capacity(
                sheet,
                insertion_row,
                amount,
                shifts_rows=True,
            )
            total_label_column = _row_total_label_column(
                sheet,
                total_row,
                sheet.max_column,
            )
            total_label_columns = (
                {total_label_column}
                if total_label_column is not None
                else set()
            )
            for column in range(1, sheet.max_column + 1):
                if column in total_label_columns:
                    continue
                formula = sheet.cell(total_row, column).value
                if (
                    isinstance(formula, str)
                    and formula.startswith("=")
                    and not _SIMPLE_SUM_RE.fullmatch(formula)
                ):
                    raise ValueError(
                        f"合计行包含需人工复核的公式 "
                        f"{sheet.cell(total_row, column).coordinate}",
                    )
            summary_formulas = {
                column: sheet.cell(total_row, column).value
                for column in range(1, sheet.max_column + 1)
                if column not in total_label_columns
                and isinstance(sheet.cell(total_row, column).value, str)
                and sheet.cell(total_row, column).value.startswith("=")
            }
            expanded_formulas = {}
            for column, formula in summary_formulas.items():
                coordinate = sheet.cell(total_row, column).coordinate
                if formula.upper().startswith("=SUM("):
                    match = _SIMPLE_SUM_RE.fullmatch(formula)
                    if match is None:
                        raise ValueError(
                            f"合计公式不是可安全扩展的简单 SUM "
                            f"{coordinate}",
                        )
                    start_ref, end_ref = match.groups()
                    start_row = _parse_sum_ref_row(
                        start_ref,
                        coordinate,
                        "起始引用",
                    )
                    end_row = _parse_sum_ref_row(
                        end_ref,
                        coordinate,
                        "结束引用",
                    )
                    # Deterministic structural checks only: the script does
                    # not guess title/header rows or detect a SUM range that
                    # starts after the first detail row. Such a range is
                    # accepted when start_row <= last_detail_row; callers
                    # must choose the first actual detail row themselves.
                    if start_row > end_row:
                        raise ValueError(
                            f"合计公式起始行晚于结束行 {coordinate}",
                        )
                    if start_row > last_detail_row:
                        raise ValueError(
                            f"合计公式起始行超出明细区 {coordinate}",
                        )
                    if end_row < last_detail_row:
                        raise ValueError(
                            f"合计公式未覆盖现有末行 {coordinate}",
                        )
                    if end_row > total_row - 1:
                        raise ValueError(
                            f"合计公式范围超出明细区 {coordinate}",
                        )
                    if end_row + amount > 1048576:
                        raise ValueError(
                            f"合计公式扩展后超出范围 {coordinate}",
                        )
                    expanded_formulas[column] = _extend_sum_formula(
                        formula,
                        end_row + amount,
                        coordinate,
                    )
                else:
                    expanded_formulas[column] = None
            validate_total_row_insertion(
                book,
                sheet,
                insertion_row,
                protected_total_row=total_row,
                amount=amount,
            )
            shift_row_dimensions(sheet, insertion_row, amount)
            shift_freeze_panes(sheet, insertion_row, amount)
            removed_merges = _remove_merged_ranges_for_insert(
                sheet,
                insertion_row,
            )
            sheet.insert_rows(insertion_row, amount=amount)
            _restore_shifted_merges(sheet, removed_merges, amount)
            moved_total = total_row + amount
            for column, formula in summary_formulas.items():
                cell = sheet.cell(moved_total, column)
                expanded = expanded_formulas[column]
                if expanded is not None:
                    cell.value = expanded
                else:
                    from openpyxl.formula.translate import Translator

                    cell.value = Translator(
                        formula,
                        origin=cell.coordinate,
                    ).translate_formula(cell.coordinate)
        if source_row >= 1:
            from openpyxl.formula.translate import Translator

            for offset in range(amount):
                for column in range(1, sheet.max_column + 1):
                    source = sheet.cell(source_row, column)
                    target = sheet.cell(insertion_row + offset, column)
                    if source.has_style:
                        target._style = copy(source._style)
                    if source.number_format:
                        target.number_format = source.number_format
                    if isinstance(
                        source.value,
                        str,
                    ) and source.value.startswith("="):
                        target.value = Translator(
                            source.value,
                            origin=source.coordinate,
                        ).translate_formula(target.coordinate)
                copy_previous_row_height(
                    sheet,
                    source_row,
                    insertion_row + offset,
                )
        extend_auto_filter(sheet, insertion_row + amount - 1)
        extend_print_area(sheet, insertion_row, amount)
        extend_data_validations(sheet, insertion_row, amount)
        extend_conditional_formatting(sheet, insertion_row, amount)
        values = {
            sheet.cell(r, c).coordinate: value
            for r, row in enumerate(values, insertion_row)
            for c, value in enumerate(row, 1)
        }
    if not isinstance(values, dict) or not values:
        raise ValueError("请指定单元格和值")
    changes = {}
    for key, value in values.items():
        try:
            row, column = coordinate_to_tuple(key)
        except (
            ValueError,
            TypeError,
            UnboundLocalError,
            AttributeError,
        ) as exc:
            raise ValueError(f"无效坐标 {key}") from exc
        if row < 1 or row > 1048576 or column < 1 or column > 16384:
            raise ValueError(f"无效坐标 {key}")
        cell = sheet.cell(row, column)
        if isinstance(cell, MergedCell):
            raise ValueError(
                f"目标 {sheet.title}!{key} 位于合并单元格的非首格",
            )
        if cell.coordinate in changes or cell.coordinate != key.upper():
            raise ValueError(f"无效或重复坐标 {key}")
        if (
            not append
            and cell.data_type == "f"
            and not (
                isinstance(value, dict)
                and set(value) - {"format", "number_format"} == {"formula"}
            )
        ):
            raise ValueError(
                f"目标 {sheet.title}!{key} 是公式单元格，--set 不会覆盖"
                '公式；如需替换请使用 {"formula": "=..."}',
            )
        if append and value is None and cell.data_type == "f":
            # A null in an appended row keeps the formula inherited from the
            # template row; an explicit empty string clears it.
            continue
        changes[cell.coordinate] = apply_cell_value(cell, value)
    return changes


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("input")
    parser.add_argument("--sheet")
    parser.add_argument("--area")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--set", type=Path)
    mode.add_argument("--append", type=Path)
    parser.add_argument("--out")
    args = parser.parse_args()
    try:
        input_path = Path(args.input)
        try:
            input_resolved = input_path.resolve(strict=True)
        except (OSError, RuntimeError) as exc:
            if input_path.is_symlink():
                raise ValueError(
                    f"输入文件符号链接无法解析（可能已损坏或循环）: "
                    f"{args.input}",
                ) from exc
            raise ValueError(f"输入文件不存在: {args.input}") from exc
        if not input_resolved.is_file():
            raise ValueError(f"输入路径不是文件: {args.input}")
        input_suffix = input_path.suffix.lower()
        resolved_suffix = input_resolved.suffix.lower()
        input_abspath = Path(os.path.abspath(args.input))
        input_target = (
            f"（实际文件 {input_resolved}）"
            if input_resolved != input_abspath
            else ""
        )
        if input_suffix == ".xlsm" or resolved_suffix == ".xlsm":
            raise ValueError(
                f"仅支持 .xlsx 或 .xls 工作簿，不支持 .xlsm（宏文件）: "
                f"{args.input}{input_target}",
            )
        if input_suffix not in (".xlsx", ".xls") or resolved_suffix not in (
            ".xlsx",
            ".xls",
        ):
            raise ValueError(
                f"仅支持 .xlsx 或 .xls 工作簿: {args.input}{input_target}",
            )
        if input_suffix != resolved_suffix:
            raise ValueError(
                f"输入文件后缀与实际目标不一致: "
                f"{args.input}{input_target}",
            )
        if input_suffix == ".xls":
            if args.set or args.append or args.out:
                legacy_xls.validate_legacy_xls(input_resolved)
                raise ValueError(
                    "旧版 .xls 仅支持读取，不支持编辑、追加或另存；"
                    "请另存为 .xlsx 后重试",
                )
            legacy_xls.inspect_legacy(input_resolved, args.sheet, args.area)
            return
        if legacy_xls.detect_container(input_resolved) == "ole2":
            raise ValueError(
                "输入文件实际为 OLE2 二进制文档（可能是旧版 .xls 或"
                f"加密文件），无法作为 .xlsx 读取: {args.input}{input_target}",
            )
        # Bind loading to the already validated resolved target rather than
        # reopening args.input, which could have been swapped after validation.
        book = _load_workbook(input_resolved)
        if args.set or args.append:
            if not args.sheet or not args.out:
                parser.error("编辑需要 --sheet 和 --out")
            if Path(args.out).suffix.lower() != ".xlsx":
                raise ValueError(
                    f"输出文件必须使用 .xlsx 扩展名: {args.out}",
                )
            target = _resolve_worksheet(book, args.sheet, "编辑")
            changes = edit(
                book,
                target,
                args.set or args.append,
                bool(args.append),
            )
            save(book, args.out, {args.sheet: changes})
        elif args.out:
            parser.error("请指定 --set 或 --append")
        else:
            target = _resolve_worksheet(book, args.sheet, "读取")
            inspect(input_resolved, book, target, args.area)
    except (
        ValueError,
        FileExistsError,
        OSError,
        KeyError,
        InvalidFileException,
        BadZipFile,
        ParseError,
        SyntaxError,
    ) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
