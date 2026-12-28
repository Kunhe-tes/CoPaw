# Office Skills implementation map

## Notes

- Integration branch: `feature/office-skills`.
- Source packages are in `skills/office/`. Independently importable release archives are in `output/office-skills/`.
- Local Python examples, extracted ZIP workflows, and selected edit flows passed in temporary workspaces. Office-client rendering, Excel's actual formula recalculation, and live chat download require client acceptance.

## Decisions-so-far

- [01 · DOCX generation and reading](issues/01-docx-create-and-read.md) resolved with standalone report, minutes, notice, and long-table examples.
- [02 · DOCX template filling](issues/02-docx-edit-template.md) resolved with table/row/column scoping, expected hit counts, exclusive output creation, and readback.
- [03 · PPTX planning and generation](issues/03-pptx-create-briefing.md) resolved with business and light analysis themes, editable layouts, and chart readback.
- [04 · PPTX template update](issues/04-pptx-edit-and-check-layout.md) resolved with page/object targeting, group-aware slide geometry, chart metadata, page-scoped layout warnings, and zero-dimension bounds checks.
- [05 · XLSX generation and formula delivery](issues/05-xlsx-create-analyze-recalculate.md) resolved with typed ledger/monthly summary, formula/cache separation, and open-time recalculation.
- [06 · XLSX append and totals](issues/06-xlsx-append-preserve-totals.md) resolved for simple contiguous ranges and simple `SUM` totals, including auto-filter extension and preflight rejection of workbook objects with potentially stale references. Ambiguous layouts stop before output publication.
- [07 · Cross-format release acceptance](issues/07-office-cross-format-release.md) resolved for package import and script workflows. Live SWE chat delivery and Office-client checks remain recorded for client acceptance.
- 08 · Legacy `.doc` / `.xls` read-only support resolved with pure-Python `olefile`/`xlrd` readers, read-only legacy input, `.docx`/`.xlsx` only outputs, and acceptance tests in `tests/unit/agents/test_office_skills_legacy.py`. Local design and ticket notes live under `.scratch/office-skills/` (gitignored).

## Fog

- Word pagination and table layout need review in a Word client.
- PowerPoint fonts, wrapping, and intentional overlaps need review in a PowerPoint client.
- Excel formula results need confirmation after opening the delivered workbook in Excel.
- Chat attachment upload/download needs an authenticated SWE conversation.
