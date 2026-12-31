"""Pass 3: Deterministic assembly of manifest.json (+ optional patches.json) into Astro Markdown and images."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

import pymupdf as fitz
import yaml
from PIL import Image

from common import (
    DEFAULT_END_MARKERS,
    SOFT_TERMINAL_PUNCT,
    TERMINAL_PUNCT,
    format_styled_runs,
    has_rtl,
    is_bold_font,
    median,
    smart_join_texts,
)

# Roles eligible for inline bold emission (headings/leads/captions already carry structural emphasis)
_BOLD_ELIGIBLE_ROLES = {
    "body",
    "callout",
    "list_item",
    "ordered_list_item",
    "unordered_list_item",
    "footnote",
}

_NUMBERED_ITEM_RE = re.compile(r"^(\*\*)?(\d+)(\*\*)?\s*([.．、])(\*\*)?\s*(.+)$")


def _format_numbered_item(m: re.Match[str]) -> tuple[int, str, str]:
    """Extract (num, sep, rest) from _NUMBERED_ITEM_RE without orphaning bold '**' markers."""
    open_b, num_s, b_after_num, sep, b_after_sep, rest = m.groups()
    if open_b and not b_after_num and not b_after_sep:
        # e.g. "**1. Title**：body" -> preserve bold around "Title" without orphan closing "**"
        rest = f"**{rest}"
    return int(num_s), sep, rest


def _index_raw_layout(raw_layout: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    blocks_by_id: dict[str, dict[str, Any]] = {}
    lines_by_id: dict[str, dict[str, Any]] = {}
    images_by_id: dict[str, dict[str, Any]] = {}

    for page in raw_layout["pages"]:
        for blk in page["blocks"]:
            blocks_by_id[blk["id"]] = blk
            for ln in blk["lines"]:
                ln_copy = dict(ln)
                ln_copy["block_id"] = blk["id"]
                ln_copy["page"] = page["page"]
                lines_by_id[ln["id"]] = ln_copy
        for im in page["images"]:
            images_by_id[im["id"]] = im
    return blocks_by_id, lines_by_id, images_by_id


def _line_style(line: dict[str, Any]) -> tuple[float, bool, str]:
    total = 0
    size_sum = 0.0
    bold_chars = 0
    colors: dict[str, int] = {}
    for sp in line.get("spans", []):
        w = len(sp["text"].strip())
        if w == 0:
            continue
        total += w
        size_sum += sp["size"] * w
        if is_bold_font(sp["font"], sp["flags"]):
            bold_chars += w
        colors[sp["color"]] = colors.get(sp["color"], 0) + w
    if total == 0:
        return 0.0, False, "#000000"
    dom_color = max(colors.items(), key=lambda kv: kv[1])[0]
    return size_sum / total, (bold_chars / total) >= 0.5, dom_color


def _block_metrics(block: dict[str, Any]) -> dict[str, float]:
    lines = block["lines"]
    if not lines:
        return {"col_left": 0.0, "col_right": 0.0, "median_h": 10.0, "median_gap": 4.0, "body_size": 10.0}
    heights = [max(1.0, l["bbox"][3] - l["bbox"][1]) for l in lines]
    sizes = [_line_style(l)[0] for l in lines if _line_style(l)[0] > 0]
    body_size = median(sizes, default=block["dominant_size"] or 10.0)
    # Estimate col_left / col_right using body-sized lines if enough exist
    body_lines = [l for l in lines if abs(_line_style(l)[0] - body_size) <= 1.2] or lines
    col_left = min(l["bbox"][0] for l in body_lines)
    col_right = max(l["bbox"][2] for l in body_lines)
    gaps = []
    for i in range(1, len(lines)):
        g = lines[i]["bbox"][1] - lines[i - 1]["bbox"][3]
        if -4.0 <= g <= 30.0:
            gaps.append(g)
    return {
        "col_left": col_left,
        "col_right": col_right,
        "median_h": median(heights, default=10.0),
        "median_gap": median(gaps, default=4.0),
        "body_size": body_size,
    }


def _export_optimized_image(
    src_path: Path,
    dest_path: Path,
    max_width: int = 1400,
    jpeg_quality: int = 85,
) -> str:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(src_path) as im:
        has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
        if im.width > max_width:
            new_h = int(round(im.height * (max_width / im.width)))
            im = im.resize((max_width, new_h), Image.Resampling.LANCZOS)
        if has_alpha:
            rgba = im.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[3])
            im = bg
        elif im.mode != "RGB":
            im = im.convert("RGB")
        final_path = dest_path.with_suffix(".jpg")
        im.save(final_path, format="JPEG", quality=jpeg_quality, optimize=True, progressive=True)
    return final_path.name


def _render_page_crop(
    pdf_doc: fitz.Document,
    crop_spec: dict[str, Any],
    dest_path: Path,
    max_width: int = 1400,
    jpeg_quality: int = 85,
) -> str:
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    page_num = int(crop_spec["page"])
    rect = fitz.Rect(*crop_spec["rect"])
    dpi = int(crop_spec.get("dpi", 200))
    page = pdf_doc[page_num - 1]
    pix = page.get_pixmap(dpi=dpi, clip=rect, alpha=False)
    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    if img.width > max_width:
        new_h = int(round(img.height * (max_width / img.width)))
        img = img.resize((max_width, new_h), Image.Resampling.LANCZOS)
    final_path = dest_path.with_suffix(".jpg")
    img.save(final_path, format="JPEG", quality=jpeg_quality, optimize=True, progressive=True)
    return final_path.name


def _parse_patches(patches: dict[str, Any] | None) -> tuple[dict[str, dict[str, Any]], int]:
    by_article: dict[str, dict[str, Any]] = {}
    if not patches:
        return by_article, 0
    if not isinstance(patches, dict):
        raise ValueError("patches.json must be a JSON object with an 'operations' array.")
    allowed_keys = {"issue", "issueId", "operations", "notes"}
    unknown = set(patches.keys()) - allowed_keys
    if unknown:
        raise ValueError(f"Unknown top-level key(s) in patches.json: {sorted(unknown)}. Expected 'operations'.")
    ops = patches.get("operations", [])
    if not isinstance(ops, list):
        raise ValueError("patches.json 'operations' must be a list.")
    for op in ops:
        slug = op.get("article", "*")
        bucket = by_article.setdefault(
            slug,
            {
                "split_paragraph": set(),
                "merge_paragraph": set(),
                "set_heading": {},       # line_id -> level
                "heading_groups": [],    # list of (line_ids, level)
                "join_hyphen": {},       # boundary_id -> keep_hyphen (bool)
                "strip_markers": {},     # line_id -> list[str]
                "set_list_item": {},     # line_id -> "ordered" | "unordered"
            },
        )
        kind = op["op"]
        if kind == "split_paragraph":
            bucket["split_paragraph"].add(op["boundary_id"])
        elif kind == "merge_paragraph":
            bucket["merge_paragraph"].add(op["boundary_id"])
        elif kind == "set_heading":
            level = int(op.get("level", 2))
            if "line_ids" in op:
                bucket["heading_groups"].append((list(op["line_ids"]), level))
            else:
                bucket["set_heading"][op["line_id"]] = level
        elif kind == "join_hyphen":
            bucket["join_hyphen"][op["boundary_id"]] = bool(op.get("keep_hyphen", False))
        elif kind == "strip_marker":
            bucket["strip_markers"].setdefault(op["line_id"], []).append(op["marker"])
        elif kind == "set_list_item":
            bucket["set_list_item"][op["line_id"]] = op.get("list_type", "ordered")
    return by_article, len(ops)


def _merge_article_patches(by_article: dict[str, dict[str, Any]], slug: str) -> dict[str, Any]:
    merged = {
        "split_paragraph": set(),
        "merge_paragraph": set(),
        "set_heading": {},
        "heading_groups": [],
        "join_hyphen": {},
        "strip_markers": {},
        "set_list_item": {},
    }
    for key in ("*", slug):
        b = by_article.get(key)
        if not b:
            continue
        merged["split_paragraph"].update(b["split_paragraph"])
        merged["merge_paragraph"].update(b["merge_paragraph"])
        merged["set_heading"].update(b["set_heading"])
        merged["heading_groups"].extend(b["heading_groups"])
        merged["join_hyphen"].update(b["join_hyphen"])
        for lid, ms in b["strip_markers"].items():
            merged["strip_markers"].setdefault(lid, []).extend(ms)
        merged["set_list_item"].update(b["set_list_item"])
    return merged


def _strip_explicit_markers(
    text: str,
    line_id: str,
    role: str,
    strip_map: dict[str, list[str]],
    removed_log: list[dict[str, str]],
) -> str:
    out = text
    # Custom patch strip markers
    for marker in strip_map.get(line_id, []):
        if marker in out:
            out = out.replace(marker, "", 1)
            removed_log.append({"line_id": line_id, "reason": "patch_strip_marker", "chars": marker})

    # Gallery captions often start with a decorative square bullet "■"
    if role == "caption":
        stripped_l = out.lstrip()
        if stripped_l and stripped_l[0] in DEFAULT_END_MARKERS:
            m = stripped_l[0]
            idx = out.index(m)
            out = out[:idx] + out[idx + 1 :]
            removed_log.append({"line_id": line_id, "reason": "gallery_caption_bullet", "chars": m})

    # End-of-article square marker "■"
    if role in ("body", "lead", "callout", "list_item"):
        stripped_r = out.rstrip()
        if stripped_r and stripped_r[-1] in DEFAULT_END_MARKERS:
            m = stripped_r[-1]
            idx = out.rindex(m)
            out = out[:idx] + out[idx + 1 :]
            removed_log.append({"line_id": line_id, "reason": "article_end_marker", "chars": m})

    return out


def _get_block_lines(block: dict[str, Any], line_indices: list[int] | None) -> list[dict[str, Any]]:
    if line_indices is None:
        return block["lines"]
    return [block["lines"][i] for i in line_indices if 0 <= i < len(block["lines"])]


def _strip_explicit_markers_runs(
    runs: list[tuple[str, bool]],
    line_id: str,
    role: str,
    strip_map: dict[str, list[str]],
    removed_log: list[dict[str, str]],
) -> list[tuple[str, bool]]:
    """Strip explicit patch/gallery/end markers from styled (text, is_bold) runs without losing span styles."""
    out = list(runs)

    def remove_first(marker: str, reason: str) -> None:
        for idx, (txt, bold) in enumerate(out):
            pos = txt.find(marker)
            if pos != -1:
                out[idx] = (txt[:pos] + txt[pos + len(marker) :], bold)
                removed_log.append({"line_id": line_id, "reason": reason, "chars": marker})
                return

    for marker in strip_map.get(line_id, []):
        remove_first(marker, "patch_strip_marker")

    # Gallery captions and unordered list items often start with decorative square/circle/dot bullets
    _bullet_set = DEFAULT_END_MARKERS | {"•", "●"} if role == "unordered_list_item" else DEFAULT_END_MARKERS
    if role in ("caption", "unordered_list_item"):
        for idx, (txt, bold) in enumerate(out):
            stripped_l = txt.lstrip()
            if stripped_l:
                if stripped_l[0] in _bullet_set:
                    m = stripped_l[0]
                    pos = txt.index(m)
                    out[idx] = (txt[:pos] + txt[pos + 1 :], bold)
                    removed_log.append({"line_id": line_id, "reason": "bullet_marker", "chars": m})
                break

    # End-of-article square marker "■"
    if role in _BOLD_ELIGIBLE_ROLES or role == "lead":
        for idx in range(len(out) - 1, -1, -1):
            txt, bold = out[idx]
            stripped_r = txt.rstrip()
            if stripped_r:
                if stripped_r[-1] in DEFAULT_END_MARKERS:
                    m = stripped_r[-1]
                    pos = txt.rindex(m)
                    out[idx] = (txt[:pos] + txt[pos + 1 :], bold)
                    removed_log.append({"line_id": line_id, "reason": "article_end_marker", "chars": m})
                break

    return [(t, b) for t, b in out if t]


def _runs_to_text(runs: list[tuple[str, bool]]) -> str:
    return "".join(t for t, _ in runs)


def _compute_dominant_body_font(items: list[dict[str, Any]], blocks_by_id: dict[str, dict[str, Any]]) -> str:
    counts: dict[str, int] = {}
    for item in items:
        if "block" not in item:
            continue
        role = item.get("role", "body")
        if role not in _BOLD_ELIGIBLE_ROLES:
            continue
        blk = blocks_by_id[item["block"]]
        for ln in _get_block_lines(blk, item.get("lines")):
            for sp in ln.get("spans", []):
                w = len(sp["text"].strip())
                if w > 0:
                    counts[sp["font"]] = counts.get(sp["font"], 0) + w
    if not counts:
        return ""
    return max(counts.items(), key=lambda kv: kv[1])[0]


def _smart_join_runs(
    prev_runs: list[tuple[str, bool]],
    curr_runs: list[tuple[str, bool]],
    keep_hyphen: bool | None = None,
) -> tuple[list[tuple[str, bool]], bool, str]:
    """Join two lines of styled runs using CJK-aware spacing at the seam."""
    # Trim trailing whitespace on prev and leading whitespace on curr
    p = list(prev_runs)
    while p:
        t, b = p[-1]
        rt = t.rstrip()
        if rt:
            p[-1] = (rt, b)
            break
        p.pop()

    c = list(curr_runs)
    while c:
        t, b = c[0]
        lt = t.lstrip()
        if lt:
            c[0] = (lt, b)
            break
        c.pop(0)

    if not p:
        return c, False, ""
    if not c:
        return p, False, ""

    p_last_txt, p_last_bold = p[-1]
    c_first_txt, c_first_bold = c[0]

    joined_seam, was_hyphen, removed_ch = smart_join_texts(p_last_txt, c_first_txt, keep_hyphen=keep_hyphen)
    if was_hyphen and removed_ch == "-":
        # Drop trailing hyphen from previous run while keeping both runs' bold flags intact
        p[-1] = (p_last_txt[:-1], p_last_bold)
        return p + c, True, "-"

    # Detect whether smart_join_texts inserted a space at the seam
    expected_no_space = p_last_txt + c_first_txt
    if joined_seam == expected_no_space:
        return p + c, was_hyphen, removed_ch
    return p + [(" ", p_last_bold and c_first_bold)] + c, was_hyphen, removed_ch


def _format_markdown_lists(
    typed_blocks: list[tuple[str, str]],
    removed_log: list[dict[str, str]],
) -> list[str]:
    """
    Convert explicit list items and sequential Arabic-numbered body paragraphs
    (1, 2, 3, ... with >=2 items) into tight CommonMark Markdown lists.
    """
    out: list[str] = []
    n = len(typed_blocks)
    i = 0

    while i < n:
        role, text = typed_blocks[i]

        # Explicit unordered list items
        if role == "unordered_list_item":
            items: list[str] = []
            while i < n and typed_blocks[i][0] == "unordered_list_item":
                t = typed_blocks[i][1].strip()
                items.append(t if t.startswith("- ") else f"- {t}")
                i += 1
            out.append("\n".join(items))
            continue

        # Explicit ordered list items
        if role == "ordered_list_item":
            items = []
            num_seq = 1
            while i < n and typed_blocks[i][0] == "ordered_list_item":
                t = typed_blocks[i][1].strip()
                m = _NUMBERED_ITEM_RE.match(t)
                if m:
                    num, sep, rest = _format_numbered_item(m)
                    if sep != ".":
                        removed_log.append({"reason": "list_marker_norm", "num": str(num), "from": sep, "to": ".", "chars": sep})
                    items.append(f"{num}. {rest}")
                else:
                    items.append(f"{num_seq}. {t}")
                num_seq += 1
                i += 1
            out.append("\n".join(items))
            continue

        # Auto-detect sequential Arabic-numbered body paragraphs starting at 1 (length >= 2)
        if role == "body":
            m0 = _NUMBERED_ITEM_RE.match(text.strip())
            if m0:
                n0, s0, r0 = _format_numbered_item(m0)
                if n0 == 1:
                    run_items: list[tuple[int, str, str]] = [(1, s0, r0)]
                    j = i + 1
                    expected_num = 2
                    while j < n and typed_blocks[j][0] == "body":
                        mj = _NUMBERED_ITEM_RE.match(typed_blocks[j][1].strip())
                        if mj:
                            nj, sj, rj = _format_numbered_item(mj)
                            if nj == expected_num:
                                run_items.append((expected_num, sj, rj))
                                expected_num += 1
                                j += 1
                                continue
                        break
                    if len(run_items) >= 2:
                        md_items = []
                        for num, sep, rest in run_items:
                            if sep != ".":
                                removed_log.append({"reason": "list_marker_norm", "num": str(num), "from": sep, "to": ".", "chars": sep})
                            md_items.append(f"{num}. {rest}")
                        out.append("\n".join(md_items))
                        i = j
                        continue

        out.append(text)
        i += 1

    return out


def _assemble_text_items(
    items: list[dict[str, Any]],
    blocks_by_id: dict[str, dict[str, Any]],
    patches: dict[str, Any],
    article_slug: str,
    review_queue: list[dict[str, Any]],
    removed_log: list[dict[str, str]],
) -> tuple[list[str], str | None]:
    """
    Assemble ordered text flow entries (plus bio collection) into Markdown blocks.
    Returns (markdown_paragraphs, author_bio_text).
    """
    dominant_body_font = _compute_dominant_body_font(items, blocks_by_id)

    # Map any multi-line heading groups so those lines are merged into a single heading
    heading_group_head: dict[str, tuple[list[str], int]] = {}
    heading_group_tail: set[str] = set()
    for line_ids, level in patches["heading_groups"]:
        if not line_ids:
            continue
        heading_group_head[line_ids[0]] = (line_ids, level)
        for lid in line_ids[1:]:
            heading_group_tail.add(lid)

    # Flatten lines with role + styled runs + block metrics
    stream: list[dict[str, Any]] = []
    bio_lines: list[dict[str, Any]] = []
    pending_dropcap = ""

    block_metrics_cache: dict[str, dict[str, float]] = {}

    for item in items:
        if "block" not in item:
            stream.append({"__kind__": "image_md", "md": item["md"]})
            continue
        bid = item["block"]
        blk = blocks_by_id[bid]
        role = item.get("role", "body")
        level = int(item.get("level", 2))
        metrics = block_metrics_cache.setdefault(bid, _block_metrics(blk))
        selected = _get_block_lines(blk, item.get("lines"))

        for ln in selected:
            lid = ln["id"]
            if lid in patches["set_list_item"]:
                eff_role = (
                    "unordered_list_item"
                    if patches["set_list_item"][lid] == "unordered"
                    else "ordered_list_item"
                )
            else:
                eff_role = role

            enable_bold = eff_role in _BOLD_ELIGIBLE_ROLES
            raw_runs: list[tuple[str, bool]] = []
            for sp in ln.get("spans", []):
                sp_text = sp.get("text", "")
                if not sp_text:
                    continue
                sp_bold = enable_bold and is_bold_font(sp["font"], sp["flags"]) and sp["font"] != dominant_body_font
                raw_runs.append((sp_text, sp_bold))

            cleaned_runs = _strip_explicit_markers_runs(
                raw_runs, lid, eff_role, patches["strip_markers"], removed_log
            )
            raw_text = _runs_to_text(cleaned_runs)

            if eff_role == "dropcap":
                pending_dropcap += raw_text.strip()
                continue
            if eff_role == "bio":
                bio_lines.append({"line": ln, "text": raw_text, "block": blk, "metrics": metrics})
                continue

            if pending_dropcap:
                if cleaned_runs:
                    ft, fb = cleaned_runs[0]
                    cleaned_runs[0] = (pending_dropcap + ft.lstrip(), fb)
                else:
                    cleaned_runs = [(pending_dropcap, False)]
                raw_text = _runs_to_text(cleaned_runs)
                pending_dropcap = ""
                had_dropcap = True
            else:
                had_dropcap = False

            size, is_bold, color = _line_style(ln)
            stream.append(
                {
                    "__kind__": "line",
                    "line": ln,
                    "text": raw_text,
                    "runs": cleaned_runs,
                    "role": eff_role,
                    "level": level,
                    "block": blk,
                    "metrics": metrics,
                    "size": size,
                    "is_bold": is_bold,
                    "color": color,
                    "had_dropcap": had_dropcap,
                }
            )

    if pending_dropcap:
        stream.append({"__kind__": "raw_para", "text": pending_dropcap})

    # Convert line stream into typed Markdown blocks
    typed_blocks: list[tuple[str, str]] = []
    current_runs: list[tuple[str, bool]] | None = None
    current_role: str | None = None
    prev_entry: dict[str, Any] | None = None

    def flush_para() -> None:
        nonlocal current_runs, current_role
        if current_runs is None:
            return
        text = format_styled_runs(current_runs).strip()
        if text:
            if current_role in ("callout", "footnote"):
                typed_blocks.append((current_role, f"> {text}"))
            else:
                typed_blocks.append((current_role or "body", text))
        current_runs = None
        current_role = None

    # Pre-index line text by id for heading groups
    line_text_by_id: dict[str, str] = {}
    for entry in stream:
        if entry["__kind__"] == "line":
            line_text_by_id[entry["line"]["id"]] = entry["text"]

    i = 0
    while i < len(stream):
        entry = stream[i]
        kind = entry["__kind__"]

        if kind == "image_md":
            flush_para()
            typed_blocks.append(("image", entry["md"]))
            prev_entry = None
            i += 1
            continue

        if kind == "raw_para":
            flush_para()
            typed_blocks.append(("body", entry["text"]))
            prev_entry = None
            i += 1
            continue

        ln = entry["line"]
        lid = ln["id"]
        role = entry["role"]
        text = entry["text"].strip()

        if lid in heading_group_tail:
            i += 1
            continue

        if lid in heading_group_head:
            flush_para()
            g_ids, g_level = heading_group_head[lid]
            merged_heading = ""
            for gid in g_ids:
                piece = line_text_by_id.get(gid, "").strip()
                if not merged_heading:
                    merged_heading = piece
                else:
                    merged_heading, _, rem = smart_join_texts(merged_heading, piece)
                    if rem:
                        removed_log.append({"line_id": gid, "reason": "hyphen_join", "chars": rem})
            typed_blocks.append(("heading", f"{'#' * g_level} {merged_heading}"))
            prev_entry = entry
            i += 1
            continue

        if lid in patches["set_heading"]:
            flush_para()
            h_level = patches["set_heading"][lid]
            typed_blocks.append(("heading", f"{'#' * h_level} {text}"))
            prev_entry = entry
            i += 1
            continue

        if role in ("heading", "subheading"):
            h_level = entry["level"] if role == "heading" else max(3, entry["level"])
            merged_heading = text
            j = i + 1
            while j < len(stream):
                nxt = stream[j]
                if (
                    nxt["__kind__"] == "line"
                    and nxt["role"] == role
                    and nxt["block"]["id"] == entry["block"]["id"]
                    and nxt["line"]["id"] not in patches["set_heading"]
                    and nxt["line"]["id"] not in heading_group_head
                ):
                    gap = nxt["line"]["bbox"][1] - stream[j - 1]["line"]["bbox"][3]
                    if gap <= entry["metrics"]["median_h"] * 0.9:
                        merged_heading, _, rem = smart_join_texts(merged_heading, nxt["text"].strip())
                        if rem:
                            removed_log.append({"line_id": nxt["line"]["id"], "reason": "hyphen_join", "chars": rem})
                        j += 1
                        continue
                break
            flush_para()
            typed_blocks.append(("heading", f"{'#' * h_level} {merged_heading}"))
            prev_entry = stream[j - 1]
            i = j
            continue

        # Check for RTL / replacement characters
        if "\ufffd" in text:
            review_queue.append(
                {
                    "article": article_slug,
                    "type": "replacement_char",
                    "line_id": lid,
                    "text": text,
                }
            )
        elif has_rtl(text):
            review_queue.append(
                {
                    "article": article_slug,
                    "type": "rtl_span",
                    "line_id": lid,
                    "text": text,
                }
            )

        # Decide whether to start a new paragraph before this line
        is_break = False
        if current_runs is None:
            is_break = True
        elif prev_entry is not None:
            boundary_id = f"{prev_entry['line']['id']}->{lid}"
            prev_ln = prev_entry["line"]
            prev_text = prev_entry["text"].strip()
            prev_m = prev_entry["metrics"]
            curr_m = entry["metrics"]

            if prev_entry["role"] in ("heading", "subheading"):
                is_break = True
            elif boundary_id in patches["split_paragraph"]:
                is_break = True
            elif boundary_id in patches["merge_paragraph"]:
                is_break = False
            elif prev_entry["role"] != role:
                is_break = True
            else:
                same_block = prev_entry["block"]["id"] == entry["block"]["id"]
                same_baseline = (
                    same_block
                    and abs(ln["bbox"][1] - prev_ln["bbox"][1]) <= 3.0
                    and ln["bbox"][0] >= prev_ln["bbox"][2] - 2.0
                )
                curr_indent = ln["bbox"][0] - curr_m["col_left"]
                prev_right_gap = prev_m["col_right"] - prev_ln["bbox"][2]
                vert_gap = ln["bbox"][1] - prev_ln["bbox"][3]

                curr_size = entry["size"] or curr_m["body_size"]
                prev_size = prev_entry["size"] or prev_m["body_size"]

                looks_indented = (
                    not same_baseline
                    and not prev_entry.get("had_dropcap", False)
                    and curr_indent >= 1.1 * curr_size
                )
                looks_big_gap = (
                    same_block
                    and not same_baseline
                    and vert_gap > max(curr_m["median_gap"] * 1.45, curr_m["median_h"] * 0.45)
                )
                looks_short_terminal = (
                    not same_baseline
                    and bool(prev_text)
                    and prev_text[-1] in TERMINAL_PUNCT
                    and prev_right_gap >= 1.5 * prev_size
                )
                looks_style_heading = (
                    not same_baseline
                    and entry["is_bold"]
                    and not prev_entry["is_bold"]
                    and len(text) <= 32
                    and (
                        entry["size"] >= prev_entry["size"] + 0.8
                        or (entry["color"] != prev_entry["color"] and entry["color"] != "#000000")
                    )
                )

                if looks_style_heading:
                    review_queue.append(
                        {
                            "article": article_slug,
                            "type": "possible_heading",
                            "boundary_id": boundary_id,
                            "line_id": lid,
                            "prev_tail": prev_text[-35:],
                            "curr_head": text[:45],
                            "size": round(entry["size"], 1),
                            "color": entry["color"],
                        }
                    )
                    is_break = True
                elif looks_indented or looks_big_gap or looks_short_terminal:
                    is_break = True
                else:
                    if bool(prev_text) and prev_text[-1] in SOFT_TERMINAL_PUNCT and not looks_indented:
                        review_queue.append(
                            {
                                "article": article_slug,
                                "type": "ambiguous_break",
                                "boundary_id": boundary_id,
                                "cross_block": not same_block,
                                "prev_tail": prev_text[-35:],
                                "curr_head": text[:35],
                                "prev_right_gap": round(prev_right_gap, 1),
                                "curr_indent": round(curr_indent, 1),
                            }
                        )

        if is_break:
            flush_para()
            current_runs = list(entry["runs"])
            current_role = role
        else:
            boundary_id = f"{prev_entry['line']['id']}->{lid}"
            keep_h = patches["join_hyphen"].get(boundary_id)
            joined_runs, was_hyphen, removed_ch = _smart_join_runs(
                current_runs, entry["runs"], keep_hyphen=keep_h
            )
            if was_hyphen and boundary_id not in patches["join_hyphen"]:
                review_queue.append(
                    {
                        "article": article_slug,
                        "type": "hyphen_wrap",
                        "boundary_id": boundary_id,
                        "prev_tail": _runs_to_text(current_runs)[-30:],
                        "curr_head": text[:30],
                        "default_keep_hyphen": not bool(removed_ch),
                    }
                )
            if removed_ch:
                removed_log.append(
                    {
                        "line_id": prev_entry["line"]["id"],
                        "boundary_id": boundary_id,
                        "reason": "hyphen_join",
                        "chars": removed_ch,
                    }
                )
            current_runs = joined_runs

        prev_entry = entry
        i += 1

    flush_para()

    md_blocks = _format_markdown_lists(typed_blocks, removed_log)

    # Assemble bio text deterministically
    bio_text: str | None = None
    if bio_lines:
        acc = ""
        prev_bio_lid = ""
        for entry in bio_lines:
            piece = entry["text"].strip()
            if not acc:
                acc = piece
            else:
                acc, _, rem = smart_join_texts(acc, piece)
                if rem:
                    removed_log.append({"line_id": prev_bio_lid, "reason": "hyphen_join", "chars": rem})
            prev_bio_lid = entry["line"]["id"]
        bio_text = acc

    return md_blocks, bio_text


def _assemble_gallery_items(
    flow: list[dict[str, Any]],
    blocks_by_id: dict[str, dict[str, Any]],
    images_by_id: dict[str, dict[str, Any]],
    raw_images_dir: Path,
    out_images_dir: Path,
    issue_id: str,
    order: int,
    pdf_doc: fitz.Document,
    patches: dict[str, Any],
    removed_log: list[dict[str, str]],
    referenced_images: set[str],
) -> tuple[list[dict[str, str]], list[str]]:
    gallery_meta: list[dict[str, str]] = []
    md_blocks: list[str] = []
    photo_idx = 0

    for item in flow:
        if "image" in item or "page_crop" in item:
            photo_idx += 1
            base_name = Path(item["filename"]).stem if item.get("filename") else f"{order:02d}-photo-{photo_idx:02d}"
            dest_stem = out_images_dir / base_name
            if "image" in item:
                im_rec = images_by_id[item["image"]]
                out_name = _export_optimized_image(raw_images_dir / im_rec["filename"], dest_stem)
            else:
                out_name = _render_page_crop(pdf_doc, item["page_crop"], dest_stem)
            web_path = f"/images/newsletters/{issue_id}/{out_name}"
            referenced_images.add(out_name)

            caption = ""
            if item.get("caption_block"):
                blk = blocks_by_id[item["caption_block"]]
                pieces = []
                for ln in _get_block_lines(blk, item.get("lines")):
                    t = _strip_explicit_markers(ln["text"], ln["id"], "caption", patches["strip_markers"], removed_log).strip()
                    if t:
                        pieces.append(t)
                acc = ""
                for p in pieces:
                    if not acc:
                        acc = p
                    else:
                        acc, _, rem = smart_join_texts(acc, p)
                        if rem:
                            removed_log.append({"line_id": blk["id"], "reason": "hyphen_join", "chars": rem})
                caption = acc

            alt = item.get("alt") or caption or f"Photo {photo_idx}"
            entry = {"src": web_path, "alt": alt}
            if caption:
                entry["caption"] = caption
            gallery_meta.append(entry)
            md_blocks.append(f"![{alt}]({web_path})")
            if caption:
                md_blocks.append(caption)
    return gallery_meta, md_blocks


def run_assembly(
    manifest_path: Path,
    patches_path: Path | None,
    work_dir: Path,
    out_content_root: Path,
    out_images_root: Path,
) -> dict[str, Any]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    issue_id = manifest["issueId"]
    issue_work_dir = work_dir / issue_id
    raw_layout = json.loads((issue_work_dir / "raw_layout.json").read_text(encoding="utf-8"))
    raw_images_dir = issue_work_dir / "images_raw"
    blocks_by_id, lines_by_id, images_by_id = _index_raw_layout(raw_layout)

    patches_data = json.loads(patches_path.read_text(encoding="utf-8")) if patches_path and patches_path.exists() else None
    patches_by_article, patch_count = _parse_patches(patches_data)

    out_content_dir = out_content_root / issue_id
    out_images_dir = out_images_root / issue_id
    out_content_dir.mkdir(parents=True, exist_ok=True)
    out_images_dir.mkdir(parents=True, exist_ok=True)

    # Clear previously generated article markdown files in this issue folder
    for old_md in out_content_dir.glob("*.md"):
        old_md.unlink()

    pdf_path = Path(raw_layout["pdf"])
    pdf_doc = fitz.open(str(pdf_path))

    referenced_images: set[str] = set()
    review_queue: list[dict[str, Any]] = []
    removed_markers_by_article: dict[str, list[dict[str, str]]] = {}
    generated_articles: list[dict[str, Any]] = []

    for art in manifest["articles"]:
        order = int(art["order"])
        slug = art["slug"]
        art_type = art.get("type", "article")
        art_patches = _merge_article_patches(patches_by_article, slug)
        removed_log: list[dict[str, str]] = []
        removed_markers_by_article[slug] = removed_log

        # Export hero image if specified
        hero_web_path: str | None = None
        hero_alt: str | None = None
        if art.get("heroImage"):
            h_spec = art["heroImage"]
            if isinstance(h_spec, str):
                hero_web_path = h_spec
            else:
                base_name = Path(h_spec["filename"]).stem if h_spec.get("filename") else f"{order:02d}-hero"
                dest_stem = out_images_dir / base_name
                if "image" in h_spec:
                    im_rec = images_by_id[h_spec["image"]]
                    out_name = _export_optimized_image(raw_images_dir / im_rec["filename"], dest_stem)
                elif "page_crop" in h_spec:
                    out_name = _render_page_crop(pdf_doc, h_spec["page_crop"], dest_stem)
                else:
                    raise ValueError(f"Unsupported heroImage spec in {slug}: {h_spec}")
                hero_web_path = f"/images/newsletters/{issue_id}/{out_name}"
                hero_alt = h_spec.get("alt")
                referenced_images.add(out_name)

        # Resolve excerpt deterministically from block if excerptBlock given
        excerpt: str | None = art.get("excerpt")
        if art.get("excerptBlock"):
            eblk = blocks_by_id[art["excerptBlock"]]
            acc = ""
            for ln in eblk["lines"]:
                p = ln["text"].strip()
                if not acc:
                    acc = p
                else:
                    acc, _, _ = smart_join_texts(acc, p)
            excerpt = acc

        gallery_meta: list[dict[str, str]] = []
        author_bio: str | None = None
        if art_type == "gallery":
            gallery_meta, md_blocks = _assemble_gallery_items(
                art["flow"],
                blocks_by_id,
                images_by_id,
                raw_images_dir,
                out_images_dir,
                issue_id,
                order,
                pdf_doc,
                art_patches,
                removed_log,
                referenced_images,
            )
        else:
            resolved_flow: list[dict[str, Any]] = []
            inline_idx = 0
            for item in art["flow"]:
                if "image" in item or "page_crop" in item:
                    inline_idx += 1
                    base_name = Path(item["filename"]).stem if item.get("filename") else f"{order:02d}-fig-{inline_idx:02d}"
                    dest_stem = out_images_dir / base_name
                    if "image" in item:
                        im_rec = images_by_id[item["image"]]
                        out_name = _export_optimized_image(raw_images_dir / im_rec["filename"], dest_stem)
                    else:
                        out_name = _render_page_crop(pdf_doc, item["page_crop"], dest_stem)
                    web_path = f"/images/newsletters/{issue_id}/{out_name}"
                    referenced_images.add(out_name)
                    alt = item.get("alt") or f"Figure {inline_idx}"
                    resolved_flow.append({"md": f"![{alt}]({web_path})"})
                    if item.get("caption_block"):
                        resolved_flow.append({"block": item["caption_block"], "role": "caption"})
                else:
                    resolved_flow.append(item)

            md_blocks, author_bio = _assemble_text_items(
                resolved_flow,
                blocks_by_id,
                art_patches,
                slug,
                review_queue,
                removed_log,
            )

        # Build YAML frontmatter cleanly
        fm: dict[str, Any] = {
            "title": art["title"],
        }
        if art.get("subtitle"):
            fm["subtitle"] = art["subtitle"]
        fm["issue"] = issue_id
        fm["order"] = order
        if art.get("category"):
            fm["category"] = art["category"]
        fm["type"] = art_type
        for field in ("authors", "speakers", "translators", "editors"):
            if art.get(field):
                fm[field] = art[field]
        if author_bio:
            fm["authorBio"] = author_bio
        fm["pages"] = art["pages"]
        if hero_web_path:
            fm["heroImage"] = hero_web_path
        if hero_alt:
            fm["heroAlt"] = hero_alt
        if excerpt:
            fm["excerpt"] = excerpt
        if gallery_meta:
            fm["gallery"] = gallery_meta

        fm_yaml = yaml.safe_dump(fm, allow_unicode=True, sort_keys=False, width=1000).strip()
        body_md = "\n\n".join(md_blocks).strip()
        out_md_path = out_content_dir / f"{order:02d}-{slug}.md"
        out_md_path.write_text(f"---\n{fm_yaml}\n---\n\n{body_md}\n", encoding="utf-8")

        generated_articles.append(
            {
                "slug": slug,
                "order": order,
                "path": str(out_md_path),
                "body_md": body_md,
                "author_bio": author_bio,
                "type": art_type,
            }
        )

    # Remove unreferenced images left over in out_images_dir
    for existing in list(out_images_dir.iterdir()):
        if existing.is_file() and existing.name not in referenced_images:
            existing.unlink()

    # Build issue.yml
    issue_yml_data: dict[str, Any] = {
        "issueId": issue_id,
        "year": int(manifest["year"]),
        "issueNumber": int(manifest["issueNumber"]),
        "publishDate": manifest["publishDate"],
        "chineseDate": manifest["chineseDate"],
        "title": manifest["title"],
        "pdf": manifest["pdf"],
        "coverImage": manifest["coverImage"],
    }
    if manifest.get("financialReport"):
        fr = {k: v for k, v in manifest["financialReport"].items() if k != "sourceBlocks"}
        issue_yml_data["financialReport"] = fr
    if manifest.get("boardOfDirectors"):
        issue_yml_data["boardOfDirectors"] = manifest["boardOfDirectors"]

    issue_yml_path = out_content_dir / "issue.yml"
    issue_yml_path.write_text(
        yaml.safe_dump(issue_yml_data, allow_unicode=True, sort_keys=False, width=1000),
        encoding="utf-8",
    )

    review_path = issue_work_dir / "review_queue.json"
    review_path.write_text(
        json.dumps(
            {
                "issue": issue_id,
                "count": len(review_queue),
                "items": review_queue,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    return {
        "issue_id": issue_id,
        "manifest": manifest,
        "raw_layout": raw_layout,
        "blocks_by_id": blocks_by_id,
        "out_content_dir": out_content_dir,
        "out_images_dir": out_images_dir,
        "issue_yml_path": issue_yml_path,
        "generated_articles": generated_articles,
        "referenced_images": referenced_images,
        "review_queue": review_queue,
        "removed_markers_by_article": removed_markers_by_article,
        "patch_count": patch_count,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Pass 3: Assemble newsletter Markdown and images from manifest.json.")
    parser.add_argument("manifest_path", help="Path to manifests/<issue>/manifest.json")
    parser.add_argument("--patches", default=None, help="Optional path to patches.json")
    parser.add_argument("--work-dir", default="tools/newsletter-parser/work")
    parser.add_argument("--out-content", default="src/content/newsletters")
    parser.add_argument("--out-images", default="public/images/newsletters")
    args = parser.parse_args()

    res = run_assembly(
        Path(args.manifest_path).resolve(),
        Path(args.patches).resolve() if args.patches else None,
        Path(args.work_dir).resolve(),
        Path(args.out_content).resolve(),
        Path(args.out_images).resolve(),
    )
    print(f"Assembled {len(res['generated_articles'])} articles for {res['issue_id']}")
    print(f"  content dir:  {res['out_content_dir']}")
    print(f"  images dir:   {res['out_images_dir']} ({len(res['referenced_images'])} images)")
    print(f"  review queue: {len(res['review_queue'])} flagged item(s)")


if __name__ == "__main__":
    main()
