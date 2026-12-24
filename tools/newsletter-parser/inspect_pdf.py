"""Pass 1: CropBox-clipped PDF inspection, column-aware block splitting, SMask image extraction, and Set-of-Marks page rendering."""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

import pymupdf as fitz
from PIL import Image, ImageDraw, ImageFont

from common import infer_issue_id, is_bold_font, make_preview, rgb_int_to_hex


def _line_bbox_valid(bbox: list[float]) -> bool:
    return bbox[2] > bbox[0] and bbox[3] > bbox[1]


def _y_overlap(a: list[float], b: list[float]) -> float:
    return max(0.0, min(a[3], b[3]) - max(a[1], b[1]))


def _x_gap(a: list[float], b: list[float]) -> float:
    return max(0.0, max(a[0], b[0]) - min(a[2], b[2]))


def _split_block_into_columns(raw_lines: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """
    Split a PyMuPDF text block into column-local sub-blocks when lines overlap
    vertically (y_overlap > 0.45 * min(h1, h2)) while separated horizontally (x_gap > 4.0).
    Uses union-find on lines that share vertical column occupancy without colliding side-by-side.
    """
    if len(raw_lines) <= 1:
        return [raw_lines] if raw_lines else []

    n = len(raw_lines)
    # Quick check: are there any side-by-side line pairs?
    has_side_by_side = False
    for i in range(n):
        bi = raw_lines[i]["bbox"]
        hi = max(0.1, bi[3] - bi[1])
        for j in range(i + 1, n):
            bj = raw_lines[j]["bbox"]
            hj = max(0.1, bj[3] - bj[1])
            if _y_overlap(bi, bj) > 0.45 * min(hi, hj) and _x_gap(bi, bj) > 4.0:
                has_side_by_side = True
                break
        if has_side_by_side:
            break

    if not has_side_by_side:
        return [sorted(raw_lines, key=lambda l: (l["bbox"][1], l["bbox"][0]))]

    # Cluster lines by horizontal center / overlap into column groups.
    # Start by sorting lines left-to-right by x0.
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for i in range(n):
        bi = raw_lines[i]["bbox"]
        hi = max(0.1, bi[3] - bi[1])
        wi = max(0.1, bi[2] - bi[0])
        for j in range(i + 1, n):
            bj = raw_lines[j]["bbox"]
            hj = max(0.1, bj[3] - bj[1])
            wj = max(0.1, bj[2] - bj[0])
            # Never merge two side-by-side lines
            if _y_overlap(bi, bj) > 0.45 * min(hi, hj) and _x_gap(bi, bj) > 4.0:
                continue
            # Merge lines that overlap significantly in x and are reasonably close in y
            x_ov = max(0.0, min(bi[2], bj[2]) - max(bi[0], bj[0]))
            y_gap = max(0.0, max(bi[1], bj[1]) - min(bi[3], bj[3]))
            if x_ov > 0.35 * min(wi, wj) and y_gap <= max(hi, hj) * 2.5:
                union(i, j)

    groups: dict[int, list[dict[str, Any]]] = {}
    for i, line in enumerate(raw_lines):
        groups.setdefault(find(i), []).append(line)

    result = []
    for grp in groups.values():
        grp.sort(key=lambda l: (l["bbox"][1], l["bbox"][0]))
        result.append(grp)
    # Sort column sub-blocks top-to-bottom bands, then left-to-right
    result.sort(key=lambda g: (round(g[0]["bbox"][1] / 20.0), g[0]["bbox"][0]))
    return result


def _compute_union_bbox(items: list[dict[str, Any]]) -> list[float]:
    return [
        round(min(it["bbox"][0] for it in items), 2),
        round(min(it["bbox"][1] for it in items), 2),
        round(max(it["bbox"][2] for it in items), 2),
        round(max(it["bbox"][3] for it in items), 2),
    ]


def _extract_block_style(lines: list[dict[str, Any]]) -> tuple[str, float, bool, str]:
    font_weights: Counter[str] = Counter()
    size_weights: Counter[float] = Counter()
    color_weights: Counter[str] = Counter()
    bold_chars = 0
    total_chars = 0

    for line in lines:
        for sp in line["spans"]:
            t = sp["text"].strip()
            w = len(t)
            if w == 0:
                continue
            font_weights[sp["font"]] += w
            size_weights[round(sp["size"], 1)] += w
            color_weights[sp["color"]] += w
            is_span_bold = is_bold_font(sp["font"], sp["flags"])
            if is_span_bold:
                bold_chars += w
            total_chars += w

    dom_font = font_weights.most_common(1)[0][0] if font_weights else ""
    dom_size = size_weights.most_common(1)[0][0] if size_weights else 0.0
    dom_color = color_weights.most_common(1)[0][0] if color_weights else "#000000"
    is_bold = total_chars > 0 and (bold_chars / total_chars) >= 0.5
    return dom_font, dom_size, is_bold, dom_color


def _load_badge_font(size: int = 13) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    candidates = [
        "/System/Library/Fonts/Helvetica.ttc",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def _save_pixmap_image(doc: fitz.Document, xref: int, out_stem: Path) -> tuple[str, int, int, str] | None:
    """
    Extract an embedded PDF image with SMask alpha compositing and CMYK->RGB conversion.
    Returns (filename, pixel_w, pixel_h, md5_hash) or None if extraction fails.
    """
    try:
        base_pix = fitz.Pixmap(doc, xref)
    except Exception:
        return None

    # Check if this image has an SMask
    smask_xref = 0
    try:
        smask_val = doc.xref_get_key(xref, "SMask")
        if smask_val[0] == "xref":
            smask_xref = int(smask_val[1].split()[0])
    except Exception:
        smask_xref = 0

    try:
        if smask_xref > 0:
            mask_pix = fitz.Pixmap(doc, smask_xref)
            if base_pix.colorspace is None or base_pix.colorspace.n != 3:
                base_pix = fitz.Pixmap(fitz.csRGB, base_pix)
            if base_pix.alpha:
                base_pix = fitz.Pixmap(base_pix, 0)  # drop existing alpha before applying smask
            if mask_pix.colorspace and mask_pix.colorspace.n > 1:
                mask_pix = fitz.Pixmap(fitz.csGRAY, mask_pix)
            if mask_pix.width == base_pix.width and mask_pix.height == base_pix.height:
                pix = fitz.Pixmap(base_pix, mask_pix)
            else:
                pix = base_pix
        else:
            pix = base_pix

        if pix.colorspace is None or (pix.colorspace.n not in (1, 3)):
            pix = fitz.Pixmap(fitz.csRGB, pix)
        elif pix.colorspace.n == 4:  # CMYK
            pix = fitz.Pixmap(fitz.csRGB, pix)

        # Convert grayscale+alpha or grayscale to RGB if needed
        if pix.colorspace.n == 1 and not pix.alpha:
            pix = fitz.Pixmap(fitz.csRGB, pix)
        elif pix.colorspace.n == 1 and pix.alpha:
            pix = fitz.Pixmap(fitz.csRGB, pix)

        digest = hashlib.md5(pix.samples).hexdigest()
        w, h = pix.width, pix.height

        if pix.alpha:
            out_path = out_stem.with_suffix(".png")
            pix.save(str(out_path))
        else:
            out_path = out_stem.with_suffix(".jpg")
            img = Image.frombytes("RGB", (w, h), pix.samples)
            img.save(out_path, format="JPEG", quality=92)
        return out_path.name, w, h, digest
    except Exception:
        return None


def _draw_annotations(
    page: fitz.Page,
    blocks: list[dict[str, Any]],
    images: list[dict[str, Any]],
    out_path: Path,
    dpi: int,
) -> None:
    scale = dpi / 72.0
    crop = page.cropbox
    pix = page.get_pixmap(dpi=dpi, clip=crop, alpha=False)
    img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    draw = ImageDraw.Draw(img, "RGBA")
    font = _load_badge_font(12)

    def to_px(bbox: list[float]) -> tuple[float, float, float, float]:
        return (
            (bbox[0] - crop.x0) * scale,
            (bbox[1] - crop.y0) * scale,
            (bbox[2] - crop.x0) * scale,
            (bbox[3] - crop.y0) * scale,
        )

    def draw_badge(x: float, y: float, text: str, bg: tuple[int, int, int, int]) -> None:
        tb = draw.textbbox((0, 0), text, font=font)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
        bx = max(0, min(img.width - tw - 6, x))
        by = max(0, min(img.height - th - 4, y))
        draw.rectangle([bx, by, bx + tw + 6, by + th + 4], fill=bg)
        draw.text((bx + 3, by + 1), text, fill=(255, 255, 255, 255), font=font)

    # Draw candidate images first (green)
    for im in images:
        if "full_page_bg" in im["flags"] or "tiny" in im["flags"]:
            continue
        x0, y0, x1, y1 = to_px(im["bbox"])
        draw.rectangle([x0, y0, x1, y1], outline=(0, 160, 70, 220), width=2)
        draw_badge(x0, max(0, y0 - 15), im["id"], (0, 130, 55, 220))

    # Draw text blocks (blue for body, red for large/bold headings)
    for blk in blocks:
        x0, y0, x1, y1 = to_px(blk["bbox"])
        is_display = blk["dominant_size"] >= 14 or blk["is_bold"]
        outline = (210, 45, 45, 220) if is_display else (30, 90, 220, 210)
        fill = (210, 45, 45, 220) if is_display else (25, 75, 195, 215)
        draw.rectangle([x0, y0, x1, y1], outline=outline, width=2)
        draw_badge(x0, y0, blk["id"], fill)

    img.save(out_path, format="PNG")


def inspect_pdf(pdf_path: Path, issue_id: str, work_dir: Path, dpi: int) -> None:
    issue_dir = work_dir / issue_id
    annotated_dir = issue_dir / "pages_annotated"
    images_dir = issue_dir / "images_raw"
    annotated_dir.mkdir(parents=True, exist_ok=True)
    images_dir.mkdir(parents=True, exist_ok=True)

    # Clear previous annotated PNGs / extracted raw images for cleanliness
    for old in annotated_dir.glob("*.png"):
        old.unlink()
    for old in images_dir.glob("*"):
        if old.is_file():
            old.unlink()

    doc = fitz.open(str(pdf_path))
    num_pages = len(doc)

    # First pass across all pages: count how many pages each xref appears on + identify SMask xrefs
    xref_pages: dict[int, set[int]] = {}
    smask_xrefs: set[int] = set()
    for page_idx in range(num_pages):
        page = doc[page_idx]
        for info in page.get_image_info(xrefs=True):
            xref = info.get("xref", 0)
            if not xref:
                continue
            xref_pages.setdefault(xref, set()).add(page_idx + 1)
            try:
                sv = doc.xref_get_key(xref, "SMask")
                if sv[0] == "xref":
                    smask_xrefs.add(int(sv[1].split()[0]))
            except Exception:
                pass

    raw_pages: list[dict[str, Any]] = []
    summary_pages: list[dict[str, Any]] = []

    for page_idx in range(num_pages):
        page_num = page_idx + 1
        page = doc[page_idx]
        crop = page.cropbox
        page_w = round(crop.width, 2)
        page_h = round(crop.height, 2)
        page_area = max(1.0, crop.width * crop.height)

        text_dict = page.get_text(
            "dict",
            clip=crop,
            flags=fitz.TEXT_PRESERVE_LIGATURES | fitz.TEXT_PRESERVE_WHITESPACE,
        )

        # Gather sub-blocks (after splitting side-by-side columns inside PyMuPDF blocks)
        raw_subblocks: list[list[dict[str, Any]]] = []
        for b in text_dict.get("blocks", []):
            if b.get("type") != 0:
                continue
            parsed_lines: list[dict[str, Any]] = []
            for ln in b.get("lines", []):
                spans_out: list[dict[str, Any]] = []
                text_parts: list[str] = []
                for sp in ln.get("spans", []):
                    t = sp.get("text", "")
                    if not t:
                        continue
                    sb = [round(v, 2) for v in sp["bbox"]]
                    spans_out.append(
                        {
                            "text": t,
                            "font": sp.get("font", ""),
                            "size": round(float(sp.get("size", 0.0)), 2),
                            "flags": int(sp.get("flags", 0)),
                            "color": rgb_int_to_hex(int(sp.get("color", 0))),
                            "bbox": sb,
                        }
                    )
                    text_parts.append(t)
                full_text = "".join(text_parts)
                if not full_text.strip():
                    continue
                lb = [round(v, 2) for v in ln["bbox"]]
                if not _line_bbox_valid(lb):
                    continue
                parsed_lines.append(
                    {
                        "bbox": lb,
                        "text": full_text,
                        "spans": spans_out,
                    }
                )
            for grp in _split_block_into_columns(parsed_lines):
                if grp:
                    raw_subblocks.append(grp)

        # Order sub-blocks cleanly: coarse vertical band then left-to-right x0
        def sort_key(grp: list[dict[str, Any]]) -> tuple[float, float]:
            bb = _compute_union_bbox(grp)
            return (round(bb[1] / 12.0), bb[0])

        raw_subblocks.sort(key=sort_key)

        blocks_out: list[dict[str, Any]] = []
        summary_blocks: list[dict[str, Any]] = []
        for b_idx, grp in enumerate(raw_subblocks, start=1):
            bid = f"p{page_num}_b{b_idx:02d}"
            lines_out: list[dict[str, Any]] = []
            for l_idx, ln in enumerate(grp):
                lines_out.append(
                    {
                        "id": f"{bid}_l{l_idx:02d}",
                        "bbox": ln["bbox"],
                        "text": ln["text"],
                        "spans": ln["spans"],
                    }
                )
            dom_font, dom_size, is_bold, dom_color = _extract_block_style(lines_out)
            union_bb = _compute_union_bbox(lines_out)
            joined_preview_text = " ".join(l["text"].strip() for l in lines_out)
            char_count = sum(len(l["text"].strip()) for l in lines_out)
            bold_states = {
                is_bold_font(sp["font"], sp["flags"])
                for l in lines_out
                for sp in l["spans"]
                if sp["text"].strip()
            }
            has_inline_bold = len(bold_states) > 1

            blocks_out.append(
                {
                    "id": bid,
                    "page": page_num,
                    "bbox": union_bb,
                    "dominant_font": dom_font,
                    "dominant_size": dom_size,
                    "is_bold": is_bold,
                    "dominant_color": dom_color,
                    "char_count": char_count,
                    "lines": lines_out,
                }
            )
            sum_entry = {
                "id": bid,
                "bbox": [int(round(v)) for v in union_bb],
                "size": dom_size,
                "bold": is_bold,
                "color": dom_color,
                "chars": char_count,
                "lines": len(lines_out),
                "preview": make_preview(joined_preview_text),
            }
            if has_inline_bold:
                sum_entry["has_inline_bold"] = True
            summary_blocks.append(sum_entry)

        # Extract embedded images on this page
        images_out: list[dict[str, Any]] = []
        summary_images: list[dict[str, Any]] = []
        seen_xref_on_page: set[tuple[int, tuple[int, int, int, int]]] = set()
        img_counter = 0

        for info in page.get_image_info(xrefs=True):
            xref = int(info.get("xref", 0))
            if xref <= 0 or xref in smask_xrefs:
                continue
            ib = [round(float(v), 2) for v in info["bbox"]]
            # Clip bbox to cropbox for area / visibility calculations
            cx0 = max(crop.x0, ib[0])
            cy0 = max(crop.y0, ib[1])
            cx1 = min(crop.x1, ib[2])
            cy1 = min(crop.y1, ib[3])
            rw = cx1 - cx0
            rh = cy1 - cy0
            if rw <= 1 or rh <= 1:
                continue
            dedup_key = (xref, (int(round(cx0)), int(round(cy0)), int(round(cx1)), int(round(cy1))))
            if dedup_key in seen_xref_on_page:
                continue
            seen_xref_on_page.add(dedup_key)

            img_counter += 1
            img_id = f"p{page_num}_img{img_counter:02d}"
            saved = _save_pixmap_image(doc, xref, images_dir / img_id)
            if not saved:
                continue
            filename, pw, ph, digest = saved

            flags: list[str] = []
            if len(xref_pages.get(xref, set())) >= 3:
                flags.append("repeated")
            if rw < 30 or rh < 30 or (pw * ph) < 2500:
                flags.append("tiny")
            aspect = rw / max(0.1, rh)
            if aspect > 10.0 or aspect < 0.1:
                flags.append("strip")
            if (rw * rh) > 0.80 * page_area:
                flags.append("full_page_bg")

            im_record = {
                "id": img_id,
                "page": page_num,
                "xref": xref,
                "bbox": [round(cx0, 2), round(cy0, 2), round(cx1, 2), round(cy1, 2)],
                "pixel_width": pw,
                "pixel_height": ph,
                "filename": filename,
                "md5": digest,
                "flags": flags,
            }
            images_out.append(im_record)
            summary_images.append(
                {
                    "id": img_id,
                    "bbox": [int(round(cx0)), int(round(cy0)), int(round(cx1)), int(round(cy1))],
                    "pixel_width": pw,
                    "pixel_height": ph,
                    "filename": filename,
                    "flags": flags,
                }
            )

        _draw_annotations(
            page,
            blocks_out,
            images_out,
            annotated_dir / f"page_{page_num:02d}.png",
            dpi=dpi,
        )

        raw_pages.append(
            {
                "page": page_num,
                "cropbox": [round(crop.x0, 2), round(crop.y0, 2), round(crop.x1, 2), round(crop.y1, 2)],
                "width": page_w,
                "height": page_h,
                "blocks": blocks_out,
                "images": images_out,
            }
        )
        summary_pages.append(
            {
                "page": page_num,
                "width": page_w,
                "height": page_h,
                "blocks": summary_blocks,
                "images": summary_images,
            }
        )

    raw_layout = {
        "issue": issue_id,
        "pdf": str(pdf_path),
        "num_pages": num_pages,
        "pages": raw_pages,
    }
    summary = {
        "issue": issue_id,
        "pdf": str(pdf_path),
        "num_pages": num_pages,
        "pages": summary_pages,
    }

    (issue_dir / "raw_layout.json").write_text(
        json.dumps(raw_layout, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (issue_dir / "layout_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    total_blocks = sum(len(p["blocks"]) for p in raw_pages)
    total_imgs = sum(len(p["images"]) for p in raw_pages)
    print(f"Inspect complete for {issue_id}: {num_pages} pages, {total_blocks} text blocks, {total_imgs} images")
    print(f"  raw_layout.json:     {issue_dir / 'raw_layout.json'}")
    print(f"  layout_summary.json: {issue_dir / 'layout_summary.json'}")
    print(f"  pages_annotated/:    {annotated_dir}")
    print(f"  images_raw/:         {images_dir}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Pass 1: Inspect PDF layout and extract candidates.")
    parser.add_argument("pdf_path", help="Path to the newsletter PDF file.")
    parser.add_argument("--issue", default=None, help="Issue ID (defaults to inferred from filename, e.g. 2026C).")
    parser.add_argument("--work-dir", default="tools/newsletter-parser/work", help="Working directory for intermediate artifacts.")
    parser.add_argument("--dpi", type=int, default=150, help="DPI for annotated page renders.")
    args = parser.parse_args()

    pdf_path = Path(args.pdf_path).resolve()
    if not pdf_path.exists():
        raise SystemExit(f"PDF not found: {pdf_path}")

    issue_id = args.issue or infer_issue_id(pdf_path)
    inspect_pdf(pdf_path, issue_id, Path(args.work_dir).resolve(), dpi=args.dpi)


if __name__ == "__main__":
    main()
