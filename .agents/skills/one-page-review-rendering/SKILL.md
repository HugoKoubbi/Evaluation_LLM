---
name: one-page-review-rendering
description: Change or diagnose review-to-PDF rendering and the hard one-page output contract. Use for layout, overflow, page counting, or ReportLab text handling.
---

# One-Page Review Rendering

Treat the rendered A4 PDF as the evaluated artifact. A word or character count is not a substitute for checking the produced page count.

## Preserve the contract

- `paper_review/render.py` owns PDF construction and page counting.
- `paper_review/evaluate.py` requires the rendered result to contain exactly one page and retains the original model response through the run flow.
- Do not silently truncate, omit, or rewrite review content to make it fit. If the requested behavior needs compaction or retrying generation, make that policy explicit outside the renderer.
- Escape model-provided text before passing it to ReportLab `Paragraph`. Support markup only when it is deliberately defined and tested.

## Change layout deliberately

- Evaluate font size, leading, margins, heading spacing, and paragraph splitting as a system; a local adjustment can change overflow behavior elsewhere.
- Keep output deterministic and in memory unless the task requires persisted intermediate files.
- Preserve section-heading recognition when changing parsing, including the five prompt sections used by the project.
- Use `page_count()` on the final PDF bytes for acceptance decisions.

## Verify observable output

- Extend `tests/test_render.py` with representative short content, content that overflows, blank lines, XML-sensitive characters such as `&`, `<`, and `>`, and any newly supported heading syntax.
- Assert page counts and successful PDF parsing. For visual changes, render a representative PDF to images and inspect it when suitable rendering tools are available.
- Run `pytest tests/test_render.py` first, then the full test suite when practical.
