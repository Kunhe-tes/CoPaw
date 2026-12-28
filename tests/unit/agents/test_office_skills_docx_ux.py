# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from docx import Document

ROOT = Path(__file__).resolve().parents[3]
DOCX_SKILL = ROOT / "skills" / "office" / "docx"
WORD = DOCX_SKILL / "scripts" / "word.py"
EXAMPLES = DOCX_SKILL / "scripts" / "examples.py"
REPORT = DOCX_SKILL / "scripts" / "report.py"

EXAMPLE_NAMES = (
    "简报示例.docx",
    "会议纪要示例.docx",
    "通知示例.docx",
    "长表分页检查.docx",
)


def _run(script: Path, *args, cwd: Path | None = None):
    return subprocess.run(
        [sys.executable, str(script), *map(str, args)],
        cwd=str(cwd or script.parent),
        capture_output=True,
        text=True,
        check=False,
    )


def _write_doc(path: Path, body: str = "", table_rows=None):
    document = Document()
    if body:
        document.add_paragraph(body)
    if table_rows is not None:
        table = document.add_table(
            rows=len(table_rows), cols=len(table_rows[0])
        )
        for row_index, row in enumerate(table_rows):
            for column_index, text in enumerate(row):
                table.cell(row_index, column_index).text = text
    document.save(path)


def _fill(tmp_path: Path, source: Path, values: dict, *args):
    fields = tmp_path / "fields.json"
    fields.write_text(json.dumps(values), encoding="utf-8")
    output = tmp_path / "output.docx"
    return output, _run(
        WORD,
        source,
        "--fields",
        fields,
        "--out",
        output,
        *args,
    )


def test_scoped_missing_field_reports_range_instead_of_expected_count(
    tmp_path: Path,
):
    source = tmp_path / "scoped.docx"
    _write_doc(
        source,
        table_rows=[
            ["{{A}}", "空"],
            ["空", "{{B}}"],
        ],
    )
    output, proc = _fill(
        tmp_path,
        source,
        {"{{A}}": "甲", "{{B}}": "乙"},
        "--table",
        "1",
        "--row",
        "1",
        "--column",
        "1",
    )
    assert proc.returncode != 0
    assert proc.stdout == ""
    assert "未找到占位符" in proc.stderr
    assert "{{B}}" in proc.stderr
    assert "表1" in proc.stderr
    assert "第1行" in proc.stderr
    assert "第1列" in proc.stderr
    assert "命中次数不符合要求" not in proc.stderr
    assert "可用 --expected-count 调整" not in proc.stderr
    assert "Traceback" not in proc.stderr
    assert not output.exists()


def test_unscoped_missing_field_has_no_expected_count_hint(tmp_path: Path):
    source = tmp_path / "plain.docx"
    _write_doc(source, "正文")
    output, proc = _fill(tmp_path, source, {"{{缺失}}": "值"})
    assert proc.returncode != 0
    assert proc.stdout == ""
    assert "未找到占位符" in proc.stderr
    assert "{{缺失}}" in proc.stderr
    assert "可用 --expected-count 调整" not in proc.stderr
    assert "命中次数不符合要求" not in proc.stderr
    assert "Traceback" not in proc.stderr
    assert not output.exists()


def test_scoped_nonzero_mismatch_keeps_expected_count_hint(tmp_path: Path):
    source = tmp_path / "duplicate.docx"
    _write_doc(source, table_rows=[["{{A}} {{A}}"]])
    output, proc = _fill(
        tmp_path,
        source,
        {"{{A}}": "甲"},
        "--table",
        "1",
        "--row",
        "1",
        "--column",
        "1",
    )
    assert proc.returncode != 0
    assert proc.stdout == ""
    assert "命中次数不符合要求" in proc.stderr
    assert "期望 1" in proc.stderr
    assert "可用 --expected-count 调整" in proc.stderr
    assert "未找到占位符" not in proc.stderr
    assert "Traceback" not in proc.stderr
    assert not output.exists()

    ok_output = tmp_path / "ok.docx"
    fields = tmp_path / "fields.json"
    ok = _run(
        WORD,
        source,
        "--fields",
        fields,
        "--table",
        "1",
        "--row",
        "1",
        "--column",
        "1",
        "--expected-count",
        "2",
        "--out",
        ok_output,
    )
    assert ok.returncode == 0, ok.stderr
    assert ok_output.exists()


def test_fields_json_accepts_utf8_bom_and_keeps_chinese_errors(
    tmp_path: Path,
):
    source = tmp_path / "template.docx"
    _write_doc(source, "负责人：{{负责人}}")
    fields = tmp_path / "fields-bom.json"
    fields.write_text(
        json.dumps({"{{负责人}}": "王明"}, ensure_ascii=False),
        encoding="utf-8-sig",
    )
    output = tmp_path / "filled.docx"
    ok = _run(
        WORD,
        source,
        "--fields",
        fields,
        "--out",
        output,
    )
    assert ok.returncode == 0, ok.stderr
    assert "王明" in "\n".join(
        paragraph.text for paragraph in Document(output).paragraphs
    )

    malformed = tmp_path / "malformed.json"
    malformed.write_text("{bad", encoding="utf-8-sig")
    bad_output = tmp_path / "bad-malformed.docx"
    malformed_proc = _run(
        WORD,
        source,
        "--fields",
        malformed,
        "--out",
        bad_output,
    )
    assert malformed_proc.returncode != 0
    assert "不是有效的 JSON" in malformed_proc.stderr
    assert "Traceback" not in malformed_proc.stderr
    assert not bad_output.exists()

    non_utf8 = tmp_path / "gbk.json"
    non_utf8.write_bytes('{"{{负责人}}":"王明"}'.encode("gbk"))
    bad_encoding_output = tmp_path / "bad-encoding.docx"
    encoding_proc = _run(
        WORD,
        source,
        "--fields",
        non_utf8,
        "--out",
        bad_encoding_output,
    )
    assert encoding_proc.returncode != 0
    assert "不是 UTF-8 编码" in encoding_proc.stderr
    assert "Traceback" not in encoding_proc.stderr
    assert not bad_encoding_output.exists()


