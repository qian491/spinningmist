#!/usr/bin/env python3
"""A tiny offline mock of llama-server's HTTP API. It is NOT a language model.

Use it to preview the framework workflow without loading a real GGUF model:
    python tools/mock_llama_server.py --port 18080
    python novel.py run --project projects/demo --base-url http://127.0.0.1:18080/v1 --rounds 1
All mock prose is labelled so it can never be mistaken for real model output.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class MockState:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.chapters = 0

    def next_chapter(self) -> int:
        with self.lock:
            self.chapters += 1
            return self.chapters


ACTOR_LINES: dict[str, list[str]] = {
    "林雾": [
        "我把怀表攥进掌心，表盖边缘硌得指腹发疼。“先别急着讲规矩。”我抬眼盯住对面的人，把声音压得很稳，“这只表停在三年前她失踪的那个时辰，你还要说它只是巧合？”",
        "我没有立刻接话，只用拇指摩挲着怀表盖上那道旧划痕。雾从门缝里漫进来，我顺着对方刚才的话尾追问：“你既然知道封条的事，那当年签字的夜里，你又在哪儿？”",
    ],
    "沈砚": [
        "我把左手往袖口里收了收，隔着手套按平桌上的卷宗。“林小姐，照章办事并不等于隐瞒。”我推了推镜框，语气依旧温和，“只是有些页码，翻得太急，会割伤手。”",
        "我笑了笑，请她先坐，自己却不急着落座。“你说的每一句，我都可以当作没听见；也可以一字不差地记进笔录。选哪一种，取决于你接下来愿不愿意信我一次。”",
    ],
    "顾潮": [
        "“得，又是我去跑腿。”我把铜哨在指间转了一圈，咧嘴一笑，声音却低了下去，“不过话说在前头，码头上的事归码头上的规矩。你要我跟到那扇封死的门前，得先告诉我，你到底在找什么。”",
        "我抬手压了压被海风吹乱的卷发，头一回没接玩笑。“暗号这东西，我爷爷教过我，三长两短走水路，多一下都算催命。”我顿了顿，“你真想听后半句？”",
    ],
    "白鹭": [
        "我没有回答，只把腕上的银铃轻轻按进掌心，低头看着水里摇晃的灯影。“你心里其实已经有答案了，不是吗？”我抬眼望向对方，声音放得很轻，“钟声从不替人撒谎，替它遮掩的，一直是听钟的人。”",
        "“归钟礼不是驱赶什么，而是请它回来。”我微微侧过头，银灰长发从肩头滑下，“你若愿意在仪式前夜来圣坛点一盏灯，或许就能听清，那第十三下之后，究竟是谁在应声。”",
    ],
}

DESCRIPTIONS: dict[str, str] = {
    "林雾": "她总把左手揣在深蓝工装外套的口袋里，指腹一遍遍摩挲那只停摆的黄铜怀表，像在数一段只有自己听得见的节拍。黑发压到耳下，露出右手虎口那道旧疤；她不说话时像一枚合拢的表壳，冷硬、安静，只有眼底偶尔掠过的一点光，泄露出里面从未停下的齿轮。",
    "沈砚": "深灰制服与银边眼镜把他收拾得没有一丝褶皱，连坐姿都像用尺子量过。只有左手那只不合时宜的黑皮手套，在他翻动卷宗时微微停驻片刻，仿佛底下藏着的不是一道伤疤，而是一页他亲手签过字、却再也翻不过去的旧案。",
    "顾潮": "栗色卷发被海风吹得东倒西歪，雀斑鼻梁下常挂着一个不太认真的笑，旧呢斗篷的肩头磨得发亮。他总拿指间那枚缺角铜哨敲桌沿，一下快过一下；可一旦说到真正要紧的事，笑意会先收干净，声音沉得像是从码头的水底浮上来的。",
    "白鹭": "她走路时听不见一点铃声。素白长袍掠过潮湿的石阶，银灰长发盘得一丝不乱，只有眼尾那点淡红，像香灰里没熄的火星。她看人时很专注，仿佛在听一场只有她听得懂的告解；等你回过神，才发觉自己已经把不该说的话说出了口。",
}


def _messages_from_payload(payload: dict[str, Any]) -> list[dict[str, str]]:
    messages = payload.get("messages")
    if isinstance(messages, list):
        return [
            {"role": str(item.get("role", "")), "content": str(item.get("content", ""))}
            for item in messages
            if isinstance(item, dict)
        ]
    prompt = str(payload.get("prompt", ""))
    found = re.findall(r"<\|im_start\|>(\w+)\n(.*?)<\|im_end\|>", prompt, flags=re.DOTALL)
    return [{"role": role, "content": content} for role, content in found]


def _first(pattern: str, text: str, default: str = "") -> str:
    match = re.search(pattern, text, flags=re.MULTILINE)
    return match.group(1).strip() if match else default


def _cast_from_director(user: str) -> list[str]:
    match = re.search(r"【本轮出镜角色资料】\n(.*?)(?:\n\n【|\Z)", user, flags=re.DOTALL)
    block = match.group(1) if match else ""
    names = re.findall(r"^- ([^\n]+)$", block, flags=re.MULTILINE)
    return [name.strip() for name in names if name.strip()]


def _director_reply(user: str, chapter: int) -> str:
    requested = int(_first(r"设计 (\d+) 个", user, "3") or 3)
    cast = _cast_from_director(user) or ["主角", "同行者"]
    first = cast[0]
    second = cast[1] if len(cast) > 1 else cast[0]
    event = _first(r"事件卡\[[^\]]+\]：(.+)", user, "新的变数")
    outcome = _first(r"结局骰：1d6=\d+ → ([^：\n]+)", user, "意外岔路")
    snippet = event.rstrip("。！？")[:30]
    candidates = [
        f"{first}决定不再回避，当着{second}的面把“{snippet}”背后的疑问摆上桌面，逼对方当场解释；{second}的回答避重就轻，却露出了一个只有心虚的人才会有的破绽。",
        f"{first}按兵不动，借口离开后独自追查“{snippet}”留下的痕迹；{second}察觉了异样，抢在前头动了一处手脚，让{first}扑了个空，也留下了新的把柄。",
        f"{second}抢先一步，以“{snippet}”为契机向{first}提出交换条件，看似把主动权让了出来，实则把两人一起推向“{outcome}”的处境，逼{first}当场表态。",
        f"{first}与{second}暂时搁下猜忌，约定分头查证“{snippet}”；可刚一分头，{first}就发现有人正躲在暗处听完了他们的全部计划。",
    ]
    return "\n".join(f"{index}. {text}" for index, text in enumerate(candidates[:requested], 1))


def _actor_reply(user: str, system: str, chapter: int) -> str:
    name = _first(r"【角色卡：([^】]+)】", user) or _first(r"角色「([^」]+)」", system, "角色")
    lines = ACTOR_LINES.get(name)
    if lines:
        return lines[(chapter - 1) % len(lines)]
    event = _first(r"事件卡\[[^\]]+\]：(.+)", user, "眼前的变化")
    snippet = event.rstrip("。！？")[:36]
    return (
        f"我停下手里的动作，抬头看向对面的人。“{snippet}——你早就知道会这样，是不是？”"
        "我往前走了半步，把声音放低，既是试探，也是给对方最后一次说实话的机会。"
    )


def _narrator_reply(user: str) -> str:
    event = _first(r"事件卡\[[^\]]+\]：(.+)", user, "夜色里起了新的变化")
    outcome = _first(r"结局骰：1d6=\d+ → ([^：\n]+)", user, "意外岔路")
    direction = _first(r"- 本轮走向：(.+)", user, "众人被推向新的局面")
    cast = _first(r"- 出镜角色：(.+)", user, "众人")
    material_match = re.search(
        r"【角色们的即兴表演（供你提炼、润色、落笔，不必逐字照抄）】\n(.*?)(?:\n\n【|\Z)",
        user,
        flags=re.DOTALL,
    )
    materials = material_match.group(1) if material_match else ""
    performances = re.findall(r"【([^】]+)的表演素材】\n(.*?)(?=\n\n【|\Z)", materials, flags=re.DOTALL)
    parts = [
        f"【模拟演示正文 · 非真实模型生成，仅用于验证框架流程】",
        f"雾气压低了港口的灯火。{event.rstrip('。')}。",
        f"事情朝着谁也没能完全预料的方向滑去——『{outcome}』。{direction}",
    ]
    for name, text in performances:
        first_line = next((line.strip() for line in text.splitlines() if line.strip()), "")
        if len(first_line) > 160:
            first_line = first_line[:160].rstrip("，。、；：") + "……"
        parts.append(f"{name}的反应：{first_line}")
    parts.append(f"雾还没有散。{cast.split('、')[0]}知道，这一夜留下的疑问，才刚刚开始。")
    return "\n\n".join(parts)


def _summary_reply(user: str) -> str:
    chapter = _first(r"【新增章节】第 (\d+) 章", user, "1")
    event = _first(r"事件卡：(.+)", user, "新的变数")
    outcome = _first(r"结局：([^：\n]+)", user, "意外岔路")
    snippet = event.rstrip("。！？")[:40]
    return f"【模拟摘要】截至第 {chapter} 章，故事围绕“{snippet}”推进，以“{outcome}”收束；人物之间的试探加深，旧案仍留有未解的关键线索。"


def _description_reply(user: str) -> str:
    name = _first(r"【角色卡：([^】]+)】", user, "角色")
    if name in DESCRIPTIONS:
        return DESCRIPTIONS[name]
    appearance = _first(r"外貌：(.+)", user, "一身寻常装束")
    voice = _first(r"说话方式：(.+)", user, "语速不快")
    return (
        f"{name}给人留下的第一印象是{appearance.rstrip('。')[:56]}。"
        f"不开口时像一幅收着锋芒的速写，一旦开口，{voice.rstrip('。')[:44]}——"
        "像在平静的水面上轻轻敲了一下，余波比声音本身更久。"
    )


def _relations_reply(user: str) -> str:
    pairs = re.findall(r"^- ([^|\n]+)\|([^：\n]+)：trust=", user, flags=re.MULTILINE)
    if not pairs:
        # Shorthand-engine relation analyst input: codes plus t/a/x values.
        roster = dict(re.findall(r"([A-Z]{1,3})=([^\s；]+)", user.split("【关系评估速记", 1)[-1].split("输出仍须", 1)[0]))
        for a, b in re.findall(r"^([A-Z]{1,3})\|([A-Z]{1,3}) t-?\d+ a-?\d+ x-?\d+", user, flags=re.MULTILINE):
            if a in roster and b in roster: pairs.append((roster[a], roster[b]))
    if not pairs:
        return "{}"
    payload = {}
    for index, (a, b) in enumerate(pairs):
        if index == 0:
            payload[f"{a}|{b}"] = {"trust": 1, "affinity": 1, "tension": 3, "reason": "模拟评估：两人在本章有直接交锋，张力上升。"}
    return json.dumps(payload, ensure_ascii=False)


def _embedding_for_text(text: str, dim: int = 64) -> list[float]:
    vector = [0.0] * dim
    pieces = list(text) + [text[i:i + 2] for i in range(max(0, len(text) - 1))]
    for piece in pieces:
        digest = hashlib.md5(piece.encode("utf-8")).digest()
        index = int.from_bytes(digest[:2], "big") % dim
        vector[index] += 1.0
    norm = math.sqrt(sum(value * value for value in vector)) or 1.0
    return [round(value / norm, 6) for value in vector]


def mock_reply(messages: list[dict[str, str]], state: MockState) -> str:
    system = "\n".join(item["content"] for item in messages if item.get("role") == "system")
    user = "\n".join(item["content"] for item in messages if item.get("role") == "user")
    if "独立演出审查员" in system:
        return json.dumps({"pass": True, "score": 95, "summary": "离线 mock 审查通过", "violations": []}, ensure_ascii=False)
    if "长篇小说导演" in system:
        return _director_reply(user, state.next_chapter())
    if "中的角色「" in system and "从现在起你只以这个角色" in system:
        chapter = state.chapters or 1
        return _actor_reply(user, system, chapter)
    if "的叙事者" in system:
        return _narrator_reply(user)
    if "前情记录员" in system:
        return _summary_reply(user)
    if "人物关系分析师" in system:
        return _relations_reply(user)
    if "人物速写" in system:
        return _description_reply(user)
    return "【模拟回复】已收到请求。这是一个离线模拟服务，只用于验证 llama-ccp 的接口与流程。"


class MockHandler(BaseHTTPRequestHandler):
    server_version = "MockLlamaServer/0.1"
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A003
        if getattr(self.server, "verbose", False):
            super().log_message(format, *args)

    def _send(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError):
            pass

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if path in ("/health", "/v1/health"):
            self._send(200, {"status": "ok"})
        elif path in ("/v1/models", "/models"):
            self._send(200, {"object": "list", "data": [{"id": "mock-local", "object": "model", "owned_by": "mock"}]})
        elif path == "/":
            self._send(200, {"status": "mock llama.cpp server", "note": "offline demo only; not a real model"})
        else:
            self._send(404, {"error": {"message": f"unknown path: {path}", "code": 404}})

    def do_POST(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        try:
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("payload must be a JSON object")
        except Exception as exc:
            self._send(400, {"error": {"message": f"invalid JSON body: {exc}", "code": 400}})
            return
        if path in ("/v1/embeddings", "/embeddings"):
            raw_input = payload.get("input", [])
            texts = [raw_input] if isinstance(raw_input, str) else list(raw_input) if isinstance(raw_input, list) else []
            data = [
                {"object": "embedding", "index": index, "embedding": _embedding_for_text(str(text))}
                for index, text in enumerate(texts)
            ]
            self._send(
                200,
                {
                    "object": "list",
                    "model": payload.get("model") or "mock-bge",
                    "data": data,
                    "usage": {"prompt_tokens": sum(len(str(text)) for text in texts), "total_tokens": sum(len(str(text)) for text in texts)},
                },
            )
            return
        if path not in ("/v1/chat/completions", "/chat/completions", "/completion", "/v1/completion"):
            self._send(404, {"error": {"message": f"unknown path: {path}", "code": 404}})
            return
        messages = _messages_from_payload(payload)
        with self.server.state.lock:  # type: ignore[attr-defined]
            text = mock_reply(messages, self.server.state)  # type: ignore[attr-defined]
        if payload.get("stream"):
            self._send_sse(path, text, messages, payload)
            return
        if path in ("/completion", "/v1/completion"):
            self._send(
                200,
                {
                    "content": text,
                    "stop": True,
                    "model": "mock-local",
                    "tokens_evaluated": sum(len(item["content"]) for item in messages),
                    "tokens_predicted": len(text),
                },
            )
        else:
            self._send(
                200,
                {
                    "id": f"mock-{id(text)}",
                    "object": "chat.completion",
                    "model": payload.get("model") or "mock-local",
                    "choices": [
                        {
                            "index": 0,
                            "message": {"role": "assistant", "content": text},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {
                        "prompt_tokens": sum(len(item["content"]) for item in messages),
                        "completion_tokens": len(text),
                        "total_tokens": sum(len(item["content"]) for item in messages) + len(text),
                    },
                    "timings": {
                        "prompt_n": sum(len(item["content"]) for item in messages),
                        "prompt_ms": round(sum(len(item["content"]) for item in messages) * 0.4, 2),
                        "predicted_n": len(text),
                        "predicted_ms": round(len(text) * 1.2, 2),
                        "predicted_per_second": 833.3,
                    },
                },
            )

    def _send_sse(self, path: str, text: str, messages: list[dict[str, str]], payload: dict[str, Any]) -> None:
        """Stream a mock response as SSE so streaming clients/browsers can be exercised offline."""
        completion = path in ("/completion", "/v1/completion")
        prompt_tokens = sum(len(item["content"]) for item in messages)
        timings = {
            "prompt_n": prompt_tokens,
            "prompt_ms": round(prompt_tokens * 0.4, 2),
            "predicted_n": len(text),
            "predicted_ms": round(len(text) * 1.2, 2),
            "predicted_per_second": 833.3,
        }
        usage = {"prompt_tokens": prompt_tokens, "completion_tokens": len(text), "total_tokens": prompt_tokens + len(text)}
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        try:
            for offset in range(0, len(text), 3):
                piece = text[offset:offset + 3]
                if completion:
                    event: dict[str, Any] = {"content": piece, "stop": False}
                else:
                    event = {
                        "id": "mock-stream",
                        "object": "chat.completion.chunk",
                        "model": payload.get("model") or "mock-local",
                        "choices": [{"index": 0, "delta": {"content": piece}, "finish_reason": None}],
                    }
                self.wfile.write(("data: " + json.dumps(event, ensure_ascii=False) + "\n\n").encode("utf-8"))
                self.wfile.flush()
            if completion:
                final: dict[str, Any] = {"content": "", "stop": True, "tokens_predicted": len(text), "timings": timings}
            else:
                final = {
                    "id": "mock-stream",
                    "object": "chat.completion.chunk",
                    "model": payload.get("model") or "mock-local",
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    "usage": usage,
                    "timings": timings,
                }
            self.wfile.write(("data: " + json.dumps(final, ensure_ascii=False) + "\n\n").encode("utf-8"))
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            pass


def create_server(host: str = "127.0.0.1", port: int = 18080, verbose: bool = False) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), MockHandler)
    server.daemon_threads = True
    server.state = MockState()  # type: ignore[attr-defined]
    server.verbose = verbose  # type: ignore[attr-defined]
    return server


def main() -> int:
    parser = argparse.ArgumentParser(description="离线 mock llama-server（不是真实模型，仅用于预览流程或跑测试）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18080)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    server = create_server(args.host, args.port, args.verbose)
    print(f"Mock llama-server listening on http://{args.host}:{server.server_address[1]} (offline demo only)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
