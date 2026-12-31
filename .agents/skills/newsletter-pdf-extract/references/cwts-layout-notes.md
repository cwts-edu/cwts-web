# CWTS Newsletter Layout Notes

## All 36 Issues (`2017A`–`2026C`)
- Every issue is born-digital Adobe InDesign output with embedded Unicode text and `/ToUnicode` CMaps (no OCR needed).
- **2017–2020 era**: Left sidebar on page 1 containing printed TOC, motto, ATS badge, and board of directors.
- **2021–2026 era**: Full-width cover hero + bottom footer bar with board of directors; no printed TOC.
- **Back cover (last page)**: Mailing address, USPS postage permit, and often a full-width event promo banner (can be excluded from TOC text while optionally reused as `heroImage` for a related article, e.g. `2026C` `p8_img02` → `2027-babc`).

## Common Layout Patterns & Quirks
- **Drop-caps**: Styled single characters often sit in their own text block (`p1_b06`, `p6_b03`, `p7_b05`). Mark them `"role": "dropcap"` right before the body block.
- **Justified line splits**: Wide InDesign justification can split a single visual line into multiple line objects with identical `y` coordinates (e.g. `Taiwanese` / `Christian` / `Church` on `2026C` p.7, `multigenerational` / `trans-` on p.5). `assemble.py` merges same-baseline continuations automatically.
- **End-of-article markers**: Articles typically end with `■` (`\u25a0`). `assemble.py` strips and logs trailing `■` automatically.
- **Rotated / clipped XObjects**: Always compare `pixel_width`/`pixel_height` in `layout_summary.json` against the rendered `bbox` aspect ratio. In `2026C` p.3, `p3_img12` is stored portrait (`825x1338`) but rendered landscape (`[276, 553, 597, 751]`); use `page_crop` to get the exact upright InDesign render.
- **Off-page artifacts**: Occasional clipped characters from facing spreads or InDesign color swatches appear outside the page bounds (e.g. `2026C` `p5_b04` at `x0=-30`). Exclude them with reason `"off_page_artifact"`.
- **Wingdings / Private-Use bullets**: Course lists sometimes use `\uf084` (``). Remove cleanly via `strip_marker` in `patches.json`.
- **RTL spans**: Occasional Hebrew/Greek words appear in theology/testimony articles (e.g. `2025C` p.6). `assemble.py` flags them in `review_queue.json` (`type: "rtl_span"`).

## Common Byline Patterns
- `文/院長蔡明謀牧師/博士 翻譯整理/金 甌` → `authors: [{name: "蔡明謀", displayName: "院長蔡明謀牧師/博士"}]`, `translators: [{name: "金甌"}]`
- `Joey Fung PhD, Fuller Theological Seminary, ... 翻譯/金 甌` → `authors: [{name: "Joey Fung", displayName: "Joey Fung PhD, Fuller Theological Seminary, ..."}]`, `translators: [{name: "金甌"}]`
- `講員/呂紹昌牧師/博士/基神榮譽院長 整理 倪國旭` → `speakers: [{name: "呂紹昌", displayName: "呂紹昌牧師/博士/基神榮譽院長"}]`, `editors: [{name: "倪國旭"}]`
- `講員/鄒永恆博士 文/金甌姐妹根據大會錄音整理` → `speakers: [{name: "鄒永恆", displayName: "鄒永恆博士"}]`, `editors: [{name: "金甌", displayName: "金甌姐妹"}]`
- `文/實踐神學副教授 羅一強牧師/博士` → `authors: [{name: "羅一強", displayName: "實踐神學副教授 羅一強牧師/博士"}]`

