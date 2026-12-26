"""Image-generation discovery, cost/time routing and API auto-submit tests."""
from __future__ import annotations

import base64
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from llama_ccp import imagegen
from llama_ccp.imagegen import ImageGenerationError, estimate_plan, plan_route, scan_image_tools, submit_to_tool


class _WebUI(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0")); self.rfile.read(n)
        payload = {"images": [base64.b64encode(b"\x89PNG\r\n\x1a\nfake-image").decode()]}
        data = json.dumps(payload).encode(); self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(data))); self.end_headers(); self.wfile.write(data)


class ImageRouterTests(unittest.TestCase):
    def test_costs_include_wall_time_value_and_budget_filters(self):
        local = {"id": "local", "name": "local", "detected": True, "available": True, "auto_submit": True, "kind": "local_http", "outputs_per_call": 1, "seconds_per_call": 25, "concurrency": 1, "unit_cost_cny": 0}
        cloud = {"id": "cloud", "name": "cloud", "detected": True, "available": True, "auto_submit": True, "kind": "cloud_api", "outputs_per_call": 1, "seconds_per_call": 20, "concurrency": 1, "unit_cost_cny": 0.05}
        self.assertAlmostEqual(estimate_plan(local, 1, time_value_cny_per_hour=20)["total_value_cny"], 25 / 3600 * 20, places=3)
        self.assertEqual(plan_route({"tools": [local, cloud]}, 1, time_value_cny_per_hour=20)["selected"], "local")
        self.assertEqual(plan_route({"tools": [local, cloud]}, 1, time_value_cny_per_hour=100)["selected"], "cloud")
        budget = plan_route({"tools": [cloud]}, 1, time_value_cny_per_hour=100, budget_cny=0.04)
        self.assertFalse(budget["feasible"]); self.assertIsNone(budget["selected"])
        cheap = plan_route({"tools": [local]}, 3, time_value_cny_per_hour=0)
        self.assertTrue(cheap["feasible"]); self.assertEqual(cheap["selected"], "local")

    def test_gui_only_yuanbao_is_not_claimed_as_auto_submittable(self):
        tool = {"id": "yuanbao_desktop", "name": "元宝", "detected": True, "available": True, "auto_submit": False, "kind": "cloud_desktop"}
        est = estimate_plan(tool, 30)
        self.assertFalse(est["feasible"]); self.assertIn("无人值守", est["reason"])
        result = plan_route({"tools": [tool]}, 30)
        self.assertIsNone(result["selected"]); self.assertFalse(result["feasible"])

    def test_configured_openai_images_provider_is_detected(self):
        scan = scan_image_tools({"art_api": {"label": "云端生图", "type": "openai_images", "base_url": "https://example.invalid/v1", "model": "img-test", "cost_per_image": 0.2, "seconds_per_call": 18, "outputs_per_call": 2, "enabled": True}})
        tool = next(t for t in scan["tools"] if t["id"] == "api:art_api")
        self.assertTrue(tool["available"]); self.assertTrue(tool["auto_submit"]); self.assertEqual(tool["outputs_per_call"], 2)
        self.assertTrue(any(t["kind"] == "cloud_desktop" for t in scan["tools"]))
        self.assertTrue(any(t["kind"] == "local_http" for t in scan["tools"]))

    def test_webui_auto_submit_saves_returned_image(self):
        server = ThreadingHTTPServer(("127.0.0.1", 0), _WebUI); threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            tool = {"id": "a1111_test", "name": "mock webui", "engine": "a1111", "auto_submit": True, "endpoint": f"http://127.0.0.1:{server.server_address[1]}"}
            with tempfile.TemporaryDirectory() as tmp:
                res = submit_to_tool(tool, "钟楼薄雾，两个少女", "SH001", Path(tmp), negative_prompt="watermark")
                self.assertTrue(res["ok"]); self.assertEqual(len(res["images"]), 1); self.assertTrue(Path(res["images"][0]).is_file()); self.assertTrue(Path(res["images"][0]).read_bytes().startswith(b"\x89PNG"))
        finally:
            server.shutdown(); server.server_close()

    def test_non_auto_tool_refuses_submit(self):
        with self.assertRaises(ImageGenerationError):
            submit_to_tool({"id": "yuanbao_desktop", "auto_submit": False, "detail": "GUI only"}, "p", "SH001", Path(tempfile.gettempdir()))


if __name__ == "__main__": unittest.main()
