"""Import already-written external manuscripts (v0.5.0).

Supported inputs: TXT/Markdown/HTML and DOCX.  Text is extracted with the
standard library only (zipfile + ElementTree for DOCX, HTMLParser for HTML),
then automatically split into chapters using Markdown headings, Chinese
chapter headings (第X章 / 第X回 / 序章 / 楔子 / 尾声 …), English
Chapter/Part headings, or horizontal rules.  Nothing here touches a model or
the network.
"""

from __future__ import annotations

import base64
import binascii
import html
import io
import re
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

from .config import ConfigError

MAX_IMPORT_BYTES = 12 * 1024 * 1024
MAX_IMPORT_CHARS = 4_000_000
MAX_CHAPTERS = 500
SUPPORTED_EXTENSIONS = (".txt", ".md", ".markdown", ".text", ".html", ".htm", ".docx")
LEGACY_UNSUPPORTED = {".doc": "旧版 .doc 暂不支持；请在 Word 中另存为 .docx，或先导出为 TXT/Markdown。"}
OTHER_UNSUPPORTED = {".pdf": "PDF 暂不支持；请先导出为 TXT/Markdown/DOCX。", ".epub": "EPUB 暂不支持；请先转换为 TXT/Markdown/DOCX。"}

_MD_HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_CN_MARKER_RE = re.compile(r"^第\s*[0-9０-９零〇一二两三四五六七八九十百千万]+\s*[章节回卷部篇集]\s*(?:[：:、.\-—·]\s*)?(.*)$")
_EN_MARKER_RE = re.compile(r"(?i)^(?:chapter|part|volume|book)\s+[0-9ivxlcdm]+(?:\b|$)\s*(?:[：:、.\-—]\s*)?(.*)$")
_SPECIAL_HEADING_RE = re.compile(r"^(?:序章|楔子|引子|序言|前言|后记|尾声|终章|番外)(?:[\s：:·\-—].{0,30})?$")
_SEPARATOR_RE = re.compile(r"^\s*(?:(?:\*\s*){3,}|[-—=_*]{3,})\s*$")
_TITLE_LINE_RE = re.compile(r"^《\s*([^》]{1,78}?)\s*》\s*$")
_EMPHASIS_RE = re.compile(r"(\*\*|__|`|\*|_)")


def normalize_text(text: str) -> str:
    text = str(text or "").replace("\ufeff", "").replace("\xa0", " ").replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u200b", "").replace("\u2028", "\n").replace("\u2029", "\n")
    lines = [line.rstrip(" \t") for line in text.split("\n")]
    cleaned: list[str] = []
    blank_run = 0
    for line in lines:
        if line.strip():
            blank_run = 0
            cleaned.append(line)
        else:
            blank_run += 1
            if blank_run <= 1:
                cleaned.append("")
    return "\n".join(cleaned).strip()


def count_text_chars(text: str) -> int:
    return len(re.sub(r"\s+", "", str(text or "")))


def _decode_bytes(data: bytes) -> str:
    if not data:
        raise ConfigError("导入文件为空")
    if len(data) > MAX_IMPORT_BYTES:
        raise ConfigError(f"导入文件过大（{len(data) / 1024 / 1024:.1f} MB）；单次最多 {MAX_IMPORT_BYTES // 1024 // 1024} MB，建议拆分后导入")
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError as exc:
            raise ConfigError("UTF-16 文本解码失败，请另存为 UTF-8 后重试") from exc
    if b"\x00" in data:
        raise ConfigError("文件看起来是二进制格式，不是可导入的文本；支持 TXT / Markdown / HTML / DOCX")
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "big5"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ConfigError("无法识别文本编码；请用 UTF-8 重新保存后导入（也支持 UTF-16 / GB18030）")


