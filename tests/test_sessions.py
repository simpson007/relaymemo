from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

from relaymemo import sessions, web_ui


def init_git_repo(root: Path, filename: str) -> None:
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "sess@local"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Sess"], cwd=root, check=True)
    (root / filename).write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", filename], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True)


class TestSessionGrabber(unittest.TestCase):
    def test_codex_and_claude_parsing_project_isolation_and_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as home_dir, \
             tempfile.TemporaryDirectory() as dir_a, \
             tempfile.TemporaryDirectory() as dir_b:
            home = Path(home_dir)
            repo_a, repo_b = Path(dir_a), Path(dir_b)
            init_git_repo(repo_a, "app.py")
            init_git_repo(repo_b, "other.py")

            # Write a synthetic Codex session for repo_a (including a secret that must be redacted)
            codex_file = home / ".codex" / "sessions" / "2026" / "12" / "25" / "rollout-a.jsonl"
            codex_file.parent.mkdir(parents=True)
            codex_lines = [
                {"type": "session_meta", "payload": {"cwd": str(repo_a), "session_id": "codex-aaa-111"}},
                {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "<environment_context>ignore me</environment_context>"}]}},
                {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "修复支付超时重试，注意不要泄露 sk-ant-1234567890abcdef1234"}]}},
                {"type": "event_msg", "payload": {"type": "task_complete", "last_agent_message": "已定位超时点在 app.py，正准备补单测。"}},
            ]
            codex_file.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in codex_lines) + "\n", encoding="utf-8")

            # Write a synthetic Claude Code session for repo_a (simulating interrupted / no reply yet)
            claude_file = home / ".claude" / "projects" / "-tmp-repo-a" / "claude-bbb-222.jsonl"
            claude_file.parent.mkdir(parents=True)
            claude_lines = [
                {"type": "user", "cwd": str(repo_a), "sessionId": "claude-bbb-222", "gitBranch": "main", "message": {"role": "user", "content": "把 ghp_abcdefghijklmnopqrstuvwx123456 清理掉并跑测试"}},
            ]
            claude_file.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in claude_lines) + "\n", encoding="utf-8")

            # Repo A sees both sessions; Repo B sees 0 sessions (strict isolation)
            found_a = sessions.list_project_sessions(repo_a, home=home)
            found_b = sessions.list_project_sessions(repo_b, home=home)
            self.assertEqual({s["source"] for s in found_a}, {"codex", "claude"})
            self.assertEqual(found_b, [])

            # Redaction strips secrets from extracted prompts and handoff card
            (repo_a / "app.py").write_text("x = 2\n", encoding="utf-8")
            codex_sess = next(s for s in found_a if s["source"] == "codex")
            handoff = sessions.build_session_handoff(repo_a, True, codex_sess)
            self.assertNotIn("sk-ant-1234567890abcdef1234", handoff["card"])
            self.assertIn("[REDACTED]", handoff["card"])
            self.assertIn("app.py", handoff["dirty_files"])
            self.assertIn("app.py", handoff["draft"]["refs"])

            # Claude session without reply still builds a clear interrupted handoff card
            claude_sess = next(s for s in found_a if s["source"] == "claude")
            claude_handoff = sessions.build_session_handoff(repo_a, True, claude_sess)
            self.assertNotIn("ghp_abcdefghijklmnopqrstuvwx123456", claude_handoff["card"])
            self.assertIn("限流", claude_handoff["card"])

    def test_web_ui_sessions_api(self) -> None:
        with tempfile.TemporaryDirectory() as home_dir, tempfile.TemporaryDirectory() as repo_dir:
            home, repo = Path(home_dir), Path(repo_dir)
            init_git_repo(repo, "svc.py")
            codex_file = home / ".codex" / "sessions" / "2026" / "12" / "25" / "rollout-web.jsonl"
            codex_file.parent.mkdir(parents=True)
            codex_file.write_text(
                "\n".join([
                    json.dumps({"type": "session_meta", "payload": {"cwd": str(repo), "session_id": "web-sess-001"}}),
                    json.dumps({"type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "优化 svc.py 性能"}]}}),
                    json.dumps({"type": "event_msg", "payload": {"type": "task_complete", "last_agent_message": "已完成初步分析。"}}),
                ]) + "\n",
                encoding="utf-8",
            )

            server = web_ui.create_server(repo, True, port=0, home=home)
            port = server.server_address[1]
            auth = {"X-RelayMemo-Token": server.relaymemo_token}
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{port}"
            try:
                with urllib.request.urlopen(urllib.request.Request(f"{base}/api/sessions", headers=auth)) as resp:
                    items = json.loads(resp.read().decode("utf-8"))["items"]
                    self.assertEqual(len(items), 1)
                    self.assertEqual(items[0]["session_id"], "web-sess-001")

                with urllib.request.urlopen(
                    urllib.request.Request(f"{base}/api/sessions/codex/web-sess-001/handoff", headers=auth)
                ) as resp:
                    ho = json.loads(resp.read().decode("utf-8"))
                    self.assertIn("优化 svc.py 性能", ho["card"])
                    self.assertEqual(ho["draft"]["task"], "codex-web-sess")
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
