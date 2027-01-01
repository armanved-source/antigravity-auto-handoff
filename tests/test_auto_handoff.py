"""Unit and end-to-end tests for antigravity-auto-handoff (stdlib only, no deps)."""
from __future__ import annotations

import http.server
import importlib.util
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
HOOK_PATH = REPO_ROOT / "hooks" / "context_handoff_guard.py"
CLI_PATH = REPO_ROOT / "skills" / "auto-handoff" / "auto_handoff.py"


def _load_module(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class FakeConversationServer:
    """In-process mock for local Antigravity ConversationService HTTP+JSON API."""

    def __init__(self, *, reject_models: set[str] | None = None) -> None:
        self.conversations: dict[str, dict] = {}
        self.created_payloads: list[dict] = []
        self.updated_calls: list[dict] = []
        self.reject_models = set(reject_models or ())
        self._counter = 0

        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format, *args):  # noqa: A002
                return

            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
                if self.headers.get("x-antigravity-csrf-token") != "test-csrf":
                    self._send(403, {"error": "bad csrf"})
                    return

                if self.path.endswith("/GetConversation"):
                    cid = body.get("conversationId", "")
                    conv = outer.conversations.get(cid)
                    if not conv:
                        self._send(404, {"code": "not_found"})
                        return
                    self._send(200, conv)
                    return

                if self.path.endswith("/CreateConversation"):
                    outer.created_payloads.append(body)
                    model = body.get("model", "")
                    if model in outer.reject_models:
                        self._send(400, {"code": "invalid_argument", "message": f"unknown model {model}"})
                        return
                    outer._counter += 1
                    new_id = f"new-conv-{outer._counter}"
                    conv = {
                        "id": new_id,
                        "metadata": {"projectId": body.get("projectId", ""), "tags": body.get("tags", [])},
                        "annotations": {"title": body.get("title", "")},
                    }
                    outer.conversations[new_id] = conv
                    self._send(200, {"conversation": conv})
                    return

                if self.path.endswith("/UpdateConversation"):
                    outer.updated_calls.append(body)
                    cid = body.get("conversationId", "")
                    conv = outer.conversations.get(cid)
                    if not conv:
                        self._send(404, {"code": "not_found"})
                        return
                    conv.setdefault("annotations", {}).update(body.get("annotations") or {})
                    self._send(200, conv)
                    return

                self._send(404, {"error": "unknown method"})

            def _send(self, code: int, data: dict) -> None:
                raw = json.dumps(data).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def address(self) -> str:
        host, port = self.server.server_address
        return f"{host}:{port}"

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()


class TestPluginManifests(unittest.TestCase):
    def test_plugin_and_hooks_json_valid(self):
        plugin = json.loads((REPO_ROOT / "plugin.json").read_text(encoding="utf-8"))
        self.assertEqual(plugin["name"], "auto-handoff")
        self.assertTrue((REPO_ROOT / plugin["logo"]).is_file())
        self.assertEqual(len(plugin["suggestedPrompts"]), 3)

        hooks = json.loads((REPO_ROOT / "hooks.json").read_text(encoding="utf-8"))
        stop_handlers = hooks["context-handoff-guard"]["Stop"]
        self.assertEqual(len(stop_handlers), 1)
        self.assertIn("hooks/context_handoff_guard.py", stop_handlers[0]["command"])

        for skill_name in ("auto-handoff", "auto-swarm"):
            txt = (REPO_ROOT / "skills" / skill_name / "SKILL.md").read_text(encoding="utf-8")
            self.assertTrue(txt.startswith("---\n"))
            self.assertIn(f"name: {skill_name}", txt)


class TestContextHandoffGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.srv = FakeConversationServer()
        self.srv.__enter__()
        self.srv.conversations["top-1"] = {
            "id": "top-1",
            "metadata": {"projectId": "proj-1"},
            "annotations": {"title": "Main", "pinned": True, "archived": False},
        }
        self.srv.conversations["child-1"] = {
            "id": "child-1",
            "metadata": {"projectId": "proj-1", "parentConversationId": "top-1"},
            "annotations": {},
        }
        self.srv.conversations["archived-1"] = {
            "id": "archived-1",
            "metadata": {"projectId": "proj-1"},
            "annotations": {"archived": True},
        }

    def tearDown(self):
        self.srv.__exit__(None, None, None)
        self.tmp.cleanup()

    def _run_hook(self, stdin_text: str) -> tuple[int, str]:
        env = os.environ.copy()
        env["ANTIGRAVITY_LS_ADDRESS"] = self.srv.address
        env["ANTIGRAVITY_CSRF_TOKEN"] = "test-csrf"
        proc = subprocess.run(
            [sys.executable, "-B", str(HOOK_PATH)],
            input=stdin_text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
        return proc.returncode, proc.stdout.strip()

    def _write_transcript(self, name: str, rows: list[dict]) -> pathlib.Path:
        p = self.root / name
        p.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
        return p

    def test_gates_and_debounce_and_swarm_warning(self):
        tp_low = self._write_transcript("low.jsonl", [{"type": "PLANNER_RESPONSE", "input_tokens": 50000, "cache_read_tokens": 80000}])
        tp_b1 = self._write_transcript("b1.jsonl", [{"type": "PLANNER_RESPONSE", "input_tokens": 12000, "cache_read_tokens": 195000}])
        tp_b2 = self._write_transcript("b2.jsonl", [{"type": "PLANNER_RESPONSE", "input_tokens": 15000, "cache_read_tokens": 285000}])
        tp_sw = self._write_transcript(
            "sw.jsonl",
            [
                {
                    "type": "PLANNER_RESPONSE",
                    "tool_calls": [{"name": "swarm", "args": {"action": "add", "name": "worker"}}],
                    "input_tokens": 5000,
                    "cache_read_tokens": 190000,
                }
            ],
        )

        base = {
            "conversationId": "top-1",
            "transcriptPath": str(tp_b1),
            "artifactDirectoryPath": str(self.root / "art1"),
            "terminationReason": "NO_TOOL_CALL",
            "fullyIdle": True,
            "continuationActive": False,
        }

        # Must ignore non-idle, continuationActive, errors, low tokens, child, archived, /btw (404)
        for override in (
            {"fullyIdle": False},
            {"continuationActive": True},
            {"terminationReason": "ERROR"},
            {"transcriptPath": str(tp_low)},
            {"conversationId": "child-1"},
            {"conversationId": "archived-1"},
            {"conversationId": "btw-404"},
        ):
            rc, out = self._run_hook(json.dumps({**base, **override}))
            self.assertEqual((rc, out), (0, "{}"), f"Failed for override={override}")

        # Fires at 207K (bucket 1)
        rc, out = self._run_hook(json.dumps(base))
        self.assertEqual(rc, 0)
        res = json.loads(out)
        self.assertEqual(res.get("decision"), "continue")
        self.assertIn("~207K", res.get("reason", ""))

        # Debounces repeat in same bucket
        rc, out = self._run_hook(json.dumps(base))
        self.assertEqual((rc, out), (0, "{}"))

        # Fires again at 300K (bucket 2)
        rc, out = self._run_hook(json.dumps({**base, "transcriptPath": str(tp_b2)}))
        self.assertEqual(rc, 0)
        res2 = json.loads(out)
        self.assertEqual(res2.get("decision"), "continue")
        self.assertIn("~300K", res2.get("reason", ""))

        # Warns explicitly on /swarm
        rc, out = self._run_hook(
            json.dumps({**base, "transcriptPath": str(tp_sw), "artifactDirectoryPath": str(self.root / "art2")})
        )
        res_sw = json.loads(out)
        self.assertEqual(res_sw.get("decision"), "continue")
        self.assertIn("/swarm", res_sw.get("reason", ""))
        self.assertIn("swarm kill", res_sw.get("reason", ""))

        # Fail-open on corrupt stdin
        rc, out = self._run_hook("{broken json")
        self.assertEqual((rc, out), (0, "{}"))


class TestAutoHandoffCLI(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.brain = self.root / "brain"
        log_dir = self.brain / "top-1" / ".system_generated" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "transcript.jsonl").write_text(
            json.dumps({"type": "PLANNER_RESPONSE", "model": "gemini-4-neon-high", "input_tokens": 10000, "cache_read_tokens": 185000})
            + "\n",
            encoding="utf-8",
        )
        self.clean_hf = self.root / "handoff.md"
        self.clean_hf.write_text("# Handoff\n- Goal: ship v2\n- Next: run tests\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def _run_cli(self, srv: FakeConversationServer, args: list[str]) -> tuple[int, str, str]:
        env = os.environ.copy()
        env["ANTIGRAVITY_LS_ADDRESS"] = srv.address
        env["ANTIGRAVITY_CSRF_TOKEN"] = "test-csrf"
        env["ANTIGRAVITY_BRAIN_DIR"] = str(self.brain)
        proc = subprocess.run(
            [sys.executable, "-B", str(CLI_PATH), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()

    def _seed_top(self, srv: FakeConversationServer) -> None:
        srv.conversations["top-1"] = {
            "id": "top-1",
            "metadata": {"projectId": "proj-1", "tags": ["sprint"]},
            "annotations": {
                "title": "Build API",
                "pinned": True,
                "starred": True,
                "conversationGroupId": "grp-9",
                "tags": ["backend"],
            },
        }
        srv.conversations["child-1"] = {
            "id": "child-1",
            "metadata": {"projectId": "proj-1", "parentConversationId": "top-1"},
            "annotations": {},
        }

    def test_inspect_and_rejections_and_secret_guard(self):
        with FakeConversationServer() as srv:
            self._seed_top(srv)

            rc, out, _ = self._run_cli(srv, ["--inspect", "--from-cid", "top-1"])
            self.assertEqual(rc, 0)
            data = json.loads(out)
            self.assertEqual(data["ctx_tokens"], 195000)
            self.assertEqual(data["conversationGroupId"], "grp-9")

            rc, _, _ = self._run_cli(srv, ["--inspect", "--from-cid", "btw-404"])
            self.assertEqual(rc, 3)

            rc, _, _ = self._run_cli(srv, ["--inspect", "--from-cid", "child-1"])
            self.assertEqual(rc, 4)

            secret_hf = self.root / "secret.md"
            secret_hf.write_text("MY_API_KEY=supersecretvalue12345\n", encoding="utf-8")
            rc, _, err = self._run_cli(srv, ["--dry-run", "--from-cid", "top-1", "--handoff-file", str(secret_hf)])
            self.assertNotEqual(rc, 0)
            self.assertIn("Secret guard", err)

    def test_rejects_forbidden_model_aliases(self):
        with FakeConversationServer() as srv:
            self._seed_top(srv)
            for bad_model in ("pro", "PRO", "", "   ", "flash", "flash_lite"):
                rc, out, _ = self._run_cli(
                    srv,
                    [
                        "--dry-run",
                        "--from-cid",
                        "top-1",
                        "--handoff-file",
                        str(self.clean_hf),
                        "--model",
                        bad_model,
                    ],
                )
                self.assertEqual(rc, 2, f"Expected rc=2 for model={bad_model!r}, got {rc}: {out}")
                res = json.loads(out)
                self.assertFalse(res["ok"])
                self.assertIn("explicit model ID", res["error"])
            self.assertEqual(srv.created_payloads, [])

    def test_full_handoff_preserves_metadata_and_falls_back_model(self):
        with FakeConversationServer(reject_models={"gemini-pro-orchestrator-neon"}) as srv:
            self._seed_top(srv)

            rc, out, err = self._run_cli(
                srv,
                [
                    "--from-cid",
                    "top-1",
                    "--title",
                    "Build API (part 2)",
                    "--handoff-file",
                    str(self.clean_hf),
                    "--continue-immediately",
                ],
            )
            self.assertEqual(rc, 0, err)
            res = json.loads(out)
            self.assertTrue(res["ok"])
            self.assertEqual(res["model_used"], "gemini-4-neon-high")
            self.assertIn("conversation://new-conv-1", res["link"])

            # Verify explicit fallback attempt order (never falls back to "pro")
            self.assertEqual([p["model"] for p in srv.created_payloads], ["gemini-pro-orchestrator-neon", "gemini-4-neon-high"])
            self.assertNotIn("pro", [p["model"] for p in srv.created_payloads])
            self.assertIn("Continue executing the next step", srv.created_payloads[-1]["prompt"][0]["text"])

            # Verify new chat received pinned/starred/group/tags and old chat was unpinned+archived
            new_ann = srv.conversations["new-conv-1"]["annotations"]
            self.assertTrue(new_ann["pinned"])
            self.assertTrue(new_ann["starred"])
            self.assertEqual(new_ann["conversationGroupId"], "grp-9")
            self.assertIn("auto-handoff", new_ann["tags"])
            self.assertIn("backend", new_ann["tags"])

            old_ann = srv.conversations["top-1"]["annotations"]
            self.assertFalse(old_ann["pinned"])
            self.assertFalse(old_ann["starred"])
            self.assertTrue(old_ann["archived"])


if __name__ == "__main__":
    unittest.main()
