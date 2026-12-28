# -*- coding: utf-8 -*-
from __future__ import annotations

import importlib.util
import json
import shutil
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
DOCX_SKILL = ROOT / "skills" / "office" / "docx"
XLSX_SKILL = ROOT / "skills" / "office" / "xlsx"
# Generated once for tests with xlwt: 明细 (text/date/boolean/number/formula)
# and 汇总 (merged cell/formula) sheets.
XLS_FIXTURE = ROOT / "tests" / "fixtures" / "office_legacy" / "sample.xls"
SPARSE_XLS_FIXTURE = (
    ROOT / "tests" / "fixtures" / "office_legacy" / "sparse.xls"
)
EXTRAS_XLS_FIXTURE = (
    ROOT / "tests" / "fixtures" / "office_legacy" / "extras.xls"
)
OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def _run(script: Path, *args, cwd: Path | None = None):
    return subprocess.run(
        [sys.executable, str(script), *map(str, args)],
        cwd=str(cwd or script.parent),
        capture_output=True,
        text=True,
        check=False,
    )


def _corrupt_zip_member(
    path: Path, member: str, fraction: float = 0.5
):
    with zipfile.ZipFile(path) as archive:
        info = archive.getinfo(member)
    raw = bytearray(path.read_bytes())
    name_length, extra_length = struct.unpack_from(
        "<HH", raw, info.header_offset + 26
    )
    data_start = info.header_offset + 30 + name_length + extra_length
    assert info.compress_size > 8
    raw[data_start + int(info.compress_size * fraction)] ^= 0xFF
    path.write_bytes(raw)


def _replace_zip_member(path: Path, member: str, content: str):
    with zipfile.ZipFile(path) as archive:
        entries = [
            (info.filename, archive.read(info.filename))
            for info in archive.infolist()
        ]
    with zipfile.ZipFile(
        path, "w", compression=zipfile.ZIP_DEFLATED
    ) as archive:
        for name, data in entries:
            if name == member:
                archive.writestr(name, content)
            else:
                archive.writestr(name, data)


def _mark_zip_entries_encrypted(path: Path):
    raw = bytearray(path.read_bytes())
    index = 0
    found = 0
    while True:
        position = raw.find(b"PK\x01\x02", index)
        if position < 0:
            break
        raw[position + 8] |= 1
        found += 1
        index = position + 4
    assert found > 0
    path.write_bytes(raw)


def _build_legacy_doc(
    path: Path,
    pieces: list[tuple[str, bool]],
    *,
    encrypted: bool = False,
    n_fib: int = 0x00C1,
    w_ident: int = 0xA5EC,
    ccp_text_override: int | None = None,
    with_prc: bool = False,
) -> None:
    encoded = []
    for text, compressed in pieces:
        if compressed:
            raw = text.encode("cp1252")
        else:
            raw = text.encode("utf-16-le")
        encoded.append((text, compressed, raw))
    worddoc = bytearray(4096)
    struct.pack_into("<HHHHH", worddoc, 0, w_ident, n_fib, 0, 0, 0)
    flags = 0x0200 | (0x0100 if encrypted else 0)
    struct.pack_into("<H", worddoc, 10, flags)
    struct.pack_into("<H", worddoc, 12, 0x00BF)
    position = 32
    struct.pack_into("<H", worddoc, position, 14)
    position += 2 + 14 * 2
    struct.pack_into("<H", worddoc, position, 22)
    position += 2
    ccp_text = sum(len(text) for text, _, _ in encoded)
    if ccp_text_override is not None:
        ccp_text = ccp_text_override
    struct.pack_into("<I", worddoc, position + 3 * 4, ccp_text)
    position += 22 * 4
    struct.pack_into("<H", worddoc, position, 93)
    position += 2
    clx_offset = position + 33 * 8

    pcds = bytearray()
    cps = [0]
    offset = 1024
    for text, compressed, raw in encoded:
        if offset + len(raw) > len(worddoc):
            raise AssertionError("test fixture stream too small")
        worddoc[offset : offset + len(raw)] = raw
        if compressed:
            fc_raw = (offset * 2) | 0x40000000
        else:
            fc_raw = offset
        pcds += struct.pack("<HIH", 0, fc_raw, 0)
        cps.append(cps[-1] + len(text))
        offset += (len(raw) + 15) // 16 * 16
    cp_bytes = struct.pack(f"<{len(cps)}I", *cps)
    pcdt = cp_bytes + bytes(pcds)
    prc = (
        b"\x01" + struct.pack("<H", 4) + b"\x00\x00\x00\x00"
        if with_prc
        else b""
    )
    clx = prc + b"\x02" + struct.pack("<I", len(pcdt)) + pcdt
    struct.pack_into("<II", worddoc, clx_offset, 0, len(clx))

    table = bytearray(4096)
    table[: len(clx)] = clx

    def dirent(
        name: str,
        entry_type: int,
        *,
        color: int = 1,
        left: int = 0xFFFFFFFF,
        right: int = 0xFFFFFFFF,
        child: int = 0xFFFFFFFF,
        start: int = 0xFFFFFFFE,
        size: int = 0,
    ) -> bytes:
        encoded_name = (name + "\0").encode("utf-16-le")
        entry = bytearray(128)
        entry[: len(encoded_name)] = encoded_name
        struct.pack_into("<H", entry, 64, len(encoded_name))
        entry[66] = entry_type
        entry[67] = color
        struct.pack_into("<III", entry, 68, left, right, child)
        struct.pack_into("<I", entry, 116, start)
        struct.pack_into("<Q", entry, 120, size)
        return bytes(entry)

    directory = bytearray(512)
    directory[0:128] = dirent("Root Entry", 5, child=1)
    directory[128:256] = dirent(
        "1Table", 2, right=2, start=10, size=len(table)
    )
    directory[256:384] = dirent(
        "WordDocument", 2, start=2, size=len(worddoc)
    )

    header = bytearray(512)
    header[0:8] = OLE2_MAGIC
    struct.pack_into("<HHHHH", header, 24, 0x003E, 0x0003, 0xFFFE, 9, 6)
    struct.pack_into("<I", header, 44, 1)
    struct.pack_into("<I", header, 48, 1)
    struct.pack_into("<I", header, 56, 4096)
    struct.pack_into("<I", header, 60, 0xFFFFFFFE)
    struct.pack_into("<I", header, 68, 0xFFFFFFFE)
    struct.pack_into(
        "<109I",
        header,
        76,
        0,
        *([0xFFFFFFFF] * 108),
    )
    fat_entries = [0xFFFFFFFF] * 128
    fat_entries[0] = 0xFFFFFFFD
    fat_entries[1] = 0xFFFFFFFE
    for index in range(2, 10):
        fat_entries[index] = index + 1 if index < 9 else 0xFFFFFFFE
    for index in range(10, 18):
        fat_entries[index] = index + 1 if index < 17 else 0xFFFFFFFE
    fat = struct.pack("<128I", *fat_entries)
    path.write_bytes(
        bytes(header) + fat + bytes(directory) + bytes(worddoc) + bytes(table)
    )


