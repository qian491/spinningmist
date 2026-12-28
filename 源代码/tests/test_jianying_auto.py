"""Jianying export: missing local layer split falls back to a finished single-track draft."""
from __future__ import annotations

import json
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np
from PIL import Image

from llama_ccp import jianying_export


class JianyingAutoExportTests(unittest.TestCase):
    def test_export_without_layer_split_auto_falls_back_to_single_track(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "project"
            episode_id = "ep-test"
            project.mkdir()
            (project / "comic" / "episodes" / episode_id / "images").mkdir(parents=True)
            (project / "comic" / "episodes" / episode_id / "audio").mkdir(parents=True)
            image_rel = f"comic/episodes/{episode_id}/images/SH001.png"
            Image.new("RGB", (360, 640), (40, 80, 120)).save(project / image_rel)
            mix_rel = f"comic/episodes/{episode_id}/audio/mix.wav"
            mix = project / mix_rel
            with wave.open(str(mix), "wb") as wav:
                wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(24000)
                wav.writeframes(np.zeros(24000, dtype="<i2").tobytes())
            episode = {
                "id": episode_id, "title": "自动成片测试", "status": "gallery",
                "options": {"target_duration": 1, "art_style": "test", "aspect_ratio": "9:16"},
                "storyboard": {"shots": [{
                    "id": "SH001", "duration": 1.0, "camera": "缓慢推近",
                    "dialogue": "别动。", "speaker": "甲", "narration": "", "sfx": "雨声",
                }]},
                "generated_images": {"SH001": {"clean_images": [{"path": image_rel}]}},
                "dubbing": {
                    "mix": mix_rel, "language": "ja", "total_duration": 1.0,
                    "lines": [{"shot_id": "SH001", "kind": "dialogue", "text": "動くな。", "duration": 1.0}],
                },
            }
            result = jianying_export.export_jianying(project, episode, Path(tmp) / "drafts")
            self.assertEqual(result["mode"], "single_track_auto")
            self.assertEqual(result["layer_tracks"], 1)
            self.assertEqual(result["clip_count"], 1)
            self.assertEqual(result["subtitle_count"], 1)
            draft_dir = Path(result["draft_dir"])
            self.assertTrue(draft_dir.is_dir())
            self.assertTrue((draft_dir / "draft_content.json").is_file())
            self.assertIn("動くな。", (draft_dir / "draft_content.json").read_text(encoding="utf-8"))
            # The layered path is still selected as soon as a complete local split exists.
            layers = {
                "shots": {"SH001": {"plate": "p.png", "actors": "a.png"}},
                "atmosphere": {"mist": "m.png", "dust": "d.png", "vignette": "v.png"},
            }
            for key in ("p.png", "a.png", "m.png", "d.png", "v.png"):
                Image.new("RGBA", (16, 16), (0, 0, 0, 0)).save(project / key)
            episode["layers"] = layers
            layered = jianying_export.export_jianying(project, episode, Path(tmp) / "drafts", name="分层测试")
            self.assertEqual(layered["mode"], "layered")
            self.assertEqual(layered["layer_tracks"], 5)


if __name__ == "__main__":
    unittest.main()
