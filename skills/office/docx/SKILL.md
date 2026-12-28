---
name: docx
description: 创建、读取和编辑 Word .docx 报告、会议纪要、通知及模板；只读提取旧版 .doc 正文。
metadata:
  builtin_skill_version: "2.0"
---

> scripts/ 相对于本文件。运行脚本前需安装纯 Python 依赖 `python-docx` 和 `olefile>=0.47`（例如 `pip install python-docx olefile`，或使用项目虚拟环境）。输入和输出使用工作区路径。编辑始终另存 `.docx` 新文件；`save()` 拒绝覆盖已有文件。

# DOCX 创建、编辑与分析

## 运行前提

### 安装依赖

本技能脚本只使用纯 Python 包，不依赖 LibreOffice、antiword 或外部进程：

```sh
pip install python-docx olefile
```

也可以直接使用项目虚拟环境中的 Python（例如仓库根目录的 `venv/bin/python`）运行脚本。`read_file` 是宿主提供的工具，不是本技能包的一部分；`python-docx` 和 `olefile` 无法替代宿主的文件读取工具。

`.docx` 支持创建、读取和编辑。旧 `.doc` 仅支持正文段落只读提取，不支持编辑、模板填表、表格定位和另存；旧格式解析只依赖纯 Python 包 `olefile`，不依赖 LibreOffice 或 `antiword`。接受修订、复杂域、浮动文本框和 PDF 渲染不在本技能的保证范围内。生成后用宿主提供的 `read_file` 工具（不属于本技能包）获取纯文字摘要，并用本包脚本核对结构。若 `read_file` 提示截断，按段落范围继续读取，不能把截断内容当作完整文档。

## 概览与操作速查

| 目标 | 操作 | 核对 |
| --- | --- | --- |
| 摘要附件 | `read_file` | 截断、缺页或表格是否影响结论 |
| 检查结构 | `python scripts/word.py input.docx` | 段落、样式和表格坐标及内容 |
| 创建文件 | 使用 `scripts/report.py` 或任务 Python | 标题、列表、表格、页面宽度 |
| 填写模板 | `--fields fields.json --out copy.docx` | 目标位置、命中次数、周边内容 |
| 读取旧版 `.doc` | `python scripts/word.py input.doc` | 仅正文段落，无样式和表格坐标 |

读取脚本默认 `--limit 80` 分段输出，`--start` 默认 1，两者必须大于等于 1；`--start` 超出段落总数时标准输出为空，标准错误提示“已到末尾（共 N 段）”。若当前输出之后仍有内容，末尾会额外输出一行 `下一段 N`，可用 `--start N` 从该段继续读取。表格内段落在样式后标出坐标，如 `[表1 第2行 第2列]`；嵌套表格继续追加路径，如 `[表1 第2行 第2列 > 嵌套表1 第1行 第1列]`。可按 1 起始的表、行、列编号使用 `--table`、`--row`、`--column` 限定读取范围；范围过滤后输出从 1 重新编号，`--start` 和 `--limit` 作用于过滤后的段落序列，不是原文全局段落序号。`--table/--row/--column` 只能定位顶层表格（按文档顺序编号），不能把嵌套表格直接作为 `--table` 目标。也可用 `python-docx` 进一步检查。输入路径必须是 `.docx` 或 `.doc` 文件；传入目录时会明确提示“输入路径是目录”，不会按文件不存在处理。

分页符在读取文本中显示为 `[分页]`（包括 `<w:br w:type="page"/>`、`<w:lastRenderedPageBreak/>` 和段前分页 `w:pageBreakBefore`；段前分页按段落直接设置、段落显式 `w:pStyle` 指定的样式继承链、仅在未指定 `w:pStyle` 时回退到默认段落样式继承链（样式链均沿 `w:basedOn` 逐级回溯，任意长度链与循环均安全终止，未知样式跳过），以及最后 `docDefaults` 的顺序判定，任一层显式关闭的 `w:val="0"`/`false` 优先且不显示），不影响段落序号、`--start` 和 `--limit` 计数。

