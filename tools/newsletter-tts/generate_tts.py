#!/usr/bin/env python3
"""Streamlined, rate-limit-friendly Edge TTS generator for CWTS newsletters.

Examples:
  # Single article:
  python tools/newsletter-tts/generate_tts.py src/content/newsletters/2026C/01-pure-and-undivided-heart.md

  # Single issue:
  python tools/newsletter-tts/generate_tts.py --issue 2026C

  # Multiple issues (e.g. 2025-2026):
  python tools/newsletter-tts/generate_tts.py --issues 2025A 2025B 2025C 2026A 2026B 2026C

  # Dry-run (only print planned jobs + update voiceGender frontmatter without calling TTS):
  python tools/newsletter-tts/generate_tts.py --issues 2025A 2025B --dry-run
"""

from __future__ import annotations

import argparse
import asyncio
import html
import os
import pathlib
import re
import sys
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlparse

import yaml

try:
    import edge_tts
except ImportError:
    edge_tts = None  # type: ignore[assignment]

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
NEWSLETTERS_DIR = REPO_ROOT / "src" / "content" / "newsletters"
PUBLIC_AUDIO_DIR = REPO_ROOT / "public" / "audio" / "newsletters"
CACHE_ROOT = pathlib.Path(__file__).resolve().parent / ".cache"
ENV_FILE_PATH = pathlib.Path(__file__).resolve().parent / ".env"
VOICE_CONFIG_PATH = pathlib.Path(__file__).resolve().parent / "author-voices.yml"

# Defaults tuned for Edge TTS reliability without tripping throttling
MAX_CHARS_PER_CHUNK = 650
INTER_CHUNK_DELAY = 8.0
INTER_ARTICLE_DELAY = 10.0
OUTER_MAX_RETRIES = 4
OUTER_BASE_BACKOFF = 15.0

# Azure F0 free tier allows ~20 requests/minute and up to ~10 min audio per request.
AZURE_MAX_CHARS_PER_CHUNK = 2400
AZURE_REQUEST_DELAY = 3.5
AZURE_OUTPUT_FORMAT = "audio-24khz-48kbitrate-mono-mp3"

# Ordered longest-key-first so "林後" matches before "林", etc.
BIBLE_BOOKS: list[tuple[str, str]] = [
    ("林前", "哥林多前書"),
    ("林後", "哥林多後書"),
    ("提前", "提摩太前書"),
    ("提後", "提摩太後書"),
    ("帖前", "帖撒羅尼迦前書"),
    ("帖後", "帖撒羅尼迦後書"),
    ("彼前", "彼得前書"),
    ("彼後", "彼得後書"),
    ("約壹", "約翰一書"),
    ("約貳", "約翰二書"),
    ("約參", "約翰三書"),
    ("約一", "約翰一書"),
    ("約二", "約翰二書"),
    ("約三", "約翰三書"),
    ("撒上", "撒母耳記上"),
    ("撒下", "撒母耳記下"),
    ("王上", "列王紀上"),
    ("王下", "列王紀下"),
    ("代上", "歷代志上"),
    ("代下", "歷代志下"),
    ("創", "創世記"),
    ("出", "出埃及記"),
    ("利", "利未記"),
    ("民", "民數記"),
    ("申", "申命記"),
    ("書", "約書亞記"),
    ("士", "士師記"),
    ("得", "路得記"),
    ("拉", "以斯拉記"),
    ("尼", "尼希米記"),
    ("斯", "以斯帖記"),
    ("伯", "約伯記"),
    ("詩", "詩篇"),
    ("箴", "箴言"),
    ("傳", "傳道書"),
    ("歌", "雅歌"),
    ("賽", "以賽亞書"),
    ("耶", "耶利米書"),
    ("哀", "耶利米哀歌"),
    ("結", "以西結書"),
    ("但", "但以理書"),
    ("何", "何西阿書"),
    ("珥", "約珥書"),
    ("摩", "阿摩司書"),
    ("俄", "俄巴底亞書"),
    ("拿", "約拿書"),
    ("彌", "彌迦書"),
    ("鴻", "那鴻書"),
    ("哈", "哈巴谷書"),
    ("番", "西番雅書"),
    ("該", "哈該書"),
    ("亞", "撒迦利亞書"),
    ("瑪", "瑪拉基書"),
    ("太", "馬太福音"),
    ("可", "馬可福音"),
    ("路", "路加福音"),
    ("約", "約翰福音"),
    ("徒", "使徒行傳"),
    ("羅", "羅馬書"),
    ("加", "加拉太書"),
    ("弗", "以弗所書"),
    ("腓", "腓立比書"),
    ("西", "歌羅西書"),
    ("多", "提多書"),
    ("門", "腓利門書"),
    ("來", "希伯來書"),
    ("雅", "雅各書"),
    ("猶", "猶大書"),
    ("啟", "啟示錄"),
]

