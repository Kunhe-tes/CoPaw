# -*- coding: utf-8 -*-
from __future__ import annotations

import json
import os
import re
import stat
import struct
import subprocess
import sys
import zipfile
import zlib
from pathlib import Path

import pytest
from pptx import Presentation
from pptx.util import Inches

ROOT = Path(__file__).resolve().parents[3]
PPTX_SKILL = ROOT / "skills" / "office" / "pptx"
SLIDES_SCRIPT = PPTX_SKILL / "scripts" / "slides.py"
BRIEFING_SCRIPT = PPTX_SKILL / "scripts" / "briefing.py"
OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def _run(script: Path, *args, cwd: Path | None = None, umask=None):
    preexec = None
    if umask is not None:
        preexec = lambda: os.umask(umask)  # noqa: E731
    env = os.environ.copy()
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return subprocess.run(
        [sys.executable, str(script), *map(str, args)],
        cwd=str(cwd or ROOT),
        capture_output=True,
        text=True,
        env=env,
        check=False,
        preexec_fn=preexec,
    )


def _png(width: int, height: int, rgb=(220, 40, 40)) -> bytes:
    def chunk(name: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + name
            + data
            + struct.pack(">I", zlib.crc32(name + data) & 0xFFFFFFFF)
        )

    row = b"\x00" + bytes(rgb) * width
    raw = row * height
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def _json_lines(stdout: str):
    lines = stdout.splitlines()
    entries = []
    for line in lines[1:]:
        assert line.startswith("{"), line
        entries.append(json.loads(line))
    return lines[0], entries


def test_embedded_media_is_reported_as_shape_not_picture(tmp_path: Path):
    media_path = tmp_path / "clip.mp4"
    media_path.write_bytes(b"\x00\x00\x00\x18ftypisom" + b"\x00" * 32)
    deck_path = tmp_path / "media.pptx"
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    movie = slide.shapes.add_movie(
        str(media_path),
        Inches(1),
        Inches(1),
        Inches(2),
        Inches(1.5),
    )
    movie.name = "嵌入视频"
    deck.save(deck_path)

    proc = _run(SLIDES_SCRIPT, deck_path)
    assert proc.returncode == 0, proc.stderr
    _, entries = _json_lines(proc.stdout)
    media = [entry for entry in entries if entry["name"] == "嵌入视频"]
    assert len(media) == 1
    assert media[0]["type"] == "shape"
    assert media[0]["shape_type"] == "MEDIA"

    audio_path = tmp_path / "audio.pptx"
    with zipfile.ZipFile(deck_path) as source, zipfile.ZipFile(
        audio_path, "w", compression=zipfile.ZIP_DEFLATED
    ) as target:
        for info in source.infolist():
            data = source.read(info.filename)
            if info.filename == "ppt/slides/slide1.xml":
                xml = data.decode("utf-8")
                assert "videoFile" in xml
                xml = re.sub(
                    r"<p:extLst>.*?</p:extLst>",
                    "",
                    xml,
                    flags=re.DOTALL,
                )
                assert "p14:media" not in xml
                data = xml.replace("videoFile", "audioFile").encode("utf-8")
            target.writestr(info, data)
    audio_proc = _run(SLIDES_SCRIPT, audio_path)
    assert audio_proc.returncode == 0, audio_proc.stderr
    _, audio_entries = _json_lines(audio_proc.stdout)
    audio = [
        entry for entry in audio_entries if entry["name"] == "嵌入视频"
    ]
    assert len(audio) == 1
    assert audio[0]["type"] == "shape"
    assert audio[0]["shape_type"] == "MEDIA"


def _make_text_deck(path: Path):
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    first = slide.shapes.add_textbox(
        Inches(1), Inches(1), Inches(3), Inches(1)
    )
    first.name = "文本框A"
    first.text_frame.text = "旧值"
    second = slide.shapes.add_textbox(
        Inches(1), Inches(3), Inches(3), Inches(1)
    )
    second.name = "文本框B"
    second.text_frame.text = "第二处"
    deck.save(path)
    return first.shape_id, second.shape_id


