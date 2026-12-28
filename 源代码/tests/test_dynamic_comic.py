"""Dynamic-comic motion plan: every shot must have non-zero motion by construction."""
from __future__ import annotations

import unittest
import tempfile
import os
import json
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from llama_ccp import dynamic_comic
from llama_ccp import web


def _episode(cameras, with_dubbing=True):
    shots = [{"id": f"SH{i + 1:03d}", "duration": 3.0 + i % 3, "camera": cam, "dialogue": f"台词 {i + 1}"}
             for i, cam in enumerate(cameras)]
    episode = {"id": "ep-test", "title": "运动测试", "storyboard": {"shots": shots},
               "generated_images": {s["id"]: {"clean_images": [{"path": f"comic/episodes/ep-test/images/{s['id']}.png"}]} for s in shots}}
    if with_dubbing:
        cursor = 0.0
        dsh = []
        lines = []
        for s in shots:
            d = float(s["duration"])
            dsh.append({"shot_id": s["id"], "start": cursor, "end": cursor + d, "duration": d})
            lines.append({"shot_id": s["id"], "start": cursor, "duration": d, "text": "セリフ"})
            cursor += d
        episode["dubbing"] = {"shots": dsh, "lines": lines, "mix": "comic/episodes/ep-test/audio/mix.wav"}
    return episode