合并单元格（含任意跨度纵向合并、横向 `gridSpan` 及其组合）按其在表格中首次出现的起始坐标去重显示。带 `w:gridBefore` 的行保留开头省略的网格列位置，后续单元格与 `--column` 编号按视觉网格列计算，省略列不产出段落。读取和按范围填表都以表格为单位去重，每个合并单元格只访问一次：全表填表时合并格只计一次命中；`--row` 或 `--column` 命中合并单元格时同样只修改该合并单元格一次，读取时显示其起始坐标。

## 旧版 `.doc` 读取

旧版 `.doc` 只作为只读输入，解析 Word 97–2003 二进制正文：

```sh
python scripts/word.py 原件.doc
python scripts/word.py 原件.doc --start 1 --limit 80
```

- 输出每段一行：`序号 legacy "文本"`，`--start`、`--limit` 与越界提示同 `.docx`。
- 只提取主文档正文，按段落标记分段；域指令会被跳过并保留域结果，内嵌换行和分页符（`[分页]`）分别显示为换行与 `[分页]`，表格单元格/行结束标记统一显示为制表符（不还原表格结构）。不解析样式、表格行列坐标、图片、页眉页脚、批注和修订。压缩文本分片按 MS-DOC 规定的 Windows-1252（cp1252）解码，非压缩分片按 UTF-16LE 解码。
- `--table`、`--row`、`--column` 在旧 `.doc` 上会明确报错（无表格结构）；`--fields`、`--out` 会明确提示“旧版 .doc 仅支持读取，不支持编辑或另存；请另存为 .docx 后重试”。不修改原件，也不产生输出文件。
- 仅支持 OLE2 二进制 `.doc`（Word 97–2003）。Word 6.0/95（FIB 标识 `0xA5DC` 或旧 `nFib`）、加密 `.doc`、损坏文件，以及实际为 `.docx`/RTF/HTML/XML 的伪 `.doc` 会给出明确中文错误，不输出回溯。
- 需要编辑、填写模板或核对表格时，先让用户用 Word/WPS 另存为 `.docx`。
- `read_file` 是宿主提供的工具，不属于本技能包；其 `.doc` 文本提取依赖宿主侧外部 `antiword`（仅宿主提供时可用，未安装时会报错）。本技能脚本不依赖它，可用纯 Python 的 `scripts/word.py` 替代。需要精确段落范围时也使用本脚本。

## 创建新文档

### 完整纪要示例

把原始记录先整理为可追溯事实。缺少负责人或日期时写“待确认”，不要推断。此例包含结论、原生列表和行动表。

`report.py` 和 `word.py` 位于本技能 `scripts/` 目录。从其他目录运行任务脚本时，需要把 `scripts/` 加入 `sys.path`（例如设置 `PYTHONPATH=scripts`、先 `cd scripts` 再运行，或在脚本开头 `sys.path.insert(0, "scripts")`，路径按工作区实际位置调整）。直接运行 `python scripts/examples.py` 时脚本目录已在 `sys.path` 中。

```python
import sys

sys.path.insert(0, "scripts")  # 或使用 PYTHONPATH=scripts，或在 scripts/ 目录内运行
from docx.shared import Mm
from report import numbered_list, repeat_header, report, save, set_fixed_table_widths

doc = report("产品评审会议纪要", "项目组 / 2026年12月18日")
doc.add_paragraph("会议结论：按现有范围进入试点，扩大范围前复核一周数据。")
doc.add_heading("决定", 1)
numbered_list(doc, ["先在三个网点试运行。", "每周复核办结时长和未完成事项。"])
doc.add_heading("待办", 1)
table = doc.add_table(rows=1, cols=3)
table.style = "Light Shading Accent 1"
for cell, value in zip(table.rows[0].cells, ("事项", "负责人", "日期")):
    cell.text = value
for values in [("汇总反馈", "王明", "12月25日"), ("确认扩大条件", "待确认", "待确认")]:
    for cell, value in zip(table.add_row().cells, values):
        cell.text = value
set_fixed_table_widths(table, (Mm(90), Mm(36), Mm(36)))
repeat_header(table)
save(doc, "会议纪要.docx")
```

