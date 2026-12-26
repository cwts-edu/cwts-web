---
name: newsletter-pdf-extract
description: >-
  Convert CWTS newsletter PDFs in public/docs/newsletter/ into verified Astro Markdown
  articles, issue YAML metadata, and optimized web images using the zero-hallucination
  4-pass Python toolkit in tools/newsletter-parser/. Use when asked to extract, parse,
  re-generate, or audit any CWTS newsletter PDF issue.
---

# CWTS Newsletter PDF Extraction Skill

This skill converts multi-column CWTS newsletter PDFs into publication-ready Astro
Markdown and images using a **4-pass, zero-hallucination workflow**. The agent acts as
a multimodal layout planner and structural orchestrator — Python is the sole source of
truth for every character of body text and every image.

## Hard Rules (Never Violate)

1. **Never read raw newsletter PDFs directly.** Always inspect the annotated PNGs
   (`pages_annotated/page_XX.png`) and `layout_summary.json` produced by `inspect_pdf.py`.
2. **Never transcribe, paraphrase, or rewrite article body text.** Only emit declarative
   JSON recipes (`manifest.json` and `patches.json`) referencing block IDs, line IDs,
   boundary IDs, and image IDs.
3. **Never skip the verification gate.** Every issue must finish with `refine.py`
   exiting `0` (100% character fidelity, 100% block accounting, 0 image integrity errors).
4. **Always use the repo Python 3.11 venv**: `tools/newsletter-parser/.venv/bin/python`.
5. **Commit manifests, ignore working files.** Keep `tools/newsletter-parser/manifests/<issue>/`
   in Git for reproducibility; `tools/newsletter-parser/work/` and `.venv/` are gitignored.

## References

- [manifest-schema.md](./references/manifest-schema.md) — Exact JSON schemas & examples for `manifest.json` and `patches.json`.
- [cwts-layout-notes.md](./references/cwts-layout-notes.md) — CWTS newsletter layout conventions, byline patterns, gallery quirks, and template eras.

## 4-Pass Workflow

Replace `<ISSUE>` (e.g. `2026C`) and `<PDF>` (e.g. `public/docs/newsletter/newsletter-2026C.pdf`).

### Pass 1 — Preliminary Extraction & Visual Grounding
```bash
tools/newsletter-parser/.venv/bin/python tools/newsletter-parser/inspect_pdf.py <PDF>
```
Produces under `tools/newsletter-parser/work/<ISSUE>/`:
- `raw_layout.json` — CropBox-clipped blocks/lines/spans with exact `(x, y)` coordinates, font, size, color, and column-split IDs (`p1_b01`, `p1_b01_l00`).
- `layout_summary.json` — Compact per-block previews and image flags (`repeated`, `tiny`, `strip`, `full_page_bg`).
- `pages_annotated/page_XX.png` — Set-of-Marks PNGs with color-coded bounding boxes and ID badges.
- `images_raw/` — SMask-composited candidate images.

### Pass 2 — Layout Planning & Metadata Normalization (`manifest.json`)
1. View **all** `pages_annotated/page_XX.png` images and read `layout_summary.json`.
2. Inspect candidate photos in `images_raw/` as needed. Watch for rotated/cropped InDesign XObjects (compare raw pixel aspect ratio vs rendered bbox) — use `page_crop` when the raw XObject is rotated or clipped differently on the page.
3. Write `tools/newsletter-parser/manifests/<ISSUE>/manifest.json`:
   - Issue metadata (`issueId`, `year`, `issueNumber`, `publishDate`, `chineseDate`, `title`, `pdf`, `coverImage`, optional `financialReport`, `boardOfDirectors`).
   - Ordered `articles` array with:
     - `type` (`article` | `gallery` | `announcement` | `courses`) — see [manifest-schema.md](./references/manifest-schema.md#article-type--category). Only `type: "article"` appears in `延伸閱讀` recommendations.
     - `category` — exact PDF section/column header (e.g. `院長的話`, `神學園地`, `學院動態`).
     - Contributors (`authors`/`speakers`/`translators`/`editors`) as `{ name, displayName? }` — canonical short `name` for indexing/links and exact PDF byline `displayName` when it differs.
     - `metadataBlocks`, `heroImage`, and exact column-order `flow`.
   - Complete `excluded_blocks` list (masthead, date, motto, ATS badge, board list, page numbers, off-page clipped artifacts, back-cover mailer, flyer overlays).

### Pass 3 — Deterministic Assembly & Draft Review
```bash
tools/newsletter-parser/.venv/bin/python tools/newsletter-parser/assemble.py \
  tools/newsletter-parser/manifests/<ISSUE>/manifest.json
```
`assemble.py` automatically preserves inline **bold** styles (CJK & Latin bold fonts relative to the article's dominant body font, with CommonMark-safe flanking) and converts sequential Arabic-numbered body paragraphs (`1.`..`N.`) into tight Markdown ordered lists.
1. Read `tools/newsletter-parser/work/<ISSUE>/review_queue.json`.
2. Skim the generated Markdown files in `src/content/newsletters/<ISSUE>/` for:
   - Unresolved hyphenated English wraps (`join_hyphen` with `keep_hyphen: true|false`).
   - Heading hierarchy — top-level article subheadings should start at `##` (avoid `h1 → h3` jumps); use `set_heading` (single `line_id` or multi-line `line_ids`).
   - Decorative bullets (`■`, `▓`, `•`, `●`) — promote bold lead-ins and standalone bold Q&A prompts to headings, and regular-font lists to tight Markdown bullet lists (`- `).
   - Wrong paragraph splits/merges (`split_paragraph` / `merge_paragraph`).
   - Any non-standard list items needing explicit `set_list_item` (`ordered` or `unordered`).
   - Numbered footnotes — unify into a bottom `---` + `## 註釋` + tight ordered list (`1. ...`, `2. ...`).
   - Stray Private-Use-Area / Wingdings bullets (`strip_marker`).

### Pass 4 — Constrained Refinement & Zero-Hallucination Gate
1. Write `tools/newsletter-parser/manifests/<ISSUE>/patches.json` using only the allowed operations (`split_paragraph`, `merge_paragraph`, `set_heading`, `set_list_item`, `join_hyphen`, `strip_marker`).
2. Run:
   ```bash
   tools/newsletter-parser/.venv/bin/python tools/newsletter-parser/refine.py \
     tools/newsletter-parser/manifests/<ISSUE>/manifest.json \
     --patches tools/newsletter-parser/manifests/<ISSUE>/patches.json
   ```
3. Confirm exit code `0` and check `tools/newsletter-parser/work/<ISSUE>/verification_report.json`:
   - **Character Fidelity**: every article `exact_match: true`.
   - **Block Accounting**: `accounted_blocks == total_blocks`, empty `missing_blocks` / `unknown_blocks`.
   - **Image Integrity**: `missing_images: []`, `orphan_images: []`.
4. Visually spot-check exported JPEGs in `public/images/newsletters/<ISSUE>/` (especially any `page_crop` renders, flattened alpha images, and orientation).
