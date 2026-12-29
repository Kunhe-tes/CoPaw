# -*- coding: utf-8 -*-
"""Read legacy Excel 97-2003 binary .xls workbooks in read-only mode.

Cell values come from xlrd's saved results. xlrd does not expose formula
text in .xls files, so formula cells cannot be distinguished from literal
values here.
"""

from __future__ import annotations

import io
import json
import zipfile
from functools import lru_cache
from pathlib import Path
from typing import cast

from openpyxl.utils import get_column_letter, range_boundaries

_OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ZIP_MAGICS = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
_MAX_LEGACY_ROWS = 65536
_MAX_LEGACY_COLUMNS = 256
_MAX_XLS_BYTES = 64 * 1024 * 1024


class _LegacyXlsError(ValueError):
    """Expected user-facing error raised while reading legacy .xls."""


def detect_container(path) -> str:
    """Classify the leading bytes of a file for legacy-format diagnostics."""
    try:
        with Path(path).open("rb") as handle:
            head = handle.read(512)
    except OSError as exc:
        raise _LegacyXlsError(f"无法读取输入文件: {path} ({exc})") from exc
    if head.startswith(_OLE2_MAGIC):
        return "ole2"
    if any(head.startswith(magic) for magic in _ZIP_MAGICS):
        return "zip"
    stripped = head.lstrip(b"\xef\xbb\xbf \t\r\n")
    if stripped[:5].lower() == b"{\\rtf":
        return "rtf"
    lower = stripped.lower()
    if (
        lower.startswith((b"<html", b"<!doctype html"))
        or b"<html" in lower[:256]
        or b"mime-version:" in lower[:256]
    ):
        return "html"
    if lower.startswith((b"<?xml", b"<workbook")):
        return "xml"
    return "unknown"


def _non_ole_reason(path: Path, container: str) -> str:
    if container == "zip":
        try:
            with zipfile.ZipFile(path) as archive:
                names = archive.namelist()
                if "xl/workbook.xml" in names:
                    return (
                        f"输入文件实际为 .xlsx（ZIP 格式），请改名为 .xlsx "
                        f"后重试: {path}"
                    )
        except Exception:
            pass
        return f"文件是 ZIP 压缩包，不是二进制 .xls 工作簿: {path}"
    if container == "rtf":
        return (
            f"文件实际为 RTF 格式，不是二进制 .xls 工作簿；"
            f"请另存为 .xlsx 后重试: {path}"
        )
    if container in ("html", "xml"):
        return (
            f"文件实际为 HTML/XML 文本，不是二进制 .xls 工作簿；"
            f"请另存为 .xlsx 后重试: {path}"
        )
    return f"不是有效的 OLE2 二进制 .xls 工作簿: {path}"


@lru_cache(maxsize=4)
def _nonempty_mask_table(skip_types: tuple[int, ...]) -> bytes:
    skipped = set(skip_types)
    return bytes(0 if value in skipped else 1 for value in range(256))


def _row_nonempty_bounds(row_types, skip_types: tuple[int, ...]):
    """Return first/last non-empty column index in a row, or None."""
    if hasattr(row_types, "tobytes"):
        mask = row_types.tobytes().translate(
            _nonempty_mask_table(skip_types)
        )
        if not mask.strip(b"\x00"):
            return None
        first = len(mask) - len(mask.lstrip(b"\x00"))
        last = len(mask.rstrip(b"\x00")) - 1
        return first, last
    skipped = set(skip_types)
    first = -1
    last = -1
    for index, cell_type in enumerate(row_types):
        if cell_type in skipped:
            continue
        if first < 0:
            first = index
        last = index
    if first < 0:
        return None
    return first, last


def _sheet_bounds(xlrd, sheet):
    """Return the bounding box of non-empty cells as 1-based coordinates."""
    min_row = -1
    min_col = -1
    max_row = -1
    max_col = -1
    skip_types = (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK)
    for row_index, row_types in enumerate(sheet._cell_types):
        row_bounds = _row_nonempty_bounds(row_types, skip_types)
        if row_bounds is None:
            continue
        first_col, last_col = row_bounds
        if min_row < 0:
            min_row = row_index
        max_row = row_index
        if min_col < 0 or first_col < min_col:
            min_col = first_col
        if max_col < 0 or last_col > max_col:
            max_col = last_col
    if min_row < 0 or min_col < 0:
        return None
    return (min_row + 1, min_col + 1, max_row + 1, max_col + 1)


