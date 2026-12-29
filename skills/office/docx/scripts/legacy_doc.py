# -*- coding: utf-8 -*-
"""Read plain text from legacy Word 97-2003 binary .doc files.

Only the main document story is extracted. Formatting, table coordinates,
headers/footers, comments and images are outside this reader's scope.
"""

from __future__ import annotations

import struct
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

_OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ZIP_MAGICS = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
_WIDENT = 0xA5EC
_FLAG_ENCRYPTED = 0x0100
_FLAG_WHICH_TABLE = 0x0200
_MIN_SUPPORTED_NFIB = 0x00C1
_MAX_STREAM_BYTES = 256 * 1024 * 1024
_MAX_TEXT_CHARS = 20_000_000
_MAX_PIECES = 1_000_000
_PAGE_BREAK_MARKER = "[分页]"

_FIB_BASE_SIZE = 32
_CLX_FIELD_INDEX = 33


@dataclass
class LegacyDocument:
    """Read-only paragraph view of a legacy .doc file."""

    paragraphs: list[str]
    read_only: bool = field(default=True, init=False)


def detect_container(path) -> str:
    """Classify the leading bytes of a file for legacy-format diagnostics."""
    try:
        with Path(path).open("rb") as handle:
            head = handle.read(512)
    except OSError as exc:
        raise ValueError(f"无法读取输入文件: {path} ({exc})") from exc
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
    if lower.startswith((b"<?xml", b"<w:worddocument")):
        return "xml"
    return "unknown"


def _non_ole_reason(path: Path, container: str) -> str:
    if container == "zip":
        try:
            with zipfile.ZipFile(path) as archive:
                if "word/document.xml" in archive.namelist():
                    return (
                        f"输入文件实际为 .docx（ZIP 格式），请改名为 .docx "
                        f"后重试: {path}"
                    )
        except Exception:
            pass
        return f"文件是 ZIP 压缩包，不是二进制 .doc 文档: {path}"
    if container == "rtf":
        return (
            f"文件实际为 RTF 格式，不是二进制 .doc 文档；"
            f"请另存为 .docx 后重试: {path}"
        )
    if container in ("html", "xml"):
        return (
            f"文件实际为 HTML/XML 文本，不是二进制 .doc 文档；"
            f"请另存为 .docx 后重试: {path}"
        )
    return f"不是有效的 OLE2 二进制 .doc 文件: {path}"


def _corrupt(path: Path, reason: str) -> ValueError:
    return ValueError(f"无法读取 .doc 文件: {path} ({reason})")


def _read_stream(ole, name: str, path: Path) -> bytes:
    try:
        size = ole.get_size(name)
    except Exception as exc:
        raise _corrupt(path, f"无法读取 {name} 流: {exc}") from exc
    if size < 0 or size > _MAX_STREAM_BYTES:
        raise ValueError(
            f"无法读取 .doc 文件: {path}（{name} 流大小超出限制）",
        )
    try:
        return ole.openstream(name).read()
    except Exception as exc:
        raise _corrupt(path, f"无法读取 {name} 流: {exc}") from exc


