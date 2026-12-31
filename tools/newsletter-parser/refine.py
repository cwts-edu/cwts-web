"""Pass 4: Apply patches.json and run the 3-part zero-hallucination verification gate."""

from __future__ import annotations

import argparse
import difflib
import json
import re
import sys
from pathlib import Path
from typing import Any

from assemble import _get_block_lines, run_assembly
from common import normalize_for_fidelity, strip_markdown_syntax


def _apply_removals_to_line(text: str, line_recs: list[dict[str, str]]) -> str:
    out = text
    for rec in line_recs:
        reason = rec.get("reason", "")
        if reason == "list_marker_norm":
            if "num" in rec:
                pat = re.compile(rf"(?<!\d){re.escape(rec['num'])}\s*{re.escape(rec['from'])}")
                out = pat.sub(f"{rec['num']}{rec['to']}", out, count=1)
            else:
                out = out.replace(rec["from"], rec["to"], 1)
            continue
        target = rec["chars"]
        if len(target) == 1:
            if reason in ("article_end_marker", "hyphen_join"):
                # Strip from the rightmost occurrence on that specific line
                idx = out.rfind(target)
                if idx != -1:
                    out = out[:idx] + out[idx + 1 :]
            else:
                idx = out.find(target)
                if idx != -1:
                    out = out[:idx] + out[idx + 1 :]
        else:
            out = out.replace(target, "", 1)
    return out


def verify_assembly(result: dict[str, Any], work_dir: Path) -> tuple[bool, dict[str, Any]]:
    manifest = result["manifest"]
    raw_layout = result["raw_layout"]
    blocks_by_id = result["blocks_by_id"]
    issue_id = result["issue_id"]
    out_images_dir = result["out_images_dir"]
    referenced_images = result["referenced_images"]

    # 1. Zero-Hallucination Character Fidelity
    fidelity_checks: list[dict[str, Any]] = []
    fidelity_ok = True

    art_by_slug = {a["slug"]: a for a in result["generated_articles"]}
    for art in manifest["articles"]:
        slug = art["slug"]
        gen = art_by_slug[slug]
        removed_log = result["removed_markers_by_article"].get(slug, [])

        # Group logged removals by line_id so hyphens/markers are removed from the exact source line
        recs_by_line: dict[str, list[dict[str, str]]] = {}
        global_recs: list[dict[str, str]] = []
        for rec in removed_log:
            lid = rec.get("line_id")
            if lid:
                recs_by_line.setdefault(lid, []).append(rec)
            else:
                global_recs.append(rec)

        # Build exact raw source stream in flow order (separating bio to match frontmatter placement)
        body_raw_parts: list[str] = []
        bio_raw_parts: list[str] = []
        for item in art["flow"]:
            if "block" in item:
                blk = blocks_by_id[item["block"]]
                role = item.get("role", "body")
                lines = _get_block_lines(blk, item.get("lines"))
                txt = "".join(
                    _apply_removals_to_line(ln["text"], recs_by_line.get(ln["id"], []))
                    for ln in lines
                )
                if role == "bio":
                    bio_raw_parts.append(txt)
                else:
                    body_raw_parts.append(txt)
            elif item.get("caption_block"):
                blk = blocks_by_id[item["caption_block"]]
                lines = _get_block_lines(blk, item.get("lines"))
                txt = "".join(
                    _apply_removals_to_line(ln["text"], recs_by_line.get(ln["id"], []))
                    for ln in lines
                )
                body_raw_parts.append(txt)

        raw_combined = _apply_removals_to_line(
            "".join(body_raw_parts) + "".join(bio_raw_parts),
            global_recs,
        )
        expected = normalize_for_fidelity(raw_combined)
        actual = strip_markdown_syntax(gen["body_md"]) + normalize_for_fidelity(gen["author_bio"] or "")

        is_exact = expected == actual
        if not is_exact:
            fidelity_ok = False
            diff = list(
                difflib.unified_diff(
                    [expected[i : i + 60] for i in range(0, len(expected), 60)],
                    [actual[i : i + 60] for i in range(0, len(actual), 60)],
                    fromfile=f"{slug}:pdf_source",
                    tofile=f"{slug}:markdown_output",
                    lineterm="",
                )
            )[:40]
        else:
            diff = []

        fidelity_checks.append(
            {
                "slug": slug,
                "exact_match": is_exact,
                "source_chars": len(expected),
                "output_chars": len(actual),
                "removed_markers": len(removed_log),
                "diff_preview": diff,
            }
        )

    # 2. 100% Block Accounting
    all_block_ids = set(blocks_by_id.keys())
    accounted: dict[str, set[str]] = {}

    def mark(bid: str, owner: str) -> None:
        accounted.setdefault(bid, set()).add(owner)

    for art in manifest["articles"]:
        slug = art["slug"]
        for item in art["flow"]:
            if "block" in item:
                mark(item["block"], f"article:{slug}:flow")
            if item.get("caption_block"):
                mark(item["caption_block"], f"article:{slug}:caption")
        for bid in art.get("metadataBlocks", []):
            mark(bid, f"article:{slug}:metadata")
        if art.get("excerptBlock"):
            mark(art["excerptBlock"], f"article:{slug}:excerpt")

    fr = manifest.get("financialReport")
    if fr:
        for bid in fr.get("sourceBlocks", []):
            mark(bid, "issue:financialReport")

    for ex in manifest.get("excluded_blocks", []):
        mark(ex["block"], f"excluded:{ex.get('reason', 'unspecified')}")

    missing_blocks = sorted(all_block_ids - set(accounted.keys()))
    unknown_blocks = sorted(set(accounted.keys()) - all_block_ids)
    accounting_ok = len(missing_blocks) == 0 and len(unknown_blocks) == 0

    # 3. Image Integrity
    disk_images = {p.name for p in out_images_dir.iterdir() if p.is_file()} if out_images_dir.exists() else set()
    missing_images = sorted(referenced_images - disk_images)
    orphan_images = sorted(disk_images - referenced_images)
    images_ok = len(missing_images) == 0 and len(orphan_images) == 0

    overall_ok = fidelity_ok and accounting_ok and images_ok
    report = {
        "issue": issue_id,
        "overall_ok": overall_ok,
        "character_fidelity": {
            "ok": fidelity_ok,
            "articles": fidelity_checks,
        },
        "block_accounting": {
            "ok": accounting_ok,
            "total_blocks": len(all_block_ids),
            "accounted_blocks": len(all_block_ids - set(missing_blocks)),
            "missing_blocks": missing_blocks,
            "unknown_blocks": unknown_blocks,
        },
        "image_integrity": {
            "ok": images_ok,
            "referenced_count": len(referenced_images),
            "disk_count": len(disk_images),
            "missing_images": missing_images,
            "orphan_images": orphan_images,
        },
        "remaining_review_queue": len(result["review_queue"]),
    }

    report_path = work_dir / issue_id / "verification_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return overall_ok, report


