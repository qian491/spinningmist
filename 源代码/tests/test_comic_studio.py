"""Tests for the 10x short-drama studio upgrade (quality, exports, concurrency, resume)."""
from __future__ import annotations

import copy
import io
import json
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from llama_ccp import comic
from llama_ccp.config import load_project
from llama_ccp.web import WorkbenchServer

ROOT = Path(__file__).resolve().parents[1]


def _fixture_episode() -> dict:
    name = "林夏"
    script = {
        "title": "雾港钟声", "logline": "一声不该响起的钟，引出雾里的秘密。", "tone": "悬疑",
        "art_style": "日系动画电影感", "aspect_ratio": "9:16",
        "characters": [{
            "name": name, "appearance": "black-haired young woman with amber eyes",
            "outfit": "long navy coat and a red scarf", "voice": "calm and low", "personality": "brave and observant",
        }],
        "scenes": [
            {"id": "S01", "location": "钟楼石阶", "time": "夜", "summary": "主角发现钟声异常", "characters": [name],
             "beats": [
                 {"id": "B01-01", "type": "action", "character": "", "text": "她停在石阶上抬头望向钟楼。", "emotion": ""},
                 {"id": "B01-02", "type": "dialogue", "character": name, "text": "这钟声不对。", "emotion": "警惕"},
             ]},
            {"id": "S02", "location": "钟楼下的雾巷", "time": "夜", "summary": "主角向雾里走去", "characters": [name],
             "beats": [
                 {"id": "B02-01", "type": "narration", "character": "", "text": "雾里藏着第二个钟声。", "emotion": ""},
                 {"id": "B02-02", "type": "action", "character": "", "text": "她握紧伞柄，慢慢走进雾中。", "emotion": ""},
             ]},
        ],
    }
    prompts = [
        "Cinematic anime film still, a black-haired young woman with amber eyes wearing a long navy coat and a red scarf, looking up at an old clock tower on wet stone steps at night, pale fog, cold blue rim light, 9:16 vertical composition, detailed background.",
        "Medium close-up of a black-haired young woman with amber eyes in a long navy coat and red scarf, wary expression, hand resting on a stone railing, old clock tower behind her, drifting mist, moonlight, anime film style, 9:16 frame.",
        "Wide shot from behind of a young woman in a navy coat and red scarf stepping into a narrow foggy alley below a clock tower, warm street lamp on wet cobblestones, deep shadows, cinematic anime background, vertical 9:16.",
        "Low-angle anime film frame, a young woman with black hair and a red scarf holding an umbrella in a dense foggy alley, clock tower silhouette behind, drifting blue mist, moody teal lighting, sharp linework, 9:16 vertical composition.",
    ]
    board = {
        "title": "雾港钟声", "art_style": "日系动画电影感", "aspect_ratio": "9:16",
        "negative_prompt": comic.DEFAULT_NEGATIVE,
        "shots": [
            {"id": "SH001", "scene_id": "S01", "duration": 3.0, "shot_size": "全景", "camera": "缓慢推近",
             "characters": [name], "action": "她停在石阶上抬头望向钟楼。", "dialogue": "这钟声不对。",
             "speaker": name, "narration": "", "sfx": "钟声", "image_prompt": prompts[0],
             "negative_prompt": comic.DEFAULT_NEGATIVE},
            {"id": "SH002", "scene_id": "S01", "duration": 3.0, "shot_size": "近景", "camera": "固定",
             "characters": [name], "action": "她露出警惕的神色。", "dialogue": "", "speaker": "",
             "narration": "", "sfx": "风声", "image_prompt": prompts[1], "negative_prompt": comic.DEFAULT_NEGATIVE},
            {"id": "SH003", "scene_id": "S02", "duration": 3.0, "shot_size": "远景", "camera": "跟拍",
             "characters": [name], "action": "她走进雾巷。", "dialogue": "", "speaker": "",
             "narration": "雾里藏着第二个钟声。", "sfx": "脚步", "image_prompt": prompts[2],
             "negative_prompt": comic.DEFAULT_NEGATIVE},
            {"id": "SH004", "scene_id": "S02", "duration": 3.0, "shot_size": "中景", "camera": "仰拍",
             "characters": [name], "action": "她握紧伞柄。", "dialogue": "", "speaker": "",
             "narration": "", "sfx": "雾鸣", "image_prompt": prompts[3], "negative_prompt": comic.DEFAULT_NEGATIVE},
        ],
        "total_duration": 12.0, "generated_at": "2026-01-01T00:00:00+00:00",
    }
    return {
        "id": "ep-001", "title": "雾港钟声", "status": "storyboard",
        "created_at": "2026-01-01T00:00:00+00:00", "updated_at": "2026-01-01T00:00:00+00:00",
        "source": {"project_id": "demo", "chapters": [1]},
        "options": {"art_style": "日系动画电影感", "aspect_ratio": "9:16", "target_duration": 12, "creative_brief": ""},
        "script": script, "storyboard": board, "exports": {}, "review": {},
    }