def _parse_fib(data: bytes, path: Path) -> tuple[str, int, int, int]:
    if len(data) < _FIB_BASE_SIZE:
        raise _corrupt(path, "FIB 长度不足")
    w_ident, n_fib = struct.unpack_from("<HH", data, 0)
    if w_ident == 0xA5DC or (
        w_ident == _WIDENT and n_fib < _MIN_SUPPORTED_NFIB
    ):
        raise ValueError(
            f"不支持 Word 6.0/95 等更早版本的 .doc 文件，"
            f"请另存为 .docx 后重试: {path}",
        )
    if w_ident != _WIDENT:
        raise _corrupt(path, "FIB 标识不符，不是 Word 二进制文档")
    flags = struct.unpack_from("<H", data, 10)[0]
    if flags & _FLAG_ENCRYPTED:
        raise ValueError(
            f"不支持加密的 .doc 文件，请解密后另存为 .docx: {path}",
        )
    table_name = "1Table" if flags & _FLAG_WHICH_TABLE else "0Table"
    position = _FIB_BASE_SIZE
    if position + 2 > len(data):
        raise _corrupt(path, "FIB 结构被截断")
    (csw,) = struct.unpack_from("<H", data, position)
    position += 2
    if position + csw * 2 > len(data):
        raise _corrupt(path, "FIB fibRgW 长度越界")
    position += csw * 2
    if position + 2 > len(data):
        raise _corrupt(path, "FIB 结构被截断")
    (cslw,) = struct.unpack_from("<H", data, position)
    position += 2
    if position + cslw * 4 > len(data):
        raise _corrupt(path, "FIB fibRgLw 长度越界")
    if cslw < 4:
        raise _corrupt(path, "FIB 缺少 ccpText")
    (ccp_text,) = struct.unpack_from("<I", data, position + 3 * 4)
    position += cslw * 4
    if position + 2 > len(data):
        raise _corrupt(path, "FIB 结构被截断")
    (cb_rg_fc_lcb,) = struct.unpack_from("<H", data, position)
    position += 2
    if cb_rg_fc_lcb <= _CLX_FIELD_INDEX:
        raise _corrupt(path, "FIB 缺少 Clx 字段")
    clx_offset = position + _CLX_FIELD_INDEX * 8
    if clx_offset + 8 > len(data):
        raise _corrupt(path, "FIB fibRgFcLcb 长度越界")
    fc_clx, lcb_clx = struct.unpack_from("<II", data, clx_offset)
    if ccp_text > _MAX_TEXT_CHARS:
        raise ValueError(
            f"无法读取 .doc 文件: {path}（正文字符数超出限制）",
        )
    return table_name, ccp_text, fc_clx, lcb_clx


def _parse_piece_table(
    clx: bytes,
    ccp_text: int,
    document_stream: bytes,
    path: Path,
) -> str:
    position = 0
    pcdt = None
    while position < len(clx):
        record_type = clx[position]
        if record_type == 0x01:
            if position + 3 > len(clx):
                raise _corrupt(path, "Clx 记录被截断")
            (size,) = struct.unpack_from("<H", clx, position + 1)
            position += 3 + size
        elif record_type == 0x02:
            if position + 5 > len(clx):
                raise _corrupt(path, "Clx Pcdt 记录被截断")
            (size,) = struct.unpack_from("<I", clx, position + 1)
            position += 5
            if position + size > len(clx):
                raise _corrupt(path, "Clx Pcdt 长度越界")
            pcdt = clx[position : position + size]
            break
        else:
            raise _corrupt(path, "Clx 记录类型未知")
    if pcdt is None:
        raise _corrupt(path, "缺少 Clx 分片表")
    if len(pcdt) < 4 or (len(pcdt) - 4) % 12 != 0:
        raise _corrupt(path, "分片表结构无效")
    piece_count = (len(pcdt) - 4) // 12
    if piece_count < 1:
        raise _corrupt(path, "分片表为空")
    if piece_count > _MAX_PIECES:
        raise ValueError(
            f"无法读取 .doc 文件: {path}（分片数量超出限制）",
        )
    cp_values = struct.unpack_from(f"<{piece_count + 1}I", pcdt, 0)
    pcd_start = 4 * (piece_count + 1)
    pieces: list[str] = []
    total_chars = 0
    for index in range(piece_count):
        cp_start = cp_values[index]
        cp_end = cp_values[index + 1]
        if cp_end < cp_start:
            raise _corrupt(path, "分片字符范围无效")
        if cp_start >= ccp_text:
            continue
        count = min(cp_end, ccp_text) - cp_start
        if count <= 0:
            continue
        pcd_offset = pcd_start + index * 8
        if pcd_offset + 8 > len(pcdt):
            raise _corrupt(path, "PCD 表被截断")
        (fc_raw,) = struct.unpack_from("<I", pcdt, pcd_offset + 2)
        compressed = bool(fc_raw & 0x40000000)
        fc = fc_raw & 0x3FFFFFFF
        if compressed:
            fc //= 2
            byte_length = count
        else:
            byte_length = count * 2
        if fc + byte_length > len(document_stream):
            raise _corrupt(path, "分片偏移超出 WordDocument 流范围")
        raw = document_stream[fc : fc + byte_length]
        if compressed:
            text = _decode_compressed_piece(raw)
        else:
            text = raw.decode("utf-16-le", errors="replace")
        total_chars += len(text)
        if total_chars > _MAX_TEXT_CHARS:
            raise ValueError(
                f"无法读取 .doc 文件: {path}（正文长度超出限制）",
            )
        pieces.append(text)
    return "".join(pieces)


