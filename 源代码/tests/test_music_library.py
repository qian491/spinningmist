"""Music library import + BGM into the dynamic-comic audio/video mix."""
from __future__ import annotations

import base64
import io
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np
from PIL import Image

from llama_ccp import dynamic_comic, music_library, soundtrack, web


def _wav_data(seconds: float = 0.5, rate: int = 24000, hz: float = 440.0) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(rate)
        wav.writeframes((np.sin(np.arange(int(seconds * rate)) * 2 * np.pi * hz / rate) * 5000).astype("<i2").tobytes())
    return buf.getvalue()


class MusicLibraryTests(unittest.TestCase):
    def test_import_audio_probes_duration_and_delete(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = _wav_data(0.5)
            created = music_library.import_files(root, [{"name": "雨夜主题.wav", "data_b64": base64.b64encode(data).decode()}])
            self.assertEqual(len(created), 1); item = created[0]
            self.assertEqual(item["title"], "雨夜主题")
            self.assertAlmostEqual(item["duration"], 0.5, places=2)
            self.assertTrue((root / item["path"]).is_file())
            self.assertEqual(len(music_library.list_tracks(root)), 1)
            removed = music_library.delete_track(root, item["id"])
            self.assertEqual(removed["id"], item["id"])
            self.assertFalse((root / item["path"]).is_file())
            self.assertEqual(music_library.list_tracks(root), [])

    def test_import_rejects_unsupported_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(music_library.MusicLibraryError):
                music_library.import_files(Path(tmp), [{"name": "not_music.txt", "data_b64": base64.b64encode(b"x").decode()}])

    def test_soundtrack_uses_library_track_as_exact_duration_timeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            track = music_library.import_files(root, [{"name": "theme.wav", "data_b64": base64.b64encode(_wav_data(0.4)).decode()}])[0]
            episode = {"id": "ep-x", "storyboard": {"shots": [{"id": "SH001", "duration": 1.2, "sfx": "雨声"}]},
                       "music": {"track_id": track["id"], "title": track["title"], "path": track["path"], "volume": 0.2}}
            result = soundtrack.ensure_soundtrack(root, episode)
            self.assertEqual(result["bgm_source"], "library")
            self.assertEqual(result["bgm_title"], "theme")
            self.assertAlmostEqual(result["bgm_volume"], 0.2)
            bgm = root / result["bgm"]
            self.assertTrue(bgm.is_file())
            with wave.open(str(bgm), "rb") as wav:
                self.assertAlmostEqual(wav.getnframes() / wav.getframerate(), 1.2, places=2)

    def test_imported_music_is_mixed_into_dynamic_comic_mp4(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); (root / "comic" / "episodes" / "ep-x" / "images").mkdir(parents=True)
            Image.new("RGB", (180, 320), (20, 60, 100)).save(root / "comic" / "episodes" / "ep-x" / "images" / "a.png")
            track = music_library.import_files(root, [{"name": "雨夜弦乐.wav", "data_b64": base64.b64encode(_wav_data(0.3, hz=220)).decode()}])[0]
            episode = {
                "id": "ep-x", "title": "音乐合成测试",
                "storyboard": {"shots": [{"id": "SH001", "duration": 0.5, "camera": "静止", "dialogue": "テスト"}]},
                "generated_images": {"SH001": {"clean_images": [{"path": "comic/episodes/ep-x/images/a.png"}]}},
                "gallery": {"selections": {"SH001": 0}},
                "dubbing": {"shots": [{"shot_id": "SH001", "start": 0, "duration": 0.5}],
                            "lines": [{"shot_id": "SH001", "start": 0, "duration": 0.5, "text": "テスト"}], "mix": ""},
                "music": {"track_id": track["id"], "title": track["title"], "path": track["path"], "volume": 0.2},
            }
            result = dynamic_comic.render_dynamic(root, episode, width=180, height=320, fps=10)
            self.assertTrue(result["has_audio"]); self.assertTrue(result["bgm_source"] == "library")
            self.assertEqual(result["bgm_title"], "雨夜弦乐")
            self.assertTrue(result["audio_mix"]["bgm"])
            self.assertGreater(result["audio_mix"]["sfx"], 0)
            self.assertTrue((root / result["path"]).is_file())
            self.assertEqual(episode["soundtrack"]["bgm_source"], "library")

    def test_music_script_and_routes_are_registered(self):
        self.assertEqual(web.IDE_STATIC_FILES.get("ide/music-library-ui.js"), "application/javascript")
        source = Path(web.__file__).resolve().parent / "web" / "ide"
        self.assertIn('/ide/music-library-ui.js', (source / "index.html").read_text(encoding="utf-8"))
        self.assertIn("openMusicLibrary(ep)", (source / "gallery-ui.js").read_text(encoding="utf-8"))

    def test_audio_mix_peak_scales_raw_sum_before_final_pcm_clip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp); rate = 24000
            voice = root / "voice.wav"; sfx = root / "sfx.wav"
            dynamic_comic._write_wave_f32_mono(voice, np.full(rate * 3 // 5, 0.9, dtype=np.float32), rate)
            dynamic_comic._write_wave_f32_mono(sfx, np.full(rate * 1 // 5, 0.9, dtype=np.float32), rate)
            plan = {"audio": "voice.wav", "music": {"path": "", "source": "generated", "volume": 0.16},
                    "shots": [{"id": "SH001", "start": 0.25}]}
            soundtrack_data = {"bgm": "", "sfx": [{"shot_id": "SH001", "path": "sfx.wav", "duration": 0.2}],
                               "loudness": {"voice": 1.0, "sfx": 0.52, "bgm": 0.16}}
            out = root / "mix.wav"
            info = dynamic_comic._build_audio_mix(plan, soundtrack_data, root, 0.6, out, rate=rate)
            with wave.open(str(out), "rb") as wav:
                data = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").astype(np.float32) / 32768.0
            # Raw sum = 1.368. Proper order: scale the raw sum by 0.98/1.368,
            # then quantize/clip. A premature clip would leave the non-overlap
            # voice at ~0.88 instead of ~0.645.
            self.assertEqual(info["sfx"], 1)
            self.assertAlmostEqual(float(np.max(np.abs(data))), 0.98, delta=0.002)
            self.assertLess(float(np.max(np.abs(data[:rate // 10]))), 0.70)


if __name__ == "__main__":
    unittest.main()