class DynamicComicMotionTests(unittest.TestCase):
    def test_dynamic_script_is_in_the_served_static_allowlist(self):
        self.assertEqual(web.IDE_STATIC_FILES.get("ide/dynamic-comic-ui.js"), "application/javascript")
        index = (Path(web.__file__).resolve().parent / "web" / "ide" / "index.html").read_text(encoding="utf-8")
        self.assertIn('/ide/dynamic-comic-ui.js', index)
        source = (Path(web.__file__).resolve().parent / "web" / "ide" / "gallery-ui.js").read_text(encoding="utf-8")
        self.assertIn("openDynamicComic(ep, c.data.dynamic_comic)", source)

    def test_every_camera_type_yields_a_nonzero_visible_shot_motion(self):
        cameras = ["缓慢推近", "静止", "缓慢横移", "俯拍", "仰拍", "横移", "拉远", "上移", "下移", "固定"]
        plan = dynamic_comic.build_plan(_episode(cameras))
        self.assertEqual(plan["summary"]["shot_count"], len(cameras))
        self.assertEqual(plan["summary"]["moving_shots"], len(cameras))
        self.assertGreater(plan["summary"]["min_energy"], 0.05)
        for item in plan["shots"]:
            bg = item["motion"]["background"]
            fg = item["motion"]["actors"]
            bg_delta = abs(bg["scale"][-1][1] - bg["scale"][0][1]) + abs(bg["x"][-1][1] - bg["x"][0][1]) + abs(bg["y"][-1][1] - bg["y"][0][1])
            self.assertGreater(bg_delta, 0.01, item["camera"])
            for curve in (bg, fg):
                for key in ("scale", "x", "y", "alpha"):
                    self.assertGreaterEqual(len(curve[key]), 2)
            for key in ("scale", "x", "y", "rotation", "alpha"):
                self.assertGreaterEqual(len(bg[key]), 2)
            self.assertGreater(min(bg["scale"][0][1], bg["scale"][-1][1]), 1.0)
            self.assertGreater(min(fg["scale"][0][1], fg["scale"][-1][1]), 1.0)
            self.assertEqual(plan["transition"]["type"], "crossfade")
            self.assertNotEqual(bg["scale"][0][1], bg["scale"][-1][1]) if item["camera"] in ("缓慢推近", "拉远", "固定") else None

    def test_camera_direction_is_reflected_in_the_transform(self):
        push = dynamic_comic.build_plan(_episode(["缓慢推近"]))["shots"][0]["motion"]["background"]
        pull = dynamic_comic.build_plan(_episode(["拉远"]))["shots"][0]["motion"]["background"]
        pan = dynamic_comic.build_plan(_episode(["横移"]))["shots"][0]["motion"]["background"]
        self.assertGreater(push["scale"][-1][1], push["scale"][0][1])
        self.assertLess(pull["scale"][-1][1], pull["scale"][0][1])
        self.assertLess(pan["x"][0][1] * pan["x"][-1][1], 0)
        self.assertGreater(abs(pan["x"][-1][1] - pan["x"][0][1]), 0.05)

    def test_motion_v2_uses_easing_rotation_and_covered_layers(self):
        plan = dynamic_comic.build_plan(_episode(["缓慢横移", "静止", "俯拍", "缓慢推近", "拉远"]))
        W, H = plan["width"], plan["height"]
        self.assertEqual(plan["layer_order"], ["background", "actors", "mist", "dust", "vignette"])
        for item in plan["shots"]:
            for name in ("background", "actors", "mist", "dust"):
                spec = item["motion"][name]
                self.assertGreaterEqual(len(spec["scale"]), 10)
                self.assertGreaterEqual(len(spec["rotation"]), 10)
                self.assertLessEqual(max(abs(row[1]) for row in spec["rotation"]), 3.0)
            self.assertEqual(item["motion"]["background"]["alpha"][0][1], 1.0)
        # The helper samples all integer render frames of each shot at plan fps.
        self.assertEqual(dynamic_comic.layer_coverage_errors(plan, W, H, plan["fps"]), [])
        exposed = json.loads(json.dumps(plan))
        first = exposed["shots"][0]
        first["motion"]["background"]["rotation"] = [[0.0, 12.0], [first["duration"], 12.0]]
        self.assertTrue(dynamic_comic.layer_coverage_errors(exposed))
        self.assertEqual(plan["transition"], {"type": "crossfade", "duration": 0.45})

    def test_energy_v2_includes_rotation_and_sway_span(self):
        plan = dynamic_comic.build_plan(_episode(["缓慢推近"]))
        motion = plan["shots"][0]["motion"]
        self.assertEqual(plan["energy_version"], 2)
        self.assertEqual(motion["energy"], round(dynamic_comic.motion_energy(motion), 5))
        self.assertGreater(motion["energy"], motion["endpoint_energy"])
        # Remove only rotation: the remaining span energy must drop, while the
        # old endpoint energy would have stayed identical.
        without_rotation = json.loads(json.dumps(motion))
        for name in ("background", "actors", "mist", "dust"):
            without_rotation[name]["rotation"] = [[0.0, 0.0], [1.0, 0.0]]
        self.assertGreater(motion["energy"], dynamic_comic.motion_energy(without_rotation))
        self.assertEqual(plan["summary"]["min_energy"], min(item["motion"]["energy"] for item in plan["shots"]))
        self.assertEqual(plan["summary"]["moving_shots"], 1)

    def test_render_signature_covers_plan_fields_assets_and_render_options(self):
        episode = _episode(["缓慢推近"], with_dubbing=False)
        plan = dynamic_comic.build_plan(episode)
        root = Path(__file__).resolve().parents[1]
        baseline = dynamic_comic.render_signature(plan, root, 540, 960, 30)
        self.assertNotEqual(baseline, dynamic_comic.render_signature(plan, root, 180, 320, 30))
        self.assertNotEqual(baseline, dynamic_comic.render_signature(plan, root, 540, 960, 24))
        for mutate in (
            lambda p: p.__setitem__("version", p["version"] + 1),
            lambda p: p["music"].__setitem__("path", "comic/music_library/test.mp3"),
            lambda p: p.__setitem__("sfx", [{"shot_id": "SH001", "path": "comic/episodes/ep-test/soundtrack/sfx/SH001-sfx.wav", "duration": 1.0}]),
            lambda p: p.__setitem__("layer_order", list(reversed(p["layer_order"]))),
        ):
            changed = json.loads(json.dumps(plan)); mutate(changed)
            self.assertNotEqual(baseline, dynamic_comic.render_signature(changed, root, 540, 960, 30))
        self.assertEqual(plan["version"], dynamic_comic.PLAN_VERSION)

    def test_layer_order_is_shared_and_composited_actor_over_background(self):
        episode = _episode(["静止"], with_dubbing=False)
        plan = dynamic_comic.build_plan(episode)
        shot = plan["shots"][0]; shot["plate"] = "plate.png"; shot["actors"] = "actors.png"
        images = {"plate.png": Image.new("RGBA", (12, 20), (255, 0, 0, 255)),
                  "actors.png": Image.new("RGBA", (12, 20), (0, 0, 255, 255))}
        frame = dynamic_comic._composite_frame(shot, 0.0, images, plan, 12, 20, [], 0.0, {})
        red, _green, blue = frame.getpixel((6, 10))[:3]
        self.assertLess(red, blue)

    def test_fast_cv_compositor_and_cached_subtitle_match_pillow_reference(self):
        if dynamic_comic.cv2 is None:
            self.skipTest("OpenCV fast path not installed")
        W, H = 90, 160
        plan = dynamic_comic.build_plan(_episode(["缓慢推近", "静止"], with_dubbing=False))
        images = {}
        for i, shot in enumerate(plan["shots"]):
            plate = Image.new("RGBA", (W, H), (18 + i * 30, 50, 90, 255))
            actors = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            ImageDraw.Draw(actors).ellipse((18, 40, 72, 150), fill=(220, 140, 30, 230))
            images[f"plate-{i}.png"] = plate; images[f"actors-{i}.png"] = actors
            shot["plate"] = f"plate-{i}.png"; shot["actors"] = f"actors-{i}.png"
        arrays = {key: np.ascontiguousarray(np.asarray(image)) for key, image in images.items()}
        cut = float(plan["shots"][0]["end"])
        for t in (0.5, 2.3, cut + 0.2, cut + 1.0):
            reference = dynamic_comic._compose_plan_frame(plan, t, images, W, H, {})
            fast = dynamic_comic._compose_plan_frame_cv(plan, t, arrays, W, H)
            diff = np.abs(np.asarray(reference).astype(np.int16) - np.asarray(fast).astype(np.int16))
            self.assertLess(float(diff.mean()), 2.0, t)

        active = {"text": "テスト字幕"}
        cache = {}; canvas = Image.new("RGB", (W, H), (20, 30, 40))
        dynamic_comic._draw_subtitle(canvas, active, cache, W, H)
        self.assertIn("overlay", cache[active["text"]])
        self.assertLess(cache[active["text"]]["overlay"].width, W)

    def test_crossfade_blends_previous_shot_into_current_shot(self):
        episode = _episode(["缓慢推近", "缓慢推近"], with_dubbing=False)
        plan = dynamic_comic.build_plan(episode)
        first, second = plan["shots"][0], plan["shots"][1]
        images = {first["plate"]: Image.new("RGBA", (12, 20), (255, 0, 0, 255)),
                  second["plate"]: Image.new("RGBA", (12, 20), (0, 0, 255, 255))}
        cache = {}
        cut = float(first["end"])
        before = dynamic_comic._compose_plan_frame(plan, cut - 0.05, images, 12, 20, cache).getpixel((6, 10))
        at_cut = dynamic_comic._compose_plan_frame(plan, cut, images, 12, 20, cache).getpixel((6, 10))
        middle = dynamic_comic._compose_plan_frame(plan, cut + 0.225, images, 12, 20, cache).getpixel((6, 10))
        after = dynamic_comic._compose_plan_frame(plan, cut + 0.5, images, 12, 20, cache).getpixel((6, 10))
        self.assertGreater(before[0], before[2]); self.assertGreater(at_cut[0], at_cut[2])
        self.assertTrue(80 < middle[0] < 175 and 80 < middle[2] < 175)
        self.assertGreater(after[2], after[0])

    def test_subtitles_audio_and_timeline_are_projected(self):
        episode = _episode(["缓慢推近", "静止"])
        episode["dubbing"]["lines"][0]["text"] = "動くな。"
        plan = dynamic_comic.build_plan(episode)
        self.assertEqual(plan["audio"], "comic/episodes/ep-test/audio/mix.wav")
        self.assertEqual(plan["subtitles"][0]["text"], "動くな。")
        self.assertEqual(plan["duration"], plan["shots"][-1]["end"])
        self.assertEqual(plan["fps"], 30)
        self.assertEqual(plan["width"], 540)
        self.assertTrue(plan["subtitles"])

    def test_fallback_timeline_works_without_dubbing_and_keeps_image(self):
        plan = dynamic_comic.build_plan(_episode(["静止", "缓慢推近"], with_dubbing=False))
        self.assertEqual(len(plan["shots"]), 2)
        self.assertEqual(plan["audio"], "")
        self.assertIn("comic/episodes/ep-test/images/SH001.png", plan["shots"][0]["plate"])
        self.assertFalse(plan["has_layers"])
        self.assertEqual(len(plan["subtitles"]), 2)

    def test_piecewise_linear_interpolation(self):
        self.assertEqual(dynamic_comic.interpolate([[0, 1.0], [2, 1.2]], -1), 1.0)
        self.assertAlmostEqual(dynamic_comic.interpolate([[0, 1.0], [2, 1.2]], 1), 1.1)
        self.assertEqual(dynamic_comic.interpolate([[0, 1.0], [2, 1.2]], 5), 1.2)

    def test_render_dynamic_generates_real_h264_mp4_with_aac_and_cache(self):
        import av
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); base = root / "comic" / "episodes" / "ep-x"
            (base / "images").mkdir(parents=True); (base / "audio").mkdir(parents=True)
            image = Image.new("RGB", (360, 640), (20, 60, 100))
            ImageDraw.Draw(image).rectangle((100, 200, 260, 500), fill=(200, 100, 50))
            image.save(base / "images" / "a.png")
            wav = base / "audio" / "mix.wav"
            with wave.open(str(wav), "wb") as out:
                out.setnchannels(1); out.setsampwidth(2); out.setframerate(24000)
                out.writeframes((np.sin(np.arange(12000) * .05) * 6000).astype("<i2").tobytes())
            episode = {
                "id": "ep-x", "title": "渲染测试",
                "storyboard": {"shots": [{"id": "SH001", "duration": 0.5, "camera": "缓慢推近", "dialogue": "テスト"}]},
                "generated_images": {"SH001": {"clean_images": [{"path": "comic/episodes/ep-x/images/a.png"}]}},
                "gallery": {"selections": {"SH001": 0}},
                "dubbing": {"shots": [{"shot_id": "SH001", "start": 0, "duration": 0.5}],
                            "lines": [{"shot_id": "SH001", "start": 0, "duration": 0.5, "text": "テスト"}],
                            "mix": "comic/episodes/ep-x/audio/mix.wav"},
            }
            result = dynamic_comic.render_dynamic(root, episode, width=180, height=320, fps=10)
            self.assertTrue(result["has_audio"]); self.assertFalse(result["cached"])
            self.assertEqual(result["render_backend"], "cv2-warpaffine+pillow-source-over" if dynamic_comic.cv2 is not None else "pillow-transform")
            self.assertEqual(result["frames"], 5)
            path = root / result["path"]
            self.assertTrue(path.is_file()); self.assertGreater(path.stat().st_size, 1000)
            with av.open(str(path)) as container:
                streams = {s.type: s for s in container.streams}
                self.assertEqual(streams["video"].codec_context.name, "h264")
                self.assertEqual(streams["audio"].codec_context.name, "aac")
                self.assertEqual((streams["video"].width, streams["video"].height), (180, 320))
                self.assertEqual(sum(1 for _ in container.decode(video=0)), 5)
            again = dynamic_comic.render_dynamic(root, episode, width=180, height=320, fps=10)
            self.assertTrue(again["cached"])

    def test_render_dynamic_detects_layer_or_audio_change_by_signature(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); (root / "comic").mkdir(); image = root / "comic" / "a.png"
            Image.new("RGB", (16, 16), (20, 40, 60)).save(image)
            episode = {"id": "ep-x", "storyboard": {"shots": [{"id": "SH001", "duration": 0.5, "camera": "静止"}]},
                       "generated_images": {"SH001": {"clean_images": [{"path": "comic/a.png"}]}}}
            plan = dynamic_comic.build_plan(episode, root)
            first = dynamic_comic.plan_signature(plan, root)
            Image.new("RGB", (16, 16), (200, 40, 60)).save(image)
            stat = image.stat(); os.utime(image, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
            self.assertNotEqual(first, dynamic_comic.plan_signature(dynamic_comic.build_plan(episode, root), root))


if __name__ == "__main__":
    unittest.main()