## Special Content Types
- **Photo galleries (`MSTB集錦`, etc.)**: Use `"type": "gallery"`. Pair each image/crop with its `caption_block`. Leading `■` bullets in captions are stripped and logged automatically.
- **Financial reports (`財務報告`)**: Record structured numbers under `financialReport` in `manifest.json` with `sourceBlocks` for block accounting.
- **Inline bold styles (CJK fonts)**: Many InDesign CJK bold fonts (e.g. `FZLTZHK--GBK1-0`, `FZLTTHB--B51-0`, `FZPHB--B51-0`, `FZH4B--B51-0`, `FZCCHB--B51-0`) omit the PDF bold flag (`flags=0`). `common.is_bold_font()` classifies them by font-family weight while avoiding `-b` false positives on Big5 charset suffixes like `FZLTXHB--B51-0`. `inspect_pdf.py` flags mixed blocks with `"has_inline_bold": true` in `layout_summary.json`.
- **Sequential numbered lists**: Fundraising goals and numbered points are often typeset as `1.經常費用：...` with no space after `.` or using full-width `．`/`、`. `assemble.py` detects runs of ≥2 sequential items starting at `1` and emits a tight CommonMark ordered list (`1. ...\n2. ...`).
- **Inline headings**: Some 3-column articles use slightly larger/bold lines inside a block for subheadings (e.g. `2026C` `p7_b10_l00`, `p7_b14_l00`, `p7_b16_l00`). Promote them with `set_heading` in `patches.json`.
- **2017–2020 CS5 single-line lead blocks**: Older CS5 issues sometimes emit each wrapped line of a lead paragraph as a separate text block (e.g. `2017A` `p1_b07/b09/b11/b12`, `p4_b05–b08`). Pass them as consecutive `"role": "lead"` entries so `assemble.py` joins them cleanly.
- **2017–2020 printed sidebar TOC & colophon**: Exclude the page-1 left-sidebar TOC with reason `"printed_toc"` and editorial credits line with `"colophon"`.
- **Tabular curriculum / schedule graphics (`2024B` p.11 MTE)**: Multi-column academic credit tables are best rendered as crisp `page_crop` images inside the article (marking their fragmented cell blocks as `excluded_blocks` with reason `"rendered_as_table_image"`).
- **Multi-student testimonial spreads (`2024B` p.8–9)**: Assemble as one article with portrait images + `heading` level 3 student name/degree entries.
- **BiDi / Hebrew RTL spans (`2025C` p.4, p.6)**: InDesign exports inline Hebrew spans in visual order around parentheses (e.g. `be（）ְּב` or `（，）בֹקֲעַי`). Keep them 100% lossless and review flagged `rtl_span` items in `review_queue.json` for optional manual proofing.
- **Per-line fidelity verification**: `refine.py` applies logged removals (`hyphen_join`, `article_end_marker`, `bullet_marker`, `list_marker_norm`) strictly per `line_id` (and anchors `list_marker_norm` by item number) so hyphens inside unrelated dates/verses (e.g. `1月20-22日`, `徒22：6-10`) and enumeration commas (`、`) are never accidentally altered during verification.
- **Hidden draft / color-swatch underlays**: Some issues contain text layers hidden beneath opaque graphics (e.g. `2026A` p.9 CMYK swatch labels behind a banner, `2017C`/`2017D` p.8 duplicate flyer text behind the visible flyer). Exclude them explicitly (`embedded_banner_artifact`, `hidden_underlay_artifact`).
- **Leftover white-text template bylines inside dropcap blocks**: In 2017–2020 layouts, a dropcap block can occasionally hold a leftover white-text template byline on `l01` (e.g. `2020B` `p4_b04`). Check `lines: [0]` when a dropcap block has >1 line.
- **Line-jitter ordering inside a block**: Rarely, InDesign places the second half of a wrapped line 0.4pt higher than the first half (e.g. `2020C` `p4_b08`). Use explicit `lines: [1]`, `lines: [0]`, `lines: [2..]` slices in `manifest.json`.
- **Sheet music / complex infographics**: Render full-page sheet music (`2020C` p.12 `歌譜：前行`) or stacked curriculum diagrams (`2025B` p.7) as crisp `page_crop` images at 200 DPI, excluding fragmented notation/cell blocks with `rendered_as_score_image` / `rendered_as_table_image`.
- **Multi-line `set_list_item` bullets**: `unordered_list_item` auto-strips leading `■`, `•`, and `●` bullets. When marking the first line of a multi-line bullet via `set_list_item`, pair with `merge_paragraph` on `l00->l01` (and subsequent wrapped lines) so the continuation stays inside the bullet.
- **Decorative bullet (`■`, `▓`, `•`, `●`) classification — Heading (`###`) vs. List (`- `)**:
  - Use **`###` heading** when the bullet introduces a **bold lead-in label** followed by body text (e.g. `■**行政部**`, `•**呂紹昌院長**`, `•**1970年代校友**`) or a **standalone bold prompt/question** followed by regular-font answer paragraph(s) (e.g. `2018D/04-new-faculty-interviews.md` Q&A prompts using `FZLTZHB--B51-0`).
  - Use **tight Markdown bullet list (`- `)** when consecutive bulleted items are in regular body font and each item is a self-contained entry (e.g. `2017A/05-seminary-news.md`, `2017A/08-alumni-news-and-giving.md`).
