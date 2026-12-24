"""Shared helpers for the CWTS zero-hallucination newsletter PDF pipeline."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Any

# Full-width / CJK punctuation that should never get an inserted ASCII space around line wraps
CJK_PUNCT = set("，。！？；：「」『』（）—…、．‧·《》〈〉【】〔〕〖〗〝〞＂＇：；？！")
TERMINAL_PUNCT = set("。！？：」』”）”!?")
SOFT_TERMINAL_PUNCT = set("。！？」』）”!?")

# Default characters we explicitly allow stripping as structural markers
DEFAULT_END_MARKERS = {"■", "□", "▪", "▫"}

# Trailing punctuation trimmed outside closing ** markers for clean typography & CommonMark safety
_TRAILING_OUTSIDE_BOLD = set("：:，、；")

_LIGHT_FONT_HINTS = (
    "light",
    "thin",
    "extralight",
    "ultralight",
    "regular",
    "book",
    "fzltxh",  # 方正纖黑 (Founder Lanting Xi Hei)
    "w3",
    "w4",
)

_BOLD_FONT_HINTS = (
    "bold",
    "heavy",
    "black",
    "semibold",
    "demibold",
    "extrabold",
    "ultrabold",
    "demi",
    "w6",
    "w7",
    "w8",
    "w9",
    "bd",
    # CJK bold font families / Founder (方正) weights
    "fzltzh",  # 方正蘭亭中黑
    "fzltch",  # 方正蘭亭粗黑
    "fzltdh",  # 方正蘭亭大黑
    "fzltth",  # 方正蘭亭特黑
    "fzhz",
    "fzdh",
    "fzch",
    "fzcu",
    "fzzh",
    "fzph",    # 方正平黑 (used in 2017 CS5 issues for inline bold)
    "fzh4",    # 方正黑體 H4
    "fzcch",   # 方正超粗黑
    "fzdbs",   # 方正大標宋
    "fzxbs",   # 方正小標宋
    "simhei",
    "stheiti",
    "dfhei",
    "mhei",
    "lihei",
    "ligothicmed",
    "ligothic",
)


def is_bold_font(font_name: str, flags: int) -> bool:
    """Classify whether a PDF font span is bold, supporting CJK font families (avoiding '-b' false positives)."""
    if flags & 16:
        return True
    fl = (font_name or "").lower()
    if any(k in fl for k in _LIGHT_FONT_HINTS):
        return False
    return any(k in fl for k in _BOLD_FONT_HINTS)


def _is_unicode_punct(ch: str) -> bool:
    return bool(ch) and unicodedata.category(ch).startswith("P")


def _is_only_punct_or_ws(text: str) -> bool:
    return all(ch.isspace() or _is_unicode_punct(ch) for ch in text)


def format_styled_runs(runs: list[tuple[str, bool]]) -> str:
    """
    Render consecutive (text, is_bold) runs as CommonMark-safe Markdown.
    Trims whitespace and trailing colon/comma punctuation outside bold markers,
    and falls back to <strong>...</strong> when CommonMark flanking rules would fail.
    """
    # Merge adjacent runs with the same bold state
    merged: list[tuple[str, bool]] = []
    for text, bold in runs:
        if not text:
            continue
        if merged and merged[-1][1] == bold:
            merged[-1] = (merged[-1][0] + text, bold)
        else:
            merged.append((text, bold))

    out: list[str] = []
    n = len(merged)
    for i, (text, is_bold) in enumerate(merged):
        if not is_bold:
            out.append(text)
            continue

        # Separate leading/trailing whitespace outside bold markers
        lead_len = len(text) - len(text.lstrip())
        trail_len = len(text) - len(text.rstrip())
        lead_ws = text[:lead_len]
        trail_ws = text[len(text) - trail_len :] if trail_len > 0 else ""
        core = text[lead_len : len(text) - trail_len if trail_len > 0 else len(text)]

        if not core or _is_only_punct_or_ws(core):
            out.append(text)
            continue

        # Trim trailing ：:，、； outside closing ** when followed by non-bold text
        trail_punct = ""
        if i + 1 < n and not merged[i + 1][1]:
            while core and core[-1] in _TRAILING_OUTSIDE_BOLD:
                trail_punct = core[-1] + trail_punct
                core = core[:-1]

        if not core or _is_only_punct_or_ws(core):
            out.append(f"{lead_ws}{core}{trail_punct}{trail_ws}")
            continue

        # Determine immediate neighbor characters for CommonMark flanking check
        prev_str = "".join(out)
        prev_char = prev_str[-1] if prev_str else ""
        after_str = trail_punct + trail_ws + (merged[i + 1][0] if i + 1 < n else "")
        next_char = after_str[0] if after_str else ""

        left_fails = (
            _is_unicode_punct(core[0])
            and bool(prev_char)
            and not prev_char.isspace()
            and not _is_unicode_punct(prev_char)
        )
        right_fails = (
            _is_unicode_punct(core[-1])
            and bool(next_char)
            and not next_char.isspace()
            and not _is_unicode_punct(next_char)
        )

        if left_fails or right_fails:
            out.append(f"{lead_ws}<strong>{core}</strong>{trail_punct}{trail_ws}")
        else:
            out.append(f"{lead_ws}**{core}**{trail_punct}{trail_ws}")

    return "".join(out)


def is_cjk_char(ch: str) -> bool:
    if not ch:
        return False
    if ch in CJK_PUNCT:
        return True
    cp = ord(ch)
    return (
        0x4E00 <= cp <= 0x9FFF
        or 0x3400 <= cp <= 0x4DBF
        or 0x3000 <= cp <= 0x303F
        or 0xFF00 <= cp <= 0xFFEF
        or 0x20000 <= cp <= 0x2A6DF
        or 0x2A700 <= cp <= 0x2B73F
        or 0x2B740 <= cp <= 0x2B81F
        or 0xF900 <= cp <= 0xFAFF
        or 0x3040 <= cp <= 0x30FF
    )


def is_ascii_alnum(ch: str) -> bool:
    return bool(ch) and ch.isascii() and ch.isalnum()


def has_rtl(text: str) -> bool:
    for ch in text:
        bidi = unicodedata.bidirectional(ch)
        if bidi in ("R", "AL", "RLE", "RLO", "RLI"):
            return True
    return False


def rgb_int_to_hex(color: int) -> str:
    return f"#{color & 0xFFFFFF:06x}"


def normalize_for_fidelity(text: str) -> str:
    """Strip all whitespace (Unicode-aware) so fidelity compares exact character sequences."""
    return "".join(ch for ch in text if not ch.isspace() and ch != "\ufeff")


def strip_markdown_syntax(md: str) -> str:
    """Remove Markdown formatting tokens inserted deterministically by assemble.py."""
    lines = md.splitlines()
    out_lines: list[str] = []
    for line in lines:
        s = line.strip()
        # Skip standalone markdown image lines generated by assemble.py
        if re.fullmatch(r"!\[[^\]]*\]\([^)]*\)", s):
            continue
        # Strip heading prefix generated for heading/subheading roles
        s = re.sub(r"^#{1,6}\s+", "", s)
        # Strip blockquote prefix generated for callout/bio/footnote
        s = re.sub(r"^>\s?", "", s)
        # Strip generated bold markers (**...** and <strong>...</strong>)
        s = re.sub(r"\*\*(.+?)\*\*", r"\1", s)
        s = re.sub(r"</?strong>", "", s)
        # Strip generated unordered list prefix "- " (ordered list numbers like "1." stay intact)
        s = re.sub(r"^-\s+", "", s)
        out_lines.append(s)
    joined = "".join(out_lines)
    # Remove any inline markdown images
    joined = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", joined)
    return normalize_for_fidelity(joined)


def infer_issue_id(pdf_path: Path) -> str:
    stem = pdf_path.stem
    m = re.search(r"(\d{4}[A-Za-z])", stem)
    if m:
        return m.group(1).upper()
    return stem


def make_preview(text: str, head: int = 45, tail: int = 25) -> str:
    clean = " ".join(text.split())
    if len(clean) <= head + tail + 5:
        return clean
    return f"{clean[:head]} ... {clean[-tail:]}"


def smart_join_texts(
    prev_text: str,
    curr_text: str,
    keep_hyphen: bool | None = None,
) -> tuple[str, bool, str]:
    """
    Join two consecutive wrapped lines with CJK-aware spacing.
    Returns (joined_text, was_hyphen_wrap, removed_chars).
    """
    prev_r = prev_text.rstrip()
    curr_l = curr_text.lstrip()
    if not prev_r:
        return curr_l, False, ""
    if not curr_l:
        return prev_r, False, ""

    # Detect ASCII hyphenated wrap: "...foo-" + "bar..."
    if (
        len(prev_r) >= 2
        and prev_r[-1] == "-"
        and prev_r[-2].isascii()
        and prev_r[-2].isalpha()
        and curr_l[0].isascii()
        and curr_l[0].isalpha()
    ):
        should_keep = keep_hyphen if keep_hyphen is not None else curr_l[0].isupper()
        if should_keep:
            return prev_r + curr_l, True, ""
        return prev_r[:-1] + curr_l, True, "-"

    last_ch = prev_r[-1]
    first_ch = curr_l[0]

    if is_cjk_char(last_ch) or is_cjk_char(first_ch):
        return prev_r + curr_l, False, ""

    if is_ascii_alnum(last_ch) and is_ascii_alnum(first_ch):
        return prev_r + " " + curr_l, False, ""

    # Punctuation like "," ";" ":" followed by ASCII word/digit
    if last_ch in ",;:)]}" and (is_ascii_alnum(first_ch) or first_ch in "([{"):
        return prev_r + " " + curr_l, False, ""

    if last_ch in "([{@" or first_ch in ",.;:!?)]}":
        return prev_r + curr_l, False, ""

    return prev_r + " " + curr_l, False, ""


def resolve_path(p: str | Path) -> Path:
    return Path(p).expanduser().resolve()


def median(values: list[float], default: float = 0.0) -> float:
    if not values:
        return default
    s = sorted(values)
    n = len(s)
    mid = n // 2
    if n % 2 == 1:
        return s[mid]
    return (s[mid - 1] + s[mid]) / 2.0


def rect_area(bbox: list[float]) -> float:
    return max(0.0, bbox[2] - bbox[0]) * max(0.0, bbox[3] - bbox[1])
