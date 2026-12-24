"""Tests for v0.5.0: importing already-written external manuscripts."""

from __future__ import annotations

import base64
import io
import json
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

from llama_ccp import text_import as ti
from llama_ccp.config import ConfigError, load_project
from llama_ccp.web import WorkbenchServer

ROOT = Path(__file__).resolve().parents[1]

MD_SAMPLE = """# 长夜行

> 一句简介

## 第 1 章 雾起

  夜色很深。

她推门而入。

## 第 2 章 潮落

海面平静。
"""

TXT_SAMPLE = """《长夜行》

第一章 初见

雾港的钟响了。

第二章 重逢

她回来了。

番外 雨夜

雨下了一夜。
"""


def make_docx(paragraphs: list[tuple[str | None, str]]) -> bytes:
    body = []
    for style, text in paragraphs:
        ppr = f'<w:pPr><w:pStyle w:val="{escape(style)}"/></w:pPr>' if style else ""
        body.append(f'<w:p>{ppr}<w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>')
    xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>'
        + "".join(body)
        + "</w:body></w:document>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>')
        archive.writestr("word/document.xml", xml)
    return buffer.getvalue()


class TextImportParsingTests(unittest.TestCase):
    def test_markdown_plain_heading_separator_and_single_modes(self):
        md = ti.analyze_import({"file_name": "长夜行.md", "text": MD_SAMPLE, "split": "auto"})
        self.assertEqual(md["suggested_title"], "长夜行")
        self.assertEqual(md["count"], 2)
        self.assertEqual(md["total_chars"], 21)
        self.assertEqual([c["title"] for c in md["chapters"]], ["雾起", "潮落"])
        self.assertIn("> 一句简介", md["chapters"][0]["prose"], "short epigraph is kept with the first chapter")
        self.assertEqual(md["warnings"], [])
        preview = ti.preview_payload(md)
        self.assertTrue(preview["ok"])
        self.assertEqual(preview["chapters"][0]["title"], "雾起")
        self.assertIn("夜色很深", preview["chapters"][0]["preview"])
        self.assertGreater(preview["chapters"][0]["chars"], 0)

        txt = ti.analyze_import({"file_name": "长夜行.txt", "text": TXT_SAMPLE, "split": "auto"})
        self.assertEqual(txt["suggested_title"], "长夜行")
        self.assertEqual(txt["count"], 3)
        self.assertEqual([c["title"] for c in txt["chapters"]], ["初见", "重逢", "番外 雨夜"])
        self.assertEqual(txt["chapters"][0]["prose"], "雾港的钟响了。")
        self.assertNotIn("《长夜行》", "".join(c["prose"] for c in txt["chapters"]), "book-title line is not imported as a chapter")

        plain = ti.analyze_import({"file_name": "随笔.txt", "text": "只是一个没有标题的段落。\n\n第二段。"})
        self.assertEqual(plain["count"], 1)
        self.assertEqual(plain["chapters"][0]["title"], "")
        self.assertEqual(plain["suggested_title"], "随笔")
        self.assertTrue(any("未识别到章节标题" in w for w in plain["warnings"]))

        single = ti.analyze_import({"file_name": "长夜行.md", "text": MD_SAMPLE, "split": "single"})
        self.assertEqual(single["count"], 1)
        self.assertIn("## 第 1 章 雾起", single["chapters"][0]["prose"])
        self.assertTrue(any("整篇作为一章" in w for w in single["warnings"]))

        separated = ti.analyze_import({"file_name": "分节.txt", "text": "第一段内容。\n\n***\n\n第二段内容。\n\n---\n\n第三段内容。"})
        self.assertEqual(separated["count"], 3)
        self.assertEqual([c["chars"] for c in separated["chapters"]], [6, 6, 6])

        english = ti.analyze_import({"file_name": "book.txt", "text": "Chapter 1: Dawn\n\nText one.\n\nChapter 2 - Dusk\n\nText two.\n\n序章\n\n序幕内容。"})
        self.assertEqual(english["count"], 3)
        self.assertEqual([c["title"] for c in english["chapters"]], ["Dawn", "Dusk", "序章"])

        with self.assertRaises(ConfigError):
            ti.analyze_import({"file_name": "bad.txt", "text": "正文", "split": "bogus"})
        too_many = "\n\n".join(f"第 {i} 章\n\n内容{i}。" for i in range(1, ti.MAX_CHAPTERS + 2))
        with self.assertRaises(ConfigError) as ctx:
            ti.analyze_import({"file_name": "many.txt", "text": too_many})
        self.assertIn("超过单次导入上限", str(ctx.exception))

    def test_docx_html_encodings_base64_and_rejections(self):
        docx = make_docx([
            ("Heading1", "长夜行"),
            ("Heading2", "第 1 章 起雾"),
            (None, "这是 Word 里写好的正文。"),
            ("Heading2", "第 2 章 回声"),
            (None, "还有第二段正文。"),
        ])
        extracted = ti.extract_text("稿件.docx", docx)
        self.assertIn("# 长夜行", extracted)
        self.assertIn("## 第 1 章 起雾", extracted)
        self.assertIn("这是 Word 里写好的正文。", extracted)
        analyzed = ti.analyze_import({"file_name": "稿件.docx", "text": extracted})
        self.assertEqual(analyzed["suggested_title"], "长夜行")
        self.assertEqual(analyzed["count"], 2)
        self.assertEqual([c["title"] for c in analyzed["chapters"]], ["起雾", "回声"])
        self.assertIn("还有第二段正文。", analyzed["chapters"][1]["prose"])

        docx_b64 = base64.b64encode(docx).decode("ascii")
        via_b64 = ti.analyze_import({"file_name": "稿件.docx", "file_base64": docx_b64})
        self.assertEqual(via_b64["count"], 2)
        self.assertEqual(via_b64["suggested_title"], "长夜行")

        html_bytes = (
            "<html><head><title>网页标题</title><style>.x{color:red}</style><script>alert(1)</script></head>"
            "<body><h1>长夜行</h1><h2>第1章 起雾</h2><p>网页上的正文。</p><h2>第2章 回声</h2><p>网页下文。</p>"
            "<h3>小节</h3><p>附注。</p></body></html>"
        ).encode("utf-8")
        html_text = ti.extract_text("稿件.html", html_bytes)
        self.assertIn("# 长夜行", html_text)
        self.assertNotIn("alert(1)", html_text)
        self.assertNotIn("color:red", html_text)
        html_analyzed = ti.analyze_import({"file_name": "稿件.html", "text": html_text})
        self.assertEqual(html_analyzed["suggested_title"], "长夜行")
        self.assertEqual(html_analyzed["count"], 2)
        self.assertIn("小节", html_analyzed["chapters"][1]["prose"], "H3 stays in chapter body without heading markers")
        self.assertNotIn("### 小节", html_analyzed["chapters"][1]["prose"])

        gbk_data = "第一章 起点\n\n雾从海上来。\n".encode("gb18030")
        gbk_text = ti.extract_text("旧稿.txt", gbk_data)
        self.assertIn("雾从海上来", gbk_text)
        gbk_analyzed = ti.analyze_import({"file_name": "旧稿.txt", "text": gbk_text})
        self.assertEqual(gbk_analyzed["count"], 1)
        self.assertEqual(gbk_analyzed["chapters"][0]["title"], "起点")

        utf16_text = ti.extract_text("u16.txt", "第一章 夜航\n\nUTF-16 正文。".encode("utf-16"))
        self.assertIn("UTF-16 正文", utf16_text)

        for name, data, needle in (
            ("稿.pdf", b"%PDF-1.4 fake", "PDF"),
            ("稿.doc", b"legacy", ".doc"),
            ("稿.epub", b"epub", "EPUB"),
            ("稿.exe", b"MZ\x90\x00", "不支持的文件类型"),
        ):
            with self.assertRaises(ConfigError) as ctx:
                ti.extract_text(name, data)
            self.assertIn(needle, str(ctx.exception))
        with self.assertRaises(ConfigError) as ctx:
            ti.extract_text("bad.docx", b"not a zip")
        self.assertIn("DOCX", str(ctx.exception))
        with self.assertRaises(ConfigError):
            ti.extract_text("empty.txt", b"   \n\n")
        with self.assertRaises(ConfigError):
            ti.load_import_source({"file_name": "x.txt", "file_base64": "!!!not-base64!!!"})
        with self.assertRaises(ConfigError):
            ti.load_import_source({})
        with self.assertRaises(ConfigError):
            ti.extract_text("big.txt", b"a" * (ti.MAX_IMPORT_BYTES + 1))
        with self.assertRaises(ConfigError):
            ti.extract_text("binary.txt", b"abc\x00\x00def\x00")


class ManuscriptImportApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        shutil.copytree(ROOT / "templates", self.root / "templates")
        shutil.copytree(ROOT / "examples", self.root / "examples")
        (self.root / "projects").mkdir()
        from tests.test_llama_ccp import FakeEmbedding, FakeLLM

        self.server = WorkbenchServer(
            "127.0.0.1", 0, root=self.root,
            llm_factory=lambda project_dir, settings: FakeLLM(load_project(project_dir)[1]),
            embedding_factory=lambda project_dir, settings: FakeEmbedding(),
        )

    def tearDown(self):
        self.server.server_close()
        self.tmp.cleanup()

    def test_import_as_new_project_then_continue_generation_and_index_memory(self):
        result = self.server.import_external_text({
            "mode": "new", "file_name": "长夜行.md", "text": MD_SAMPLE, "split": "auto",
            "name": "spinning_mist_09", "title": "Spinning Mist 09 · 长夜行", "template": "blank",
        })
        self.assertTrue(result["ok"])
        self.assertTrue(result["is_new"])
        self.assertEqual(result["id"], "spinning_mist_09")
        self.assertEqual(result["title"], "Spinning Mist 09 · 长夜行")
        self.assertEqual(result["imported"]["chapters"], 2)
        self.assertEqual(result["imported"]["total_chars"], 21)
        self.assertEqual(result["imported"]["first_round"], 1)
        self.assertEqual(result["imported"]["last_round"], 2)
        self.assertEqual(result["imported"]["titles"], ["雾起", "潮落"])
        pid = result["id"]
        project = self.root / "projects" / pid
        self.assertTrue((project / "state.json").is_file())
        state = json.loads((project / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(len(state["rounds"]), 2)
        first, second = state["rounds"]
        for idx, record in enumerate((first, second), 1):
            self.assertEqual(record["number"], idx)
            self.assertEqual(record["seed"], f"{state['seed']}:{idx}")
            self.assertTrue(record["imported"])
            self.assertEqual(record["imported_from"], "长夜行.md")
            self.assertEqual(record["event"]["category"], "导入原稿")
            self.assertEqual(record["outcome"]["roll"], 0)
            self.assertEqual(record["options"], [])
            self.assertEqual(record["forks"], [])
            self.assertTrue(record["imported_at"])
        self.assertEqual(first["chapter_title"], "雾起")
        self.assertEqual(second["chapter_title"], "潮落")
        self.assertIn("夜色很深", first["prose"])
        self.assertEqual(second["prose"], "海面平静。")
        novel = (project / "novel.md").read_text(encoding="utf-8")
        self.assertIn("# 《Spinning Mist 09 · 长夜行》", novel)
        self.assertIn("## 第 1 章 雾起", novel)
        self.assertIn("## 第 2 章 潮落", novel)
        self.assertIn("她推门而入。", novel)

        lib = self.server.library_payload()
        item = next(p for p in lib["projects"] if p["id"] == pid)
        self.assertEqual(item["rounds"], 2)
        self.assertEqual(item["imported_chapters"], 2)
        self.assertEqual(item["title"], "Spinning Mist 09 · 长夜行")
        self.assertIn(pid, json.loads((self.root / "projects" / ".library_meta.json").read_text(encoding="utf-8"))["projects"])
        detail = self.server.project_detail(pid)
        self.assertEqual(len(detail["rounds"]), 2)
        self.assertTrue(detail["latest_chapter"]["needs_fork"] is False)
        self.assertTrue(detail["latest_chapter"]["imported"])
        engine = self.server.engine(pid)
        progress = engine.chapter_progress()
        self.assertFalse(progress["needs_fork"])
        self.assertTrue(progress["complete"])
        self.assertEqual(progress["forks"], 0)
        text_export = engine.render_novel("txt")
        self.assertIn("第 1 章 雾起", text_export)
        self.assertIn("第 2 章 潮落", text_export)

        # Memory indexing can pick up imported chapters (witnesses = current characters).
        indexed = engine.memory_index()
        self.assertEqual(indexed["indexed_rounds"], 2)
        self.assertGreater(indexed["chunks"], 0)
        self.assertIn(1, engine.memory.stats().get("chapters", []))
        self.assertIn(2, engine.memory.stats().get("chapters", []))

        # The next generation starts a BRAND NEW chapter (chapters are already complete).
        advanced = engine.advance("继续写下一章")
        self.assertEqual(advanced["number"], 3)
        engine2 = self.server.engine(pid)
        self.assertEqual(len(engine2.state["rounds"]), 3)
        self.assertFalse(engine2.state["rounds"][2].get("imported", False))
        self.assertEqual(engine2.state["rounds"][0]["prose"], first["prose"], "imported prose is never rewritten")
        self.assertEqual(engine2.state["rounds"][1]["prose"], second["prose"])
        self.assertIn("## 第 3 章", (project / "novel.md").read_text(encoding="utf-8"))

    def test_append_import_to_existing_project_and_validation(self):
        created = self.server.create_project({"name": "series_01", "title": "Spinning Mist 01 · 旧稿", "template": "mist_harbor"})
        pid = created["id"]
        engine = self.server.engine(pid)
        first = engine.advance("原来的第一章")
        self.assertEqual(first["number"], 1)
        original_prose = first["prose"]
        result = self.server.import_external_text({
            "mode": "append", "pid": pid, "file_name": "补稿.txt", "text": TXT_SAMPLE, "split": "auto",
        })
        self.assertTrue(result["ok"])
        self.assertFalse(result["is_new"])
        self.assertEqual(result["id"], pid)
        self.assertEqual(result["imported"]["first_round"], 2)
        self.assertEqual(result["imported"]["last_round"], 4)
        self.assertEqual(result["imported"]["titles"], ["初见", "重逢", "番外 雨夜"])
        detail = self.server.project_detail(pid)
        self.assertEqual(len(detail["rounds"]), 4)
        self.assertEqual(detail["rounds"][0]["prose"], original_prose, "existing generated chapter untouched")
        self.assertFalse(detail["rounds"][0].get("imported", False))
        self.assertEqual(detail["rounds"][1]["number"], 2)
        self.assertTrue(detail["rounds"][1]["imported"])
        self.assertEqual(detail["rounds"][1]["chapter_title"], "初见")
        self.assertEqual(detail["rounds"][3]["chapter_title"], "番外 雨夜")
        self.assertEqual(detail["rounds"][3]["prose"], "雨下了一夜。")
        self.assertIn("## 第 4 章 番外 雨夜", (self.root / "projects" / pid / "novel.md").read_text(encoding="utf-8"))
        item = next(p for p in self.server.library_payload()["projects"] if p["id"] == pid)
        self.assertEqual(item["rounds"], 4)
        self.assertEqual(item["imported_chapters"], 3)
        # imported last chapter is complete → next generation opens chapter 5
        advanced = self.server.engine(pid).advance("继续")
        self.assertEqual(advanced["number"], 5)

        before_state = (self.root / "projects" / pid / "state.json").read_text(encoding="utf-8")
        # validation failures leave the project untouched.
        with self.assertRaises(ConfigError):
            self.server.import_external_text({"mode": "append", "pid": "missing", "text": "正文"})
        with self.assertRaises(ConfigError):
            self.server.import_external_text({"mode": "append", "pid": pid, "text": "   "})
        with self.assertRaises(ConfigError):
            self.server.import_external_text({"mode": "append", "pid": pid, "file_name": "a.pdf", "file_base64": base64.b64encode(b"%PDF").decode()})
        with self.assertRaises(ConfigError):
            self.server.import_external_text({"mode": "weird", "pid": pid, "text": "正文"})
        with self.assertRaises(ConfigError):
            self.server.import_external_text({"mode": "new", "text": "没有书名也没有文件名的粘贴文本"})
        with self.assertRaises(ConfigError):
            self.server.import_external_text({"mode": "new", "text": MD_SAMPLE, "name": "series_01", "title": "重名"})
        self.assertEqual((self.root / "projects" / pid / "state.json").read_text(encoding="utf-8"), before_state)
        self.assertFalse((self.root / "projects" / "series_01_copy").exists())
        # busy guard
        self.server.active_jobs[pid] = object()  # type: ignore[assignment]
        try:
            with self.assertRaises(Exception) as busy:
                self.server.import_external_text({"mode": "append", "pid": pid, "text": "补一段。"})
            self.assertIn("正在生成", str(busy.exception))
            with self.assertRaises(Exception) as busy_new:
                self.server.import_external_text({"mode": "new", "text": "正文。", "title": "忙时新项目", "name": "busy_new"})
            self.assertIn("正在生成", str(busy_new.exception))
            self.assertFalse((self.root / "projects" / "busy_new").exists())
        finally:
            self.server.active_jobs.pop(pid, None)

    def test_new_project_from_docx_base64_defaults_and_frontend_assets(self):
        docx = make_docx([
            ("Heading1", "潮汐回声"),
            ("Heading2", "第 1 章 归港"),
            (None, "轮船靠岸的时候，雾还没有散。"),
            ("Heading2", "第 2 章 灯下"),
            (None, "灯塔的光扫过海面。"),
        ])
        result = self.server.import_external_text({
            "mode": "new", "file_name": "潮汐回声.docx", "file_base64": base64.b64encode(docx).decode(), "split": "auto", "template": "blank",
        })
        self.assertTrue(result["is_new"])
        self.assertEqual(result["id"], "spinning_mist_01", "name omitted → next Spinning Mist series folder")
        self.assertEqual(result["title"], "潮汐回声", "title omitted → suggested from docx H1")
        self.assertEqual(result["imported"]["chapters"], 2)
        detail = self.server.project_detail(result["id"])
        self.assertEqual(detail["rounds"][0]["chapter_title"], "归港")
        self.assertEqual(detail["rounds"][1]["chapter_title"], "灯下")
        self.assertIn("轮船靠岸", detail["rounds"][0]["prose"])

        preview = self.server.preview_import({"file_name": "潮汐回声.docx", "file_base64": base64.b64encode(docx).decode()})
        self.assertEqual(preview["count"], 2)
        self.assertEqual(preview["suggested_title"], "潮汐回声")
        self.assertEqual(preview["chapters"][1]["title"], "灯下")
        self.assertEqual(self.server.registry[result["id"]].name, "spinning_mist_01")

        app_js = (ROOT / "llama_ccp" / "web" / "ide" / "app.js").read_text(encoding="utf-8")
        for token in (
            "openImportModal", "readFileAsBase64", "/api/import/preview", "/api/import/apply",
            "导入已有文本", "从外部导入已有文本", "选择外部文本文件", "或直接粘贴文本", "自动识别章节", "整篇作为一章",
            "import-file", "import-paste", "import-title", "import-name", "import-template", "import-split",
            "chapter_title", "record.imported", "导入原稿", "补索引",
            'accept: ".txt,.md,.markdown,.text,.html,.htm,.docx"', '"import-text"',
        ):
            self.assertIn(token, app_js, token)
        theme_css = (ROOT / "llama_ccp" / "web" / "ide" / "theme.css").read_text(encoding="utf-8")
        for token in (".import-drop", ".import-preview", ".import-chapter-row", ".import-paste"):
            self.assertIn(token, theme_css, token)
        web_py = (ROOT / "llama_ccp" / "web.py").read_text(encoding="utf-8")
        for token in ("/api/import/preview", "/api/import/apply", "def preview_import", "def import_external_text", "24 * 1024 * 1024", "text_import"):
            self.assertIn(token, web_py, token)
        engine_py = (ROOT / "llama_ccp" / "engine.py").read_text(encoding="utf-8")
        self.assertIn("and not latest.get(\"imported\")", engine_py)
        self.assertIn("chapter_title", engine_py)
        self.assertTrue((ROOT / "llama_ccp" / "text_import.py").is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