def test_examples_are_repeatable_with_clean_errors(tmp_path: Path):
    default_dir = tmp_path / "default"
    default_dir.mkdir()
    first = _run(EXAMPLES, cwd=default_dir)
    assert first.returncode == 0, first.stderr
    for name in EXAMPLE_NAMES:
        assert (default_dir / name).exists()
    snapshots = {
        name: (default_dir / name).read_bytes() for name in EXAMPLE_NAMES
    }

    second = _run(EXAMPLES, cwd=default_dir)
    assert second.returncode != 0
    assert second.stdout == ""
    assert "输出文件已存在" in second.stderr
    assert "Traceback" not in second.stderr
    for name in EXAMPLE_NAMES:
        assert (default_dir / name).read_bytes() == snapshots[name]

    other_dir = tmp_path / "out"
    other_dir.mkdir()
    third = _run(EXAMPLES, other_dir, cwd=tmp_path)
    assert third.returncode == 0, third.stderr
    for name in EXAMPLE_NAMES:
        assert (other_dir / name).exists()

    missing = _run(EXAMPLES, tmp_path / "missing", cwd=tmp_path)
    assert missing.returncode != 0
    assert "输出目录不存在" in missing.stderr
    assert "Traceback" not in missing.stderr

    dangling_dir = tmp_path / "dangling"
    dangling_dir.mkdir()
    (dangling_dir / "通知示例.docx").symlink_to(tmp_path / "missing.docx")
    dangling = _run(EXAMPLES, dangling_dir, cwd=tmp_path)
    assert dangling.returncode != 0
    assert "输出文件已存在" in dangling.stderr
    assert "Traceback" not in dangling.stderr
    for name in EXAMPLE_NAMES:
        if name != "通知示例.docx":
            assert not (dangling_dir / name).exists()

    if hasattr(os, "geteuid") and os.geteuid() != 0:
        readonly = tmp_path / "readonly"
        readonly.mkdir()
        readonly.chmod(0o500)
        try:
            denied = _run(EXAMPLES, readonly, cwd=tmp_path)
            source = tmp_path / "source.docx"
            _write_doc(source, body="{{字段}}")
            fields = tmp_path / "fields.json"
            fields.write_text(
                json.dumps({"{{字段}}": "值"}), encoding="utf-8"
            )
            denied_write = _run(
                WORD,
                source,
                "--fields",
                fields,
                "--out",
                readonly / "输出.docx",
                cwd=tmp_path,
            )
        finally:
            readonly.chmod(0o700)
        for proc in (denied, denied_write):
            assert proc.returncode != 0
            assert proc.stdout == ""
            assert "无法写入输出文件" in proc.stderr
            assert "Permission denied" not in proc.stderr
            assert ".docx." not in proc.stderr
            assert "Traceback" not in proc.stderr


def test_report_main_refuses_overwrite_without_traceback(tmp_path: Path):
    work = tmp_path / "report"
    work.mkdir()
    first = _run(REPORT, cwd=work)
    assert first.returncode == 0, first.stderr
    target = work / "会议纪要.docx"
    assert target.exists()
    original = target.read_bytes()

    second = _run(REPORT, cwd=work)
    assert second.returncode != 0
    assert second.stdout == ""
    assert "输出文件已存在" in second.stderr
    assert "Traceback" not in second.stderr
    assert target.read_bytes() == original

    other = _run(REPORT, "新纪要.docx", cwd=work)
    assert other.returncode == 0, other.stderr
    assert (work / "新纪要.docx").exists()


def test_range_errors_include_actual_counts(tmp_path: Path):
    source = tmp_path / "table.docx"
    _write_doc(source, table_rows=[["A", "B"], ["C", "D"]])

    table_proc = _run(WORD, source, "--table", "2")
    assert table_proc.returncode != 0
    assert table_proc.stdout == ""
    assert "表格编号越界" in table_proc.stderr
    assert "共 1 个顶层表格" in table_proc.stderr
    assert "Traceback" not in table_proc.stderr

    row_proc = _run(WORD, source, "--table", "1", "--row", "3")
    assert row_proc.returncode != 0
    assert "行号越界" in row_proc.stderr
    assert "共 2 行" in row_proc.stderr
    assert "Traceback" not in row_proc.stderr

    column_proc = _run(
        WORD, source, "--table", "1", "--row", "1", "--column", "3"
    )
    assert column_proc.returncode != 0
    assert "列号越界" in column_proc.stderr
    assert "共 2 列" in column_proc.stderr
    assert "Traceback" not in column_proc.stderr


def test_skill_documents_user_boundaries():
    text = (DOCX_SKILL / "SKILL.md").read_text(encoding="utf-8")
    for phrase in (
        "pip install python-docx olefile",
        "read_file` 是宿主提供的工具",
        "默认 `--limit 80`",
        "下一段 N",
        "从 1 重新编号",
        "UTF-8 BOM",
        "只能定位顶层表格",
        "`save()` 拒绝覆盖已有文件",
        "页眉",
        "section.header.paragraphs",
    ):
        assert phrase in text