def _parse_legacy_lines(output: str):
    parsed = []
    for line in output.strip().splitlines():
        if line.startswith("下一段 "):
            continue
        index, kind, payload = line.split(" ", 2)
        assert kind == "legacy"
        parsed.append((int(index), json.loads(payload)))
    return parsed


def test_doc_reads_legacy_paragraphs_and_ranges(tmp_path: Path):
    path = tmp_path / "old.doc"
    _build_legacy_doc(
        path,
        [
            ('Hello \x13 HYPERLINK "x" \x14link\x15 world café — €\r', True),
            ("第二段\x0c第三段\r第四段\r", False),
            ("甲\x07乙\x07\r", False),
        ],
        with_prc=True,
    )
    proc = _run(DOCX_SKILL / "scripts/word.py", path)
    assert proc.returncode == 0, proc.stderr
    assert _parse_legacy_lines(proc.stdout) == [
        (1, "Hello link world café — €"),
        (2, "第二段\n[分页]\n第三段"),
        (3, "第四段"),
        (4, "甲\t乙\t"),
    ]

    ranged = _run(
        DOCX_SKILL / "scripts/word.py", path, "--start", "2", "--limit", "1"
    )
    assert ranged.returncode == 0, ranged.stderr
    assert _parse_legacy_lines(ranged.stdout) == [
        (2, "第二段\n[分页]\n第三段"),
    ]
    assert ranged.stdout.strip().splitlines()[-1] == "下一段 3"

    tail = _run(DOCX_SKILL / "scripts/word.py", path, "--start", "99")
    assert tail.returncode == 0
    assert tail.stdout == ""
    assert "已到末尾（共 4 段）" in tail.stderr


def test_doc_respects_ccp_text_limit(tmp_path: Path):
    path = tmp_path / "limited.doc"
    _build_legacy_doc(
        path,
        [("保留\r丢弃\r", False)],
        ccp_text_override=3,
    )
    proc = _run(DOCX_SKILL / "scripts/word.py", path)
    assert proc.returncode == 0, proc.stderr
    assert _parse_legacy_lines(proc.stdout) == [(1, "保留")]


