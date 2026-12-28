"""Visual/3DGS-2.0 tests: anisotropic PLY, full-splat cinematic renderer, migration."""
from __future__ import annotations

import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from llama_ccp import terrain_render
from llama_ccp.terrain import RENDER_VERSION, ensure_terrain, generate_terrain, load_terrain, save_terrain, terrain_paths

ROOT = Path(__file__).resolve().parents[1]
TEXT = "林雾走过钟楼广场的石阶，钟声在雾里回荡，钟楼尖顶压着阴云，石灯旁有青苔。"


class TerrainVisualV2Tests(unittest.TestCase):
    def test_software_compositor_sorts_far_to_near_before_over_blending(self):
        width = height = 32
        projected = {
            "n": 2,
            "cx": np.array([16.0, 16.0]), "cy": np.array([16.0, 16.0]),
            "z": np.array([1.0, 2.0]),              # index 0 near(red), index 1 far(blue)
            "a": np.ones(2), "b": np.zeros(2), "c": np.ones(2), "det": np.ones(2),
            "rgb": np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0]]),
            "opacity": np.array([0.9, 0.9]), "flags": np.zeros(2, dtype=np.int32),
            "half_x": np.array([5, 5]), "half_y": np.array([5, 5]),
        }
        out = terrain_render._composite(np.zeros((height, width, 3), dtype=np.float64), projected, width, height)
        red, _green, blue = out[16, 16]
        # z=1 red is nearer and must be painted last (far blue first, then over).
        self.assertGreater(red, blue)

    def test_ply_is_anisotropic_lit_and_renderer_uses_the_full_cloud(self):
        meta, preview, ply = generate_terrain(20261224, 2, TEXT, gaussian_count=1800, preview_limit=60)
        self.assertEqual(meta["render_version"], RENDER_VERSION)
        self.assertEqual(meta["gaussians"], 1800)
        self.assertEqual(len(preview), 60)
        parsed = terrain_render.parse_terrain_ply(ply)
        self.assertEqual(parsed["xyz"].shape[0], 1800)
        # New surface normals make directional shading meaningful (legacy PLY had zeros).
        usable_normals = np.linalg.norm(parsed["normals"], axis=1) > 0.1
        self.assertGreater(float(usable_normals.mean()), 0.9)
        # The PLY has genuine anisotropic basis axes, not the old fixed x/y/z circle triple.
        ratios = parsed["scales"].max(axis=1) / np.maximum(1e-6, parsed["scales"].min(axis=1))
        self.assertGreater(float(np.percentile(ratios, 95)), 2.0)
        # Non-identity yaw quaternions were written, not four fixed floats.
        self.assertGreater(float(np.abs(parsed["quat"][:, 2]).max()), 0.2)

        cloud = terrain_render.splats_from_meta(meta, ply)
        self.assertEqual(cloud["xyz"].shape[0], 1800)
        self.assertIn(terrain_render.F_GROUND, set(int(x) for x in cloud["flags"]))
        self.assertIn(terrain_render.F_ATMOSPHERE, set(int(x) for x in cloud["flags"]))
        report = terrain_render.render_quality_report(meta, ply_bytes=ply, width=480, height=270)
        self.assertEqual(report["renderer"], "cinematic-software-gaussian-splatting-v2")
        self.assertTrue(report["uses_ply"])
        self.assertEqual(report["splats_total"], 1800)
        self.assertEqual(report["preview_points_before"], 60)
        self.assertTrue(report["has_anisotropic_scales"])

        image = terrain_render.render_terrain_array(meta, width=480, height=270, ply_bytes=ply)
        self.assertEqual(image.shape, (270, 480, 3))
        self.assertTrue(np.isfinite(image).all())
        self.assertGreater(float(image.std()), 0.04)
        self.assertGreater(float(image.mean()), 0.03)
        png = terrain_render.render_terrain_png(meta, width=480, height=270, ply_bytes=ply)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(Image.open(io.BytesIO(png)).size, (480, 270))
        # Embedded preview remains a safe fallback for callers that only have metadata.
        fallback = terrain_render.render_terrain_png(meta, width=320, height=180)
        self.assertEqual(Image.open(io.BytesIO(fallback)).size, (320, 180))

    def test_legacy_v2_is_archived_and_visually_migrated_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            (project / "terrain").mkdir()
            old, _, old_ply = generate_terrain(20261224, 1, TEXT, gaussian_count=900, preview_limit=60)
            old.pop("render_version", None)
            old["version"] = 2
            old["alignment_version"] = 1
            save_terrain(project, old, old_ply)
            self.assertEqual(load_terrain(project, 1)["version"], 2)
            migrated = ensure_terrain(project, 20261224, 1, TEXT)
            self.assertEqual(migrated["render_version"], RENDER_VERSION)
            self.assertEqual(migrated["gaussians"], 18000)
            self.assertGreater(len(migrated.get("structures", [])), 2)
            self.assertTrue(migrated["alignment"]["aligned"])
            archive = project / "terrain" / "archive"
            self.assertTrue((archive / "chapter-1-render2.json").is_file())
            self.assertTrue((archive / "chapter-1-render2.ply").is_file())
            _, ply_path = terrain_paths(project, 1)
            self.assertGreater(ply_path.stat().st_size, 1_000_000)  # 18,000 * 17 floats + header
            same = ensure_terrain(project, 20261224, 1, TEXT)
            self.assertEqual(same["id"], migrated["id"])
            self.assertEqual(load_terrain(project, 1)["render_version"], RENDER_VERSION)


if __name__ == "__main__":
    unittest.main()