def _decode_compressed_piece(raw: bytes) -> str:
    """Decode a compressed piece (MS-DOC specifies code page 1252)."""
    return raw.decode("cp1252", errors="replace")


def _strip_fields(text: str) -> str:
    output: list[str] = []
    states: list[str] = []
    for char in text:
        if char == "\x13":
            states.append("instr")
            continue
        if char == "\x14":
            if states:
                states[-1] = "result"
            continue
        if char == "\x15":
            if states:
                states.pop()
            continue
        if any(state == "instr" for state in states):
            continue
        output.append(char)
    return "".join(output)


def _paragraphs_from_text(text: str) -> list[str]:
    cleaned = _strip_fields(text)
    translated: list[str] = []
    for char in cleaned:
        if char == "\x0b":
            translated.append("\n")
        elif char == "\x0c":
            translated.append(f"\n{_PAGE_BREAK_MARKER}\n")
        elif char == "\x07":
            translated.append("\t")
        elif char == "\x1e":
            translated.append("-")
        elif char == "\x1f" or char == "\x00":
            continue
        elif char == "\t" or char == "\n" or char == "\r":
            translated.append(char)
        elif ord(char) < 0x20 or ord(char) == 0x7F:
            continue
        else:
            translated.append(char)
    normalized = "".join(translated)
    if not normalized:
        return []
    if normalized.endswith("\r"):
        normalized = normalized[:-1]
    return normalized.split("\r")


def require_legacy_doc(path) -> Path:
    """Validate that path is an OLE2 legacy .doc before parsing it."""
    input_path = Path(path)
    container = detect_container(input_path)
    if container != "ole2":
        raise ValueError(_non_ole_reason(input_path, container))
    return input_path


def load_legacy_document(path) -> LegacyDocument:
    """Parse a Word 97-2003 binary .doc file into plain text paragraphs."""
    input_path = require_legacy_doc(path)
    try:
        import olefile
    except ImportError as exc:
        raise ValueError(
            "读取旧版 .doc 需要安装纯 Python 依赖 olefile",
        ) from exc
    try:
        ole = olefile.OleFileIO(str(input_path))
    except Exception as exc:
        raise _corrupt(input_path, str(exc)) from exc
    try:
        if ole.exists("EncryptionInfo") or ole.exists("EncryptedPackage"):
            raise ValueError(
                f"不支持加密的 .doc 文件，请解密后另存为 .docx: "
                f"{input_path}",
            )
        if not ole.exists("WordDocument"):
            raise ValueError(
                f"文件不是 Word 文档（缺少 WordDocument 流）: {input_path}",
            )
        document_stream = _read_stream(ole, "WordDocument", input_path)
        table_name, ccp_text, fc_clx, lcb_clx = _parse_fib(
            document_stream,
            input_path,
        )
        if not ole.exists(table_name):
            raise _corrupt(input_path, f"缺少 {table_name} 流")
        table_stream = _read_stream(ole, table_name, input_path)
        if fc_clx + lcb_clx > len(table_stream):
            raise _corrupt(input_path, "Clx 偏移超出表流范围")
        clx = table_stream[fc_clx : fc_clx + lcb_clx]
        text = _parse_piece_table(
            clx,
            ccp_text,
            document_stream,
            input_path,
        )
        return LegacyDocument(_paragraphs_from_text(text))
    finally:
        try:
            ole.close()
        except Exception:
            pass