def test_doc_rejects_edit_table_ranges_and_bad_inputs(tmp_path: Path):
    path = tmp_path / "old.doc"
    _build_legacy_doc(path, [("正文\r", False)])
    fields = tmp_path / "fields.json"
    fields.write_text(json.dumps({"{{x}}": "y"}), encoding="utf-8")
    output = tmp_path / "out.docx"

    edit = _run(
        DOCX_SKILL / "scripts/word.py",
        path,
        "--fields",
        fields,
        "--out",
        output,
    )
    assert edit.returncode != 0
    assert "旧版 .doc 仅支持读取" in edit.stderr
    assert "Traceback" not in edit.stderr
    assert not output.exists()

    table = _run(
        DOCX_SKILL / "scripts/word.py", path, "--table", "1"
    )
    assert table.returncode != 0
    assert "旧版 .doc 不支持表格范围定位" in table.stderr

    rtf = tmp_path / "fake_rtf.doc"
    rtf.write_text(r"{\rtf1\ansi hello}", encoding="utf-8")
    rtf_proc = _run(DOCX_SKILL / "scripts/word.py", rtf)
    assert rtf_proc.returncode != 0
    assert "RTF" in rtf_proc.stderr
    assert "Traceback" not in rtf_proc.stderr

    html = tmp_path / "fake_html.doc"
    html.write_text("<html><body>hello</body></html>", encoding="utf-8")
    html_proc = _run(DOCX_SKILL / "scripts/word.py", html)
    assert html_proc.returncode != 0
    assert "HTML/XML" in html_proc.stderr

    disguised_docx = tmp_path / "disguised.doc"
    with zipfile.ZipFile(disguised_docx, "w") as archive:
        archive.writestr("word/document.xml", "<w:document/>")
    disguised_proc = _run(DOCX_SKILL / "scripts/word.py", disguised_docx)
    assert disguised_proc.returncode != 0
    assert "实际为 .docx" in disguised_proc.stderr

    disguised_edit = _run(
        DOCX_SKILL / "scripts/word.py",
        disguised_docx,
        "--fields",
        fields,
        "--out",
        tmp_path / "unused-disguised.docx",
    )
    assert disguised_edit.returncode != 0
    assert "实际为 .docx" in disguised_edit.stderr

    encrypted = tmp_path / "encrypted.doc"
    _build_legacy_doc(encrypted, [("secret\r", False)], encrypted=True)
    encrypted_proc = _run(DOCX_SKILL / "scripts/word.py", encrypted)
    assert encrypted_proc.returncode != 0
    assert "加密" in encrypted_proc.stderr

    old_version = tmp_path / "word6.doc"
    _build_legacy_doc(
        old_version, [("old\r", False)], n_fib=0x0065, w_ident=0xA5DC
    )
    old_proc = _run(DOCX_SKILL / "scripts/word.py", old_version)
    assert old_proc.returncode != 0
    assert "Word 6.0/95" in old_proc.stderr

    broken_link = tmp_path / "broken.doc"
    broken_link.symlink_to(tmp_path / "missing.doc")
    broken_proc = _run(DOCX_SKILL / "scripts/word.py", broken_link)
    assert broken_proc.returncode != 0
    assert "符号链接无法解析" in broken_proc.stderr

    mismatch_link = tmp_path / "mismatch.docx"
    mismatch_link.symlink_to(path)
    mismatch_proc = _run(DOCX_SKILL / "scripts/word.py", mismatch_link)
    assert mismatch_proc.returncode != 0
    assert "后缀与实际目标不一致" in mismatch_proc.stderr

    corrupt = tmp_path / "corrupt.doc"
    corrupt.write_bytes(OLE2_MAGIC + b"\0" * 100)
    corrupt_proc = _run(DOCX_SKILL / "scripts/word.py", corrupt)
    assert corrupt_proc.returncode != 0
    assert "Traceback" not in corrupt_proc.stderr

    corrupt_edit = _run(
        DOCX_SKILL / "scripts/word.py",
        corrupt,
        "--fields",
        fields,
        "--out",
        tmp_path / "unused.docx",
    )
    assert corrupt_edit.returncode != 0
    assert "旧版 .doc 仅支持读取" in corrupt_edit.stderr
    assert "Traceback" not in corrupt_edit.stderr

    ole_as_docx = tmp_path / "renamed.docx"
    _build_legacy_doc(ole_as_docx, [("正文\r", False)])
    renamed_proc = _run(DOCX_SKILL / "scripts/word.py", ole_as_docx)
    assert renamed_proc.returncode != 0
    assert "OLE2" in renamed_proc.stderr


def test_docx_output_extension_is_enforced(tmp_path: Path):
    from docx import Document

    source = tmp_path / "input.docx"
    document = Document()
    document.add_paragraph("{{负责人}}")
    document.save(source)
    fields = tmp_path / "fields.json"
    fields.write_text(json.dumps({"{{负责人}}": "王明"}), encoding="utf-8")
    wrong_output = tmp_path / "output.doc"
    proc = _run(
        DOCX_SKILL / "scripts/word.py",
        source,
        "--fields",
        fields,
        "--out",
        wrong_output,
    )
    assert proc.returncode != 0
    assert "输出文件必须使用 .docx 扩展名" in proc.stderr
    assert not wrong_output.exists()

    correct_output = tmp_path / "output.docx"
    ok = _run(
        DOCX_SKILL / "scripts/word.py",
        source,
        "--fields",
        fields,
        "--out",
        correct_output,
    )
    assert ok.returncode == 0, ok.stderr
    assert correct_output.exists()


