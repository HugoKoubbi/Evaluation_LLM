---
name: one-page-review-rendering
description: Change or diagnose review-to-PDF rendering and the page-limit output contract (one page preferred, two allowed). Use for layout, overflow, page counting, or LaTeX equation handling.
---

# One-Page Review Rendering

Treat the rendered A4 PDF as the evaluated artifact. A word or character count is not a substitute for checking the produced page count.

## Preserve the contract

- `paper_review/render.py` owns PDF construction and page counting.
- `paper_review/evaluate.py` requires a default-mode review to render to at most `MAX_STANDARD_PAGES` (two) pages, one preferred, and retains the original model response through the run flow.
- Do not silently truncate, omit, or rewrite review content to make it fit. If the requested behavior needs compaction or retrying generation, make that policy explicit outside the renderer.
- Escape model-provided prose before placing it in the TeX document. Compile only explicitly delimited math with an allowlisted command set and shell escape disabled.
- Keep LaTeX's temporary source and outputs isolated and short-lived. Surface compilation failures instead of returning a success-shaped PDF.

## Change layout deliberately

- Evaluate font size, leading, margins, heading spacing, and paragraph splitting as a system; a local adjustment can change overflow behavior elsewhere.
- Keep output deterministic and in memory unless the task requires persisted intermediate files.
- Preserve section-heading recognition when changing parsing, including the review's six required headings.
- Use `page_count()` on the final PDF bytes for acceptance decisions.

## Verify observable output

- Extend `tests/test_render.py` with representative short content, content that overflows, blank lines, special text characters, inline/display equations, unsafe TeX commands, and any newly supported heading syntax.
- Assert page counts and successful PDF parsing. For visual changes, render a representative PDF to images and inspect it when suitable rendering tools are available.
- Run `pytest tests/test_render.py` first, then the full test suite when practical.