def _sheet_dimension(xlrd, sheet) -> str:
    bounds = _sheet_bounds(xlrd, sheet)
    if bounds is None:
        return "A1:A1"
    top, left, bottom, right = bounds
    return (
        f"{get_column_letter(left)}{top}:"
        f"{get_column_letter(right)}{bottom}"
    )


def _resolve_area(xlrd, sheet, area):
    explicit = area is not None
    if explicit:
        if not isinstance(area, str) or not area.strip():
            raise _LegacyXlsError("无效区域，需要 A1:F30 形式的矩形区域")
        area = area.strip()
    else:
        area = _sheet_dimension(xlrd, sheet)
    try:
        bounds = range_boundaries(area)
    except (ValueError, TypeError) as exc:
        raise _LegacyXlsError(
            f"无效区域 {area!r}，需要 A1:F30 形式的矩形区域",
        ) from exc
    if not all(isinstance(value, int) for value in bounds):
        raise _LegacyXlsError(
            f"无效区域 {area!r}，需要 A1:F30 形式的矩形区域",
        )
    left, top, right, bottom = cast(tuple[int, int, int, int], bounds)
    if left > right or top > bottom:
        raise _LegacyXlsError(
            f"区域 {area} 行列起止顺序颠倒，应为 A1:F30 形式",
        )
    if not (
        1 <= left <= right <= _MAX_LEGACY_COLUMNS
        and 1 <= top <= bottom <= _MAX_LEGACY_ROWS
    ):
        raise _LegacyXlsError(f"区域 {area} 超出工作表范围")
    count = (right - left + 1) * (bottom - top + 1)
    if count > 500:
        if explicit:
            raise _LegacyXlsError(
                f"区域 {area} 共 {count} 格，超过单次最多 500 格，"
                "请缩小 --area",
            )
        raise _LegacyXlsError(
            f"工作表 {sheet.name} 已用区域 {area} 共 {count} 格，"
            "超过单次最多 500 格；请使用 --area 指定不超过 500 格的"
            "矩形区域（如 --area A1:J20）",
        )
    return area, (left, top, right, bottom)


def _number_format(book, cell) -> str:
    xf_index = getattr(cell, "xf_index", None)
    if xf_index is None:
        return "General"
    try:
        xf = book.xf_list[xf_index]
        fmt = book.format_map.get(xf.format_key)
        if fmt is not None and getattr(fmt, "format_str", None):
            return fmt.format_str
    except (AttributeError, IndexError, KeyError, TypeError):
        pass
    return "General"


def _cell_value(xlrd, book, cell, sheet_name, coordinate):
    value = cell.value
    if cell.ctype == xlrd.XL_CELL_TEXT:
        return value, "s"
    if cell.ctype == xlrd.XL_CELL_NUMBER:
        if (
            isinstance(value, float)
            and value.is_integer()
            and abs(value) < 1e16
        ):
            value = int(value)
        return value, "n"
    if cell.ctype == xlrd.XL_CELL_DATE:
        try:
            converted = xlrd.xldate_as_datetime(value, book.datemode)
        except Exception as exc:
            raise _LegacyXlsError(
                f"工作表 {sheet_name} 单元格 {coordinate} 的日期值无效: "
                f"{exc}",
            ) from exc
        return converted, "d"
    if cell.ctype == xlrd.XL_CELL_BOOLEAN:
        return bool(value), "b"
    if cell.ctype == xlrd.XL_CELL_ERROR:
        return xlrd.error_text_from_code.get(value, f"#ERROR({value})"), "e"
    return value, "s"


