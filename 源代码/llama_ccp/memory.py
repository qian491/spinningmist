"""Persistent character long-term memory vector store (cosine search over embeddings)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from .config import ConfigError, read_json
from .embedding import cosine_similarity


def _split_long_piece(text: str, limit: int) -> list[str]:
    pieces: list[str] = []
    for part in re.split(r"(?<=[。！？!?…；;])", text):
        part = part.strip()
        if part:
            pieces.append(part)
    if not pieces:
        pieces = [text.strip()]
    result: list[str] = []
    for piece in pieces:
        while len(piece) > limit:
            result.append(piece[:limit])
            piece = piece[limit:]
        if piece:
            result.append(piece)
    return result


def split_scene_chunks(text: str, limit: int = 240) -> list[str]:
    """Split prose into paragraph/sentence chunks of at most ~limit characters."""
    pieces: list[str] = []
    for paragraph in re.split(r"\n+", text.strip()):
        paragraph = paragraph.strip()
        if not paragraph:
            continue
        if len(paragraph) > limit:
            pieces.extend(_split_long_piece(paragraph, limit))
        else:
            pieces.append(paragraph)
    chunks: list[str] = []
    current = ""
    for piece in pieces:
        if current and len(current) + len(piece) + 1 > limit:
            chunks.append(current)
            current = piece
        else:
            current = (current + "\n" + piece).strip() if current else piece
    if current:
        chunks.append(current)
    return chunks


def round_fingerprint(record: dict[str, Any]) -> str:
    """Fingerprint of the chapter content that matters for memory retrieval.

    It changes when a fork is appended or dialogue is extended, so the memory index
    can re-embed the whole chapter instead of only indexing brand-new chapter numbers.
    """
    dialogue = list(record.get("dialogue", []) or [])
    for fork in record.get("forks", []) or []:
        if isinstance(fork, dict):
            dialogue.extend(fork.get("dialogue", []) or [])
    payload = {
        "prose": record.get("prose", ""),
        "cast": record.get("cast", []),
        "dialogue": dialogue,
    }
    return hashlib.sha1(json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]


class MemoryStore:
    """JSON-backed vector store. Small enough for local novels; brute-force cosine search."""

    def __init__(self, project_dir: Path):
        self.path = Path(project_dir) / "memory_vectors.json"
        self.data: dict[str, Any] = {"version": 1, "chunks": []}
        if self.path.exists():
            loaded = read_json(self.path)
            if not isinstance(loaded, dict) or not isinstance(loaded.get("chunks"), list):
                raise ConfigError("memory_vectors.json 格式损坏。可删除它并运行 memory --index 重建。")
            self.data = {"version": 1, "chunks": loaded["chunks"]}

    @property
    def chunks(self) -> list[dict[str, Any]]:
        return self.data["chunks"]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix="memory_vectors.", suffix=".tmp", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                json.dump(self.data, handle, ensure_ascii=False, separators=(",", ":"))
            os.replace(temp_name, self.path)
        except Exception:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
            raise

    def indexed_chapters(self) -> set[int]:
        return {int(chunk.get("chapter", 0)) for chunk in self.chunks}

    def pending_rounds(self, rounds: list[dict[str, Any]], model: str | None = None) -> list[dict[str, Any]]:
        """Chapters that need (re)indexing.

        When ``model`` is given, chapters whose stored vectors were produced by a
        different embedding model are pending again — so switching embedding
        models (e.g. bge-m3 → bge-small-zh or Qwen3-Embedding) rebuilds the
        vector memory with the new model on the next generation / "补索引".
        """
        by_chapter: dict[int, list[dict[str, Any]]] = {}
        for chunk in self.chunks:
            chapter = int(chunk.get("chapter", 0))
            by_chapter.setdefault(chapter, []).append(chunk)
        pending: list[dict[str, Any]] = []
        for record in rounds:
            chapter = int(record["number"])
            chapter_chunks = by_chapter.get(chapter) or []
            if not chapter_chunks:
                pending.append(record)
                continue
            if model is not None and all(str(chunk.get("model") or "") != str(model) for chunk in chapter_chunks):
                pending.append(record)
                continue
            stored = {chunk.get("fingerprint") for chunk in chapter_chunks}
            if all(value is None for value in stored):
                # Chunks written before fingerprints existed: refresh chapters that
                # gained fork content, otherwise treat them as already indexed.
                if record.get("forks"):
                    pending.append(record)
                continue
            if round_fingerprint(record) not in stored:
                pending.append(record)
        return pending

    @staticmethod
    def build_round_chunks(record: dict[str, Any], limit: int = 240) -> list[dict[str, Any]]:
        number = int(record["number"])
        cast = [str(name) for name in record.get("cast", [])]
        fingerprint = round_fingerprint(record)
        rows: list[dict[str, Any]] = []
        for index, text in enumerate(split_scene_chunks(record.get("prose", ""), limit), 1):
            rows.append(
                {
                    "id": f"r{number}-scene-{index}",
                    "chapter": number,
                    "kind": "scene",
                    "text": text,
                    "witnesses": cast,
                    "fingerprint": fingerprint,
                }
            )
        dialogue = list(record.get("dialogue", []) or [])
        for fork in record.get("forks", []) or []:
            if isinstance(fork, dict):
                dialogue.extend(fork.get("dialogue", []) or [])
        for index, line in enumerate(dialogue, 1):
            rows.append(
                {
                    "id": f"r{number}-inner-{index}",
                    "chapter": number,
                    "kind": "inner",
                    "text": line.get("text", ""),
                    "witnesses": [line.get("character", "")],
                    "fingerprint": fingerprint,
                }
            )
        return rows

    def add_chunks(self, rows: list[dict[str, Any]], vectors: list[list[float]], model: str) -> None:
        if len(rows) != len(vectors):
            raise ValueError("rows and vectors length mismatch")
        chapters = {int(row["chapter"]) for row in rows}
        self.data["chunks"] = [chunk for chunk in self.chunks if int(chunk.get("chapter", 0)) not in chapters]
        for row, vector in zip(rows, vectors):
            item = dict(row)
            item["model"] = model
            item["dim"] = len(vector)
            item["vector"] = [round(float(value), 7) for value in vector]
            self.chunks.append(item)

    def search(
        self,
        query_vector: list[float],
        *,
        top_k: int = 5,
        character: str | None = None,
        max_chapter: int | None = None,
        exclude_chapters: set[int] | None = None,
        model: str | None = None,
    ) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        exclude = exclude_chapters or set()
        for chunk in self.chunks:
            chapter = int(chunk.get("chapter", 0))
            if max_chapter is not None and chapter > max_chapter:
                continue
            if chapter in exclude:
                continue
            if character is not None and character not in chunk.get("witnesses", []):
                continue
            if model is not None and chunk.get("model") != model:
                continue
            vector = chunk.get("vector") or []
            if len(vector) != len(query_vector):
                continue
            score = cosine_similarity(query_vector, vector)
            results.append(
                {
                    "id": chunk.get("id"),
                    "chapter": chapter,
                    "kind": chunk.get("kind"),
                    "text": chunk.get("text", ""),
                    "witnesses": chunk.get("witnesses", []),
                    "score": round(score, 4),
                }
            )
        results.sort(key=lambda item: (-item["score"], item["chapter"], item["id"] or ""))
        return results[: max(0, top_k)]

    def stats(self) -> dict[str, Any]:
        chapters = sorted(self.indexed_chapters())
        scenes = sum(1 for chunk in self.chunks if chunk.get("kind") == "scene")
        inner = sum(1 for chunk in self.chunks if chunk.get("kind") == "inner")
        models = sorted({str(chunk.get("model")) for chunk in self.chunks if chunk.get("model")})
        dims = sorted({int(chunk.get("dim", 0)) for chunk in self.chunks if chunk.get("dim")})
        return {
            "chunks": len(self.chunks),
            "scene_chunks": scenes,
            "inner_chunks": inner,
            "chapters": chapters,
            "models": models,
            "dim": dims[0] if dims else 0,
        }