# Build combined lookup of full names + abbreviations (longest-first so e.g. 羅馬書 matches before 羅)
FULL_BOOK_NAMES: list[str] = [
    "所羅門智慧書",
    *[full for _, full in BIBLE_BOOKS],
]
ALL_BOOKS_MAP: dict[str, str] = {full: full for full in FULL_BOOK_NAMES}
for abbr, full in BIBLE_BOOKS:
    ALL_BOOKS_MAP[abbr] = full

ALL_BOOKS_PATTERN = "|".join(
    re.escape(k) for k in sorted(ALL_BOOKS_MAP.keys(), key=len, reverse=True)
)
# Match a book name (full or abbr) followed by chapter:verse and any chained chapters/verses
# (e.g. "羅馬書12:1-2", "羅1:16-17; 8:29-30; 11:1-32", "太13:31-33, 44-46", "林後3:18")
BIBLE_INLINE_RE = re.compile(
    rf"({ALL_BOOKS_PATTERN})\s*(\d+)\s*[:：]\s*(\d+[a-z]?)"
    rf"((?:\s*[\-–—〜~]\s*\d+[a-z]?"
    rf"|\s*[,，、]\s*\d+(?:\s*[:：]\s*\d+[a-z]?)?(?:\s*[\-–—〜~]\s*\d+[a-z]?)?"
    rf"|\s*[；;]\s*\d+(?:\s*[:：]\s*\d+[a-z]?)?(?:\s*[\-–—〜~]\s*\d+[a-z]?)?)*)"
)
# Match standalone chapter-only inside parentheses: e.g. （王上21）
CHAPTER_ONLY_RE = re.compile(rf"([（(])\s*({ALL_BOOKS_PATTERN})\s*(\d+)\s*([）)])")


def _format_ref_tail(chapter: str, first_verse: str, tail: str) -> str:
    combined = f"{chapter}:{first_verse}{tail}"
    # Normalize dashes inside ranges (including spaces like "26- 29")
    combined = re.sub(r"\s*[\-–—〜~]\s*", "至", combined)
    # Split on semicolons (typically new chapter of same book)
    semi_parts = re.split(r"\s*[；;]\s*", combined)
    rendered_parts: list[str] = []
    for sp in semi_parts:
        sp = sp.strip()
        if not sp:
            continue
        if ":" in sp or "：" in sp:
            ch_vs = re.split(r"\s*[:：]\s*", sp, maxsplit=1)
            ch, vs = ch_vs[0].strip(), ch_vs[1].strip()
            # Handle comma-separated next chapter: e.g. "14至16，27:3至5" -> "14至16節、27章3至5"
            vs = re.sub(r"\s*[,，、]\s*(\d+)\s*[:：]\s*", r"節、\1章", vs)
            vs = re.sub(r"\s*[,，、]\s*", "、", vs)
            vs = re.sub(r"\s+", "", vs)
            rendered_parts.append(f"{ch}章{vs}節")
        else:
            sp = re.sub(r"\s*[,，、]\s*", "、", sp)
            sp = re.sub(r"\s+", "", sp)
            rendered_parts.append(f"{sp}節")
    return "，".join(rendered_parts)


