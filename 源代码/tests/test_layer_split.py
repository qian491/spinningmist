"""Pure-code checks for automatic layer split (matte merge, wide-shot guard, cache)."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

from llama_ccp import comic, layer_split


class LayerSplitAlgorithmTests(unittest.TestCase):
    def test_rmbg_fine_matte_and_person_mask_are_merged(self):
        prob = np.zeros((80, 80), dtype=np.float32)
        prob[30:50, 35:45] = 0.9
        person = np.zeros((80, 80), dtype=np.float32)
        person[25:55, 30:50] = 0.9
        alpha = layer_split._alpha_from_probability(prob, (300, 600), person)
        a = np.asarray(alpha, dtype=np.float32) / 255.0
        self.assertEqual(a.shape, (600, 300))
        self.assertGreater(float(a[390:410, 140:160].mean()), 0.5)
        self.assertLess(float(a[:50, :50].mean()), 0.05)

    def test_wide_shot_guard_prefers_person_mask_when_rmbg_is_whole_frame(self):
        prob = np.full((80, 80), 0.95, dtype=np.float32)
        person = np.zeros((80, 80), dtype=np.float32)
        person[30:55, 30:50] = 0.9
        alpha = layer_split._alpha_from_probability(prob, (300, 600), person)
        a = np.asarray(alpha, dtype=np.float32) / 255.0
        self.assertLess(float((a > 0.5).mean()), 0.2)

    def test_small_component_filter(self):
        binary = np.zeros((80, 80), dtype=bool)
        binary[20:40, 30:50] = True
        binary[70:73, 70:73] = True
        kept = layer_split._keep_big_components(binary, 50)
        self.assertTrue(kept[30, 40])
        self.assertFalse(kept[71, 71])

    def test_layers_ready_requires_plate_actors_and_atmosphere_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            for name in ("plate.png", "actors.png", "mist.png", "dust.png", "vignette.png"):
                Image.new("RGBA", (8, 8)).save(project / name)
            episode = {
                "storyboard": {"shots": [{"id": "SH001"}]},
                "layers": {
                    "shots": {"SH001": {"plate": "plate.png", "actors": "actors.png"}},
                    "atmosphere": {"mist": "mist.png", "dust": "dust.png", "vignette": "vignette.png"},
                },
            }
            self.assertTrue(layer_split.layers_ready(project, episode))
            (project / "actors.png").unlink()
            self.assertFalse(layer_split.layers_ready(project, episode))

    def test_cache_hit_does_not_load_or_run_the_model(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp); missing_dir = project / "comic" / "episodes" / "ep-001" / "layers"; missing_dir.mkdir(parents=True)
            source = missing_dir / "source.png"; Image.new("RGB", (16, 16), (20, 40, 80)).save(source)
            (missing_dir / "SH001-plate.jpg").write_bytes(b"x")
            (missing_dir / "SH001-actors.png").write_bytes(b"x")
            for name in layer_split.ATMOSPHERE_FILES.values(): (missing_dir / name).write_bytes(b"x")
            stat = source.stat()
            rel = source.relative_to(project).as_posix()
            episode = {
                "id": "ep-001", "title": "cache", "storyboard": {"shots": [{"id": "SH001"}]},
                "generated_images": {"SH001": {"clean_images": [{"path": rel}]}},
                "gallery": {"selections": {"SH001": 0}},
                "layers": {
                    "shots": {"SH001": {"plate": f"comic/episodes/ep-001/layers/SH001-plate.jpg", "actors": f"comic/episodes/ep-001/layers/SH001-actors.png",
                                         "source": rel, "source_mtime_ns": stat.st_mtime_ns, "source_size": stat.st_size}},
                    "atmosphere": {k: f"comic/episodes/ep-001/layers/{v}" for k, v in layer_split.ATMOSPHERE_FILES.items()},
                },
            }
            with mock.patch.object(layer_split, "_load_model", side_effect=AssertionError("model must not load on cache hit")), \
                    mock.patch.object(comic, "save_episode", lambda *_args, **_kwargs: None):
                result = layer_split.split_episode(project, episode)
            self.assertEqual(result["generated"], 0)
            self.assertEqual(result["shots"], 1)


if __name__ == "__main__":
    unittest.main()