class ComicStudioUnitTests(unittest.TestCase):
    def test_quality_audit_scores_clean_episode_and_detects_problems(self):
        ep = _fixture_episode()
        report = comic.audit_episode(ep)
        self.assertEqual(report["score"], 100.0)
        self.assertEqual(sum(check["max_score"] for check in report["checks"]), 100)
        self.assertEqual(report["grade"], "S")
        self.assertTrue(report["ready"])
        self.assertEqual(report["summary"]["errors"], 0)

        broken = copy.deepcopy(ep)
        broken["options"]["target_duration"] = 20
        broken["storyboard"]["total_duration"] = 99.0
        broken["storyboard"]["shots"][0]["image_prompt"] = "黑发少女站在钟楼下抬头看"
        broken["storyboard"]["shots"][1]["scene_id"] = "S99"
        broken["storyboard"]["shots"][1]["negative_prompt"] = ""
        broken["storyboard"]["shots"][1]["dialogue"] = "这钟声不对。"
        broken["storyboard"]["shots"][1]["speaker"] = ""
        broken["storyboard"]["shots"][2]["image_prompt"] = broken["storyboard"]["shots"][3]["image_prompt"]
        broken["storyboard"]["shots"][2]["scene_id"] = "S01"
        broken["storyboard"]["shots"][3]["scene_id"] = "S01"
        bad_report = comic.audit_episode(broken)
        codes = {issue["code"] for issue in bad_report["issues"]}
        self.assertLess(bad_report["score"], 85)
        self.assertFalse(bad_report["ready"])
        self.assertIn("prompt_not_english", codes)
        self.assertIn("scene_id_invalid", codes)
        self.assertIn("speaker_missing", codes)
        self.assertIn("total_duration_mismatch", codes)
        self.assertIn("scene_uncovered", codes)
        self.assertIn("duplicate_prompt", codes)
        self.assertIn("duration_off", codes)

        repaired = comic.repair_episode(broken)
        self.assertTrue(repaired["changes"])
        fixed_ep = repaired["episode"]
        self.assertEqual(fixed_ep["storyboard"]["total_duration"], 20.0)
        self.assertEqual(fixed_ep["storyboard"]["shots"][1]["speaker"], "林夏")
        self.assertEqual(fixed_ep["storyboard"]["shots"][1]["scene_id"], "S01")
        self.assertTrue(fixed_ep["storyboard"]["shots"][1]["negative_prompt"])
        self.assertAlmostEqual(sum(s["duration"] for s in fixed_ep["storyboard"]["shots"]), 20.0, places=1)
        after_codes = {issue["code"] for issue in repaired["report"]["issues"]}
        self.assertNotIn("speaker_missing", after_codes)
        self.assertNotIn("scene_id_invalid", after_codes)
        self.assertNotIn("total_duration_mismatch", after_codes)
        self.assertNotIn("duration_off", after_codes)
        self.assertIn("prompt_not_english", after_codes)
        self.assertGreater(repaired["report"]["score"], bad_report["score"])
        self.assertFalse(repaired["report"]["ready"])  # Chinese prompt still needs a model/human rewrite.

    def test_script_only_and_no_script_states_are_safe(self):
        empty = comic.audit_episode({})
        self.assertEqual(empty["score"], 0)
        self.assertFalse(empty["ready"])
        script_only = _fixture_episode()
        script_only["storyboard"] = None
        report = comic.audit_episode(script_only)
        self.assertEqual(report["grade"], "待分镜")
        self.assertFalse(report["ready"])
        self.assertIn("no_storyboard", {issue["code"] for issue in report["issues"]})
        self.assertEqual(comic.repair_episode(script_only)["changes"], [])

    def test_exports_timeline_srt_continuity_and_bundle(self):
        ep = _fixture_episode()
        rows = comic.timeline_rows(ep)
        self.assertEqual([row["start"] for row in rows], [0.0, 3.0, 6.0, 9.0])
        self.assertEqual([row["end"] for row in rows], [3.0, 6.0, 9.0, 12.0])
        self.assertEqual(rows[0]["start_timecode"], "00:00:00.000")
        overview = comic.timeline_overview(ep)
        self.assertEqual(len(overview), 4)
        self.assertEqual(set(overview[0]), {"index", "shot_id", "scene_id", "start", "end", "duration", "has_image"})

        srt = comic.srt_text(ep)
        self.assertIn("00:00:00,000 --> 00:00:03,000", srt)
        self.assertIn("林夏：这钟声不对。", srt)
        self.assertIn("00:00:06,000 --> 00:00:09,000", srt)
        self.assertIn("旁白：雾里藏着第二个钟声。", srt)
        self.assertEqual(srt.count("-->"), 2)  # one dialogue cue + one narration cue
        self.assertTrue(srt.rstrip().endswith("旁白：雾里藏着第二个钟声。"))

        with_narration = copy.deepcopy(ep)
        with_narration["storyboard"]["shots"][0]["narration"] = "第一声钟响来自雾里。"
        mixed_srt = comic.srt_text(with_narration)
        self.assertEqual(mixed_srt.count("-->"), 3)
        self.assertIn("00:00:00,000 --> ", mixed_srt)
        self.assertIn(" --> 00:00:03,000", mixed_srt)

        files = comic.export_files(ep)
        for name in ("timeline.csv", "subtitles.srt", "continuity.md", "quality_report.json", "ai_comic_package.json"):
            self.assertIn(name, files)
        self.assertIn("林夏", files["continuity.md"])
        self.assertIn("SH001", files["timeline.csv"])
        self.assertIn("林夏", files["timeline.csv"])
        self.assertTrue(files["timeline.csv"].startswith("\ufeff"))
        report = json.loads(files["quality_report.json"])
        self.assertEqual(report["score"], 100.0)

        bundle = comic.export_zip_bytes(ep)
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            names = set(archive.namelist())
            self.assertIn("timeline.csv", names)
            self.assertIn("subtitles.srt", names)
            self.assertIn("README.txt", names)
            self.assertFalse(any(".." in name or name.startswith("/") for name in names))
            self.assertTrue(archive.read("timeline.csv").startswith(b"\xef\xbb\xbf"))
            self.assertIn("雾港钟声", archive.read("README.txt").decode("utf-8"))

    def test_prompt_builders_include_short_drama_pacing_and_continuity(self):
        ep = _fixture_episode()
        with_more_beats = copy.deepcopy(ep)
        first = with_more_beats["script"]["scenes"][0]
        for index in range(4):
            first["beats"].append({"id": f"B01-X{index}", "type": "action", "character": "", "text": "动作", "emotion": ""})
        second = with_more_beats["script"]["scenes"][1]
        for index in range(4):
            second["beats"].append({"id": f"B02-X{index}", "type": "action", "character": "", "text": "动作", "emotion": ""})
        batches = comic.storyboard_scene_batches(with_more_beats)
        self.assertEqual([[scene["id"] for scene in batch] for batch in batches], [["S01"], ["S02"]])
        messages = comic.shots_llm_messages(
            type("Project", (), {"title": "测试"})(), with_more_beats, scene_batch=batches[1], shot_start=1,
            previous_shots=[with_more_beats["storyboard"]["shots"][0]],
        )
        joined = "\n".join(message["content"] for message in messages)
        self.assertIn("前序镜头", joined)
        self.assertIn("SH001", joined)
        self.assertIn("短剧节奏", joined)
        self.assertIn("约 ", joined)
        script_messages = comic.script_llm_messages(type("Project", (), {"title": "测试"})(), [], [{"number": 1, "title": "章", "text": "正文"}], {"target_duration": 60, "art_style": "x", "aspect_ratio": "9:16"})
        script_text = "\n".join(message["content"] for message in script_messages)
        self.assertIn("前 3 秒", script_text)
        self.assertIn("10–15 秒", script_text)
        rewrites = comic.regenerate_shot_messages(type("Project", (), {"title": "测试"})(), ep, "SH002", instructions="更有压迫感")
        rewrite_text = "\n".join(message["content"] for message in rewrites)
        self.assertIn("更有压迫感", rewrite_text)
        self.assertIn("只重写指定的一镜", rewrite_text)


class ComicStudioApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "projects" / "demo"
        self.project.parent.mkdir(parents=True)
        shutil.copytree(ROOT / "examples" / "mist_harbor", self.project)
        from tests.test_llama_ccp import FakeEmbedding, FakeLLM
        self.llms = []

        def factory(project, settings):
            fake = FakeLLM(load_project(project)[1])
            self.llms.append(fake)
            return fake

        self.server = WorkbenchServer(
            "127.0.0.1", 0, root=self.root, llm_factory=factory,
            embedding_factory=lambda project, settings: FakeEmbedding(),
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.tmp.cleanup()

    def _json(self, path, method="GET", body=None):
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        request = urllib.request.Request(self.base + path, data=data, method=method, headers={"Content-Type": "application/json"} if data else {})
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise AssertionError(exc.read().decode("utf-8"))

    def _bytes(self, path):
        with urllib.request.urlopen(self.base + path, timeout=30) as response:
            return response.headers, response.read()

    def _make_pipeline(self):
        self.server.engine("demo").step("测试章节")
        return self._json("/api/projects/demo/comic/pipeline", "POST", {
            "chapters": [1], "target_duration": 30, "art_style": "日系动画电影感", "aspect_ratio": "9:16",
        })

    def test_state_contains_quality_stats_timeline_and_episode_library(self):
        result = self._make_pipeline()
        ep = result["episode"]
        state = self._json("/api/projects/demo/comic")
        self.assertEqual(state["episode"]["id"], ep["id"])
        self.assertEqual(state["quality"]["score"], 100.0)
        self.assertTrue(state["quality"]["ready"])
        self.assertEqual(state["stats"]["shots"], 2)
        self.assertEqual(state["stats"]["total_duration"], 30.0)
        self.assertEqual(len(state["timeline"]), 2)
        self.assertEqual(state["timeline"][0]["start"], 0.0)
        self.assertGreaterEqual(state["recommended_parallel"], 1)

        handoff = Path(state["handoff_dir"])
        for name in ("timeline.csv", "subtitles.srt", "continuity.md", "quality_report.json", "script.md"):
            self.assertTrue((handoff / name).is_file(), name)

        duplicate = self._json("/api/projects/demo/comic/episodes/duplicate", "POST", {"episode_id": ep["id"]})
        copy_ep = duplicate["episode"]
        self.assertEqual(copy_ep["id"], "ep-002")
        self.assertIn("副本", copy_ep["title"])
        self.assertEqual(len(copy_ep["storyboard"]["shots"]), 2)
        self.assertNotIn("generated_images", copy_ep)
        self.assertEqual(len(self._json("/api/projects/demo/comic")["episodes"]), 2)
        selected = self._json("/api/projects/demo/comic?episode_id=ep-001")
        self.assertEqual(selected["episode"]["id"], "ep-001")

        renamed = self._json("/api/projects/demo/comic/episodes/rename", "POST", {"episode_id": "ep-002", "title": "第二版 · 雨夜"})
        self.assertEqual(renamed["episode"]["title"], "第二版 · 雨夜")
        headers, payload = self._bytes("/api/projects/demo/comic/bundle?episode_id=ep-002")
        self.assertEqual(headers.get("Content-Type"), "application/zip")
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            names = set(archive.namelist())
            self.assertTrue({"timeline.csv", "subtitles.srt", "quality_report.json", "README.txt"} <= names)
            self.assertFalse(any(".." in name or name.startswith("/") for name in names))

        deleted = self._json("/api/projects/demo/comic/episodes/delete", "POST", {"episode_id": "ep-002"})
        self.assertEqual(deleted["id"], "ep-002")
        self.assertEqual([item["id"] for item in deleted["episodes"]], ["ep-001"])
        trash = list((self.project / "comic" / "_trash").iterdir())
        self.assertEqual(len(trash), 1)
        self.assertTrue((trash[0] / "ep-002.json").is_file())

        # Trashed ids are never reused: the next new episode must be ep-003.
        fresh = self._json("/api/projects/demo/comic/script", "POST", {"chapters": [1], "target_duration": 30})
        self.assertEqual(fresh["episode"]["id"], "ep-003")
        state_default = self._json("/api/projects/demo/comic")
        self.assertEqual(state_default["episode"]["id"], "ep-003")

    def test_save_invalidates_only_dependent_artifacts_and_repair_works(self):
        ep = self._make_pipeline()["episode"]
        stored = comic.load_episode(self.project, ep["id"])
        stored["generated_images"] = {
            "SH001": {"images": [{"path": "comic/episodes/ep-001/images/a.png"}], "clean_images": []},
            "SH002": {"images": [{"path": "comic/episodes/ep-001/images/b.png"}], "clean_images": []},
        }
        stored["gallery"] = {"selections": {"SH001": 0, "SH002": 0}}
        stored["layers"] = {"shots": {"SH001": {"actors": "a"}, "SH002": {"actors": "b"}}}
        stored["dubbing"] = {"lines": [{"shot_id": "SH001"}], "mix": "comic/episodes/ep-001/audio/mix.wav"}
        stored["jianying"] = {"draft_name": "old"}
        stored["soundtrack"] = {"bgm_title": "old"}
        stored["prompt_translation"] = {"fields": ["image_prompt"]}
        comic.save_episode(self.project, stored)

        board = copy.deepcopy(ep["storyboard"])
        old_prompt = board["shots"][0]["image_prompt"]
        board["shots"][0]["image_prompt"] = old_prompt + " Extra drifting embers illuminate the scene in warm orange tones."
        saved = self._json("/api/projects/demo/comic/save", "POST", {"episode_id": ep["id"], "storyboard": board})
        self.assertEqual(saved["invalidated"]["images_cleared"], ["SH001"])
        after = saved["episode"]
        self.assertEqual(set(after["generated_images"]), {"SH002"})
        self.assertEqual(set(after["gallery"]["selections"]), {"SH002"})
        self.assertEqual(set(after["layers"]["shots"]), {"SH002"})
        self.assertTrue(after["dubbing"]["lines"])
        self.assertNotIn("jianying", after)
        self.assertNotIn("prompt_translation", after)

        board2 = copy.deepcopy(after["storyboard"])
        board2["shots"][0]["dialogue"] = "这不是风声。"
        saved2 = self._json("/api/projects/demo/comic/save", "POST", {"episode_id": ep["id"], "storyboard": board2})
        self.assertTrue(saved2["invalidated"]["timing_cleared"])
        self.assertNotIn("dubbing", saved2["episode"])
        self.assertNotIn("soundtrack", saved2["episode"])

        raw = comic.load_episode(self.project, ep["id"])
        raw["storyboard"]["shots"][1]["negative_prompt"] = ""
        raw["storyboard"]["total_duration"] = 999.0
        comic.save_episode(self.project, raw)
        repaired = self._json("/api/projects/demo/comic/quality/repair", "POST", {"episode_id": ep["id"]})
        self.assertTrue(repaired["changes"])
        self.assertEqual(repaired["episode"]["storyboard"]["total_duration"], 30.0)
        self.assertTrue(repaired["episode"]["storyboard"]["shots"][1]["negative_prompt"])
        self.assertNotIn("total_duration_mismatch", {issue["code"] for issue in repaired["quality"]["issues"]})

    def test_regenerate_single_shot_replaces_only_one_and_invalidates_its_media(self):
        ep = self._make_pipeline()["episode"]
        stored = comic.load_episode(self.project, ep["id"])
        stored["generated_images"] = {
            "SH001": {"images": [{"path": "comic/episodes/ep-001/images/a.png"}], "clean_images": []},
            "SH002": {"images": [{"path": "comic/episodes/ep-001/images/b.png"}], "clean_images": []},
        }
        stored["gallery"] = {"selections": {"SH001": 0, "SH002": 0}}
        stored["dubbing"] = {"lines": []}
        comic.save_episode(self.project, stored)
        before_other = copy.deepcopy(stored["storyboard"]["shots"][1])

        result = self._json("/api/projects/demo/comic/shots/regenerate", "POST", {
            "episode_id": ep["id"], "shot_id": "SH001", "instructions": "更有压迫感，保留钟楼与深蓝外套",
        })
        regenerated = result["episode"]
        self.assertEqual(len(regenerated["storyboard"]["shots"]), 2)
        self.assertEqual(regenerated["storyboard"]["shots"][0]["id"], "SH001")
        self.assertEqual(regenerated["storyboard"]["shots"][0]["scene_id"], "S01")
        self.assertEqual(regenerated["storyboard"]["shots"][1], before_other)
        self.assertNotIn("SH001", regenerated.get("generated_images", {}))
        self.assertIn("SH002", regenerated.get("generated_images", {}))
        self.assertEqual(set(regenerated["gallery"]["selections"]), {"SH002"})
        self.assertNotIn("dubbing", regenerated)
        calls = self.server.engine("demo").llm.calls
        last = calls[-1]
        self.assertEqual(last["purpose"], "comic")
        self.assertEqual(last["max_tokens"], 1800)
        self.assertIn("更有压迫感", last["messages"][1]["content"])
        self.assertEqual(regenerated["storyboard"]["total_duration"], 30.0)

    def test_regenerating_script_cleans_stale_storyboard_exports_and_handoff(self):
        ep = self._make_pipeline()["episode"]
        state = self._json("/api/projects/demo/comic")
        handoff = Path(state["handoff_dir"])
        export_dir = Path(state["export_dir"])
        self.assertTrue((handoff / "storyboard.csv").is_file())
        self.assertTrue((handoff / "timeline.csv").is_file())
        self.assertTrue((export_dir / "subtitles.srt").is_file())

        regenerated = self._json("/api/projects/demo/comic/script", "POST", {
            "episode_id": ep["id"], "chapters": [1], "target_duration": 30,
        })
        self.assertEqual(regenerated["episode"]["id"], ep["id"])
        self.assertIsNone(regenerated["episode"]["storyboard"])
        self.assertFalse((export_dir / "storyboard.csv").exists())
        self.assertFalse((export_dir / "subtitles.srt").exists())
        self.assertFalse((handoff / "storyboard.csv").exists())
        self.assertFalse((handoff / "timeline.csv").exists())
        self.assertTrue((handoff / "script.md").is_file())
        self.assertTrue((handoff / "script.json").is_file())


class MultiSceneLLMBase:
    pass


def _multi_scene_llm_class():
    from tests.test_llama_ccp import FakeLLM
    from llama_ccp.llm import LLMError

    class MultiSceneLLM(FakeLLM):
        def __init__(self, characters, control):
            super().__init__(characters)
            self.control = control
            self.name = characters[0].name if characters else "主角"

        def _script_payload(self):
            name = self.name
            scenes = []
            for scene_number in (1, 2):
                beats = []
                for beat_number in range(1, 7):
                    beat_id = f"B{scene_number:02d}-{beat_number:02d}"
                    if beat_number % 2 == 1:
                        beats.append({
                            "id": beat_id, "type": "dialogue", "character": name,
                            "text": f"第{scene_number}场第{(beat_number + 1) // 2}句，别回头。", "emotion": "警惕",
                        })
                    else:
                        beats.append({"id": beat_id, "type": "action", "character": "", "text": "她停住脚步，望向雾里。", "emotion": ""})
                scenes.append({
                    "id": f"S{scene_number:02d}", "location": f"雾巷{scene_number}", "time": "夜",
                    "summary": "短剧节奏测试场", "characters": [name], "beats": beats,
                })
            return {
                "title": "多场景测试短剧", "logline": "雾里的钟声", "tone": "悬疑", "art_style": "日系动画电影感",
                "characters": [{
                    "name": name, "appearance": "black-haired detective in a navy coat", "outfit": "navy coat and red scarf",
                    "voice": "calm", "personality": "brave",
                }],
                "scenes": scenes,
            }

        def _shots_payload(self, scene):
            scene_number = int(scene[-1])
            first_dialogue = (scene_number - 1) * 3 + 1
            shots = []
            for index in range(3):
                dialogue = f"第{scene_number}场第{index + 1}句，别回头。"
                shots.append({
                    "id": f"SH{index + 1:03d}", "scene_id": scene, "duration": 2.0,
                    "shot_size": "近景" if index % 2 else "中景", "camera": "缓慢推近",
                    "characters": [self.name], "action": f"第{scene_number}场动作{index + 1}，她握紧伞柄。",
                    "dialogue": dialogue, "speaker": self.name, "narration": "", "sfx": "风声",
                    "image_prompt": f"Cinematic anime film still {scene} shot {index + 1}, a black-haired detective in a navy coat and red scarf holding an umbrella in a foggy alley beneath an old clock tower, cold teal moonlight, drifting mist, detailed background, vertical 9:16 composition.",
                    "negative_prompt": "blurry, watermark, text, deformed hands",
                })
            return {
                "title": "多场景测试短剧", "art_style": "日系动画电影感", "aspect_ratio": "9:16",
                "negative_prompt": "blurry, watermark, text", "shots": shots,
            }

        def chat(self, messages, *, purpose, temperature=None, max_tokens=None, on_token=None, **kwargs):
            if purpose != "comic":
                return super().chat(messages, purpose=purpose, temperature=temperature, max_tokens=max_tokens, on_token=on_token, **kwargs)
            self.calls.append({"purpose": purpose, "messages": messages, "temperature": temperature, "max_tokens": max_tokens})
            system, user = messages[0]["content"], messages[1]["content"]
            with self.control["lock"]:
                self.control["max_tokens_seen"].append(max_tokens)
            if "改编编剧" in system:
                return self._out(json.dumps(self._script_payload(), ensure_ascii=False), on_token)
            scene = "S02" if "B02-01" in user else "S01"
            with self.control["lock"]:
                self.control.setdefault("scene_max_tokens", {}).setdefault(scene, []).append(max_tokens)
                truncate = self.control.setdefault("truncate_pending", {}).get(scene, 0) > 0
                if truncate:
                    self.control["truncate_pending"][scene] -= 1
                self.control["scene_calls"][scene] += 1
                self.control["active"] += 1
                self.control["max_active"] = max(self.control["max_active"], self.control["active"])
            try:
                time.sleep(self.control["delay"])
                if self.control["fail"] and scene == "S02":
                    self.last_metrics = {"finish_reason": "stop"}
                    return "这不是一个 JSON 对象"
                if truncate:
                    self.last_metrics = {"finish_reason": "length"}
                    return json.dumps({"title": "多场景测试短剧", "shots": [{
                        "scene_id": scene, "image_prompt": "Cinematic anime still of a detective beneath a clock tower in fog",
                    }]}, ensure_ascii=False)[:-12]
                self.last_metrics = {"finish_reason": "stop"}
                return self._out(json.dumps(self._shots_payload(scene), ensure_ascii=False), on_token)
            finally:
                with self.control["lock"]:
                    self.control["active"] -= 1

    return MultiSceneLLM


class ComicStudioGenerationTests(unittest.TestCase):
    def setUp(self):
        from tests.test_llama_ccp import FakeEmbedding

        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = self.root / "projects" / "demo"
        self.project.parent.mkdir(parents=True)
        shutil.copytree(ROOT / "examples" / "mist_harbor", self.project)
        self.control = {
            "lock": threading.Lock(), "active": 0, "max_active": 0, "delay": 0.22, "fail": False,
            "scene_calls": {"S01": 0, "S02": 0}, "max_tokens_seen": [],
        }
        self.LLMClass = _multi_scene_llm_class()

        def factory(project, settings):
            return self.LLMClass(load_project(project)[1], self.control)

        self.server = WorkbenchServer(
            "127.0.0.1", 0, root=self.root, llm_factory=factory,
            embedding_factory=lambda project, settings: FakeEmbedding(),
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.tmp.cleanup()

    def _json(self, path, method="GET", body=None):
        data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
        request = urllib.request.Request(self.base + path, data=data, method=method, headers={"Content-Type": "application/json"} if data else {})
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))

    def _prepare_script(self, target_duration=30, parallel=2):
        self.server.engine("demo").step("测试章节")
        result = self._json("/api/projects/demo/comic/script", "POST", {
            "chapters": [1], "target_duration": target_duration, "parallel_batches": parallel,
            "art_style": "日系动画电影感", "aspect_ratio": "9:16",
        })
        return result["episode"]

    def test_parallel_storyboard_uses_multiple_batches_and_large_token_budget(self):
        ep = self._prepare_script()
        self.assertEqual(len(ep["script"]["scenes"]), 2)
        self.assertEqual(len(comic.storyboard_scene_batches(ep)), 2)
        result = self._json("/api/projects/demo/comic/storyboard", "POST", {"episode_id": ep["id"], "parallel_batches": 2})
        done = result["episode"]
        self.assertEqual(done["storyboard"]["batches"], 2)
        self.assertEqual([shot["id"] for shot in done["storyboard"]["shots"]], ["SH001", "SH002", "SH003", "SH004", "SH005", "SH006"])
        self.assertEqual(done["storyboard"]["total_duration"], 30.0)
        self.assertNotIn("storyboard_progress", done)
        self.assertGreaterEqual(self.control["max_active"], 2)
        self.assertTrue(all(tokens and tokens >= 1500 for tokens in self.control["max_tokens_seen"]))
        self.assertTrue(result["episode"]["storyboard"]["shots"][0]["scene_id"] == "S01")
        self.assertTrue(all(shot["scene_id"] == "S02" for shot in done["storyboard"]["shots"][3:]))

    def test_truncated_storyboard_batch_escalates_budget_and_recovers(self):
        ep = self._prepare_script(target_duration=30, parallel=2)
        self.control["truncate_pending"] = {"S01": 1, "S02": 0}
        result = self._json("/api/projects/demo/comic/storyboard", "POST", {
            "episode_id": ep["id"], "parallel_batches": 2,
        })
        done = result["episode"]
        self.assertEqual(len(done["storyboard"]["shots"]), 6)
        self.assertNotIn("storyboard_progress", done)
        budgets = self.control["scene_max_tokens"]["S01"]
        self.assertEqual(len(budgets), 2)  # first truncated, second retry succeeded
        self.assertGreater(budgets[1], budgets[0])
        self.assertGreaterEqual(budgets[0], 2000)
        self.assertEqual(len(self.control["scene_max_tokens"]["S02"]), 1)
        self.assertTrue(all(shot["image_prompt"] for shot in done["storyboard"]["shots"]))

    def test_failed_batch_keeps_resumable_progress_and_only_retries_missing_batch(self):
        ep = self._prepare_script()
        self.control["fail"] = True
        data = json.dumps({"episode_id": ep["id"], "parallel_batches": 2}).encode()
        request = urllib.request.Request(self.base + "/api/projects/demo/comic/storyboard", data=data, method="POST", headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(request, timeout=30)
        body = json.loads(ctx.exception.read().decode("utf-8"))
        self.assertIn("断点", body["error"])
        self.assertIn("已完成 1/2", body["error"])

        state = self._json("/api/projects/demo/comic?episode_id=" + ep["id"])
        progress = state["episode"]["storyboard_progress"]
        self.assertEqual(progress["batches_done"], 1)
        self.assertEqual(progress["batches_total"], 2)
        self.assertEqual(len(progress["shots"]), 3)
        self.assertEqual(set(progress["parts"]), {"0"})
        self.assertEqual(self.control["scene_calls"]["S01"], 1)
        self.assertEqual(self.control["scene_calls"]["S02"], 4)  # 4 normalization retries for the bad batch

        self.control["fail"] = False
        resumed = self._json("/api/projects/demo/comic/storyboard", "POST", {"episode_id": ep["id"], "parallel_batches": 2})
        done = resumed["episode"]
        self.assertNotIn("storyboard_progress", done)
        self.assertEqual(len(done["storyboard"]["shots"]), 6)
        self.assertEqual(done["storyboard"]["total_duration"], 30.0)
        self.assertEqual(self.control["scene_calls"]["S01"], 1)  # completed batch was not regenerated
        self.assertEqual(self.control["scene_calls"]["S02"], 5)

    def test_fresh_flag_discards_saved_partial_progress(self):
        ep = self._prepare_script()
        self.control["fail"] = True
        data = json.dumps({"episode_id": ep["id"], "parallel_batches": 1}).encode()
        request = urllib.request.Request(self.base + "/api/projects/demo/comic/storyboard", data=data, method="POST", headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(request, timeout=30)
        # The failed batch is S02 because S01 succeeds first; now restart with fresh=True.
        state = self._json("/api/projects/demo/comic?episode_id=" + ep["id"])
        self.assertEqual(state["episode"]["storyboard_progress"]["batches_done"], 1)
        self.control["fail"] = False
        resumed = self._json("/api/projects/demo/comic/storyboard", "POST", {"episode_id": ep["id"], "parallel_batches": 1, "fresh": True})
        self.assertEqual(resumed["episode"]["storyboard"]["batches"], 2)
        self.assertEqual(len(resumed["episode"]["storyboard"]["shots"]), 6)
        self.assertEqual(self.control["scene_calls"]["S01"], 2)


if __name__ == "__main__":
    unittest.main()