def _write_picture_deck(path: Path, image_path: Path):
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    picture = slide.shapes.add_picture(
        str(image_path), Inches(1), Inches(1), width=Inches(2)
    )
    picture.name = "竖版图片"
    deck.save(path)
    return picture.shape_id


@pytest.fixture
def pptx_modules():
    scripts_dir = str(PPTX_SKILL / "scripts")
    sys.path.insert(0, scripts_dir)
    try:
        import briefing as briefing_module
        import slides as slides_module

        yield briefing_module, slides_module
    finally:
        sys.path.remove(scripts_dir)
        sys.modules.pop("briefing", None)
        sys.modules.pop("slides", None)


def test_overlap_warning_does_not_crash_and_stdout_stays_parseable(tmp_path):
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    first = slide.shapes.add_textbox(
        Inches(1), Inches(1), Inches(3), Inches(1.5)
    )
    first.text_frame.text = "重叠一"
    second = slide.shapes.add_textbox(
        Inches(2), Inches(1.5), Inches(3), Inches(1.5)
    )
    second.text_frame.text = "重叠二"
    source = tmp_path / "overlap.pptx"
    deck.save(source)

    proc = _run(SLIDES_SCRIPT, source)
    assert proc.returncode == 0, proc.stderr
    assert proc.stderr == ""
    header, entries = _json_lines(proc.stdout)
    assert "页，" in header
    warnings = [item for item in entries if "warning" in item]
    texts = [item for item in entries if item.get("type") == "text"]
    assert len(texts) == 2
    overlap = [
        item for item in warnings if item["warning"] == "文本对象几何重叠，请检查是否有意叠放"
    ]
    assert len(overlap) == 1
    assert set(overlap[0]["objects"]) == {first.shape_id, second.shape_id}
    assert overlap[0]["page"] == 1


def test_read_output_includes_picture_and_geometry(tmp_path):
    image_path = tmp_path / "portrait.png"
    image_path.write_bytes(_png(10, 40))
    source = tmp_path / "picture.pptx"
    picture_id = _write_picture_deck(source, image_path)

    proc = _run(SLIDES_SCRIPT, source)
    assert proc.returncode == 0, proc.stderr
    header, entries = _json_lines(proc.stdout)
    assert "画布" in header and "EMU" in header
    pictures = [item for item in entries if item.get("type") == "picture"]
    assert len(pictures) == 1
    picture = pictures[0]
    assert picture["id"] == picture_id
    assert picture["name"] == "竖版图片"
    assert picture["shape_type"] == "PICTURE"
    assert picture["page"] == 1
    for key in ("left", "top", "width", "height"):
        assert isinstance(picture[key], int)
    assert picture["height"] > picture["width"]
    overflow = [
        item
        for item in entries
        if item.get("warning") == "对象超出幻灯片画布"
        and item.get("object") == picture_id
    ]
    assert len(overflow) == 1


def test_image_evidence_portrait_fits_content_area(tmp_path, pptx_modules):
    briefing, _slides = pptx_modules
    image_path = tmp_path / "portrait.png"
    image_path.write_bytes(_png(30, 90))
    deck = briefing.presentation()
    briefing.image_evidence(
        deck,
        "竖版证据",
        str(image_path),
        "观察要点",
        "测试来源",
    )
    output = tmp_path / "evidence.pptx"
    briefing.save(deck, output)

    saved = Presentation(output)
    slide = saved.slides[0]
    pictures = [shape for shape in slide.shapes if shape.name == "证据图片"]
    assert len(pictures) == 1
    picture = pictures[0]
    assert picture.left >= Inches(0.8)
    assert picture.left + picture.width <= Inches(7.9)
    assert picture.top >= Inches(1.65)
    assert picture.top + picture.height <= Inches(6.35)
    assert picture.left + picture.width <= saved.slide_width
    assert picture.top + picture.height <= saved.slide_height
    assert abs(picture.width / picture.height - 30 / 90) < 0.01

    proc = _run(SLIDES_SCRIPT, output)
    assert proc.returncode == 0, proc.stderr
    _header, entries = _json_lines(proc.stdout)
    assert any(
        item.get("type") == "picture" and item.get("id") == picture.shape_id
        for item in entries
    )
    assert not any(
        item.get("warning") == "对象超出幻灯片画布"
        and item.get("object") == picture.shape_id
        for item in entries
    )
    assert not any(
        "几何重叠" in item.get("warning", "")
        and picture.shape_id in item.get("objects", [])
        for item in entries
    )