重新打开文件，核对标题层级、两条编号、行动表列数、日期和待确认项。报告与通知可沿用 `report()` 的页面和样式，再按受众调整标题、正文与行动字段。模板 `scripts/report.py` 是可复用的 A4 简报起点，`report()` 会写入当前标题和时间并清除 python-docx 模板默认作者信息；生成后设置的核心属性会保留。`save()` 拒绝覆盖已有文件，目标存在时抛出“输出文件已存在”并保留原文件；重做或重复生成时请换用新路径或新目录。`python scripts/examples.py` 会在当前目录生成简报、纪要、通知和 40 行长表样例（长表用于检查跨页重复表头和列宽），也接受已存在的输出目录参数，例如 `mkdir out && python scripts/examples.py out`；目录内任一示例文件已存在时会先报出中文错误且不写入任何文件。直接运行 `python scripts/report.py [输出.docx]` 默认生成当前目录的 `会议纪要.docx`，也可传入新的输出路径。

### 按对象排版

- 页面与分节：读取目标节的纸张和边距。A4 纵向且左右边距 24 mm 时可用宽度为 162 mm。横向节重新计算，不沿用旧列宽。
- 标题与正文：用内置 `Title`、`Heading 1`、`Heading 2` 和 `Normal` 样式管理层级。中文设置 `eastAsia` 字体，标题设置 `keep_with_next`。
- 列表：使用 `List Bullet` 或 `List Number`，不要手工输入项目符号冒充列表。原始 `style="List Number"` 的所有段落共享同一编号实例，跨节继续编号；每个需要从 1 重新开始的列表都应调用 `report.py` 的 `numbered_list(doc, items)`（或别名 `add_numbered_list`），它会为每组列表创建独立的编号实例和起始值覆盖。
- 表格：固定布局并按可用宽度分列。使用 `report.py` 的 `set_fixed_table_widths(table, widths)` 设置固定布局、网格和单元格宽度，并使 `tblW` 与列宽总和一致（A4 纵向左右边距 24 mm 时可用宽度 162 mm）。列宽须为正数（整数按 EMU 换算，与 `Mm`/`Length` 使用同一四舍五入结果），数量与表格列数一致，单列列宽及总和不得超过 Word 的 22 英寸（31680 twips）上限；校验失败不会改动表格。横向合并单元格取所跨列宽之和，纵向合并的起始与续接单元格都设置对应的单元格宽度；带 `w:gridBefore` 的行按实际网格列偏移取列宽。长表设置重复表头，调用 `repeat_header(table)` 为表头行添加跨页重复标记，并启用已有的禁用标记；重复调用不会重复添加。长文字允许换行。检查表头、行列数和跨页分页。
- 图片：按可用页面宽度等比缩放，提供图题和来源。复杂分节、图片环绕和最终分页需在 Word 客户端预览。
- 页眉页脚：确认分节是否链接到前一节。页码域和目录需要客户端更新后核验。

长表、图片或跨节文档应重新打开并检查节尺寸、表头及关键格式。脚本验证文件结构，不验证 Word 实际分页。将需要客户端预览的页码或表格位置写入交付说明。

## 编辑已有文档

### 第一步：定位目标

```sh
python scripts/word.py 原件.docx --start 1 --limit 80
```

先查看正文、表格坐标和占位符所在段落。默认替换正文和所有表格中的所有同名标记。要只改某表，指定 `--table`，还可用 `--row`、`--column` 限定位置，编号从 1 开始；读取时使用相同参数可只显示该范围（过滤后重新从 1 编号）。按 `--table` 范围填表时默认要求每个字段恰好命中 1 次（相当于 `--expected-count 1`）；如果该范围内同一字段出现多次，需显式传入对应次数的 `--expected-count`，否则会报命中次数不符并提示该默认值。该提示只用于范围内有命中但次数不符的情况：如果某字段在所选 `--table/--row/--column` 范围内一次也没有命中，脚本会先报告该占位符未在所选范围内找到并列出范围（如 `表1 第2行 第2列`），不会提示调整 `--expected-count`。相同标记出现多次时，先确认用户要求修改的范围。

### 第二步：保留格式替换