def normalize_bible_refs(text: str) -> str:
    def _repl_inline(m: re.Match[str]) -> str:
        book_full = ALL_BOOKS_MAP[m.group(1)]
        chapter = m.group(2)
        first_verse = m.group(3)
        tail = m.group(4) or ""
        return f"{book_full}{_format_ref_tail(chapter, first_verse, tail)}"

    def _repl_chapter(m: re.Match[str]) -> str:
        book_full = ALL_BOOKS_MAP[m.group(2)]
        return f"（{book_full}{m.group(3)}章）"

    text = BIBLE_INLINE_RE.sub(_repl_inline, text)
    text = CHAPTER_ONLY_RE.sub(_repl_chapter, text)
    return text


def load_voice_config() -> dict[str, Any]:
    return yaml.safe_load(VOICE_CONFIG_PATH.read_text(encoding="utf-8"))


def load_env_file(env_path: pathlib.Path = ENV_FILE_PATH) -> None:
    """Load simple KEY=VALUE lines from tools/newsletter-tts/.env without overriding os.environ."""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def resolve_azure_tts_url() -> tuple[str | None, str | None]:
    """Return (tts_url, api_key) if Azure Speech credentials are configured."""
    key = os.environ.get("AZURE_SPEECH_KEY", "").strip()
    region = os.environ.get("AZURE_SPEECH_REGION", "").strip()
    endpoint = os.environ.get("AZURE_SPEECH_ENDPOINT", "").strip()
    if not key or key.startswith("your-"):
        return None, None

    if endpoint:
        parsed = urlparse(endpoint)
        host = parsed.netloc or parsed.path.rstrip("/")
        if "tts.speech.microsoft.com" in host:
            return f"https://{host}/cognitiveservices/v1", key
        # If user pasted the Cognitive Services endpoint (e.g. *.api.cognitive.microsoft.com),
        # prefer the dedicated TTS host for the region when available.
    if region:
        return f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1", key
    return None, None


def synthesize_chunk_azure_sync(
    text: str, voice: str, rate: str, tts_url: str, api_key: str, dest: pathlib.Path, idx: int, total: int
) -> bool:
    """Synthesize one chunk via Azure AI Speech REST API. Returns True if freshly generated."""
    if dest.exists() and dest.stat().st_size > 1024:
        print(f"    [{idx}/{total}] CACHED ({dest.stat().st_size / 1024:.1f} KB)", flush=True)
        return False

    locale = "-".join(voice.split("-")[:2]) if "-" in voice else "zh-TW"
    escaped_text = html.escape(text)
    # Add a clear natural pause after full-width Chinese colons (e.g., 作者： / 信息一：)
    escaped_text = escaped_text.replace("：", '：<break time="350ms"/>')
    if rate and rate not in ("+0%", "0%", "0"):
        inner = f'<prosody rate="{html.escape(rate)}">{escaped_text}</prosody>'
    else:
        inner = escaped_text
    ssml = (
        f'<speak version="1.0" xml:lang="{locale}">'
        f'<voice name="{html.escape(voice)}">{inner}</voice>'
        f"</speak>"
    ).encode("utf-8")

    headers = {
        "Ocp-Apim-Subscription-Key": api_key,
        "Content-Type": "application/ssml+xml",
        "X-Microsoft-OutputFormat": AZURE_OUTPUT_FORMAT,
        "User-Agent": "cwts-newsletter-tts",
    }

    tmp_dest = dest.with_suffix(".mp3.part")
    last_err: Exception | None = None
    for attempt in range(1, OUTER_MAX_RETRIES + 1):
        try:
            req = urllib.request.Request(tts_url, data=ssml, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=120) as resp:
                audio = resp.read()
            if not audio:
                raise RuntimeError("Azure returned empty audio")
            tmp_dest.write_bytes(audio)
            tmp_dest.replace(dest)
            print(f"    [{idx}/{total}] OK via Azure ({len(audio) / 1024:.1f} KB, {len(text)} chars)", flush=True)
            return True
        except urllib.error.HTTPError as err:
            body_preview = err.read().decode("utf-8", errors="ignore")[:200]
            last_err = RuntimeError(f"HTTP {err.code}: {body_preview}")
            if err.code in (401, 403):
                raise last_err from err
            if tmp_dest.exists():
                tmp_dest.unlink()
            if attempt < OUTER_MAX_RETRIES:
                wait = 10.0 * attempt if err.code == 429 else 5.0 * attempt
                print(
                    f"    [{idx}/{total}] Azure attempt {attempt}/{OUTER_MAX_RETRIES} failed ({err.code}); waiting {wait:.0f}s...",
                    flush=True,
                )
                import time
                time.sleep(wait)
        except Exception as err:  # noqa: BLE001
            last_err = err
            if tmp_dest.exists():
                tmp_dest.unlink()
            if attempt < OUTER_MAX_RETRIES:
                wait = 5.0 * attempt
                print(
                    f"    [{idx}/{total}] Azure attempt {attempt}/{OUTER_MAX_RETRIES} failed: {err!r}; waiting {wait:.0f}s...",
                    flush=True,
                )
                import time
                time.sleep(wait)

    raise RuntimeError(f"Azure chunk {idx}/{total} failed after {OUTER_MAX_RETRIES} attempts: {last_err}")


