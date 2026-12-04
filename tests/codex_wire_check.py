"""Run inside the isolated Codex image with --network none. Simulated provider, no login."""

import asyncio
import json
from pathlib import Path
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, "/opt")
import bridge

requests_seen = []


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        decoded = json.loads(body)
        requests_seen.append(decoded.get("tools", []))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()
        item = {
            "id": "msg_qa",
            "type": "message",
            "role": "assistant",
            "status": "completed",
            "content": [{"type": "output_text", "text": "QA draft", "annotations": []}],
        }
        events = [
            {
                "type": "response.created",
                "response": {"id": "resp_qa", "status": "in_progress"},
            },
            {
                "type": "response.output_item.added",
                "output_index": 0,
                "item": {**item, "status": "in_progress", "content": []},
            },
            {
                "type": "response.output_text.delta",
                "item_id": "msg_qa",
                "output_index": 0,
                "content_index": 0,
                "delta": "QA draft",
            },
            {"type": "response.output_item.done", "output_index": 0, "item": item},
            {
                "type": "response.completed",
                "response": {"id": "resp_qa", "status": "completed", "output": [item]},
            },
        ]
        for event in events:
            self.wfile.write(("data: " + json.dumps(event) + "\n\n").encode())


async def verify():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    settings = {
        "model_provider": "fixture",
        "model_providers.fixture.name": "fixture",
        "model_providers.fixture.base_url": f"http://127.0.0.1:{server.server_port}/v1",
        "model_providers.fixture.wire_api": "responses",
        "model_providers.fixture.supports_websockets": False,
    }
    try:
        settings["model_catalog_json"] = "/opt/draft-models.json"
        supported = [
            m["slug"]
            for m in json.loads(Path("/opt/draft-models.json").read_text())["models"]
            if m.get("visibility") == "list"
        ]
        async with asyncio.timeout(100), bridge.session(settings) as rpc:
            assert not await bridge.connected(rpc)
            for model in supported:
                result = await bridge.draft(rpc, "Create one test draft", model)
                assert result == {"text": "QA draft"}, (model, result)
        assert len(requests_seen) >= len(supported)
        assert requests_seen
        print(
            "Model-visible tools:",
            [[t.get("name", t.get("type")) for t in req] for req in requests_seen],
        )
        allowed = set()
        assert all(
            t.get("name", "") in allowed for req in requests_seen for t in req
        ), "Unexpected tool exposed to draft model"
    finally:
        server.shutdown()


asyncio.run(verify())