def _xls_lines(proc):
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.strip().splitlines()
    return [
        json.loads(lines[0]),
        json.loads(lines[1]),
        lines[2],
        *[json.loads(line) for line in lines[3:]],
    ]


def test_xls_reads_values_and_metadata():
    proc = _run(XLSX_SKILL / "scripts/sheet.py", XLS_FIXTURE)
    lines = proc.stdout.strip().splitlines()
    assert proc.returncode == 0, proc.stderr
    assert json.loads(lines[0]) == {
        "明细": "A1:D4",
        "汇总": "A1:B3",
    }
    assert json.loads(lines[1]) == {
        "calculation": {"available": False},
        "source_format": "xls",
        "formula_text_available": False,
    }
    assert lines[2] == "明细 A1:D4"
    cells = {
        item["cell"]: item
        for item in (json.loads(line) for line in lines[3:])
    }
    assert cells["A2"] == {
        "cell": "A2",
        "value": "00123",
        "data_type": "s",
        "number_format": "General",
    }
    assert cells["B2"] == {
        "cell": "B2",
        "value": "2026-11-03 00:00:00",
        "data_type": "d",
        "number_format": "yyyy-mm-dd",
    }
    assert cells["C2"]["value"] == 1200.5
    assert cells["C2"]["data_type"] == "n"
    assert cells["C2"]["number_format"] == "#,##0.00"
    assert cells["D2"]["value"] is True
    assert cells["D2"]["data_type"] == "b"
    assert cells["A4"]["value"] == 0
    assert cells["A4"]["data_type"] == "n"

    scoped = _run(
        XLSX_SKILL / "scripts/sheet.py",
        XLS_FIXTURE,
        "--sheet",
        "汇总",
        "--area",
        "A1:B2",
    )
    scoped_cells = {
        item["cell"]: item
        for item in _xls_lines(scoped)[3:]
    }
    assert set(scoped_cells) == {"A1", "B1"}
    assert scoped_cells["A1"]["value"] == "合计"

    merged = _run(
        XLSX_SKILL / "scripts/sheet.py",
        XLS_FIXTURE,
        "--sheet",
        "汇总",
        "--area",
        "A3:B3",
    )
    merged_cells = {
        item["cell"]: item for item in _xls_lines(merged)[3:]
    }
    assert merged_cells["A3"]["value"] == "合并标题"
    assert "B3" not in merged_cells


def test_xls_uses_sparse_cell_bounds():
    proc = _run(XLSX_SKILL / "scripts/sheet.py", SPARSE_XLS_FIXTURE)
    lines = proc.stdout.strip().splitlines()
    assert proc.returncode == 0, proc.stderr
    assert json.loads(lines[0]) == {"稀疏": "Z1000:Z1000"}
    assert lines[2] == "稀疏 Z1000:Z1000"
    cells = [json.loads(line) for line in lines[3:]]
    assert cells == [
        {
            "cell": "Z1000",
            "value": "角落",
            "data_type": "s",
            "number_format": "General",
        }
    ]