def split_frontmatter(md_text: str) -> tuple[str, dict[str, Any], str]:
    match = re.match(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", md_text, flags=re.S)
    if not match:
        return "", {}, md_text
    raw_fm, body = match.group(1), match.group(2)
    data = yaml.safe_load(raw_fm) or {}
    return raw_fm, data, body


def set_frontmatter_field(raw_fm: str, key: str, value: str) -> str:
    """Safely add or replace a top-level YAML scalar field while preserving formatting."""
    pattern = re.compile(rf"^{re.escape(key)}\s*:.*$", flags=re.M)
    new_line = f"{key}: {value}"
    if pattern.search(raw_fm):
        return pattern.sub(new_line, raw_fm, count=1)
    # Insert before `gallery:` if present, else append
    gallery_match = re.search(r"^gallery\s*:", raw_fm, flags=re.M)
    if gallery_match:
        idx = gallery_match.start()
        return raw_fm[:idx] + new_line + "\n" + raw_fm[idx:]
    return raw_fm.rstrip() + "\n" + new_line


def update_article_frontmatter(
    md_path: pathlib.Path,
    voice_gender: str | None = None,
    audio_url: str | None = None,
) -> None:
    text = md_path.read_text(encoding="utf-8")
    raw_fm, _, body = split_frontmatter(text)
    if not raw_fm:
        return
    updated_fm = raw_fm
    if voice_gender is not None:
        updated_fm = set_frontmatter_field(updated_fm, "voiceGender", voice_gender)
    if audio_url is not None:
        updated_fm = set_frontmatter_field(updated_fm, "audio", audio_url)
    if updated_fm != raw_fm:
        md_path.write_text(f"---\n{updated_fm}\n---\n{body}", encoding="utf-8")


def clean_markdown_for_tts(data: dict[str, Any], body: str, issue_label: str) -> str:
    title = str(data.get("title", "")).strip()
    subtitle = str(data.get("subtitle", "")).strip()
    authors = data.get("authors") or data.get("speakers") or []
    translators = data.get("translators") or []

    intro_parts = [f"基神院訊，{issue_label}。"]
    if title:
        intro_parts.append(f"{title}。" if not subtitle else f"{title}，{subtitle}。")
    if authors:
        names = "、".join(
            str(a.get("displayName") or a.get("name", "")).replace("/", "、")
            for a in authors
            if a.get("name") or a.get("displayName")
        )
        if names:
            intro_parts.append(f"作者：{names}。")
    if translators:
        tnames = "、".join(
            str(t.get("displayName") or t.get("name", "")).replace("/", "、")
            for t in translators
            if t.get("name") or t.get("displayName")
        )
        if tnames:
            intro_parts.append(f"譯者：{tnames}。")

    intro = "".join(intro_parts) + "\n\n"

    # Remove markdown images and HTML tags
    body = re.sub(r"!\[[^\]]*\]\([^)]+\)", "", body)
    body = re.sub(r"<[^>]+>", "", body)
    # Unwrap markdown links [text](url) -> text
    body = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", body)
    # Headings -> sentence break
    body = re.sub(r"^##+\s*(.+)$", r"\1。", body, flags=re.M)
    # Bold / italic / inline code
    body = re.sub(r"\*\*([^*]+)\*\*", r"\1", body)
    body = re.sub(r"\*([^*]+)\*", r"\1", body)
    body = re.sub(r"`([^`]+)`", r"\1", body)
    # Blockquotes
    body = re.sub(r"^>\s*", "", body, flags=re.M)
    # Numbered lists -> spoken Chinese
    body = re.sub(r"^(\d+)\.\s+", r"第\1項，", body, flags=re.M)
    # Bullet lists -> clean break
    body = re.sub(r"^[-*]\s+", "", body, flags=re.M)
    # Remove long English parenthetical glosses inside Chinese prose
    body = re.sub(r"（[A-Za-z][A-Za-z0-9\s\-',.&/]+）", "", body)
    # Currency normalization: $75萬 -> 75萬美元
    body = re.sub(r"\$(\d+(?:\.\d+)?)\s*(萬|億)", r"\1\2美元", body)
    # Em-dash, title abbreviation, and slash cleanup
    body = body.replace("——", "，").replace("牧師/博士", "牧師、博士").replace("基金: ", "基金：")
    # Expand honorific "Dr. Name" -> "Doctor Name" (avoid street addresses like Concourse Dr.)
    body = re.sub(r"(?<!Concourse )(?<![A-Za-z])Dr\.\s*(?=[A-Z])", "Doctor ", body)
    # Expand Bible references
    body = normalize_bible_refs(body)
    # Collapse excess whitespace
    body = re.sub(r"\n{3,}", "\n\n", body).strip()

    intro = re.sub(r"(?<!Concourse )(?<![A-Za-z])Dr\.\s*(?=[A-Z])", "Doctor ", intro)
    return intro + body + "\n"


def format_issue_label(issue_id: str) -> str:
    issue_yml = NEWSLETTERS_DIR / issue_id / "issue.yml"
    if issue_yml.exists():
        meta = yaml.safe_load(issue_yml.read_text(encoding="utf-8")) or {}
        if meta.get("chineseDate"):
            return str(meta["chineseDate"])
    return issue_id


def resolve_voice_gender(data: dict[str, Any], cfg: dict[str, Any]) -> str:
    explicit = data.get("voiceGender")
    if explicit in ("male", "female"):
        return str(explicit)
    authors = data.get("authors") or data.get("speakers") or []
    author_map = cfg.get("authors", {})
    for a in authors:
        name = str(a.get("name", "")).strip()
        if name in author_map:
            return str(author_map[name])
    return str(cfg.get("default", "male"))


def split_chunks(text: str, max_chars: int = MAX_CHARS_PER_CHUNK) -> list[str]:
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: list[str] = []
    buf = ""
    for p in paras:
        if len(p) > max_chars:
            if buf:
                chunks.append(buf)
                buf = ""
            parts = re.split(r"(?<=[。！？；])", p)
            for part in parts:
                if not part:
                    continue
                if buf and len(buf) + len(part) > max_chars:
                    chunks.append(buf)
                    buf = part
                else:
                    buf += part
        elif buf and len(buf) + len(p) + 1 > max_chars:
            chunks.append(buf)
            buf = p
        else:
            buf = f"{buf}\n{p}".strip() if buf else p
    if buf:
        chunks.append(buf)
    return chunks


async def synthesize_chunk(
    text: str, voice: str, rate: str, dest: pathlib.Path, idx: int, total: int
) -> bool:
    """Returns True if freshly generated, False if served from cache."""
    if dest.exists() and dest.stat().st_size > 1024:
        print(f"    [{idx}/{total}] CACHED ({dest.stat().st_size / 1024:.1f} KB)", flush=True)
        return False

    tmp_dest = dest.with_suffix(".mp3.part")
    last_err: Exception | None = None

    for attempt in range(1, OUTER_MAX_RETRIES + 1):
        try:
            communicate = edge_tts.Communicate(
                text=text,
                voice=voice,
                rate=rate,
                max_retries=2,
                retry_delay=3.0,
            )
            audio = bytearray()
            async with asyncio.timeout(90):
                async for msg in communicate.stream():
                    if msg["type"] == "audio":
                        audio.extend(msg["data"])
            if not audio:
                raise RuntimeError("Received empty audio stream")
            tmp_dest.write_bytes(bytes(audio))
            tmp_dest.replace(dest)
            print(f"    [{idx}/{total}] OK ({len(audio) / 1024:.1f} KB, {len(text)} chars)", flush=True)
            return True
        except Exception as err:  # noqa: BLE001
            last_err = err
            if tmp_dest.exists():
                tmp_dest.unlink()
            if attempt < OUTER_MAX_RETRIES:
                wait = OUTER_BASE_BACKOFF * (2 ** (attempt - 1))
                print(
                    f"    [{idx}/{total}] attempt {attempt}/{OUTER_MAX_RETRIES} failed: {err!r}; waiting {wait:.0f}s...",
                    flush=True,
                )
                await asyncio.sleep(wait)

    raise RuntimeError(f"Chunk {idx}/{total} failed after {OUTER_MAX_RETRIES} attempts: {last_err}")


async def process_article(
    md_path: pathlib.Path,
    cfg: dict[str, Any],
    backend: str,
    azure_cfg: tuple[str | None, str | None],
    rate: str,
    dry_run: bool,
    force: bool,
    write_gender: bool,
    min_chars: int = 200,
    include_all: bool = False,
) -> bool:
    """Process one article. Returns True if TTS network calls were made."""
    issue_id = md_path.parent.name
    slug = md_path.stem
    _, data, body = split_frontmatter(md_path.read_text(encoding="utf-8"))
    article_type = str(data.get("type", "")).strip()
    authors = data.get("authors") or data.get("speakers") or []

    if not include_all:
        if article_type != "article":
            print(f"SKIP (type={article_type}) {issue_id}/{slug}", flush=True)
            return False
        if not authors:
            print(f"SKIP (no author) {issue_id}/{slug}", flush=True)
            return False

    gender = resolve_voice_gender(data, cfg)
    voice = cfg["voices"][gender]
    out_mp3 = PUBLIC_AUDIO_DIR / issue_id / f"{slug}.mp3"
    audio_url = f"/audio/newsletters/{issue_id}/{slug}.mp3"

    if write_gender:
        update_article_frontmatter(md_path, voice_gender=gender)

    if out_mp3.exists() and out_mp3.stat().st_size > 1024 and not force:
        update_article_frontmatter(md_path, voice_gender=gender, audio_url=audio_url)
        print(f"SKIP (exists) {issue_id}/{slug} [{gender}:{voice}] -> {audio_url}", flush=True)
        return False

    issue_label = format_issue_label(issue_id)
    narration = clean_markdown_for_tts(data, body, issue_label)
    if len(narration.strip()) < min_chars and not force:
        print(
            f"SKIP (too short: {len(narration.strip())} chars < {min_chars}) {issue_id}/{slug}",
            flush=True,
        )
        return False

    max_chunk = AZURE_MAX_CHARS_PER_CHUNK if backend == "azure" else MAX_CHARS_PER_CHUNK
    chunk_delay = AZURE_REQUEST_DELAY if backend == "azure" else INTER_CHUNK_DELAY
    chunks = split_chunks(narration, max_chunk)
    print(
        f"GEN  {issue_id}/{slug} | {backend} | {gender} ({voice}) | {len(narration)} chars | {len(chunks)} chunks",
        flush=True,
    )

    if dry_run:
        return False

    azure_url, azure_key = azure_cfg
    if backend == "azure":
        if not azure_url or not azure_key:
            raise RuntimeError(
                "Azure Speech credentials missing. Copy tools/newsletter-tts/.env.example to tools/newsletter-tts/.env and fill in AZURE_SPEECH_KEY and AZURE_SPEECH_REGION."
            )
    elif edge_tts is None:
        raise RuntimeError(
            "edge-tts is not installed. Run inside your venv with: pip install -r tools/newsletter-tts/requirements.txt"
        )

    cache_dir = CACHE_ROOT / issue_id / slug / f"{backend}_{gender}"
    cache_dir.mkdir(parents=True, exist_ok=True)
    chunk_files: list[pathlib.Path] = []
    did_network = False

    for i, chunk_text in enumerate(chunks, start=1):
        dest = cache_dir / f"chunk_{i:02d}.mp3"
        if backend == "azure":
            fresh = await asyncio.to_thread(
                synthesize_chunk_azure_sync,
                chunk_text,
                voice,
                rate,
                azure_url,
                azure_key,
                dest,
                i,
                len(chunks),
            )
        else:
            fresh = await synthesize_chunk(chunk_text, voice, rate, dest, i, len(chunks))
        chunk_files.append(dest)
        if fresh:
            did_network = True
            if i < len(chunks):
                await asyncio.sleep(chunk_delay)

    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    merged = b"".join(f.read_bytes() for f in chunk_files)
    out_mp3.write_bytes(merged)
    update_article_frontmatter(md_path, voice_gender=gender, audio_url=audio_url)
    print(f"  DONE -> {out_mp3} ({len(merged) / (1024 * 1024):.2f} MB) | linked {audio_url}", flush=True)
    return did_network


def collect_articles(args: argparse.Namespace) -> list[pathlib.Path]:
    paths: list[pathlib.Path] = []
    for p in args.files:
        paths.append(pathlib.Path(p).resolve())
    for iss in args.issues:
        paths.extend(sorted((NEWSLETTERS_DIR / iss).glob("*.md")))
    return paths


async def async_main() -> None:
    load_env_file()
    parser = argparse.ArgumentParser(description="Generate TTS MP3s for CWTS newsletter articles.")
    parser.add_argument("files", nargs="*", help="Markdown article file(s) to process.")
    parser.add_argument("--issues", nargs="*", default=[], help="Issue IDs (e.g. 2025A 2026C).")
    parser.add_argument(
        "--backend",
        choices=("auto", "azure", "edge"),
        default="auto",
        help="TTS backend: auto (use Azure when configured, else edge-tts), azure, or edge.",
    )
    parser.add_argument("--rate", default="+0%", help="Speaking rate (e.g. -5%%, +0%%, +10%%).")
    parser.add_argument("--dry-run", action="store_true", help="Plan only without generating audio.")
    parser.add_argument("--force", action="store_true", help="Regenerate MP3 even if it already exists.")
    parser.add_argument("--write-gender", action="store_true", help="Ensure voiceGender is written to frontmatter.")
    parser.add_argument("--min-chars", type=int, default=200, help="Skip articles shorter than N narration chars.")
    parser.add_argument("--include-all", action="store_true", help="Include non-article types and authorless entries.")
    args = parser.parse_args()

    articles = collect_articles(args)
    if not articles:
        parser.error("Provide at least one article file or --issues <ID>...")

    azure_cfg = resolve_azure_tts_url()
    if args.backend == "auto":
        backend = "azure" if (azure_cfg[0] and azure_cfg[1]) else "edge"
    else:
        backend = args.backend

    article_delay = AZURE_REQUEST_DELAY if backend == "azure" else INTER_ARTICLE_DELAY
    cfg = load_voice_config()
    print(
        f"Backend: {backend} | Processing {len(articles)} article(s) (rate={args.rate}, dry_run={args.dry_run})",
        flush=True,
    )

    failed: list[tuple[pathlib.Path, str]] = []
    for idx, md_path in enumerate(articles, start=1):
        try:
            did_network = await process_article(
                md_path,
                cfg,
                backend,
                azure_cfg,
                args.rate,
                args.dry_run,
                args.force,
                args.write_gender,
                args.min_chars,
                args.include_all,
            )
            if did_network and idx < len(articles):
                print(f"  sleeping {article_delay:.1f}s before next article...", flush=True)
                await asyncio.sleep(article_delay)
        except Exception as err:  # noqa: BLE001
            print(f"  ERROR on {md_path.name}: {err}", file=sys.stderr, flush=True)
            failed.append((md_path, str(err)))

    if failed:
        print(f"\nCompleted with {len(failed)} failure(s):", file=sys.stderr)
        for p, err in failed:
            print(f"  - {p.parent.name}/{p.name}: {err}", file=sys.stderr)
        sys.exit(1)
    print("\nAll requested articles processed successfully.", flush=True)


if __name__ == "__main__":
    asyncio.run(async_main())
