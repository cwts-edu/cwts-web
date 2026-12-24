# Manifest & Patch Schemas

## `manifest.json` (`tools/newsletter-parser/manifests/<ISSUE>/manifest.json`)

```json
{
  "issueId": "2026C",
  "year": 2026,
  "issueNumber": 3,
  "publishDate": "2026-12",
  "chineseDate": "二○二六年十二月",
  "title": "純一清潔的心",
  "pdf": "/docs/newsletter/newsletter-2026C.pdf",
  "coverImage": "/docs/newsletter/newsletter-2026C.pdf.cover.png",
  "financialReport": {
    "title": "2026年財務報告",
    "annualBudgetLabel": "2026年年度總預算",
    "annualBudget": "$2,600,042",
    "period": "2026年1至11月報告",
    "items": [
      { "label": "收入", "amount": "$1,747,602.32" }
    ],
    "sourceBlocks": ["p6_b12", "p6_b14", "p6_b15", "p6_b16"]
  },
  "boardOfDirectors": {
    "year": 2026,
    "officers": [{ "role": "主席", "name": "呂紹昌牧師/博士" }],
    "members": ["蔡明謀牧師/博士"]
  },
  "articles": [
    {
      "order": 1,
      "slug": "pure-and-undivided-heart",
      "type": "article", // "article" | "gallery" | "announcement" | "courses"
      "category": "院長的話",
      "title": "純一清潔的心",
      "subtitle": "Optional subtitle",
      "authors": [
        { "name": "蔡明謀", "title": "院長/牧師/博士", "affiliation": "Optional" }
      ],
      "speakers": [],
      "translators": [{ "name": "金甌", "displayName": "金甌姐妹", "role": "翻譯整理" }],
      "editors": [],
      "pages": [1, 2],
      "heroImage": { "image": "p1_img01", "alt": "純一清潔的心" },
      "metadataBlocks": ["p1_b05", "p1_b08", "p2_b01"],
      "excerptBlock": "Optional block ID for deterministic excerpt extraction",
      "flow": [
        { "block": "p1_b06", "role": "dropcap" },
        { "block": "p1_b07", "role": "lead" },
        { "block": "p1_b09", "role": "body" },
        { "block": "p2_b05", "role": "heading", "level": 2 },
        { "block": "p6_b13", "role": "callout" },
        {
          "image": "p6_img03",
          "caption_block": "p6_b17",
          "alt": "掃碼了解近期課程"
        },
        {
          "page_crop": { "page": 3, "rect": [276, 553, 597, 751], "dpi": 200 },
          "filename": "02-photo-12.jpg",
          "caption_block": "p3_b13",
          "alt": "嘉賓享受心靈的饗宴"
        }
      ]
    }
  ],
  "excluded_blocks": [
    { "block": "p1_b01", "reason": "masthead" }
  ]
}
```

### Contributor fields (`authors`, `speakers`, `translators`, `editors`)
- `name` (required) — canonical short name used for author indexing, filtering, and link URLs (e.g. `"蔡明謀"`).
- `displayName` (optional) — exact PDF byline long form (e.g. `"院長蔡明謀牧師/博士"`, `"實踐神學副教授 羅一強牧師/博士"`). When present, templates display `displayName` verbatim and link only the `name` substring inside it.
- `title` / `affiliation` / `role` (optional) — structured fallback metadata.

### Supported `flow` roles
- `dropcap` — prepended directly (no space) onto the next `lead`/`body` line; suppresses dropcap-wrap indent false split.
- `lead` / `body` / `list_item` — assembled with CJK-aware line joining and geometric paragraph-break detection. Sequential Arabic-numbered `body` paragraphs (`1.`..`N.`, ≥2 items) are auto-converted into tight CommonMark ordered lists (`1. ...\n2. ...`).
- `ordered_list_item` / `unordered_list_item` — explicitly emit tight Markdown ordered (`1. ...`) or unordered (`- ...`) list items.
- `heading` / `subheading` — emits `#` headings (uses `level`, default `2` for `heading`, `3+` for `subheading`).
- `callout` / `footnote` — emits Markdown blockquote (`>`).
- `bio` — extracted deterministically into frontmatter `authorBio` (still checked by character-fidelity gate!).
- `caption` — used internally for `caption_block` on images/gallery items; leading `■` bullet is logged and stripped cleanly.
- Optional `lines: [0, 1, ...]` selects 0-based line indices when splitting a single block (also works on gallery image items alongside `caption_block` when one block holds captions for multiple photos).

Inline **bold** formatting is automatically preserved for `body`, `callout`, `list_item`, `ordered_list_item`, `unordered_list_item`, and `footnote` roles whenever a span uses a bold CJK/Latin font distinct from the article's dominant body font (trailing `：:，、；` punctuation is trimmed outside closing `**`, and `<strong>...</strong>` is emitted if CommonMark flanking would fail).

### Image specs (`heroImage` or `flow` item)
- `{"image": "pX_imgYY", "alt": "...", "filename": "optional"}` — optimizes extracted raw image from `images_raw/`.
- `{"page_crop": {"page": N, "rect": [x0, y0, x1, y1], "dpi": 200}, "alt": "...", "filename": "optional"}` — renders cropped PDF region directly at target DPI (fixes rotated/clipped InDesign XObjects).

## `patches.json` (`tools/newsletter-parser/manifests/<ISSUE>/patches.json`)

Must be a JSON object with a top-level `"operations"` array (unknown top-level keys such as `"patches"` raise an error):

```json
{
  "issue": "2026C",
  "operations": [
    { "op": "join_hyphen", "article": "pure-and-undivided-heart", "boundary_id": "p2_b11_l03->p2_b11_l04", "keep_hyphen": true },
    { "op": "set_heading", "article": "2027-babc", "line_id": "p7_b16_l00", "level": 2 }
  ]
}
```

All operations are strictly structural (no arbitrary body prose rewrites):

| `op` | Fields | Effect |
|---|---|---|
| `split_paragraph` | `article`, `boundary_id` | Force paragraph break between `prev->curr` line IDs. |
| `merge_paragraph` | `article`, `boundary_id` | Force join between `prev->curr` line IDs. |
| `set_heading` | `article`, `line_id` or `line_ids`, `level` | Promote one line (or merged lines) to Markdown heading. |
| `set_list_item` | `article`, `line_id`, `list_type` | Explicitly mark a line as `"ordered"` or `"unordered"` list item. |
| `join_hyphen` | `article`, `boundary_id`, `keep_hyphen` | Explicitly keep (`Faculty-in-Development`) or drop (`Salvador`) wrap hyphen. |
| `strip_marker` | `article`, `line_id`, `marker` | Remove and log a decorative glyph (e.g. Wingdings `\uf084`). |
