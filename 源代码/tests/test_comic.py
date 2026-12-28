"""AI comic-drama pipeline: script export, shot prompts and import handoff."""
from __future__ import annotations

import json
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from llama_ccp import comic
from llama_ccp.config import load_project
from llama_ccp.web import WorkbenchServer

ROOT = Path(__file__).resolve().parents[1]


class ComicPipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "projects" / "demo"
        self.project.parent.mkdir(parents=True)
        shutil.copytree(ROOT / "examples" / "mist_harbor", self.project)
        from tests.test_llama_ccp import FakeEmbedding, FakeLLM
        self.FakeLLM = FakeLLM; self.FakeEmbedding = FakeEmbedding
        self.llms = []
        def llm_factory(project, settings):
            fake = FakeLLM(load_project(project)[1]); self.llms.append(fake); return fake
        self.server = WorkbenchServer("127.0.0.1", 0, root=self.root, llm_factory=llm_factory,
                                      embedding_factory=lambda project, settings: FakeEmbedding())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True); self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.thread.join(timeout=3); self.tmp.cleanup()

    def _json(self, path, method="GET", body=None):
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method, headers={"Content-Type": "application/json"} if data else {})
        try:
            with urllib.request.urlopen(req, timeout=30) as r: return json.loads(r.read().decode())
        except urllib.error.HTTPError as e: raise AssertionError(e.read().decode())

    def _make_chapter(self):
        engine = self.server.engine("demo")
        engine.step("测试章节")
        self.assertTrue(engine.state["rounds"])

    def test_handoff_dir_accepts_explorer_copy_as_path_quotes(self):
        self.assertEqual(comic.clean_handoff_dir('  "D:\\AI 漫剧\\收件箱 (4)"  '), r"D:\AI 漫剧\收件箱 (4)")
        self.assertEqual(comic.clean_handoff_dir("“D:\\AI 漫剧\\收件箱”"), r"D:\AI 漫剧\收件箱")
        self.assertEqual(comic.clean_handoff_dir("\ufeffD:\\AI 漫剧\\收件箱\u200b"), r"D:\AI 漫剧\收件箱")
        self._make_chapter()
        target = self.root / "交接 收件箱 (4)" / "AI漫画"
        quoted = f'  "{target}"  '
        result = self._json("/api/projects/demo/comic/pipeline", "POST", {
            "chapters": [1], "target_duration": 30, "art_style": "日系动画电影感",
            "aspect_ratio": "9:16", "handoff_dir": quoted,
        })
        self.assertEqual(Path(result["episode"]["exports"]["handoff_dir"]), target.resolve())
        self.assertTrue((target / "script.md").is_file())
        self.assertTrue((target / "storyboard.csv").is_file())
        self.assertTrue((target / "prompts_jimeng.txt").is_file())
        # Re-export with Chinese quotes and whitespace from a copied chat/path string.
        exported = self._json("/api/projects/demo/comic/export", "POST", {
            "episode_id": result["episode"]["id"], "handoff_dir": f"“{target}” ",
        })
        self.assertEqual(Path(exported["handoff"]["dir"]), target.resolve())
        self.assertTrue((target / "storyboard.csv").is_file())

    def test_pipeline_creates_script_shots_prompts_and_handoff_files(self):
        self._make_chapter()
        before = (self.project / "novel.md").read_text(encoding="utf-8")
        result = self._json("/api/projects/demo/comic/pipeline", "POST", {"chapters": [1], "target_duration": 30, "art_style": "日系动画电影感", "aspect_ratio": "9:16"})
        ep = result["episode"]
        self.assertEqual(ep["status"], "storyboard")
        self.assertEqual([s["id"] for s in ep["script"]["scenes"]], ["S01"])
        self.assertEqual(ep["script"]["scenes"][0]["beats"][1]["type"], "dialogue")
        self.assertEqual(len(ep["storyboard"]["shots"]), 2)
        self.assertEqual(ep["storyboard"]["total_duration"], 30.0)
        self.assertIn("Black-haired girl", ep["storyboard"]["shots"][0]["image_prompt"])
        self.assertIsNone(__import__("re").search(r"[\u3400-\u9fff]", ep["storyboard"]["shots"][0]["image_prompt"] + ep["storyboard"]["shots"][0]["negative_prompt"]))
        self.assertTrue(ep["storyboard"]["shots"][0]["negative_prompt"])
        # 导出文件写入稳定交接目录
        self.assertEqual(ep["exports"]["handoff_dir"], "comic/inbox")
        self.assertEqual(ep["exports"]["dir"], "comic/episodes/ep-001/exports")
        state = self._json("/api/projects/demo/comic")
        handoff = Path(state["handoff_dir"])
        self.assertTrue((handoff / "script.md").is_file())
        self.assertTrue((handoff / "storyboard.csv").is_file())
        self.assertTrue((handoff / "typetale_ai_import.md").is_file())
        self.assertTrue((handoff / "prompts_jimeng.txt").is_file())
        self.assertTrue((handoff / "prompts_doubao.txt").is_file())
        csv_text = (handoff / "storyboard.csv").read_bytes()
        self.assertTrue(csv_text.startswith(b"\xef\xbb\xbf"))
        self.assertIn("SH001", csv_text.decode("utf-8"))
        self.assertIn("image_prompt", json.loads((handoff / "storyboard.json").read_text(encoding="utf-8"))["shots"][0])
        package = json.loads((handoff / "ai_comic_package.json").read_text(encoding="utf-8"))
        self.assertEqual(package["format"], "spinning-mist-ai-comic-v1")
        self.assertEqual(len(package["episode"]["storyboard"]["shots"]), 2)
        self.assertEqual((self.project / "novel.md").read_text(encoding="utf-8"), before)
        self.assertIn("中间剧本", state["script_markdown"])
        self.assertIn("SH001", state["storyboard_markdown"])
        self.assertEqual(len(state["prompts"]), 2)
        self.assertTrue(any(c["purpose"] == "comic" for llm in self.llms for c in llm.calls))
        models = self._json("/api/projects/demo/models")
        self.assertIn("comic", [p["id"] for p in models["purposes"]])
        self.assertEqual(models["routing"]["comic"], "primary")

        # Copying the project to another machine/path must not keep old absolute paths.
        moved = self.root / "other-machine" / "projects" / "demo"
        shutil.copytree(self.project, moved)
        moved_ep = comic.load_episode(moved)
        exports_dir, moved_handoff, fallback = comic.resolve_export_paths(moved, moved_ep)
        self.assertEqual(exports_dir, (moved / "comic" / "episodes" / "ep-001" / "exports").resolve())
        self.assertEqual(moved_handoff, (moved / "comic" / "inbox").resolve())
        self.assertFalse(fallback)
        # Legacy metadata containing an old machine's absolute path also falls back safely.
        moved_ep["exports"]["handoff_dir"] = r"Z:\OldMachine\nowhere\inbox"
        _, fallback_dir, was_fallback = comic.resolve_export_paths(moved, moved_ep)
        self.assertTrue(was_fallback)
        self.assertEqual(fallback_dir, (moved / "comic" / "inbox").resolve())

    def test_script_only_can_export_but_storyboard_requires_script(self):
        self._make_chapter()
        failed = urllib.request.Request(self.base + "/api/projects/demo/comic/storyboard", data=b"{}", method="POST", headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as ctx: urllib.request.urlopen(failed, timeout=20)
        self.assertEqual(ctx.exception.code, 400)
        result = self._json("/api/projects/demo/comic/script", "POST", {"chapters": "1", "art_style": "国风厚涂"})
        ep = result["episode"]
        self.assertEqual(ep["status"], "script")
        self.assertIsNone(ep["storyboard"])
        exported = Path(result["export"]["dir"])
        self.assertTrue((exported / "script.md").is_file())
        self.assertFalse((exported / "storyboard.csv").exists())
        state = self._json("/api/projects/demo/comic")
        self.assertEqual(state["storyboard_markdown"], "")
        # Editing the intermediate script is allowed; malformed selections are rejected.
        ep["script"]["title"] = "改过的标题"
        saved = self._json("/api/projects/demo/comic/save", "POST", {"episode_id": ep["id"], "script": ep["script"]})
        self.assertEqual(saved["episode"]["script"]["title"], "改过的标题")
        with self.assertRaises(AssertionError):
            self._json("/api/projects/demo/comic/script", "POST", {"chapters": [99]})

    def test_normalizers_reject_empty_or_nonsense_and_clip_durations(self):
        with self.assertRaises(comic.ComicError):
            comic.normalize_script({}, default_title="x", options={})
        raw = {"shots": [{"image_prompt": "夜雾钟楼，少女仰望", "duration": 100}, {"image_prompt": "", "duration": 3}]}
        board = comic.normalize_shots(raw, default_title="x", options={"aspect_ratio": "16:9"})
        self.assertEqual(len(board["shots"]), 1); self.assertEqual(board["shots"][0]["duration"], 15.0)
        self.assertEqual(board["aspect_ratio"], "16:9")
        with self.assertRaises(comic.ComicError):
            comic.normalize_shots({"shots": []}, default_title="x", options={})
        with self.assertRaises(comic.ComicError):
            comic.normalize_shots({"shots": [{"image_prompt": "钟楼夜景，少女仰望"}]}, default_title="x", options={}, require_english=True)
        english = comic.normalize_shots({"shots": [{"image_prompt": "A girl looking up at a clock tower at night"}]}, default_title="x", options={}, require_english=True)
        self.assertIn("low resolution", english["shots"][0]["negative_prompt"])
        self.assertIn("English only", " ".join(m["content"] for m in comic.shots_llm_messages(__import__("types").SimpleNamespace(title="x"), {"script": {"scenes": []}, "options": {}})))

    def test_scene_batches_are_bounded_and_durations_fit_target(self):
        ep = {"script": {"scenes": [
            {"id": "S01", "beats": [{"type": "action", "text": str(i)} for i in range(3)]},
            {"id": "S02", "beats": [{"type": "action", "text": str(i)} for i in range(3)]},
            {"id": "S03", "beats": [{"type": "action", "text": str(i)} for i in range(3)]},
        ]}}
        batches = comic.storyboard_scene_batches(ep, max_beats=6)
        self.assertEqual([[s["id"] for s in b] for b in batches], [["S01", "S02"], ["S03"]])
        shots = [{"duration": 5.0} for _ in range(20)]
        comic.fit_durations_to_target(shots, 60)
        self.assertAlmostEqual(sum(s["duration"] for s in shots), 60.0, places=1)
        self.assertTrue(all(1.0 <= s["duration"] <= 15.0 for s in shots))

    def test_exports_include_script_before_shots(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "p"; shutil.copytree(ROOT / "examples" / "mist_harbor", p)
            ep = comic.new_episode(p, title="t", chapters=[1], options={})
            ep["script"] = comic.normalize_script({"scenes": [{"beats": [{"type": "action", "text": "她抬头"}]}], "title": "t"}, default_title="t", options={})
            meta = comic.write_exports(p, ep)
            self.assertIn("script.md", meta["files"]); self.assertNotIn("storyboard.csv", meta["files"])
            board = comic.normalize_shots({"shots": [{"image_prompt": "女孩抬头看钟楼", "duration": 3}]}, default_title="t", options={})
            ep["storyboard"] = board; meta = comic.write_exports(p, ep)
            self.assertIn("typetale_ai_import.md", meta["files"]); self.assertIn("typetale_ai_import.md", comic.export_files(ep))


if __name__ == "__main__":
    unittest.main()
