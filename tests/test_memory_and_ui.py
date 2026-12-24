from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from relaymemo import mcp_server, memory, web_ui
from relaymemo.core import DIR, RelayError, save_note


def init_git_repo(root: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    (root / "config.py").write_text("MODE = 'v1'\n", encoding="utf-8")
    subprocess.run(["git", "add", "config.py"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True)


class TestSharedMemoryAndWebUI(unittest.TestCase):
    def test_memory_crud_search_drift_and_legacy_db_readonly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_git_repo(root)

            # Uninitialized project: recall is empty and does not create .relaymemo
            self.assertEqual(memory.recall(root), [])
            self.assertFalse((root / DIR).exists())

            # Legacy DB with only notes/receipts: recall stays readonly & returns []
            save_note(root, True, "legacy-task", {
                "summary": "old note",
                "next": ["keep going"],
                "goal": "",
                "acceptance": "",
                "notes": "",
                "refs": [],
            })
            self.assertEqual(memory.recall(root), [])

            # Secret rejection
            with self.assertRaises(RelayError):
                memory.remember(root, title="bad", content="api_key = sk-ant-1234567890abcdef1234")

            # Create + upsert + drift detection
            created = memory.remember(
                root,
                key="zero-deps",
                category="decision",
                title="严格保持零第三方依赖",
                content="核心逻辑和 MCP/Web UI 全部基于 Python 标准库。",
                source_agent="claude",
                tags=["architecture", "python"],
                refs=["config.py"],
            )
            self.assertEqual(created["action"], "created")
            self.assertFalse(created["stale"])

            updated = memory.remember(
                root,
                key="zero-deps",
                category="decision",
                title="严格保持零第三方依赖",
                content="Codex 与 Claude 共识：继续保持纯标准库，不引入重型向量库。",
                source_agent="codex",
                tags=["architecture"],
                refs=["config.py"],
            )
            self.assertEqual(updated["action"], "updated")
            self.assertEqual(updated["source_agent"], "codex")

            # Mutate referenced file -> stale flag triggers automatically
            (root / "config.py").write_text("MODE = 'v2'\n", encoding="utf-8")
            hits = memory.recall(root, query="标准库", category="decision")
            self.assertEqual(len(hits), 1)
            self.assertTrue(hits[0]["stale"])
            self.assertEqual(hits[0]["stale_refs"]["config.py"], "changed")

            # Forget removes entry
            self.assertTrue(memory.forget(root, "zero-deps"))
            self.assertEqual(memory.recall(root), [])

    def test_mcp_remember_and_recall(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            init_git_repo(root)

            save_resp = mcp_server.handle_request({
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "relaymemo_remember",
                    "arguments": {
                        "project": str(root),
                        "key": "codex-rule",
                        "category": "convention",
                        "title": "默认使用中文回复",
                        "content": "所有文档、注释和回复默认使用简洁中文。",
                        "source_agent": "codex",
                        "refs": ["config.py"],
                    },
                },
            })
            assert save_resp is not None
            self.assertFalse(save_resp["result"].get("isError", False))
            self.assertIn("codex-rule", save_resp["result"]["content"][0]["text"])

            recall_resp = mcp_server.handle_request({
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "relaymemo_recall",
                    "arguments": {"project": str(root), "query": "中文", "format": "json"},
                },
            })
            assert recall_resp is not None
            payload = json.loads(recall_resp["result"]["content"][0]["text"])
            self.assertEqual(payload["project"], root.name)
            self.assertEqual(len(payload["items"]), 1)
            self.assertEqual(payload["items"][0]["key"], "codex-rule")

    def test_web_ui_http_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as fake_home:
            root = Path(tmp)
            init_git_repo(root)
            server = web_ui.create_server(root, True, port=0, home=Path(fake_home))
            port = server.server_address[1]
            token = server.relaymemo_token
            auth = {"X-RelayMemo-Token": token}
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{port}"
            try:
                # Missing token is rejected with 403
                with self.assertRaises(urllib.error.HTTPError) as unauth:
                    urllib.request.urlopen(f"{base}/api/overview")
                self.assertEqual(unauth.exception.code, 403)

                # Cross-origin request is rejected with 403
                evil_req = urllib.request.Request(
                    f"{base}/api/overview",
                    headers={**auth, "Origin": "https://evil.example"},
                )
                with self.assertRaises(urllib.error.HTTPError) as evil_ctx:
                    urllib.request.urlopen(evil_req)
                self.assertEqual(evil_ctx.exception.code, 403)

                # HTML index loads cleanly with token and does not create .relaymemo
                with urllib.request.urlopen(f"{base}/?token={token}") as resp:
                    html = resp.read().decode("utf-8")
                    self.assertEqual(resp.status, 200)
                    self.assertIn("RelayMemo", html)
                self.assertFalse((root / DIR).exists())

                # Overview works before init
                with urllib.request.urlopen(urllib.request.Request(f"{base}/api/overview", headers=auth)) as resp:
                    ov = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(ov["memory_count"], 0)
                    self.assertTrue(ov["git"]["in_git"])

                # Null title/content must be rejected (never coerced to "None")
                null_req = urllib.request.Request(
                    f"{base}/api/memories",
                    data=json.dumps({"title": None, "content": None}).encode("utf-8"),
                    headers={"Content-Type": "application/json", **auth},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as null_ctx:
                    urllib.request.urlopen(null_req)
                self.assertEqual(null_ctx.exception.code, 400)

                # Create memory via POST JSON
                req = urllib.request.Request(
                    f"{base}/api/memories",
                    data=json.dumps({
                        "key": "ui-mem",
                        "category": "pitfall",
                        "title": "端口冲突自动顺延",
                        "content": "默认 8765 被占用时自动尝试后续端口。",
                        "source_agent": "user",
                        "refs": ["config.py"],
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json", **auth},
                    method="POST",
                )
                with urllib.request.urlopen(req) as resp:
                    created = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(created["key"], "ui-mem")

                # Query memory via GET
                with urllib.request.urlopen(
                    urllib.request.Request(f"{base}/api/memories?category=pitfall", headers=auth)
                ) as resp:
                    listed = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(len(listed["items"]), 1)
                    self.assertEqual(listed["total"], 1)

                # Create task handoff via POST JSON
                task_req = urllib.request.Request(
                    f"{base}/api/tasks",
                    data=json.dumps({
                        "task": "ui-handoff",
                        "summary": "网页新建交接测试通过",
                        "next": ["在 Codex 恢复"],
                        "refs": ["config.py"],
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json", **auth},
                    method="POST",
                )
                with urllib.request.urlopen(task_req) as resp:
                    task_res = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(task_res["task"], "ui-handoff")

                with urllib.request.urlopen(
                    urllib.request.Request(f"{base}/api/tasks/ui-handoff", headers=auth)
                ) as resp:
                    detail = json.loads(resp.read().decode("utf-8"))
                    self.assertIn("RelayMemo · ui-handoff / r1", detail["card"])

                # Reject non-JSON POST
                bad_req = urllib.request.Request(
                    f"{base}/api/memories",
                    data=b"title=bad",
                    headers={"Content-Type": "application/x-www-form-urlencoded", **auth},
                    method="POST",
                )
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    urllib.request.urlopen(bad_req)
                self.assertEqual(ctx.exception.code, 400)

                # Delete memory
                del_req = urllib.request.Request(
                    f"{base}/api/memories/ui-mem", headers=auth, method="DELETE"
                )
                with urllib.request.urlopen(del_req) as resp:
                    self.assertEqual(resp.status, 200)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