创建 UTF-8 JSON（也接受带 UTF-8 BOM 的文件，兼容 Windows 编辑器），例如 `{"{{负责人}}":"王明"}`。脚本按 `utf-8-sig` 读取字段文件，BOM 会被忽略；非 UTF-8 编码或非法 JSON 会给出明确中文错误。字段键必须包含完整的 `{{...}}` 占位符标记；脚本会在一个段落的多个文本片段（含内联 `w:sdt` 中的片段）间查找字面标记，替换文字沿用标记首片段的字符样式。如果键未包含完整花括号标记（例如只写 `负责人`）却匹配到模板中 `{{负责人}}` 的内部或边界，脚本会拒绝并提示应使用的完整标记，避免留下损坏的 `{{...}}` 文本；占位符内容含内层花括号时同样按完整标记边界校验。以 `{{` 开头且以 `}}` 结尾的完整键，即使占位符外侧还有多余或重叠花括号也可替换；扫描不会把外层未闭合的 `{{` 与后续占位符拼接成错误标记。不位于占位符内的普通字面文本仍可作为键正常替换；键中的正则特殊字符按字面处理，重复键按命中次数分别计数。跨段落标记、超链接混排，或占位符所在文本片段包含换行、符号、脚注/批注引用等非文字节点时会拒绝处理，以免丢失这些内容。不要整段重建来绕过错误。

```sh
python scripts/word.py 原件.docx --fields fields.json --table 1 --row 2 --column 2 --expected-count 1 --out 已更新.docx
```

### 第三步：另存并核对

输出必须是新路径，且输出目录必须已存在，`--out` 必须使用 `.docx` 扩展名（输出 `.doc` 或其他后缀会被拒绝）。脚本在发布前回读并比对主文档及表格内的段落文本，并拒绝覆盖已有文件；输出权限遵循当前 umask（通常为 0644）。目标缺失、所选范围内未找到占位符、指定范围错误、占位符键格式错误、输出已存在或输出目录不存在时会给出中文原因，原件与已有输出保留。重新打开成品，核对目标格、正文中同名字段、邻近日期、列数和样式。

## 脚本范围与 python-docx 补充检查

`word.py` 的读取和填表只处理主文档正文（`w:body`）及正文表格中的内容，**不检查也不修改**页眉、页脚、批注、脚注/尾注、修订标记（`w:ins`/`w:del`）、浮动文本框、节页面设置（纸张大小、边距、方向）和列表编号（包括编号重启）。`--table/--row/--column` 只能定位顶层表格，不能以嵌套表格为目标；读取输出会显示嵌套表格路径，但无法用范围参数直接选中嵌套表。需要核对这些内容时，用 `python-docx` 或 Word 客户端检查：

```python
from docx import Document

doc = Document("成品.docx")
section = doc.sections[0]
print("页面:", section.page_width, section.page_height)
print(
    "边距:",
    section.left_margin,
    section.right_margin,
    section.top_margin,
    section.bottom_margin,
)
for para in section.header.paragraphs:
    print("页眉:", para.text)
for para in section.footer.paragraphs:
    print("页脚:", para.text)
for paragraph in doc.paragraphs:
    p_pr = paragraph._p.pPr
    num_pr = p_pr.numPr if p_pr is not None else None
    if num_pr is not None:
        print(
            paragraph.style.name,
            num_pr.numId.val if num_pr.numId is not None else None,
            num_pr.ilvl.val if num_pr.ilvl is not None else None,
        )
```

保存回读只核对主文档及表格内段落文本一致，不验证页眉页脚、节设置、编号、表格合并结构或 Word 实际分页；这些需要按上述方式或客户端预览确认。

## 文档结构与边界

脚本递归读取正文和嵌套表格（包括块级 `w:sdt` 内容控件中的段落、表格及其嵌套结构，表格内行级和单元格级 `w:sdt/w:sdtContent` 包裹的行、单元格及其嵌套，以及段落内联 `w:sdt` 中的文本片段），表格行号、列坐标（`gridBefore` 保留前导空列位置，`gridSpan` 与纵向合并回溯起始单元格）、`--table/--row/--column` 范围（仅顶层表格）、填表命中计数和保存回读均覆盖这些控件，并对合并单元格去重。字段替换覆盖普通段落、表格文本及段落内联 `w:sdt` 中的文本片段，仅限主文档正文。以下结构适用于 `.docx`；旧 `.doc` 只提供上述正文段落读取，页眉页脚、批注、修订、域、超链接及浮动文本框不在覆盖范围内。`.docx` 的跨页表头、分页、实际字体替换和换行需用 Word 客户端确认。
