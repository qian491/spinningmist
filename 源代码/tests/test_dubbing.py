"""Dubbing engine: Unicode-safe audio decoding, concurrent synthesis and resumable cache."""
from __future__ import annotations

import asyncio
import io
import sys
import tempfile
import time
import types
import unittest
import wave
from pathlib import Path
from unittest import mock

import numpy as np

from llama_ccp import comic
from llama_ccp import dubbing
from llama_ccp.config import Character


def _wav_bytes(samples: int = 2400, rate: int = 24000) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1); wav.setsampwidth(2); wav.setframerate(rate)
        wav.writeframes((np.sin(np.linspace(0, 20, samples)) * 8000).astype("<i2").tobytes())
    return buf.getvalue()


class DubbingEngineTests(unittest.TestCase):
    def test_translation_contract_is_batched_and_requires_every_id(self):
        items = [
            {"id": "SH001-dialogue", "speaker": "甲", "text": "你好。"},
            {"id": "SH002-dialogue", "speaker": "乙", "text": "再见。"},
        ]
        messages = dubbing.translation_messages(items)
        self.assertIn("SH001-dialogue", messages[1]["content"])
        self.assertIn("SH002-dialogue", messages[1]["content"])
        value = dubbing.normalize_translations(
            {"translations": {"SH001-dialogue": "こんにちは。", "SH002-dialogue": "さようなら。"}},
            ids=["SH001-dialogue", "SH002-dialogue"],
        )
        self.assertEqual(value["SH001-dialogue"], "こんにちは。")
        with self.assertRaises(ValueError):
            dubbing.normalize_translations({"translations": {"SH001-dialogue": "こんにちは。"}}, ids=["SH001-dialogue", "SH002-dialogue"])

    def test_japanese_voice_pack_and_translated_dubbing_import(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            episode = {
                "id": "ep-001", "title": "日语音频测试",
                "storyboard": {"shots": [
                    {"id": "SH001", "duration": 3.0, "dialogue": "别动。", "speaker": "甲"},
                ]},
            }
            characters = [Character(name="甲", role="讲述者", gender="女", voice="温柔")]
            translations = {"SH001-dialogue": "動くな。"}
            seen: list[dict] = []

            def fake_many(specs):
                seen.extend(specs)
                out = []
                for spec in specs:
                    Path(spec["path"]).write_bytes(_wav_bytes(2400))
                    out.append((spec, np.ones(2400, dtype=np.float32) * 0.01, 24000, None))
                return out

            with mock.patch.object(dubbing, "_synthesize_many", fake_many), \
                    mock.patch.object(comic, "write_exports", lambda *_args, **_kwargs: {}), \
                    mock.patch.object(comic, "copy_export_to_handoff", lambda *_args, **_kwargs: {}):
                result = dubbing.synthesize_episode(
                    project, episode, characters, include_narration=False,
                    language="ja", translations=translations,
                )
            self.assertEqual(result["language"], "ja")
            self.assertTrue(result["lines"][0]["voice"].startswith("ja-JP-"))
            self.assertEqual(result["lines"][0]["text"], "動くな。")
            self.assertEqual(result["lines"][0]["source_text"], "别动。")
            self.assertEqual(seen[0]["text"], "動くな。")
            self.assertTrue(any(v["voice"].startswith("ja-JP-") for v in result["voices"].values()))

    def test_decode_audio_works_under_a_chinese_folder_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "中文目录 测试" / "声音 测试.wav"
            path.parent.mkdir()
            path.write_bytes(_wav_bytes())
            samples, rate = dubbing._decode_audio(path)
            self.assertGreater(samples.size, 0)
            self.assertEqual(rate, 24000)

    def test_synthesize_many_runs_lines_concurrently(self):
        class FakeCommunicate:
            def __init__(self, text, voice, **kwargs):
                self.text = text; self.voice = voice

            async def save(self, path):
                await asyncio.sleep(0.15)
                Path(path).write_bytes(_wav_bytes(2400))

        with tempfile.TemporaryDirectory() as tmp:
            specs = [{
                "id": f"SH{i:03d}-dialogue", "text": f"第 {i} 句台词。",
                "voice": {"voice": "zh-CN-XiaoxiaoNeural", "rate": 0, "pitch": 0},
                "path": Path(tmp) / f"{i}.mp3",
            } for i in range(8)]
            fake_edge = types.SimpleNamespace(Communicate=FakeCommunicate)
            with mock.patch.dict(sys.modules, {"edge_tts": fake_edge}):
                started = time.monotonic()
                results = dubbing._synthesize_many(specs)
                elapsed = time.monotonic() - started
            self.assertEqual(len(results), 8)
            self.assertTrue(all(error is None and samples is not None for _spec, samples, _sr, error in results))
            # Serial 8 × 0.15 s would be 1.2 s; the 16-way semaphore must overlap them.
            self.assertLess(elapsed, 0.7)

    def test_long_performance_extends_shot_instead_of_truncating_at_30_seconds(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            episode = {"id": "ep-001", "title": "长台词测试",
                       "storyboard": {"shots": [{"id": "SH001", "duration": 3.0, "dialogue": "一句很长的独白。", "speaker": "甲"}]}}
            characters = [Character(name="甲", role="讲述者", gender="女", voice="温柔")]
            samples = np.full(31 * 24000, 0.01, dtype=np.float32)

            def fake_many(specs):
                return [(spec, samples, 24000, None) for spec in specs]

            with mock.patch.object(dubbing, "_synthesize_many", fake_many), \
                    mock.patch.object(comic, "write_exports", lambda *_args, **_kwargs: {}), \
                    mock.patch.object(comic, "copy_export_to_handoff", lambda *_args, **_kwargs: {}):
                result = dubbing.synthesize_episode(project, episode, characters, include_narration=False)
            shot = result["shots"][0]; line = result["lines"][0]
            self.assertGreaterEqual(shot["duration"], 31.2)
            self.assertGreaterEqual(shot["end"], line["start"] + line["duration"])
            self.assertEqual(result["total_duration"], shot["duration"])
            self.assertTrue(result["warnings"])
            self.assertIn("未截断", result["warnings"][0])

    def test_partial_failure_keeps_successful_audio_in_sidecar_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            dialogue = "这是第一句。"
            episode = {
                "id": "ep-001", "title": "测试短剧",
                "storyboard": {"shots": [
                    {"id": "SH001", "duration": 3.0, "dialogue": dialogue, "speaker": "甲"},
                    {"id": "SH002", "duration": 3.0, "dialogue": "这是第二句。", "speaker": "甲"},
                ]},
            }
            characters = [
                Character(name="甲", role="讲述者", gender="女", voice="温柔"),
                Character(name="乙", role="旁听者", gender="男"),
            ]
            calls: list[list[str]] = []
            fail = {"SH002-dialogue"}

            def fake_many(specs):
                calls.append([spec["id"] for spec in specs])
                out = []
                for spec in specs:
                    if spec["id"] in fail:
                        out.append((spec, None, None, "模拟单句网络失败"))
                    else:
                        Path(spec["path"]).write_bytes(_wav_bytes(2400))
                        out.append((spec, np.ones(2400, dtype=np.float32) * 0.01, 24000, None))
                return out

            with mock.patch.object(dubbing, "_synthesize_many", fake_many), \
                    mock.patch.object(comic, "write_exports", lambda *_args, **_kwargs: {}), \
                    mock.patch.object(comic, "copy_export_to_handoff", lambda *_args, **_kwargs: {}):
                with self.assertRaises(dubbing.DubbingError) as ctx:
                    dubbing.synthesize_episode(project, episode, characters)
                self.assertIn("有 1 句配音合成失败", str(ctx.exception))
                self.assertIn("重新点击只会补跑失败句", str(ctx.exception))
                self.assertEqual(calls[0], ["SH001-dialogue", "SH002-dialogue"])
                audio = project / "comic" / "episodes" / "ep-001" / "audio"
                self.assertTrue((audio / "SH001-dialogue.mp3").is_file())
                self.assertTrue((audio / "SH001-dialogue.mp3.json").is_file())
                fail.clear()
                result = dubbing.synthesize_episode(project, episode, characters)
                # Only the failed line is fetched again; the successful line came from cache.
                self.assertEqual(calls[1], ["SH002-dialogue"])
                self.assertEqual(len(result["lines"]), 2)
                self.assertEqual(result["total_duration"], 6.0)
                # A further click is fully cached and must not call the TTS service.
                dubbing.synthesize_episode(project, episode, characters)
                self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
