"""Spinning Mist's own CDP bridge for a user-logged-in Yuanbao web tab.

Requires Edge/Chromium started with a non-default user-data-dir and
--remote-debugging-port. This module never reads passwords/cookies directly.
"""
from __future__ import annotations

import json
import os
import time
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_PORT = int(os.environ.get("SPINNINGMIST_YUANBAO_CDP_PORT", "9225"))


class YuanbaoWebError(RuntimeError):
    pass


def _targets(port: int = DEFAULT_PORT, timeout: float = 2.0) -> list[dict[str, Any]]:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _page_target(port: int = DEFAULT_PORT) -> dict[str, Any] | None:
    try:
        return next((x for x in _targets(port) if x.get("type") == "page" and "yuanbao.tencent.com/chat" in str(x.get("url") or "")), None)
    except Exception:
        return None


class _CDP:
    def __init__(self, ws_url: str, timeout: float = 30.0):
        import websocket
        self.ws = websocket.create_connection(ws_url, timeout=timeout, suppress_origin=True)
        self.mid = 0

    def close(self):
        try: self.ws.close()
        except Exception: pass

    def cmd(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self.mid += 1
        self.ws.send(json.dumps({"id": self.mid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self.ws.recv())
            if msg.get("id") == self.mid:
                if "error" in msg: raise YuanbaoWebError(str(msg["error"])[:300])
                return msg.get("result", {})

    def eval(self, expr: str) -> Any:
        result = self.cmd("Runtime.evaluate", {"expression": expr, "returnByValue": True, "awaitPromise": True})
        if "exceptionDetails" in result: raise YuanbaoWebError(str(result["exceptionDetails"])[:300])
        return result.get("result", {}).get("value")


def status(port: int = DEFAULT_PORT) -> dict[str, Any]:
    target = _page_target(port)
    if not target:
        return {"detected": False, "logged_in": False, "port": port, "detail": "未检测到已开启调试端口的元宝网页标签"}
    cdp = _CDP(target["webSocketDebuggerUrl"], 15)
    try:
        text = str(cdp.eval("document.body.innerText.slice(-2000)") or "")
        logged = "未登录" not in text and ("AI 生图" in text or "今天能帮你做什么" in text)
        return {"detected": True, "logged_in": bool(logged), "port": port, "title": target.get("title"), "url": target.get("url")}
    except Exception as exc:
        return {"detected": True, "logged_in": False, "port": port, "detail": str(exc)[:200]}
    finally:
        cdp.close()


def _click_by_label(cdp: _CDP, label: str) -> bool:
    expr = "(()=>{const a=Array.from(document.querySelectorAll('button,[role=button]')).filter(x=>(x.getAttribute('aria-label')||'')===" + json.dumps(label) + "&&x.offsetParent!==null&&x.getBoundingClientRect().width>0);a.sort((p,q)=>q.getBoundingClientRect().width*q.getBoundingClientRect().height-p.getBoundingClientRect().width*p.getBoundingClientRect().height);const e=a[0];if(!e)return '';const r=e.getBoundingClientRect();return JSON.stringify({x:r.x+r.width/2,y:r.y+r.height/2})})()"
    pos = cdp.eval(expr)
    if not pos: return False
    coords = json.loads(pos)
    for typ in ("mousePressed", "mouseReleased"):
        cdp.cmd("Input.dispatchMouseEvent", {"type": typ, "x": coords["x"], "y": coords["y"], "button": "left", "clickCount": 1})
    return True


def _wait(cdp: _CDP, predicate: str, timeout: float, interval: float = 1.0) -> Any:
    until = time.monotonic() + timeout
    last = None
    while time.monotonic() < until:
        last = cdp.eval(predicate)
        if last: return last
        time.sleep(interval)
    raise YuanbaoWebError("等待元宝页面响应超时")


def generate(prompt: str, shot_id: str, outdir: Path, port: int = DEFAULT_PORT, timeout: float = 180.0) -> dict[str, Any]:
    target = _page_target(port)
    if not target: raise YuanbaoWebError("未发现元宝网页标签；请先开启调试端口并登录元宝网页版")
    state = status(port)
    if not state.get("logged_in"): raise YuanbaoWebError("元宝网页显示未登录；请先在自动化窗口登录并保持窗口打开")
    started = time.monotonic()
    cdp = _CDP(target["webSocketDebuggerUrl"], 30)
    try:
        # Keep the current web conversation. New-chat controls use internal
        # pointer handlers and do not clear history under synthetic clicks.
        before = int(cdp.eval("document.querySelectorAll('img[data-download-url]').length") or 0)
        already_image = cdp.eval("(()=>{const e=document.querySelector('[contenteditable=true]');return !!e&&(e.getAttribute('data-placeholder')||e.innerText||'').includes('描述你想生成的图片')})()")
        if not already_image and not _click_by_label(cdp, "AI 生图"): raise YuanbaoWebError("找不到 AI 生图 按钮")
        _wait(cdp, "(()=>{let e=document.querySelector('[contenteditable=true]');return e && (e.getAttribute('data-placeholder')||e.innerText||'').includes('描述你想生成的图片')})()", 15)
        time.sleep(.4)
        cdp.eval("(()=>{const e=document.querySelector('[contenteditable=true]');e.focus();return true})()")
        cdp.cmd("Input.insertText", {"text": prompt})
        _wait(cdp, "document.querySelector('[contenteditable=true]').innerText.length>" + str(max(4, len(prompt) // 3)), 8)
        time.sleep(.4)
        for typ in ("keyDown", "keyUp"):
            cdp.cmd("Input.dispatchKeyEvent", {"type": typ, "key": "Enter", "code": "Enter", "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13})
        _wait(cdp, f"document.querySelectorAll('img[data-download-url]').length>={before + 4}", timeout, 1.5)
        # Let all four signed download URLs settle.
        time.sleep(1.2)
        urls = json.loads(cdp.eval("JSON.stringify(Array.from(document.querySelectorAll('img[data-download-url]')).map(i=>i.getAttribute('data-download-url')).filter(Boolean))") or "[]")
        urls = urls[before:before + 4]
    except YuanbaoWebError:
        raise
    except Exception as exc:
        raise YuanbaoWebError(f"元宝 CDP 操作失败：{exc}") from exc
    finally:
        cdp.close()
    if not urls: raise YuanbaoWebError("元宝没有返回候选图片")
    outdir.mkdir(parents=True, exist_ok=True)
    images: list[str] = []
    for idx, url in enumerate(urls, 1):
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://yuanbao.tencent.com/"})
        with urllib.request.urlopen(req, timeout=120) as resp: raw = resp.read()
        ext = ".png" if raw.startswith(b"\x89PNG") else ".jpg" if raw[:2] == b"\xff\xd8" else ".webp" if raw[:4] == b"RIFF" else ".bin"
        path = outdir / f"{shot_id}-candidate-{idx}{ext}"
        path.write_bytes(raw)
        images.append(str(path))
    return {"ok": True, "tool": "yuanbao_web_cdp", "images": images, "seconds": round(time.monotonic() - started, 2), "prompt": prompt, "model": "Hy Image3.5"}