def _load_legacy_book(path: Path):
    try:
        import xlrd
    except ImportError as exc:
        raise _LegacyXlsError(
            "读取旧版 .xls 需要安装纯 Python 依赖 xlrd",
        ) from exc
    log_stream = io.StringIO()
    try:
        try:
            book = xlrd.open_workbook(
                str(path),
                logfile=log_stream,
                verbosity=0,
                on_demand=True,
                formatting_info=True,
                ragged_rows=True,
            )
        except NotImplementedError:
            book = xlrd.open_workbook(
                str(path),
                logfile=log_stream,
                verbosity=0,
                on_demand=True,
                ragged_rows=True,
            )
    except Exception as exc:
        message = str(exc)
        lowered = message.lower()
        if "encrypt" in lowered or "password" in lowered:
            raise _LegacyXlsError(
                f"不支持加密的 .xls 文件，请解密后另存为 .xlsx: {path}",
            ) from exc
        raise _LegacyXlsError(f"无法读取 XLS 文件: {path} ({message})") from exc
    return xlrd, book


def validate_legacy_xls(path) -> Path:
    """Validate that path is an OLE2 legacy .xls before reading it."""
    input_path = Path(path)
    container = detect_container(input_path)
    if container != "ole2":
        raise _LegacyXlsError(_non_ole_reason(input_path, container))
    return input_path


def inspect_legacy(path, sheet_name=None, area=None) -> None:
    """Print worksheet metadata and cell values in the xlsx inspect format."""
    input_path = validate_legacy_xls(path)
    try:
        size = input_path.stat().st_size
    except OSError as exc:
        raise _LegacyXlsError(
            f"无法读取 XLS 文件: {input_path} ({exc})",
        ) from exc
    if size > _MAX_XLS_BYTES:
        limit_mb = _MAX_XLS_BYTES // (1024 * 1024)
        raise _LegacyXlsError(
            f"无法读取 XLS 文件: {input_path}"
            f"（文件大小超过上限 {limit_mb} MB）",
        )
    xlrd, book = _load_legacy_book(input_path)
    try:
        lines: list[str] = []
        sheets = book.sheets()
        lines.append(
            json.dumps(
                {
                    sheet.name: _sheet_dimension(xlrd, sheet)
                    for sheet in sheets
                },
                ensure_ascii=False,
            ),
        )
        lines.append(
            json.dumps(
                {
                    "calculation": {"available": False},
                    "source_format": "xls",
                    "formula_text_available": False,
                },
                ensure_ascii=False,
            ),
        )
        if sheet_name is None:
            if not sheets:
                raise _LegacyXlsError("工作簿中没有普通工作表，无法读取")
            sheet = sheets[0]
        else:
            names = [sheet.name for sheet in sheets]
            if sheet_name not in names:
                raise _LegacyXlsError(f"工作表不存在: {sheet_name}")
            sheet = sheets[names.index(sheet_name)]
        area, (left, top, right, bottom) = _resolve_area(xlrd, sheet, area)
        lines.append(f"{sheet.name} {area}")
        for row_number in range(top, bottom + 1):
            if row_number > sheet.nrows:
                continue
            row_length = sheet.row_len(row_number - 1)
            for column_number in range(left, right + 1):
                if column_number > row_length:
                    continue
                cell = sheet.cell(row_number - 1, column_number - 1)
                if cell.ctype in (
                    xlrd.XL_CELL_EMPTY,
                    xlrd.XL_CELL_BLANK,
                ):
                    continue
                coordinate = (
                    f"{get_column_letter(column_number)}{row_number}"
                )
                value, data_type = _cell_value(
                    xlrd,
                    book,
                    cell,
                    sheet.name,
                    coordinate,
                )
                item = {
                    "cell": coordinate,
                    "value": value,
                    "data_type": data_type,
                    "number_format": _number_format(book, cell),
                }
                lines.append(
                    json.dumps(item, default=str, ensure_ascii=False),
                )
        print("\n".join(lines))
    except _LegacyXlsError:
        raise
    except Exception as exc:
        raise _LegacyXlsError(
            f"无法读取 XLS 文件: {input_path} ({exc})",
        ) from exc
    finally:
        try:
            book.release_resources()
        except Exception:
            pass