class _HTMLTextExtractor(HTMLParser):
    """Convert simple HTML into Markdown-ish text with # heading markers."""

    _BLOCK = {"p", "div", "section", "article", "blockquote", "pre", "li", "ul", "ol", "tr", "table", "hr", "main", "header", "footer", "aside"}
    _SKIP = {"script", "style", "head", "noscript", "svg", "template"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0
        self._heading = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in self._SKIP:
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._heading = int(tag[1])
            self.parts.append("\n\n" + "#" * self._heading + " ")
        elif tag == "br":
            self.parts.append("\n")
        elif tag in self._BLOCK:
            self.parts.append("\n\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in self._SKIP:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self.parts.append("\n\n")
            self._heading = 0
        elif tag in self._BLOCK:
            self.parts.append("\n\n")

    def handle_data(self, data):
        if self._skip_depth:
            return
        text = re.sub(r"[ \t\r\n]+", " ", data)
        if not text.strip():
            if self._heading:
                self.parts.append(" ")
            return
        self.parts.append(text)


def _extract_html(data: bytes) -> str:
    parser = _HTMLTextExtractor()
    parser.feed(_decode_bytes(data))
    parser.close()
    return normalize_text("".join(parser.parts))


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _extract_docx(data: bytes) -> str:
    if len(data) > MAX_IMPORT_BYTES:
        raise ConfigError(f"导入文件过大（{len(data) / 1024 / 1024:.1f} MB）；单次最多 {MAX_IMPORT_BYTES // 1024 // 1024} MB")
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (zipfile.BadZipFile, OSError) as exc:
        raise ConfigError("DOCX 文件损坏或不是有效的 Word 文档") from exc
    with archive:
        try:
            raw = archive.read("word/document.xml")
        except KeyError as exc:
            raise ConfigError("DOCX 内缺少 word/document.xml，无法读取正文") from exc
    if len(raw) > 40 * 1024 * 1024:
        raise ConfigError("DOCX 正文 XML 过大，无法导入")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise ConfigError("DOCX 正文 XML 解析失败") from exc
    blocks: list[str] = []
    for paragraph in root.iter():
        if _local(paragraph.tag) != "p":
            continue
        style = ""
        outline = ""
        for child in paragraph:
            if _local(child.tag) != "pPr":
                continue
            for prop in child:
                name = _local(prop.tag)
                if name == "pStyle":
                    style = next((str(v) for k, v in prop.attrib.items() if _local(k) == "val"), "") or ""
                elif name == "outlineLvl":
                    outline = next((str(v) for k, v in prop.attrib.items() if _local(k) == "val"), "") or ""
        level = 0
        match = re.match(r"(?i)^heading\s*([1-6])$", style.strip()) or re.match(r"^([1-6])$", style.strip())
        if match:
            level = int(match.group(1))
        elif style.strip().lower() == "title":
            level = 1
        elif outline.isdigit() and 0 <= int(outline) <= 5:
            level = int(outline) + 1
        pieces: list[str] = []
        for node in paragraph.iter():
            tag = _local(node.tag)
            if tag == "t":
                pieces.append(node.text or "")
            elif tag == "tab":
                pieces.append("\t")
            elif tag in ("br", "cr"):
                pieces.append("\n")
        text = "".join(pieces).strip()
        if not text:
            continue
        text = re.sub(r"[ \t]+\n", "\n", text)
        if level and "\n" not in text and len(text) <= 80:
            blocks.append("#" * level + " " + text)
        else:
            blocks.append(text)
    return normalize_text("\n\n".join(blocks))


def extract_text(file_name: str, data: bytes) -> str:
    """Decode an external file (TXT/MD/HTML/DOCX) into normalized plain text."""
    name = str(file_name or "").strip()
    suffix = Path(name).suffix.lower()
    if suffix in LEGACY_UNSUPPORTED:
        raise ConfigError(LEGACY_UNSUPPORTED[suffix])
    if suffix in OTHER_UNSUPPORTED:
        raise ConfigError(OTHER_UNSUPPORTED[suffix])
    if suffix not in SUPPORTED_EXTENSIONS and suffix not in ("", ".text"):
        raise ConfigError(f"不支持的文件类型 {suffix or '（无后缀）'}；支持 TXT / Markdown / HTML / DOCX")
    if len(data) > MAX_IMPORT_BYTES:
        raise ConfigError(f"导入文件过大（{len(data) / 1024 / 1024:.1f} MB）；单次最多 {MAX_IMPORT_BYTES // 1024 // 1024} MB")
    if suffix == ".docx":
        text = _extract_docx(data)
    elif suffix in (".html", ".htm"):
        text = _extract_html(data)
    else:
        text = normalize_text(_decode_bytes(data))
    if not text.strip():
        raise ConfigError("导入内容为空：没有可读取的正文文本")
    if len(text) > MAX_IMPORT_CHARS:
        raise ConfigError(f"文本过长（{len(text):,} 字符）；单次最多导入 {MAX_IMPORT_CHARS:,} 字符，请拆分后导入")
    return text


def load_import_source(payload: dict[str, Any]) -> tuple[str, str]:
    """Resolve a request payload ({file_name,file_base64} or {text}) into (filename, text)."""
    file_name = str(payload.get("file_name") or "").strip()
    base64_value = payload.get("file_base64") or payload.get("content_base64")
    if isinstance(base64_value, str) and base64_value.strip():
        encoded = base64_value.strip()
        if "," in encoded[:80] and encoded[:40].lower().startswith("data:"):
            encoded = encoded.split(",", 1)[1]
        if len(encoded) > (MAX_IMPORT_BYTES * 4 // 3) + 1024:
            raise ConfigError(f"导入文件过大；单次最多 {MAX_IMPORT_BYTES // 1024 // 1024} MB")
        try:
            data = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ConfigError("文件内容编码错误（base64 无效）") from exc
        return file_name or "导入文本.txt", extract_text(file_name or "导入文本.txt", data)
    text_value = payload.get("text")
    if text_value is None:
        raise ConfigError("请选择要导入的 TXT / Markdown / HTML / DOCX 文件，或粘贴文本内容")
    if not isinstance(text_value, str):
        raise ConfigError("text 必须是字符串")
    text = normalize_text(text_value)
    if not text.strip():
        raise ConfigError("导入内容为空：请选择文件或粘贴已经写好的正文")
    if len(text) > MAX_IMPORT_CHARS:
        raise ConfigError(f"文本过长（{len(text):,} 字符）；单次最多导入 {MAX_IMPORT_CHARS:,} 字符，请拆分后导入")
    return file_name or "粘贴文本.txt", text


def _strip_heading(text: str) -> str:
    text = _MD_HEADING_RE.sub(lambda m: m.group(2), text)
    return text.strip()


def _clean_title(raw: str) -> str:
    value = _strip_heading(raw or "")
    value = _EMPHASIS_RE.sub("", value).strip(" \t-—·:：")
    match = _CN_MARKER_RE.match(value)
    if match:
        value = match.group(1).strip(" \t-—·:：")
    else:
        match = _EN_MARKER_RE.match(value)
        if match:
            value = match.group(1).strip(" \t-—·:：")
    return value[:60].strip()


def _looks_like_chapter_heading(line: str) -> bool:
    value = line.strip().strip("*_ ").strip()
    if not value or len(value) > 64:
        return False
    if value.endswith(("。", "！", "？", "；", "，", ".", "!", "?", ";")):
        return False
    if _CN_MARKER_RE.match(value) or _EN_MARKER_RE.match(value):
        return True
    return bool(_SPECIAL_HEADING_RE.match(value))


def _suggest_from_text(text: str) -> str:
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    for line in lines[:6]:
        match = _TITLE_LINE_RE.match(line.strip("*_ "))
        if match:
            return match.group(1).strip()[:80]
    if lines:
        first = lines[0]
        match = _MD_HEADING_RE.match(first)
        if match and not _looks_like_chapter_heading(match.group(2)):
            value = _EMPHASIS_RE.sub("", match.group(2)).strip()
            if value and len(value) <= 80:
                return value
    return ""


def suggest_title(file_name: str, text: str) -> str:
    from_text = _suggest_from_text(text)
    if from_text:
        return from_text
    stem = Path(str(file_name or "")).stem.strip()
    stem = re.sub(r"\s*[\(（]\d+[\)）]\s*$", "", stem).strip()
    if stem in ("粘贴文本", "导入文本", "导入文本.txt", "text", "untitled", "paste"):
        return ""
    return stem[:80]


def _make_chapter(title: str, prose: str) -> dict[str, Any]:
    prose = normalize_text(prose)
    return {"title": title.strip()[:60], "prose": prose, "chars": count_text_chars(prose)}


def _split_by_headings(lines: list[str], heading_indexes: list[int], heading_titles: list[str], preamble_mode: str = "chapter") -> list[dict[str, Any]]:
    chapters: list[dict[str, Any]] = []
    first = heading_indexes[0]
    preamble_lines = lines[:first]
    # drop any markdown headings / blank lines from the preamble (book title, subtitle)
    preamble = "\n".join(
        line for line in preamble_lines
        if not _MD_HEADING_RE.match(line.strip()) and not _TITLE_LINE_RE.match(line.strip("*_ "))
    )
    short_preamble = ""
    if preamble.strip():
        preamble_chapter = _make_chapter("前言", preamble)
        if preamble_chapter["chars"] >= 120:
            chapters.append(preamble_chapter)
        else:
            # An epigraph / short intro belongs to the first chapter rather than
            # becoming a tiny "前言" chapter of its own.
            short_preamble = preamble_chapter["prose"]
    for pos, idx in enumerate(heading_indexes):
        end = heading_indexes[pos + 1] if pos + 1 < len(heading_indexes) else len(lines)
        body_lines = lines[idx + 1:end]
        # keep sub-headings as plain lines in the prose
        cleaned_lines = []
        for line in body_lines:
            match = _MD_HEADING_RE.match(line.strip())
            if match:
                cleaned_lines.append(match.group(2).strip())
            else:
                cleaned_lines.append(line)
        chapter = _make_chapter(_clean_title(heading_titles[pos]), "\n".join(cleaned_lines))
        if short_preamble and not chapters:
            chapter["prose"] = normalize_text(short_preamble + "\n\n" + chapter["prose"])
            chapter["chars"] = count_text_chars(chapter["prose"])
        if chapter["chars"] > 0:
            chapters.append(chapter)
    return chapters


def split_chapters(text: str, mode: str = "auto") -> list[dict[str, Any]]:
    """Split normalized text into chapter dicts [{title, prose, chars}]."""
    text = normalize_text(text)
    if not text:
        raise ConfigError("导入内容为空")
    if mode not in ("auto", "single"):
        raise ConfigError("split 只能是 auto 或 single")
    if mode == "single":
        chapter = _make_chapter("", text)
        return [chapter]
    lines = text.split("\n")

    # ---- Markdown heading chapters -----------------------------------------
    md: dict[int, list[tuple[int, str]]] = {}
    for idx, line in enumerate(lines):
        match = _MD_HEADING_RE.match(line.strip())
        if match:
            md.setdefault(len(match.group(1)), []).append((idx, match.group(2).strip()))
    if md:
        multi_levels = [level for level in sorted(md) if len(md[level]) >= 2]
        if multi_levels:
            chosen = multi_levels[0]
            entries = md[chosen]
            indexes = [item[0] for item in entries]
            titles = [item[1] for item in entries]
            chapters = _split_by_headings(lines, indexes, titles)
            if chapters:
                return _enforce_limits(chapters)
        else:
            level = min(md)
            entries = md[level]
            if len(entries) >= 2:
                indexes = [item[0] for item in entries]
                titles = [item[1] for item in entries]
                chapters = _split_by_headings(lines, indexes, titles)
                if chapters:
                    return _enforce_limits(chapters)
            idx, raw_title = entries[0]
            if _looks_like_chapter_heading(raw_title) or _CN_MARKER_RE.match(raw_title.strip("*_ ")) or _EN_MARKER_RE.match(raw_title.strip("*_ ")):
                body = "\n".join(lines[idx + 1:])
                chapters = _split_by_headings(lines, [idx], [raw_title])
                if chapters:
                    return _enforce_limits(chapters)
                if body.strip():
                    return _enforce_limits([_make_chapter(_clean_title(raw_title), body)])
            else:
                # a single H1 is typically the book title, not a chapter.
                body = "\n".join(lines[idx + 1:])
                if body.strip():
                    return _enforce_limits([_make_chapter("", body)])
                return _enforce_limits([_make_chapter("", text)])

    # ---- plain-text chapter headings ---------------------------------------
    indexes: list[int] = []
    titles: list[str] = []
    for idx, line in enumerate(lines):
        stripped = line.strip().strip("*_ ").strip()
        if _looks_like_chapter_heading(stripped):
            indexes.append(idx)
            titles.append(stripped)
    if indexes:
        chapters = _split_by_headings(lines, indexes, titles)
        if chapters:
            return _enforce_limits(chapters)

    # ---- horizontal-rule separated chapters --------------------------------
    separators = [idx for idx, line in enumerate(lines) if _SEPARATOR_RE.match(line)]
    if separators:
        chapters: list[dict[str, Any]] = []
        start = 0
        for idx in [*separators, len(lines)]:
            body = "\n".join(lines[start:idx])
            body = body.strip()
            if body:
                # ignore a leading book-title line in the first segment
                if not chapters:
                    match = _TITLE_LINE_RE.match(body.split("\n", 1)[0].strip())
                    if match:
                        rest = body.split("\n", 1)[1] if "\n" in body else ""
                        body = rest.strip() or body
                if body:
                    chapter = _make_chapter("", body)
                    if chapter["chars"] > 0:
                        chapters.append(chapter)
            start = idx + 1
        if chapters:
            return _enforce_limits(chapters)

    return _enforce_limits([_make_chapter("", text)])


def _enforce_limits(chapters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    chapters = [item for item in chapters if item.get("prose", "").strip()]
    if not chapters:
        raise ConfigError("没有识别到可导入的正文文本")
    if len(chapters) > MAX_CHAPTERS:
        raise ConfigError(f"识别到 {len(chapters)} 章，超过单次导入上限 {MAX_CHAPTERS} 章；请选择“整篇作为一章”或拆分文件后导入")
    total = sum(item["chars"] for item in chapters)
    if total > MAX_IMPORT_CHARS:
        raise ConfigError(f"正文共 {total:,} 字，超过单次导入上限 {MAX_IMPORT_CHARS:,} 字；请拆分后导入")
    return chapters


def analyze_import(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate/extract/split an import request into a preview-friendly analysis."""
    file_name, text = load_import_source(payload)
    mode = str(payload.get("split") or "auto").strip().lower()
    if mode not in ("auto", "single"):
        raise ConfigError("split 只能是 auto 或 single")
    chapters = split_chapters(text, mode)
    total_chars = sum(item["chars"] for item in chapters)
    warnings: list[str] = []
    if mode == "auto" and len(chapters) == 1 and not chapters[0]["title"]:
        warnings.append("未识别到章节标题，整篇将作为第 1 章导入；如原稿有分章，可检查标题格式后重试，或选择“整篇作为一章”。")
    if mode == "single" and len(chapters) == 1:
        warnings.append("已选择“整篇作为一章”：全部内容作为第 1 章导入，不自动分章。")
    return {
        "file_name": file_name,
        "suggested_title": suggest_title(file_name, text),
        "split": mode,
        "chapters": chapters,
        "count": len(chapters),
        "total_chars": total_chars,
        "warnings": warnings,
    }


def preview_payload(analysis: dict[str, Any]) -> dict[str, Any]:
    return {
        "ok": True,
        "file_name": analysis["file_name"],
        "suggested_title": analysis["suggested_title"],
        "split": analysis["split"],
        "count": analysis["count"],
        "total_chars": analysis["total_chars"],
        "warnings": analysis["warnings"],
        "chapters": [
            {
                "index": idx,
                "title": item["title"],
                "chars": item["chars"],
                "preview": re.sub(r"\s+", " ", item["prose"])[:90],
            }
            for idx, item in enumerate(analysis["chapters"], 1)
        ],
    }


def imported_round_record(number: int, seed: int, chapter: dict[str, Any], *, file_name: str, now_iso: str, cast: list[str] | None = None) -> dict[str, Any]:
    """Build a state.rounds record compatible with the reader/exporter for an imported chapter."""
    title = str(chapter.get("title") or "").strip()
    return {
        "number": number,
        "seed": f"{seed}:{number}",
        "rolls": [],
        "event": {"category": "导入原稿", "text": "外部导入的既有正文（未经骰子/模型生成）"},
        "outcome": {"roll": 0, "name": "导入原稿", "description": "从外部文本导入的既有章节"},
        "cast": list(cast or []),
        "options": [],
        "chosen_index": 0,
        "direction": "",
        "user_note": "",
        "manual_dice": {},
        "dialogue": [],
        "prose": chapter["prose"],
        "forks": [],
        "imported": True,
        "imported_from": str(file_name or "粘贴文本"),
        "imported_at": now_iso,
        "chapter_title": title,
    }