def main() -> None:
    parser = argparse.ArgumentParser(description="Pass 4: Apply patches and verify fidelity, block coverage, and images.")
    parser.add_argument("manifest_path", help="Path to manifests/<issue>/manifest.json")
    parser.add_argument("--patches", default=None, help="Optional path to patches.json")
    parser.add_argument("--work-dir", default="tools/newsletter-parser/work")
    parser.add_argument("--out-content", default="src/content/newsletters")
    parser.add_argument("--out-images", default="public/images/newsletters")
    args = parser.parse_args()

    work_dir = Path(args.work_dir).resolve()
    res = run_assembly(
        Path(args.manifest_path).resolve(),
        Path(args.patches).resolve() if args.patches else None,
        work_dir,
        Path(args.out_content).resolve(),
        Path(args.out_images).resolve(),
    )
    ok, report = verify_assembly(res, work_dir)

    print(f"=== Verification Report: {report['issue']} ===")
    for art in report["character_fidelity"]["articles"]:
        status = "PASS" if art["exact_match"] else "FAIL"
        print(
            f"  [Fidelity {status}] {art['slug']}: {art['output_chars']}/{art['source_chars']} chars "
            f"(removed markers: {art['removed_markers']})"
        )
        for line in art["diff_preview"][:12]:
            print(f"    {line}")

    ba = report["block_accounting"]
    print(f"  [Blocks {'PASS' if ba['ok'] else 'FAIL'}] {ba['accounted_blocks']}/{ba['total_blocks']} accounted")
    if ba["missing_blocks"]:
        print(f"    Missing: {ba['missing_blocks']}")
    if ba["unknown_blocks"]:
        print(f"    Unknown: {ba['unknown_blocks']}")

    ii = report["image_integrity"]
    print(f"  [Images {'PASS' if ii['ok'] else 'FAIL'}] {ii['referenced_count']} referenced, {ii['disk_count']} on disk")
    if ii["missing_images"]:
        print(f"    Missing: {ii['missing_images']}")
    if ii["orphan_images"]:
        print(f"    Orphans: {ii['orphan_images']}")

    print(f"  [Review Queue] {report['remaining_review_queue']} item(s) (patches applied: {res.get('patch_count', 0)})")
    print(f"  Overall: {'PASS' if ok else 'FAIL'}")

    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    main()
