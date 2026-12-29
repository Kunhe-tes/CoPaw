# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.worksheet.table import Table

ROOT = Path(__file__).resolve().parents[3]
XLSX_SKILL = ROOT / "skills" / "office" / "xlsx"
SHEET_SCRIPT = XLSX_SKILL / "scripts" / "sheet.py"
EXAMPLES_SCRIPT = XLSX_SKILL / "scripts" / "examples.py"
BUDGET_SCRIPT = XLSX_SKILL / "scripts" / "budget.py"


def _run(script: Path, *args, cwd: Path | None = None):
    return subprocess.run(
        [sys.executable, str(script), *map(str, args)],
        cwd=str(cwd or script.parent),
        capture_output=True,
        text=True,
        check=False,
    )


def _build_formula_template(path: Path) -> None:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "明细"
    sheet.append(["项目", "数量", "单价", "金额", "备注"])
    sheet.append(["甲", 2, 10, "=B2*C2", "首行"])
    sheet.append(["乙", 3, 20, "=B3*C3", "次行"])
    sheet.append(["合计", None, None, "=SUM(D2:D3)", None])
    workbook.save(path)


def test_append_null_and_short_row_inherit_formula_and_expand_total(
    tmp_path: Path,
):
    source = tmp_path / "模板.xlsx"
    _build_formula_template(source)
    rows = tmp_path / "rows.json"
    rows.write_text(
        json.dumps(
            [
                ["新增", 2, 50, None, "备注"],
                ["短行", 1, 20],
            ],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    output = tmp_path / "追加.xlsx"

    proc = _run(
        SHEET_SCRIPT,
        source,
        "--sheet",
        "明细",
        "--append",
        rows,
        "--out",
        output,
    )

    assert proc.returncode == 0, proc.stderr
    workbook = load_workbook(output)
    sheet = workbook["明细"]
    assert sheet["A4"].value == "新增"
    assert sheet["E4"].value == "备注"
    assert sheet["D4"].value == "=B4*C4"
    assert sheet["D4"].data_type == "f"
    assert sheet["A5"].value == "短行"
    assert sheet["D5"].value == "=B5*C5"
    assert sheet["D6"].value == "=SUM(D2:D5)"
    assert sheet["D5"].number_format == load_workbook(source)["明细"][
        "D3"
    ].number_format

    original = load_workbook(source)["明细"]
    assert original.max_row == 4
    assert original["D4"].value == "=SUM(D2:D3)"


def test_append_empty_string_clears_inherited_formula(tmp_path: Path):
    source = tmp_path / "模板.xlsx"
    _build_formula_template(source)
    rows = tmp_path / "rows.json"
    rows.write_text(
        json.dumps([["清空", 1, 10, "", "备注"]], ensure_ascii=False),
        encoding="utf-8",
    )
    output = tmp_path / "追加.xlsx"

    proc = _run(
        SHEET_SCRIPT,
        source,
        "--sheet",
        "明细",
        "--append",
        rows,
        "--out",
        output,
    )

    assert proc.returncode == 0, proc.stderr
    sheet = load_workbook(output)["明细"]
    assert sheet["D4"].value is None
    assert sheet["D5"].value == "=SUM(D2:D4)"


def test_examples_output_errors_and_out_dir(tmp_path: Path):
    first_dir = tmp_path / "first"
    first_dir.mkdir()
    first = _run(EXAMPLES_SCRIPT, cwd=first_dir)
    assert first.returncode == 0, first.stderr
    assert (first_dir / "台账与月报.xlsx").exists()

    rerun = _run(EXAMPLES_SCRIPT, cwd=first_dir)
    assert rerun.returncode != 0
    assert rerun.stdout == ""
    assert "Traceback" not in rerun.stderr
    assert "已存在" in rerun.stderr
    assert "生成示例失败" in rerun.stderr

    custom_dir = tmp_path / "custom"
    custom_dir.mkdir()
    custom = _run(EXAMPLES_SCRIPT, "--out-dir", custom_dir, cwd=tmp_path)
    assert custom.returncode == 0, custom.stderr
    assert (custom_dir / "台账与月报.xlsx").exists()

    if hasattr(os, "geteuid") and os.geteuid() != 0:
        readonly = tmp_path / "readonly"
        readonly.mkdir()
        readonly.chmod(0o500)
        try:
            denied = _run(
                EXAMPLES_SCRIPT,
                "--out-dir",
                readonly,
                cwd=tmp_path,
            )
        finally:
            readonly.chmod(0o700)
        assert denied.returncode != 0
        assert denied.stdout == ""
        assert "Traceback" not in denied.stderr
        assert "生成示例失败" in denied.stderr
        assert "无法写入输出文件" in denied.stderr
        assert "Permission denied" not in denied.stderr
        assert ".台账与月报.xlsx." not in denied.stderr


def test_budget_example_repeat_and_output_conflict_errors(tmp_path: Path):
    work = tmp_path / "budget"
    work.mkdir()
    first = _run(BUDGET_SCRIPT, cwd=work)
    assert first.returncode == 0, first.stderr
    output = work / "预算.xlsx"
    assert output.exists()
    original = output.read_bytes()

    second = _run(BUDGET_SCRIPT, cwd=work)
    assert second.returncode != 0
    assert second.stdout == ""
    assert "生成预算示例失败" in second.stderr
    assert "输出文件已存在" in second.stderr
    assert "Traceback" not in second.stderr
    assert output.read_bytes() == original

    custom_dir = tmp_path / "budget-out"
    custom_dir.mkdir()
    custom = _run(
        BUDGET_SCRIPT, "--out-dir", custom_dir, cwd=tmp_path
    )
    assert custom.returncode == 0, custom.stderr
    custom_output = custom_dir / "预算.xlsx"
    assert custom_output.exists()
    workbook = load_workbook(custom_output)
    budget_sheet = workbook["预算"]
    assert budget_sheet["B4"].value == 3
    assert budget_sheet["D6"].value == "=SUM(D4:D5)"
    custom_snapshot = custom_output.read_bytes()

    custom_again = _run(
        BUDGET_SCRIPT, "--out-dir", custom_dir, cwd=tmp_path
    )
    assert custom_again.returncode != 0
    assert custom_again.stdout == ""
    assert "输出文件已存在" in custom_again.stderr
    assert "Traceback" not in custom_again.stderr
    assert custom_output.read_bytes() == custom_snapshot

    if hasattr(os, "geteuid") and os.geteuid() != 0:
        readonly = tmp_path / "budget-readonly"
        readonly.mkdir()
        readonly.chmod(0o500)
        try:
            denied = _run(BUDGET_SCRIPT, cwd=readonly)
        finally:
            readonly.chmod(0o700)
        assert denied.returncode != 0
        assert denied.stdout == ""
        assert "生成预算示例失败" in denied.stderr
        assert "无法写入输出文件" in denied.stderr
        assert "Permission denied" not in denied.stderr
        assert "Traceback" not in denied.stderr


def test_set_output_conflicts_and_write_errors_are_clean(tmp_path: Path):
    source = tmp_path / "source.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None
    sheet.title = "明细"
    sheet["A1"] = "值"
    workbook.save(source)
    cells = tmp_path / "cells.json"
    cells.write_text(json.dumps({"A1": "新值"}), encoding="utf-8")

    existing = tmp_path / "existing.xlsx"
    existing.write_bytes(b"original")
    conflict = _run(
        SHEET_SCRIPT,
        source,
        "--sheet",
        "明细",
        "--set",
        cells,
        "--out",
        existing,
    )
    assert conflict.returncode != 0
    assert conflict.stdout == ""
    assert "输出文件已存在" in conflict.stderr
    assert "Traceback" not in conflict.stderr
    assert existing.read_bytes() == b"original"

    link = tmp_path / "dangling.xlsx"
    link.symlink_to(tmp_path / "missing.xlsx")
    dangling = _run(
        SHEET_SCRIPT,
        source,
        "--sheet",
        "明细",
        "--set",
        cells,
        "--out",
        link,
    )
    assert dangling.returncode != 0
    assert dangling.stdout == ""
    assert "输出文件已存在" in dangling.stderr
    assert "Traceback" not in dangling.stderr
    assert link.is_symlink()
    assert not (tmp_path / "missing.xlsx").exists()

    if hasattr(os, "geteuid") and os.geteuid() != 0:
        readonly = tmp_path / "readonly"
        readonly.mkdir()
        readonly.chmod(0o500)
        try:
            denied = _run(
                SHEET_SCRIPT,
                source,
                "--sheet",
                "明细",
                "--set",
                cells,
                "--out",
                readonly / "out.xlsx",
            )
        finally:
            readonly.chmod(0o700)
        assert denied.returncode != 0
        assert denied.stdout == ""
        assert "无法写入输出文件" in denied.stderr
        assert "Permission denied" not in denied.stderr
        assert ".out.xlsx." not in denied.stderr
        assert "Traceback" not in denied.stderr


def test_append_rejects_structured_tables_with_names_and_refs(
    tmp_path: Path,
):
    source = tmp_path / "表格.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "明细"
    sheet.append(["项目", "数量", "单价", "金额", "备注"])
    sheet.append(["甲", 2, 10, "=B2*C2", "首行"])
    sheet.append(["乙", 3, 20, "=B3*C3", "次行"])
    sheet.append(["合计", None, None, "=SUM(D2:D3)", None])
    sheet["G1"] = "附加"
    sheet["G2"] = 1
    sheet.add_table(Table(displayName="DetailTable", ref="A1:E4"))
    sheet.add_table(Table(displayName="OtherTable", ref="G1:G2"))
    workbook.save(source)
    rows = tmp_path / "rows.json"
    rows.write_text(
        json.dumps([["新增", 2, 50, None, "备注"]], ensure_ascii=False),
        encoding="utf-8",
    )
    output = tmp_path / "追加.xlsx"

    blocked = _run(
        SHEET_SCRIPT,
        source,
        "--sheet",
        "明细",
        "--append",
        rows,
        "--out",
        output,
    )

    assert blocked.returncode != 0
    assert blocked.stdout == ""
    assert "Traceback" not in blocked.stderr
    assert "结构化表格" in blocked.stderr
    assert "DetailTable (A1:E4)" in blocked.stderr
    assert "OtherTable (G1:G2)" in blocked.stderr
    assert not output.exists()

    cells = tmp_path / "cells.json"
    cells.write_text(json.dumps({"B2": 5}), encoding="utf-8")
    set_output = tmp_path / "修改.xlsx"
    changed = _run(
        SHEET_SCRIPT,
        source,
        "--sheet",
        "明细",
        "--set",
        cells,
        "--out",
        set_output,
    )
    assert changed.returncode == 0, changed.stderr
    assert load_workbook(set_output)["明细"]["B2"].value == 5


def test_set_and_append_json_file_errors_and_bom(tmp_path: Path):
    source = tmp_path / "简单.xlsx"
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "数据"
    sheet.append(["名称", "数值"])
    sheet.append(["甲", 1])
    workbook.save(source)
    output = tmp_path / "输出.xlsx"
    missing = tmp_path / "missing.json"
    malformed = tmp_path / "malformed.json"
    malformed.write_text('{"A1":', encoding="utf-8")

    for option in ("--set", "--append"):
        missing_proc = _run(
            SHEET_SCRIPT,
            source,
            "--sheet",
            "数据",
            option,
            missing,
            "--out",
            output,
        )
        assert missing_proc.returncode != 0
        assert missing_proc.stdout == ""
        assert "Traceback" not in missing_proc.stderr
        assert f"{option} 文件不存在" in missing_proc.stderr
        assert str(missing) in missing_proc.stderr

        malformed_proc = _run(
            SHEET_SCRIPT,
            source,
            "--sheet",
            "数据",
            option,
            malformed,
            "--out",
            output,
        )
        assert malformed_proc.returncode != 0
        assert malformed_proc.stdout == ""
        assert "Traceback" not in malformed_proc.stderr
        assert f"{option} JSON 无效" in malformed_proc.stderr
        assert str(malformed) in malformed_proc.stderr
        assert not output.exists()

    set_cells = tmp_path / "set_bom.json"
    set_cells.write_text(
        json.dumps({"B2": 7}),
        encoding="utf-8-sig",
    )
    set_output = tmp_path / "set_out.xlsx"
    set_proc = _run(
        SHEET_SCRIPT,
        source,
        "--sheet",
        "数据",
        "--set",
        set_cells,
        "--out",
        set_output,
    )
    assert set_proc.returncode == 0, set_proc.stderr
    assert load_workbook(set_output)["数据"]["B2"].value == 7

    append_rows = tmp_path / "append_bom.json"
    append_rows.write_text(
        json.dumps([["乙", 2]], ensure_ascii=False),
        encoding="utf-8-sig",
    )
    append_output = tmp_path / "append_out.xlsx"
    append_proc = _run(
        SHEET_SCRIPT,
        source,
        "--sheet",
        "数据",
        "--append",
        append_rows,
        "--out",
        append_output,
    )
    assert append_proc.returncode == 0, append_proc.stderr
    appended = load_workbook(append_output)["数据"]
    assert appended["A3"].value == "乙"
    assert appended["B3"].value == 2
