from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from relaymemo import connector, mcp_server, memory, web_ui
from relaymemo.core import DIR, RelayError


def init_git_repo(root: Path) -> None:
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    (root / "main.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "main.py"], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True)


class TestConnectorAndGlobalMemory(unittest.TestCase):
    def test_global_memory_opt_in_and_history_archival(self) -> None:
        with tempfile.TemporaryDirectory() as home_dir, \
             tempfile.TemporaryDirectory() as repo_a, \
             tempfile.TemporaryDirectory() as repo_b:
            home = Path(home_dir)
            proj_a, proj_b = Path(repo_a), Path(repo_b)
            init_git_repo(proj_a)
            init_git_repo(proj_b)

            memory.remember(
                proj_a,
                key="kiss-rule",
                category="convention",
                title="全局 KISS 原则",
                content="第一版内容",
                source_agent="claude",
                scope="global",
                home=home,
            )
            # Update archives previous version into memory_history
            memory.remember(
                proj_a,
                key="kiss-rule",
                category="convention",
                title="全局 KISS 原则",
                content="第二版更新内容",
                source_agent="codex",
                scope="global",
                home=home,
            )
            hist = memory.list_memory_history(proj_a, "kiss-rule", scope="global", home=home)
            self.assertEqual(len(hist), 1)
            self.assertEqual(hist[0]["content"], "第一版内容")
            self.assertEqual(hist[0]["reason"], "update")

            memory.remember(
                proj_b,
                key="repo-b-fact",
                category="fact",
                title="项目 B 入口",
                content="项目 B 使用 main.py 作为入口。",
                source_agent="codex",
                scope="project",
                home=home,
            )

            # Default recall is project-only
            default_b = memory.recall(proj_b, home=home)
            self.assertEqual([it["key"] for it in default_b], ["repo-b-fact"])

            # Delete also archives into memory_history
            self.assertTrue(memory.forget(proj_a, "kiss-rule", scope="global", home=home))
            hist_after_del = memory.list_memory_history(proj_a, "kiss-rule", scope="global", home=home)
            self.assertEqual(len(hist_after_del), 2)
            self.assertEqual(hist_after_del[0]["reason"], "delete")

    def test_identical_shape_handwritten_config_is_not_claimed_or_deleted(self) -> None:
        """[P1] Hand-written JSON entry with identical command/args must NOT be claimed as managed."""
        with tempfile.TemporaryDirectory() as home_dir:
            home = Path(home_dir)
            cursor_cfg = home / ".cursor" / "mcp.json"
            cursor_cfg.parent.mkdir(parents=True)
            # Exact template shape, zero extra keys, but NOT in managed_connectors.json ledger
            handwritten = {
                "mcpServers": {
                    "relaymemo": {
                        "command": "/usr/local/bin/relaymemo",
                        "args": ["mcp"],
                    }
                }
            }
            original_text = json.dumps(handwritten, indent=2) + "\n"
            cursor_cfg.write_text(original_text, encoding="utf-8")

            st = {c["id"]: c for c in connector.inspect_all(home=home, target_scope="user", check_system=False)}["cursor"]
            self.assertTrue(st["connected"])
            self.assertFalse(st["managed"])
            self.assertEqual(st["ownership"], "manual")

            with self.assertRaises(RelayError):
                connector.connect_client("cursor", home=home, target_scope="user", command="/usr/local/bin/relaymemo")
            self.assertEqual(cursor_cfg.read_text(encoding="utf-8"), original_text)

            with self.assertRaises(RelayError):
                connector.disconnect_client("cursor", home=home, target_scope="user")
            self.assertEqual(cursor_cfg.read_text(encoding="utf-8"), original_text)

    def test_quoted_toml_table_names_detected_and_never_produce_invalid_toml(self) -> None:
        """[P1] Quoted TOML table `[mcp_servers."relaymemo"]` must be recognized semantically."""
        with tempfile.TemporaryDirectory() as home_dir:
            home = Path(home_dir)
            codex_cfg = home / ".codex" / "config.toml"
            codex_cfg.parent.mkdir(parents=True)
            quoted_toml = '[mcp_servers."relaymemo"]\ncommand = "relaymemo"\nargs = ["mcp"]\n'
            codex_cfg.write_text(quoted_toml, encoding="utf-8")

            st = {c["id"]: c for c in connector.inspect_all(home=home, target_scope="user", check_system=False)}["codex"]
            self.assertTrue(st["connected"])
            self.assertFalse(st["managed"])
            self.assertEqual(st["ownership"], "manual")

            with self.assertRaises(RelayError):
                connector.connect_client("codex", home=home, target_scope="user", command="/usr/local/bin/relaymemo")
            # Original file remains untouched and valid TOML
            self.assertEqual(codex_cfg.read_text(encoding="utf-8"), quoted_toml)
            valid, has_entry, _ = connector.parse_and_check_toml(codex_cfg.read_text(encoding="utf-8"))
            self.assertTrue(valid)
            self.assertTrue(has_entry)

    def test_optimistic_concurrency_and_per_project_isolation(self) -> None:
        """[P1] Preview sha256 mismatch aborts write; per-project configs isolate repo A and repo B."""
        with tempfile.TemporaryDirectory() as home_dir, \
             tempfile.TemporaryDirectory() as dir_a, \
             tempfile.TemporaryDirectory() as dir_b:
            home = Path(home_dir)
            repo_a, repo_b = Path(dir_a), Path(dir_b)
            init_git_repo(repo_a)
            init_git_repo(repo_b)

            prev = connector.preview_change("cursor", "connect", home=home, project_root=repo_a, target_scope="project")
            self.assertEqual(prev["file_sha256"], connector.ABSENT_SHA256)

            # Simulate concurrent external file creation after preview
            cfg_a = Path(prev["config_path"])
            cfg_a.parent.mkdir(parents=True, exist_ok=True)
            cfg_a.write_text('{"mcpServers": {}}\n', encoding="utf-8")

            with self.assertRaises(RelayError):
                connector.connect_client(
                    "cursor",
                    home=home,
                    project_root=repo_a,
                    target_scope="project",
                    expected_sha256=prev["file_sha256"],
                )

            # Re-preview and connect repo A and repo B independently
            prev2 = connector.preview_change("cursor", "connect", home=home, project_root=repo_a, target_scope="project")
            res_a = connector.connect_client(
                "cursor",
                home=home,
                project_root=repo_a,
                target_scope="project",
                command="/usr/local/bin/relaymemo",
                expected_sha256=prev2["file_sha256"],
            )
            res_b = connector.connect_client(
                "cursor",
                home=home,
                project_root=repo_b,
                target_scope="project",
                command="/usr/local/bin/relaymemo",
            )
            self.assertNotEqual(res_a["config_path"], res_b["config_path"])
            data_a = json.loads(Path(res_a["config_path"]).read_text(encoding="utf-8"))
            data_b = json.loads(Path(res_b["config_path"]).read_text(encoding="utf-8"))
            self.assertEqual(data_a["mcpServers"]["relaymemo"]["args"], ["--project", str(repo_a.resolve()), "mcp"])
            self.assertEqual(data_b["mcpServers"]["relaymemo"]["args"], ["--project", str(repo_b.resolve()), "mcp"])

            # Disconnect repo A leaves repo B intact
            connector.disconnect_client("cursor", home=home, project_root=repo_a, target_scope="project")
            self.assertNotIn("relaymemo", json.loads(Path(res_a["config_path"]).read_text(encoding="utf-8"))["mcpServers"])
            self.assertIn("relaymemo", json.loads(Path(res_b["config_path"]).read_text(encoding="utf-8"))["mcpServers"])

    def test_mcp_no_cwd_guessing_and_global_memory_gate(self) -> None:
        """[P1 & P2] Unpinned MCP refuses to guess from CWD; global memory requires server flag."""
        with tempfile.TemporaryDirectory() as dir_a, tempfile.TemporaryDirectory() as dir_b:
            repo_a, repo_b = Path(dir_a), Path(dir_b)
            init_git_repo(repo_a)
            init_git_repo(repo_b)

            # 1) Unpinned server without client roots or project arg refuses instead of guessing CWD
            ambiguous = mcp_server.handle_request(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {
                        "name": "relaymemo_save",
                        "arguments": {"task": "no-guess", "summary": "x", "next": ["y"]},
                    },
                },
                default_project=None,
                locked=False,
            )
            assert ambiguous is not None
            self.assertTrue(ambiguous["result"].get("isError"))

            # 2) Client supplies a single unambiguous rootUri during initialize -> resolves cleanly
            roots: list[str] = []
            mcp_server.handle_request(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "initialize",
                    "params": {"protocolVersion": "2024-11-05", "rootUri": repo_a.resolve().as_uri()},
                },
                default_project=None,
                locked=False,
                client_roots=roots,
            )
            ok_root = mcp_server.handle_request(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "tools/call",
                    "params": {"name": "relaymemo_list", "arguments": {}},
                },
                default_project=None,
                locked=False,
                client_roots=roots,
            )
            assert ok_root is not None
            self.assertFalse(ok_root["result"].get("isError", False))
            self.assertIn(repo_a.name, ok_root["result"]["content"][0]["text"])

            # 3) Global memory read/write rejected by default on MCP
            blocked_global_write = mcp_server.handle_request(
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "tools/call",
                    "params": {
                        "name": "relaymemo_remember",
                        "arguments": {"title": "g", "content": "c", "scope": "global"},
                    },
                },
                default_project=str(repo_a),
                locked=True,
            )
            assert blocked_global_write is not None
            self.assertTrue(blocked_global_write["result"].get("isError"))

            blocked_global_read = mcp_server.handle_request(
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "tools/call",
                    "params": {
                        "name": "relaymemo_recall",
                        "arguments": {"scope": "all"},
                    },
                },
                default_project=str(repo_a),
                locked=True,
            )
            assert blocked_global_read is not None
            self.assertTrue(blocked_global_read["result"].get("isError"))

    def test_web_ui_refresh_cookie_and_pagination_over_100_items(self) -> None:
        """[P2 & P3] Refreshing `/` without query string succeeds via session cookie; unauth `/` stays 403."""
        with tempfile.TemporaryDirectory() as repo_dir, tempfile.TemporaryDirectory() as home_dir:
            root, home = Path(repo_dir), Path(home_dir)
            init_git_repo(root)
            for idx in range(102):
                memory.remember(
                    root,
                    key=f"mem-{idx:03d}",
                    title=f"条目 {idx}",
                    content=f"内容正文 {idx}",
                    home=home,
                )

            server = web_ui.create_server(root, True, port=0, home=home)
            port = server.server_address[1]
            token = server.relaymemo_token
            auth = {"X-RelayMemo-Token": token}
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{port}"
            try:
                # 1) Bare `/` without token or cookie returns 403
                with self.assertRaises(urllib.error.HTTPError) as bare_err:
                    urllib.request.urlopen(f"{base}/")
                self.assertEqual(bare_err.exception.code, 403)

                # 2) Initial visit with `?token=...` sets HttpOnly session cookie
                with urllib.request.urlopen(f"{base}/?token={token}") as first_resp:
                    self.assertEqual(first_resp.status, 200)
                    set_cookie = first_resp.headers.get("Set-Cookie") or ""
                    self.assertIn("relaymemo_session=", set_cookie)
                    self.assertIn("HttpOnly", set_cookie)
                    cookie_pair = set_cookie.split(";", 1)[0]

                # 3) Refreshing bare `/` with that session cookie (after URL token was stripped) returns 200
                refresh_req = urllib.request.Request(f"{base}/", headers={"Cookie": cookie_pair})
                with urllib.request.urlopen(refresh_req) as refreshed:
                    html_text = refreshed.read().decode("utf-8")
                    self.assertEqual(refreshed.status, 200)
                    self.assertIn(token, html_text)

                # 4) 102 items count & SQL-pushed pagination
                with urllib.request.urlopen(urllib.request.Request(f"{base}/api/overview", headers=auth)) as resp:
                    ov = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(ov["project_memory_count"], 102)

                with urllib.request.urlopen(
                    urllib.request.Request(f"{base}/api/memories?scope=project&limit=20&offset=100", headers=auth)
                ) as resp:
                    page = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(page["total"], 102)
                    self.assertEqual(len(page["items"]), 2)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