@pytest.mark.parametrize("page", [0, 99])
def test_page_out_of_range_exits_nonzero_with_total(tmp_path, page):
    source = tmp_path / "deck.pptx"
    _make_text_deck(source)

    proc = _run(SLIDES_SCRIPT, source, "--page", page)
    assert proc.returncode != 0
    assert proc.stdout == ""
    assert "Traceback" not in proc.stderr
    assert "页码越界" in proc.stderr
    assert str(page) in proc.stderr
    assert "共 1 页" in proc.stderr

    valid = _run(SLIDES_SCRIPT, source, "--page", 1)
    assert valid.returncode == 0
    assert "1 页" in valid.stdout


def test_missing_legacy_and_corrupt_files_have_clean_chinese_errors(tmp_path):
    missing = _run(SLIDES_SCRIPT, tmp_path / "nope.pptx")
    assert missing.returncode != 0
    assert missing.stdout == ""
    assert "Traceback" not in missing.stderr
    assert "无法读取演示文稿" in missing.stderr
    assert "文件不存在" in missing.stderr

    legacy = tmp_path / "legacy.ppt"
    legacy.write_bytes(OLE2_MAGIC + b"\x00" * 32)
    legacy_proc = _run(SLIDES_SCRIPT, legacy)
    assert legacy_proc.returncode != 0
    assert legacy_proc.stdout == ""
    assert "Traceback" not in legacy_proc.stderr
    assert ".ppt" in legacy_proc.stderr
    assert "另存为 .pptx" in legacy_proc.stderr

    renamed = tmp_path / "renamed.pptx"
    renamed.write_bytes(OLE2_MAGIC + b"\x00" * 32)
    renamed_proc = _run(SLIDES_SCRIPT, renamed)
    assert renamed_proc.returncode != 0
    assert renamed_proc.stdout == ""
    assert "Traceback" not in renamed_proc.stderr
    assert "无法读取演示文稿" in renamed_proc.stderr
    assert ".pptx" in renamed_proc.stderr

    broken = tmp_path / "broken.pptx"
    broken.write_bytes(b"not a zip package")
    broken_proc = _run(SLIDES_SCRIPT, broken)
    assert broken_proc.returncode != 0
    assert broken_proc.stdout == ""
    assert "Traceback" not in broken_proc.stderr
    assert "无法读取演示文稿" in broken_proc.stderr

    directory = tmp_path / "folder"
    directory.mkdir()
    directory_proc = _run(SLIDES_SCRIPT, directory)
    assert directory_proc.returncode != 0
    assert directory_proc.stdout == ""
    assert "Traceback" not in directory_proc.stderr
    assert "不是文件" in directory_proc.stderr


