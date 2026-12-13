"""Offline contract tests for the separately installed Cloud Run proxy."""

import json
import os
import socket
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

import httpx
import main
import uvicorn
from google.oauth2.credentials import Credentials

TOOL_CALL = {"name": "review_rooms", "args": {"rooms": [{"handle": "2F", "area": 100}]}}
TOOL_RESULT = {"name": "review_rooms", "response": {"verified": ["2F"]}}


class VertexFixture(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append((self.path, body, self.headers.get("Authorization")))
        if self.path.endswith("/unavailable:generateContent"):
            payload = {"error": {"code": 404, "message": "fixture model unavailable"}}
            self.send_response(404)
        else:
            payload = {
                "candidates": [
                    {
                        "content": {
                            "role": "model",
                            "parts": [
                                {"text": "Room reviewed."},
                                {"functionCall": TOOL_CALL},
                            ],
                        }
                    }
                ]
            }
            if self.path.endswith("/signed-model:generateContent"):
                parts = payload["candidates"][0]["content"]["parts"]
                parts[1] = {
                    "functionCall": {**TOOL_CALL, "id": "call-1"},
                    "thoughtSignature": "dHJpYWw=",
                }
            self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(payload).encode())


class ProxyContract(unittest.TestCase):
    def setUp(self):
        self.vertex = ThreadingHTTPServer(("127.0.0.1", 0), VertexFixture)
        self.vertex.requests = []
        thread = threading.Thread(target=self.vertex.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.vertex.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.vertex.shutdown)
        self.enterContext(patch.object(main, "ALLOWED_LICENSE_KEYS", {"local-fixture"}))
        self.enterContext(patch.dict(main._rate_buckets, clear=True))
        self.enterContext(patch.object(main, "DEFAULT_MODEL", "seeded-model"))
        self.enterContext(patch.object(main, "GCP_PROJECT", "cad-fixture"))
        self.enterContext(patch.object(main, "GCP_LOCATION", "us-central1"))
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "GOOGLE_VERTEX_BASE_URL": f"http://127.0.0.1:{self.vertex.server_port}",
                },
            )
        )
        self.enterContext(
            patch(
                "google.auth.default",
                return_value=(
                    Credentials("local-upstream"),
                    "cad-fixture",
                ),
            )
        )
        sock = self.enterContext(socket.socket())
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(main.app, log_level="warning", ws="none"))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        worker.start()
        self.addCleanup(worker.join, 5)
        self.addCleanup(setattr, server, "should_exit", True)
        deadline = time.monotonic() + 5
        while not server.started and worker.is_alive() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue(server.started, "Proxy failed to start")
        self.api = self.enterContext(
            httpx.Client(
                base_url=f"http://127.0.0.1:{sock.getsockname()[1]}",
                trust_env=False,
            )
        )
        self.auth = {"Authorization": "Bearer local-fixture"}

    def test_tool_exchange(self):
        body = {
            "system_instruction": "Review these rooms.",
            "contents": [
                {"parts": ["Office", {"text": "ground floor"}]},
                {"role": "model", "parts": [{"function_call": TOOL_CALL}]},
                {"role": "user", "parts": [{"function_response": TOOL_RESULT}]},
            ],
            "tools": [
                {
                    "function_declarations": [
                        {
                            "name": "review_rooms",
                            "description": "Review floor areas",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "rooms": {
                                        "type": "array",
                                        "items": {"type": "object"},
                                    }
                                },
                            },
                        }
                    ]
                }
            ],
            "generation_config": {"temperature": 0, "max_output_tokens": 128},
        }
        result = self.api.post("/v1/generate", headers=self.auth, json=body)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(
            result.json(),
            {
                "candidates": [
                    {
                        "content": {
                            "role": "model",
                            "parts": [{"text": "Room reviewed."}, {"function_call": TOOL_CALL}],
                        }
                    }
                ]
            },
        )
        [(path, wire, upstream_auth)] = self.vertex.requests
        self.assertEqual(
            path,
            "/v1/projects/cad-fixture/locations/us-central1/publishers/google/"
            "models/seeded-model:generateContent",
        )
        self.assertEqual(upstream_auth, "Bearer local-upstream")
        self.assertEqual(
            wire["contents"],
            [
                {"role": "user", "parts": [{"text": "Office"}, {"text": "ground floor"}]},
                {"role": "model", "parts": [{"functionCall": TOOL_CALL}]},
                {"role": "user", "parts": [{"functionResponse": TOOL_RESULT}]},
            ],
        )
        self.assertEqual(wire["systemInstruction"]["parts"], [{"text": "Review these rooms."}])
        self.assertEqual(wire["generationConfig"], {"temperature": 0, "maxOutputTokens": 128})
        [tool] = wire["tools"][0]["functionDeclarations"]
        self.assertEqual(tool["name"], "review_rooms")
        self.assertEqual(tool["parameters"]["properties"]["rooms"]["items"]["type"], "OBJECT")

    def test_replay_returned_model_turn(self):
        body = {"model": "signed-model", "contents": [{"parts": ["Review room 2F"]}]}
        first = self.api.post("/v1/generate", headers=self.auth, json=body)
        self.assertEqual(first.status_code, 200, first.text)
        model_turn = first.json()["candidates"][0]["content"]
        tool_result = {**TOOL_RESULT, "id": "call-1"}
        body["contents"].extend(
            [model_turn, {"role": "user", "parts": [{"function_response": tool_result}]}]
        )
        replay = self.api.post("/v1/generate", headers=self.auth, json=body)
        self.assertEqual(replay.status_code, 200, replay.text)
        replayed = self.vertex.requests[1][1]["contents"]
        self.assertEqual(
            replayed[1]["parts"],
            [
                {"text": "Room reviewed."},
                {"functionCall": {**TOOL_CALL, "id": "call-1"}, "thoughtSignature": "dHJpYWw="},
            ],
        )
        self.assertEqual(replayed[2]["parts"], [{"functionResponse": tool_result}])

    def test_auth_rate_limit_and_recovery(self):
        body = {"contents": [{"parts": ["Office"]}]}
        self.assertEqual(self.api.get("/health").json()["status"], "ok")
        self.assertEqual(self.api.post("/v1/generate", json=body).status_code, 401)
        denied = self.api.post(
            "/v1/generate", json=body, headers={"Authorization": "Bearer invalid"}
        )
        self.assertEqual(denied.status_code, 403)
        with patch.object(main, "ALLOWED_LICENSE_KEYS", set()):
            self.assertEqual(
                self.api.post("/v1/generate", headers=self.auth, json=body).status_code, 500
            )
        self.assertEqual(self.vertex.requests, [])
        with patch.object(main, "MAX_REQUESTS_PER_MINUTE", 2):
            failed = self.api.post(
                "/v1/generate", headers=self.auth, json={**body, "model": "unavailable"}
            )
            self.assertEqual(failed.status_code, 502)
            self.assertEqual(
                self.api.post("/v1/generate", headers=self.auth, json=body).status_code, 200
            )
            self.assertEqual(
                self.api.post("/v1/generate", headers=self.auth, json=body).status_code, 429
            )
        self.assertEqual(len(self.vertex.requests), 2)

    def test_only_generation_fields_reach_sdk(self):
        for key in ("http_options", "httpOptions", "tools"):
            with self.subTest(key=key):
                body = {"contents": [{"parts": ["Office"]}], "generation_config": {key: {}}}
                self.assertEqual(
                    self.api.post("/v1/generate", headers=self.auth, json=body).status_code, 502
                )
        self.assertEqual(self.vertex.requests, [])
