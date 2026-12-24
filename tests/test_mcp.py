from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from relaymemo import __version__, mcp_server
from relaymemo.core import DIR


def init_git_repo(root: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    (root / "app.py").write_text("print('v1')\n", encoding="utf-8")
    subprocess.run(["git", "add", "app.py"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True)


class TestMcpServer(unittest.TestCase):
    def test_protocol_handshake_and_tool_surface(self) -> None:
        resp = mcp_server.handle_request({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "clientInfo": {"name": "test"}},
        })
        assert resp is not None
        self.assertEqual(resp["result"]["protocolVersion"], "2024-11-05")
        self.assertEqual(resp["result"]["serverInfo"], {"name": "relaymemo", "version": __version__})
        self.assertIn("tools", resp["result"]["capabilities"])

        self.assertIsNone(mcp_server.handle_request({"jsonrpc": "2.0", "method": "notifications/initialized"}))

        ping = mcp_server.handle_request({"jsonrpc": "2.0", "id": 2, "method": "ping"})
        assert ping is not None
        self.assertEqual(ping["result"], {})

        tools_resp = mcp_server.handle_request({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        assert tools_resp is not None
        names = [t["name"] for t in tools_resp["result"]["tools"]]
        self.assertEqual(
            names,
            ["relaymemo_list", "relaymemo_resume", "relaymemo_save", "relaymemo_recall", "relaymemo_remember"],
        )
        self.assertNotIn("verify", " ".join(names).lower())

        unknown = mcp_server.handle_request({"jsonrpc": "2.0", "id": 4, "method": "nonexistent/method"})
        assert unknown is not None
        self.assertEqual(unknown["error"]["code"], -32601)

    def test_readonly_before_first_save_and_security_guards(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_git_repo(root)

            # list on uninitialized project must not create .relaymemo
            listed = mcp_server.handle_request({
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "relaymemo_list", "arguments": {"project": str(root)}},
            })
            assert listed is not None
            self.assertFalse(listed["result"].get("isError", False))
            self.assertFalse((root / DIR).exists())

            # resume on uninitialized project returns error and does not create .relaymemo
            resumed = mcp_server.handle_request({
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "relaymemo_resume", "arguments": {"project": str(root)}},
            })
            assert resumed is not None
            self.assertTrue(resumed["result"].get("isError"))
            self.assertFalse((root / DIR).exists())

            # secret rejection blocks write and does not create .relaymemo
            secret_save = mcp_server.handle_request({
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "relaymemo_save",
                    "arguments": {
                        "project": str(root),
                        "task": "leak-test",
                        "summary": "token is ghp_" + "a" * 36,
                        "next": ["should fail"],
                    },
                },
            })
            assert secret_save is not None
            self.assertTrue(secret_save["result"].get("isError"))
            self.assertFalse((root / DIR).exists())

            # path traversal in refs is rejected
            bad_ref = mcp_server.handle_request({
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "relaymemo_save",
                    "arguments": {
                        "project": str(root),
                        "task": "escape-test",
                        "summary": "valid summary",
                        "next": ["check path"],
                        "refs": ["../outside.txt"],
                    },
                },
            })
            assert bad_ref is not None
            self.assertTrue(bad_ref["result"].get("isError"))
            self.assertFalse((root / DIR).exists())

    def test_save_list_resume_and_drift_detection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_git_repo(root)

            saved = mcp_server.handle_request({
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "relaymemo_save",
                    "arguments": {
                        "project": str(root),
                        "task": "mcp-handoff",
                        "goal": "Expose read/write tools over stdio",
                        "acceptance": "Tests pass without third-party dependencies",
                        "summary": "Implemented stdio JSON-RPC loop",
                        "next": ["Add integration tests"],
                        "refs": ["app.py"],
                    },
                },
            })
            assert saved is not None
            self.assertFalse(saved["result"].get("isError", False))
            self.assertIn("mcp-handoff / r1", saved["result"]["content"][0]["text"])

            listed = mcp_server.handle_request({
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "relaymemo_list", "arguments": {"project": str(root)}},
            })
            assert listed is not None
            self.assertIn("mcp-handoff", listed["result"]["content"][0]["text"])

            # Mutate tracked evidence file to trigger drift
            (root / "app.py").write_text("print('v2')\n", encoding="utf-8")

            resumed_card = mcp_server.handle_request({
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "relaymemo_resume", "arguments": {"project": str(root), "task": "mcp-handoff"}},
            })
            assert resumed_card is not None
            card_text = resumed_card["result"]["content"][0]["text"]
            self.assertIn("RelayMemo · mcp-handoff / r1", card_text)
            self.assertIn("app.py（已变化）", card_text)

            resumed_json = mcp_server.handle_request({
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "relaymemo_resume",
                    "arguments": {"project": str(root), "task": "mcp-handoff", "format": "json"},
                },
            })
            assert resumed_json is not None
            parsed = json.loads(resumed_json["result"]["content"][0]["text"])
            self.assertEqual(parsed["drift"]["refs"].get("app.py"), "changed")

    def test_content_length_framing_and_cli_subprocess_stdio(self) -> None:
        # 1) Content-Length framing in-memory
        req = json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping"}).encode("utf-8")
        framed_in = io.BytesIO(f"Content-Length: {len(req)}\r\n\r\n".encode("ascii") + req)
        framed_out = io.BytesIO()
        rc = mcp_server.serve(default_project=".", stdin=framed_in, stdout=framed_out)
        self.assertEqual(rc, 0)
        raw_out = framed_out.getvalue()
        self.assertTrue(raw_out.startswith(b"Content-Length:"))
        _, body = raw_out.split(b"\r\n\r\n", 1)
        self.assertEqual(json.loads(body.decode("utf-8")), {"jsonrpc": "2.0", "id": 7, "result": {}})

        # 1b) Oversized line is rejected cleanly without crashing subsequent messages
        oversized = b"x" * (mcp_server.MAX_MESSAGE_BYTES + 32) + b"\n"
        follow_up = (json.dumps({"jsonrpc": "2.0", "id": 8, "method": "ping"}) + "\n").encode("utf-8")
        bounded_out = io.BytesIO()
        rc2 = mcp_server.serve(stdin=io.BytesIO(oversized + follow_up), stdout=bounded_out)
        self.assertEqual(rc2, 0)
        parsed_lines = [json.loads(l) for l in bounded_out.getvalue().decode("utf-8").splitlines() if l.strip()]
        self.assertEqual(parsed_lines[0]["error"]["code"], -32700)
        self.assertEqual(parsed_lines[1], {"jsonrpc": "2.0", "id": 8, "result": {}})

        # 1c) Unhashable malformed tool parameters return isError instead of crashing with TypeError
        for bad_args in (
            {"format": []},
            {"format": {}},
            {"task": ["not-a-str"]},
        ):
            bad_resp = mcp_server.handle_request({
                "jsonrpc": "2.0",
                "id": 99,
                "method": "tools/call",
                "params": {"name": "relaymemo_resume", "arguments": bad_args},
            })
            assert bad_resp is not None
            self.assertTrue(bad_resp["result"].get("isError"))

        for bad_mem_args in (
            {"scope": []},
            {"format": {}},
            {"category": ["fact"]},
        ):
            bad_mem = mcp_server.handle_request({
                "jsonrpc": "2.0",
                "id": 100,
                "method": "tools/call",
                "params": {"name": "relaymemo_recall", "arguments": bad_mem_args},
            })
            assert bad_mem is not None
            self.assertTrue(bad_mem["result"].get("isError"))

        # 2) End-to-end subprocess via `python3 -m relaymemo --project <tmp> mcp`
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_git_repo(root)
            env = dict(os.environ)
            src_dir = str(Path(__file__).resolve().parents[1] / "src")
            env["PYTHONPATH"] = src_dir + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
            messages = "\n".join([
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}),
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
                json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
                json.dumps({
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "relaymemo_list", "arguments": {}},
                }),
            ]) + "\n"
            proc = subprocess.run(
                [sys.executable, "-m", "relaymemo", "--project", str(root), "mcp"],
                input=messages.encode("utf-8"),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                timeout=10,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", errors="replace"))
            self.assertEqual(proc.stderr, b"")
            lines = [json.loads(line) for line in proc.stdout.decode("utf-8").splitlines() if line.strip()]
            self.assertEqual([m["id"] for m in lines], [1, 2, 3])
            self.assertEqual(len(lines[1]["result"]["tools"]), 5)
            self.assertIn("尚无", lines[2]["result"]["content"][0]["text"])


if __name__ == "__main__":
    unittest.main()