def test_save_existing_output_is_clean_and_keeps_original(tmp_path):
    source = tmp_path / "deck.pptx"
    first_id, _second_id = _make_text_deck(source)
    original_input = source.read_bytes()
    edits_path = tmp_path / "edits.json"
    edits_path.write_text(
        json.dumps(
            [{"page": 1, "id": first_id, "before": "旧值", "after": "新值"}],
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    output = tmp_path / "out.pptx"
    output.write_bytes(b"keep me")

    proc = _run(
        SLIDES_SCRIPT,
        source,
        "--edits",
        edits_path,
        "--out",
        output,
    )
    assert proc.returncode != 0
    assert proc.stdout == ""
    assert "Traceback" not in proc.stderr
    assert f"输出文件已存在: {output}" in proc.stderr
    assert ".tmp" not in proc.stderr
    assert not any(
        part.startswith(f".{output.name}.") for part in proc.stderr.split()
    )
    assert output.read_bytes() == b"keep me"
    assert source.read_bytes() == original_input
    assert sorted(path.name for path in tmp_path.iterdir()) == [
        "deck.pptx",
        "edits.json",
        "out.pptx",
    ]

    wrong_suffix = _run(
        SLIDES_SCRIPT,
        source,
        "--edits",
        edits_path,
        "--out",
        tmp_path / "out.txt",
    )
    assert wrong_suffix.returncode != 0
    assert "Traceback" not in wrong_suffix.stderr
    assert ".pptx" in wrong_suffix.stderr
    assert not (tmp_path / "out.txt").exists()


def test_slides_save_permissions_follow_umask(tmp_path, pptx_modules):
    _briefing, slides = pptx_modules
    deck = Presentation()
    deck.slides.add_slide(deck.slide_layouts[6])
    for mask, expected in ((0o022, 0o644), (0o077, 0o600)):
        output = tmp_path / f"mode-{mask:o}.pptx"
        previous = os.umask(mask)
        try:
            slides.save(deck, output)
        finally:
            os.umask(previous)
        assert stat.S_IMODE(output.stat().st_mode) == expected


def test_briefing_rerun_and_out_dir_are_clean(tmp_path):
    workdir = tmp_path / "work"
    workdir.mkdir()
    first = _run(BRIEFING_SCRIPT, cwd=workdir, umask=0o022)
    assert first.returncode == 0, first.stderr
    assert first.stdout == ""
    assert first.stderr == ""
    expected_names = {"汇报.pptx", "数据分析示例.pptx"}
    first_files = {path.name for path in workdir.iterdir()}
    assert first_files == expected_names
    for name in first_files:
        path = workdir / name
        assert stat.S_IMODE(path.stat().st_mode) == 0o644
    contents_before = {
        name: (workdir / name).read_bytes() for name in first_files
    }

    second = _run(BRIEFING_SCRIPT, cwd=workdir)
    assert second.returncode != 0
    assert second.stdout == ""
    assert "Traceback" not in second.stderr
    assert "生成示例失败" in second.stderr
    assert "输出文件已存在: 汇报.pptx" in second.stderr
    assert ".stage" not in second.stderr
    assert ".tmp" not in second.stderr
    assert {path.name for path in workdir.iterdir()} == expected_names
    for name, data in contents_before.items():
        assert (workdir / name).read_bytes() == data

    outdir = workdir / "out"
    outdir.mkdir()
    explicit = _run(BRIEFING_SCRIPT, "--out-dir", outdir, cwd=workdir)
    assert explicit.returncode == 0, explicit.stderr
    assert {path.name for path in outdir.iterdir()} == expected_names
    assert {path.name for path in workdir.iterdir()} == expected_names | {"out"}

    missing_dir = workdir / "missing"
    missing = _run(
        BRIEFING_SCRIPT, "--out-dir", missing_dir, cwd=workdir
    )
    assert missing.returncode != 0
    assert missing.stdout == ""
    assert "Traceback" not in missing.stderr
    assert "输出目录不存在" in missing.stderr
    assert not missing_dir.exists()

    demo = Presentation(workdir / "汇报.pptx")
    texts = [
        shape.text
        for slide in demo.slides
        for shape in slide.shapes
        if getattr(shape, "has_text_frame", False)
    ]
    assert not any("三个阶段" in text for text in texts)
    assert any("两个方案" in text for text in texts)


def test_key_metrics_empty_unit_has_no_trailing_space(tmp_path, pptx_modules):
    briefing, slides = pptx_modules
    deck = briefing.presentation()
    briefing.key_metrics(
        deck,
        "关键指标",
        [
            ("96%", "按期办结率", ""),
            ("8", "平均时长", "分钟"),
            ("5", "数量", None),
            ("7", "其他", "   "),
        ],
        "示例数据",
    )
    output = tmp_path / "metrics.pptx"
    briefing.save(deck, output)

    rows = list(slides.contents(Presentation(output)))
    texts = {
        row["name"]: row["text"]
        for row in rows
        if row.get("type") == "text"
    }
    assert texts["指标数值1"] == "96%"
    assert texts["指标数值2"] == "8 分钟"
    assert texts["指标数值3"] == "5"
    assert texts["指标数值4"] == "7"


def _run_edit(tmp_path: Path, source: Path, edits, name="out.pptx"):
    edits_path = tmp_path / "edits.json"
    if isinstance(edits, str):
        edits_path.write_text(edits, encoding="utf-8")
    else:
        edits_path.write_text(
            json.dumps(edits, ensure_ascii=False),
            encoding="utf-8",
        )
    output = tmp_path / name
    proc = _run(
        SLIDES_SCRIPT,
        source,
        "--edits",
        edits_path,
        "--out",
        output,
    )
    return proc, output


def test_edits_validation_errors_are_specific_and_no_partial_output(
    tmp_path,
):
    source = tmp_path / "deck.pptx"
    first_id, second_id = _make_text_deck(source)
    image_path = tmp_path / "picture.png"
    image_path.write_bytes(_png(10, 10))
    deck = Presentation(source)
    slide = deck.slides[0]
    picture = slide.shapes.add_picture(
        str(image_path), Inches(5), Inches(1), width=Inches(1)
    )
    picture.name = "图片对象"
    picture_id = picture.shape_id
    deck.save(source)
    original_input = source.read_bytes()

    def assert_clean_failure(proc, output, *message_parts):
        assert proc.returncode != 0
        assert proc.stdout == ""
        assert "Traceback" not in proc.stderr
        for part in message_parts:
            assert part in proc.stderr
        assert not output.exists()
        assert source.read_bytes() == original_input

    proc, output = _run_edit(
        tmp_path,
        source,
        [{"page": 1, "id": first_id, "before": "旧值"}],
        "missing.pptx",
    )
    assert_clean_failure(proc, output, "第 1 项修改缺少字段", "after")

    proc, output = _run_edit(
        tmp_path,
        source,
        [{"page": 1, "id": first_id, "before": "旧值", "after": "新值", "extra": 1}],
        "unknown.pptx",
    )
    assert_clean_failure(proc, output, "第 1 项修改包含未知字段", "extra")

    proc, output = _run_edit(
        tmp_path,
        source,
        [{"page": "1", "id": first_id, "before": "旧值", "after": "新值"}],
        "bad-page-type.pptx",
    )
    assert_clean_failure(proc, output, "第 1 项修改", "page 必须是整数")

    proc, output = _run_edit(
        tmp_path,
        source,
        [{"page": 1, "id": True, "before": "旧值", "after": "新值"}],
        "bad-id-type.pptx",
    )
    assert_clean_failure(proc, output, "第 1 项修改", "id 必须是整数")

    proc, output = _run_edit(
        tmp_path,
        source,
        [{"page": 1, "id": first_id, "before": 1, "after": "新值"}],
        "bad-before-type.pptx",
    )
    assert_clean_failure(proc, output, "第 1 项修改", "before 必须是字符串")

    proc, output = _run_edit(
        tmp_path,
        source,
        [{"page": 1, "id": first_id, "before": "旧值", "after": None}],
        "bad-after-type.pptx",
    )
    assert_clean_failure(proc, output, "第 1 项修改", "after 必须是字符串")

    proc, output = _run_edit(
        tmp_path,
        source,
        [{"page": 9, "id": first_id, "before": "旧值", "after": "新值"}],
        "page-range.pptx",
    )
    assert_clean_failure(
        proc,
        output,
        "第 1 项修改",
        "页码越界",
        "9",
        "共 1 页",
    )

    proc, output = _run_edit(
        tmp_path,
        source,
        [
            {"page": 1, "id": first_id, "before": "旧值", "after": "新值"},
            {"page": 1, "id": first_id, "before": "旧值", "after": "再改"},
        ],
        "duplicate.pptx",
    )
    assert_clean_failure(
        proc,
        output,
        "第 2 项修改",
        "重复指定目标",
        f"第 1 页对象 {first_id}",
        "第 1 项修改",
    )

    proc, output = _run_edit(
        tmp_path,
        source,
        [{"page": 1, "id": 9999, "before": "旧值", "after": "新值"}],
        "not-found.pptx",
    )
    assert_clean_failure(
        proc,
        output,
        "第 1 项修改",
        "未找到对象 9999",
    )

    proc, output = _run_edit(
        tmp_path,
        source,
        [{"page": 1, "id": picture_id, "before": "旧值", "after": "新值"}],
        "non-text.pptx",
    )
    assert_clean_failure(
        proc,
        output,
        f"对象 {picture_id} 不是文本框",
        "第 1 页",
    )

    proc, output = _run_edit(
        tmp_path,
        source,
        [{"page": 1, "id": first_id, "before": "错误原文", "after": "新值"}],
        "mismatch.pptx",
    )
    assert_clean_failure(
        proc,
        output,
        "第 1 项修改",
        "原文不匹配",
        f"第 1 页对象 {first_id}",
        "期望 '错误原文'",
        "实际 '旧值'",
    )

    proc, output = _run_edit(
        tmp_path,
        source,
        [{"page": 1, "id": first_id, "before": "旧值", "after": "新\n值"}],
        "control.pptx",
    )
    assert_clean_failure(
        proc,
        output,
        "第 1 项修改",
        "after 不能包含换行或控制字符",
    )

    proc, output = _run_edit(tmp_path, source, "{bad json", "bad-json.pptx")
    assert_clean_failure(proc, output, "修改文件不是有效 JSON")

    proc, output = _run_edit(
        tmp_path,
        source,
        [
            {"page": 1, "id": first_id, "before": "旧值", "after": "新值"},
            {
                "page": 1,
                "id": second_id,
                "before": "不存在的原文",
                "after": "另一处",
            },
        ],
        "partial.pptx",
    )
    assert_clean_failure(proc, output, "第 2 项修改", "原文不匹配")


def test_edits_accept_utf8_bom_and_preserve_unedited_text(tmp_path):
    source = tmp_path / "deck.pptx"
    first_id, second_id = _make_text_deck(source)
    edits_path = tmp_path / "edits.json"
    edits = [
        {"page": 1, "id": first_id, "before": "旧值", "after": "新值"},
        {"page": 1, "id": second_id, "before": "第二处", "after": "已更新"},
    ]
    edits_path.write_text(
        json.dumps(edits, ensure_ascii=False),
        encoding="utf-8-sig",
    )
    output = tmp_path / "out.pptx"
    proc = _run(
        SLIDES_SCRIPT,
        source,
        "--edits",
        edits_path,
        "--out",
        output,
    )
    assert proc.returncode == 0, proc.stderr
    assert str(output) in proc.stdout
    assert output.exists()

    saved = Presentation(output)
    texts = {
        shape.name: shape.text
        for shape in saved.slides[0].shapes
        if getattr(shape, "has_text_frame", False)
    }
    assert texts == {"文本框A": "新值", "文本框B": "已更新"}
    original = Presentation(source)
    original_texts = {
        shape.name: shape.text
        for shape in original.slides[0].shapes
        if getattr(shape, "has_text_frame", False)
    }
    assert original_texts == {"文本框A": "旧值", "文本框B": "第二处"}