def _load_legacy_xls_module():
    spec = importlib.util.spec_from_file_location(
        "legacy_xls_under_test",
        XLSX_SKILL / "scripts" / "legacy_xls.py",
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_xls_date_conversion_errors_are_wrapped():
    module = _load_legacy_xls_module()

    class FakeXlrd:
        XL_CELL_TEXT = 1
        XL_CELL_NUMBER = 2
        XL_CELL_DATE = 3
        XL_CELL_BOOLEAN = 4
        XL_CELL_ERROR = 5
        XL_CELL_EMPTY = 0
        XL_CELL_BLANK = 6

        @staticmethod
        def xldate_as_datetime(value, datemode):
            raise OverflowError("date value out of range")

    class Cell:
        ctype = FakeXlrd.XL_CELL_DATE
        value = 999999999.0

    class Book:
        datemode = 0

    with pytest.raises(ValueError, match="日期值无效") as exc_info:
        module._cell_value(FakeXlrd, Book(), Cell(), "明细", "B2")
    assert "明细" in str(exc_info.value)
    assert "B2" in str(exc_info.value)


def test_xls_reads_1904_dates_errors_and_hidden_columns():
    proc = _run(XLSX_SKILL / "scripts/sheet.py", EXTRAS_XLS_FIXTURE)
    lines = proc.stdout.strip().splitlines()
    assert proc.returncode == 0, proc.stderr
    assert json.loads(lines[0]) == {"特性": "A1:D1"}
    cells = {
        item["cell"]: item
        for item in (json.loads(line) for line in lines[3:])
    }
    assert cells["B1"]["value"] == "2026-11-03 00:00:00"
    assert cells["B1"]["data_type"] == "d"
    assert cells["C1"] == {
        "cell": "C1",
        "value": "#DIV/0!",
        "data_type": "e",
        "number_format": "General",
    }
    assert cells["D1"]["value"] == "隐藏"


def test_xls_unexpected_value_errors_are_wrapped(tmp_path, monkeypatch):
    module = _load_legacy_xls_module()
    dummy = tmp_path / "dummy.xls"
    dummy.write_bytes(OLE2_MAGIC)

    class FakeBook:
        def sheets(self):
            raise UnicodeDecodeError(
                "utf-16-le", b"A", 0, 1, "truncated data"
            )

        def release_resources(self):
            pass

    monkeypatch.setattr(
        module,
        "_load_legacy_book",
        lambda path: (object(), FakeBook()),
    )
    with pytest.raises(ValueError, match="无法读取 XLS 文件") as exc_info:
        module.inspect_legacy(dummy)
    assert "truncated data" in str(exc_info.value)


def test_xls_discards_xlrd_stdout_diagnostics(tmp_path: Path):
    raw = bytearray(XLS_FIXTURE.read_bytes())
    assert raw[2649:2653] == b"\xe5\x00\x0a\x00"
    raw[2661:2663] = (300).to_bytes(2, "little")
    path = tmp_path / "merged-warning.xls"
    path.write_bytes(raw)
    proc = _run(
        XLSX_SKILL / "scripts/sheet.py", path, "--sheet", "汇总"
    )
    lines = proc.stdout.strip().splitlines()
    assert proc.returncode == 0, proc.stderr
    assert "WARNING" not in proc.stdout
    assert json.loads(lines[0]) == {"明细": "A1:D4", "汇总": "A1:B3"}


def test_xls_ignores_far_formatted_blank_cells(tmp_path: Path):
    raw = bytearray(XLS_FIXTURE.read_bytes())
    assert raw[2637:2641] == b"\xbe\x00\x08\x00"
    assert raw[2641:2649] == b"\x02\x00\x01\x00\x11\x00\x01\x00"
    raw[2641:2649] = bytes.fromhex("e7 03 19 00 11 00 19 00")
    path = tmp_path / "blank-far.xls"
    path.write_bytes(raw)
    proc = _run(
        XLSX_SKILL / "scripts/sheet.py", path, "--sheet", "汇总"
    )
    assert proc.returncode == 0, proc.stderr
    lines = proc.stdout.strip().splitlines()
    assert json.loads(lines[0]) == {"明细": "A1:D4", "汇总": "A1:B3"}


def test_malformed_zip_version_has_no_traceback(tmp_path: Path):
    path = tmp_path / "bad.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("word/document.xml", "<w:document/>")
        archive.writestr("xl/workbook.xml", "<workbook/>")
    raw = bytearray(path.read_bytes())
    central = raw.find(b"PK\x01\x02")
    assert central >= 0
    raw[central + 6 : central + 8] = (64).to_bytes(2, "little")
    path.write_bytes(raw)

    for suffix, script, skill in (
        (".doc", "scripts/word.py", DOCX_SKILL),
        (".docx", "scripts/word.py", DOCX_SKILL),
        (".xls", "scripts/sheet.py", XLSX_SKILL),
        (".xlsx", "scripts/sheet.py", XLSX_SKILL),
    ):
        target = tmp_path / f"bad{suffix}"
        target.write_bytes(raw)
        proc = _run(skill / script, target)
        assert proc.returncode != 0
        assert "Traceback" not in proc.stderr


def test_corrupt_zip_payload_and_encrypted_entry_have_no_traceback(
    tmp_path: Path,
):
    from docx import Document
    from openpyxl import Workbook

    docx_path = tmp_path / "corrupt.docx"
    document = Document()
    for index in range(40):
        document.add_paragraph(f"paragraph {index} " + "content " * 30)
    document.save(docx_path)
    _corrupt_zip_member(docx_path, "word/document.xml", 0.3)
    docx_proc = _run(DOCX_SKILL / "scripts/word.py", docx_path)
    assert docx_proc.returncode != 0
    assert docx_proc.stdout == ""
    assert "无法读取 DOCX 文件" in docx_proc.stderr
    assert "Traceback" not in docx_proc.stderr

    xlsx_path = tmp_path / "corrupt.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    for index in range(1, 81):
        sheet.cell(index, 1, f"row {index} " + "content " * 30)
    workbook.save(xlsx_path)
    _corrupt_zip_member(xlsx_path, "xl/worksheets/sheet1.xml", 0.3)
    xlsx_proc = _run(XLSX_SKILL / "scripts/sheet.py", xlsx_path)
    assert xlsx_proc.returncode != 0
    assert xlsx_proc.stdout == ""
    assert "无法读取工作簿" in xlsx_proc.stderr
    assert "Traceback" not in xlsx_proc.stderr

    encrypted_docx = tmp_path / "encrypted.docx"
    document.save(encrypted_docx)
    _mark_zip_entries_encrypted(encrypted_docx)
    encrypted_docx_proc = _run(
        DOCX_SKILL / "scripts/word.py", encrypted_docx
    )
    assert encrypted_docx_proc.returncode != 0
    assert encrypted_docx_proc.stdout == ""
    assert "无法读取 DOCX 文件" in encrypted_docx_proc.stderr
    assert "Traceback" not in encrypted_docx_proc.stderr

    encrypted_xlsx = tmp_path / "encrypted.xlsx"
    workbook.save(encrypted_xlsx)
    _mark_zip_entries_encrypted(encrypted_xlsx)
    encrypted_xlsx_proc = _run(
        XLSX_SKILL / "scripts/sheet.py", encrypted_xlsx
    )
    assert encrypted_xlsx_proc.returncode != 0
    assert encrypted_xlsx_proc.stdout == ""
    assert "无法读取工作簿" in encrypted_xlsx_proc.stderr
    assert "Traceback" not in encrypted_xlsx_proc.stderr


def test_docx_handles_minimal_styles_and_missing_body(tmp_path: Path):
    from docx import Document

    base = tmp_path / "base.docx"
    document = Document()
    document.add_paragraph("hello")
    document.save(base)

    minimal_styles = tmp_path / "minimal-styles.docx"
    shutil.copy(base, minimal_styles)
    _replace_zip_member(
        minimal_styles,
        "word/styles.xml",
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/'
        'wordprocessingml/2006/main"/>',
    )
    minimal_proc = _run(
        DOCX_SKILL / "scripts/word.py", minimal_styles
    )
    assert minimal_proc.returncode == 0, minimal_proc.stderr
    assert "hello" in minimal_proc.stdout

    odd_styles = tmp_path / "odd-styles.docx"
    shutil.copy(base, odd_styles)
    _replace_zip_member(odd_styles, "word/styles.xml", "<foo/>")
    odd_proc = _run(DOCX_SKILL / "scripts/word.py", odd_styles)
    assert odd_proc.returncode == 0, odd_proc.stderr
    assert "hello" in odd_proc.stdout
    assert "Traceback" not in odd_proc.stderr

    missing_body = tmp_path / "missing-body.docx"
    shutil.copy(base, missing_body)
    _replace_zip_member(
        missing_body,
        "word/document.xml",
        '<w:document xmlns:w="http://schemas.openxmlformats.org/'
        'wordprocessingml/2006/main"/>',
    )
    body_proc = _run(DOCX_SKILL / "scripts/word.py", missing_body)
    assert body_proc.returncode != 0
    assert body_proc.stdout == ""
    assert "缺少 w:body" in body_proc.stderr
    assert "Traceback" not in body_proc.stderr

    from docx.enum.style import WD_STYLE_TYPE

    broken_style_doc = tmp_path / "broken-style.docx"
    document = Document()
    document.styles.add_style("Broken", WD_STYLE_TYPE.PARAGRAPH)
    document.add_paragraph("first ok")
    document.add_paragraph("second broken", style="Broken")
    document.save(broken_style_doc)
    _replace_zip_member(
        broken_style_doc,
        "word/styles.xml",
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/'
        'wordprocessingml/2006/main">'
        '<w:style w:type="paragraph" w:styleId="Normal" w:default="1">'
        '<w:name w:val="Normal"/></w:style>'
        '<w:style w:type="paragraph" w:styleId="Broken">'
        "<w:name/><w:basedOn/></w:style></w:styles>",
    )
    broken_style_proc = _run(
        DOCX_SKILL / "scripts/word.py", broken_style_doc
    )
    assert broken_style_proc.returncode == 0, broken_style_proc.stderr
    assert "first ok" in broken_style_proc.stdout
    assert "second broken" in broken_style_proc.stdout
    assert "Traceback" not in broken_style_proc.stderr

    broken_default_doc = tmp_path / "broken-default.docx"
    document = Document()
    document.add_paragraph("content")
    document.save(broken_default_doc)
    _replace_zip_member(
        broken_default_doc,
        "word/styles.xml",
        '<w:styles xmlns:w="http://schemas.openxmlformats.org/'
        'wordprocessingml/2006/main">'
        '<w:style w:type="paragraph" w:styleId="Normal" w:default="1">'
        '<w:name w:val="Normal"/><w:basedOn/></w:style></w:styles>',
    )
    broken_default_proc = _run(
        DOCX_SKILL / "scripts/word.py", broken_default_doc
    )
    assert broken_default_proc.returncode == 0, broken_default_proc.stderr
    assert "content" in broken_default_proc.stdout
    assert "Traceback" not in broken_default_proc.stderr

    malformed_rels = tmp_path / "malformed-rels.docx"
    shutil.copy(base, malformed_rels)
    with zipfile.ZipFile(malformed_rels) as archive:
        rels = archive.read("_rels/.rels").decode("utf-8")
    broken_rels = rels.replace('Target="', 'TargetBroken="', 1)
    _replace_zip_member(malformed_rels, "_rels/.rels", broken_rels)
    rels_proc = _run(
        DOCX_SKILL / "scripts/word.py", malformed_rels
    )
    assert rels_proc.returncode != 0
    assert rels_proc.stdout == ""
    assert "无法读取 DOCX 文件" in rels_proc.stderr
    assert "Traceback" not in rels_proc.stderr


def test_docx_malformed_table_attributes_have_no_traceback(
    tmp_path: Path,
):
    from docx import Document

    table_doc = tmp_path / "malformed-table.docx"
    document = Document()
    document.add_paragraph("before")
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "A"
    table.cell(0, 1).text = "B"
    document.save(table_doc)
    with zipfile.ZipFile(table_doc) as archive:
        document_xml = archive.read("word/document.xml").decode("utf-8")
    assert "<w:tcPr>" in document_xml
    malformed_xml = document_xml.replace(
        "<w:tcPr>", "<w:tcPr><w:gridSpan/>", 1
    )
    _replace_zip_member(table_doc, "word/document.xml", malformed_xml)

    read_proc = _run(DOCX_SKILL / "scripts/word.py", table_doc)
    assert read_proc.returncode != 0
    assert read_proc.stdout == ""
    assert "文档结构无效" in read_proc.stderr
    assert "Traceback" not in read_proc.stderr

    fields = tmp_path / "fields.json"
    fields.write_text(json.dumps({"{{x}}": "y"}), encoding="utf-8")
    output = tmp_path / "output.docx"
    edit_proc = _run(
        DOCX_SKILL / "scripts/word.py",
        table_doc,
        "--fields",
        fields,
        "--out",
        output,
    )
    assert edit_proc.returncode != 0
    assert edit_proc.stdout == ""
    assert "文档结构无效" in edit_proc.stderr
    assert "Traceback" not in edit_proc.stderr
    assert not output.exists()

    bad_value_doc = tmp_path / "bad-gridspan-value.docx"
    document = Document()
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "A"
    document.save(bad_value_doc)
    with zipfile.ZipFile(bad_value_doc) as archive:
        xml = archive.read("word/document.xml").decode("utf-8")
    bad_value_xml = xml.replace(
        "<w:tcPr>", '<w:tcPr><w:gridSpan w:val="abc"/>', 1
    )
    _replace_zip_member(bad_value_doc, "word/document.xml", bad_value_xml)
    bad_value_proc = _run(DOCX_SKILL / "scripts/word.py", bad_value_doc)
    assert bad_value_proc.returncode != 0
    assert bad_value_proc.stdout == ""
    assert "表格结构无效" in bad_value_proc.stderr
    assert "Traceback" not in bad_value_proc.stderr


def test_xlsx_inspect_errors_emit_no_partial_stdout(tmp_path: Path):
    from openpyxl import Workbook

    path = tmp_path / "sample.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet["A1"] = "value"
    workbook.save(path)

    bad = _run(
        XLSX_SKILL / "scripts/sheet.py", path, "--area", "bad"
    )
    assert bad.returncode != 0
    assert bad.stdout == ""
    assert "无效区域" in bad.stderr

    ok = _run(
        XLSX_SKILL / "scripts/sheet.py", path, "--area", "A1:A1"
    )
    assert ok.returncode == 0, ok.stderr
    assert len(ok.stdout.strip().splitlines()) == 4


def test_xls_rejects_edits_limits_and_bad_inputs(tmp_path: Path):
    cells = tmp_path / "cells.json"
    cells.write_text("{}", encoding="utf-8")
    output = tmp_path / "out.xlsx"
    edit = _run(
        XLSX_SKILL / "scripts/sheet.py",
        XLS_FIXTURE,
        "--sheet",
        "明细",
        "--set",
        cells,
        "--out",
        output,
    )
    assert edit.returncode != 0
    assert "旧版 .xls 仅支持读取" in edit.stderr
    assert "Traceback" not in edit.stderr
    assert not output.exists()

    append = _run(
        XLSX_SKILL / "scripts/sheet.py",
        XLS_FIXTURE,
        "--sheet",
        "明细",
        "--append",
        cells,
        "--out",
        output,
    )
    assert append.returncode != 0
    assert "旧版 .xls 仅支持读取" in append.stderr
    assert not output.exists()

    missing = _run(
        XLSX_SKILL / "scripts/sheet.py",
        XLS_FIXTURE,
        "--sheet",
        "不存在",
    )
    assert missing.returncode != 0
    assert "工作表不存在" in missing.stderr

    too_large = _run(
        XLSX_SKILL / "scripts/sheet.py",
        XLS_FIXTURE,
        "--sheet",
        "明细",
        "--area",
        "A1:Z30",
    )
    assert too_large.returncode != 0
    assert "超过单次最多 500 格" in too_large.stderr

    bad_area = _run(
        XLSX_SKILL / "scripts/sheet.py",
        XLS_FIXTURE,
        "--area",
        "bad",
    )
    assert bad_area.returncode != 0
    assert "无效区域" in bad_area.stderr

    rtf = tmp_path / "fake.xls"
    rtf.write_text(r"{\rtf1\ansi hello}", encoding="utf-8")
    rtf_proc = _run(XLSX_SKILL / "scripts/sheet.py", rtf)
    assert rtf_proc.returncode != 0
    assert "RTF" in rtf_proc.stderr

    disguised_xlsx = tmp_path / "disguised.xls"
    with zipfile.ZipFile(disguised_xlsx, "w") as archive:
        archive.writestr("xl/workbook.xml", "<workbook/>")
    disguised_proc = _run(XLSX_SKILL / "scripts/sheet.py", disguised_xlsx)
    assert disguised_proc.returncode != 0
    assert "实际为 .xlsx" in disguised_proc.stderr

    disguised_edit = _run(
        XLSX_SKILL / "scripts/sheet.py",
        disguised_xlsx,
        "--set",
        cells,
        "--out",
        output,
    )
    assert disguised_edit.returncode != 0
    assert "实际为 .xlsx" in disguised_edit.stderr
    assert not output.exists()

    corrupt = tmp_path / "corrupt.xls"
    corrupt.write_bytes(OLE2_MAGIC + b"\0" * 100)
    corrupt_proc = _run(XLSX_SKILL / "scripts/sheet.py", corrupt)
    assert corrupt_proc.returncode != 0
    assert "Traceback" not in corrupt_proc.stderr

    corrupt_sheet = tmp_path / "corrupt-sheet.xls"
    raw = bytearray(XLS_FIXTURE.read_bytes())
    assert raw[2246:2248] == b"\x09\x08"
    raw[2246:2248] = b"\xff\xff"
    corrupt_sheet.write_bytes(raw)
    corrupt_sheet_proc = _run(
        XLSX_SKILL / "scripts/sheet.py", corrupt_sheet
    )
    assert corrupt_sheet_proc.returncode != 0
    assert corrupt_sheet_proc.stdout == ""
    assert "无法读取 XLS 文件" in corrupt_sheet_proc.stderr
    assert "Traceback" not in corrupt_sheet_proc.stderr

    oversized = tmp_path / "oversized.xls"
    with oversized.open("wb") as handle:
        handle.write(OLE2_MAGIC)
        handle.truncate(64 * 1024 * 1024 + 1)
    oversized_proc = _run(XLSX_SKILL / "scripts/sheet.py", oversized)
    assert oversized_proc.returncode != 0
    assert "文件大小超过上限" in oversized_proc.stderr
    assert "Traceback" not in oversized_proc.stderr

    xlsm = tmp_path / "macro.xlsm"
    xlsm.write_bytes(XLS_FIXTURE.read_bytes())
    xlsm_proc = _run(XLSX_SKILL / "scripts/sheet.py", xlsm)
    assert xlsm_proc.returncode != 0
    assert ".xlsm" in xlsm_proc.stderr

    from openpyxl import Workbook

    xlsx = tmp_path / "real.xlsx"
    Workbook().save(xlsx)
    link = tmp_path / "link.xls"
    link.symlink_to(xlsx)
    link_proc = _run(XLSX_SKILL / "scripts/sheet.py", link)
    assert link_proc.returncode != 0
    assert "后缀与实际目标不一致" in link_proc.stderr

    old_as_xlsx = tmp_path / "old.xlsx"
    old_as_xlsx.write_bytes(XLS_FIXTURE.read_bytes())
    old_as_xlsx_proc = _run(XLSX_SKILL / "scripts/sheet.py", old_as_xlsx)
    assert old_as_xlsx_proc.returncode != 0
    assert "OLE2" in old_as_xlsx_proc.stderr


def test_existing_examples_still_run(tmp_path: Path):
    docx_dir = tmp_path / "docx"
    xlsx_dir = tmp_path / "xlsx"
    docx_dir.mkdir()
    xlsx_dir.mkdir()
    docx_proc = _run(
        DOCX_SKILL / "scripts/examples.py", cwd=docx_dir
    )
    assert docx_proc.returncode == 0, docx_proc.stderr
    assert (docx_dir / "会议纪要示例.docx").exists()
    xlsx_proc = _run(
        XLSX_SKILL / "scripts/examples.py", cwd=xlsx_dir
    )
    assert xlsx_proc.returncode == 0, xlsx_proc.stderr
    assert (xlsx_dir / "台账与月报.xlsx").exists()
