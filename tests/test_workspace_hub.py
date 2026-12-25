from __future__ import annotations

import json
import subprocess
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from relaymemo import registry, web_ui
from relaymemo.core import DIR, RelayError


def init_git_repo(root: Path, filename: str) -> None:
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "hub@local"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Hub"], cwd=root, check=True)
    (root / filename).write_text("v = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", filename], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True)


class TestWorkspaceHub(unittest.TestCase):
    def test_registry_rejects_home_and_deduplicates_subdir(self) -> None:
        with tempfile.TemporaryDirectory() as home_dir, tempfile.TemporaryDirectory() as repo_dir:
            home = Path(home_dir)
            repo = Path(repo_dir)
            init_git_repo(repo, "a.py")
            sub = repo / "nested" / "pkg"
            sub.mkdir(parents=True)

            with self.assertRaises(RelayError):
                registry.add_project(str(Path.home()), home=home)

            p1 = registry.add_project(str(repo), home=home)
            p2 = registry.add_project(str(sub), home=home)
            self.assertEqual(p1["id"], p2["id"])
            self.assertEqual(len(registry.list_projects(home=home)), 1)

            self.assertTrue(registry.remove_project(p1["id"], home=home))
            self.assertEqual(registry.list_projects(home=home), [])

    def test_global_hub_without_default_project_switches_between_repos_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as home_dir, \
             tempfile.TemporaryDirectory() as dir_a, \
             tempfile.TemporaryDirectory() as dir_b:
            home = Path(home_dir)
            repo_a, repo_b = Path(dir_a), Path(dir_b)
            init_git_repo(repo_a, "alpha.py")
            init_git_repo(repo_b, "beta.py")

            # Launch workbench with root=None (simulates running `relaymemo ui` from ~)
            server = web_ui.create_server(None, False, port=0, home=home)
            port = server.server_address[1]
            auth = {"X-RelayMemo-Token": server.relaymemo_token}
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{port}"
            try:
                # 1) Empty project list + global memory works without any project selected
                with urllib.request.urlopen(urllib.request.Request(f"{base}/api/projects", headers=auth)) as resp:
                    proj_res = json.loads(resp.read().decode("utf-8"))
                    self.assertEqual(proj_res["items"], [])
                    self.assertIsNone(proj_res["default_project_id"])

                g_req = urllib.request.Request(
                    f"{base}/api/memories",
                    data=json.dumps({
                        "scope": "global",
                        "key": "hub-global",
                        "title": "全局规范",
                        "content": "跨项目通用约定",
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json", **auth},
                    method="POST",
                )
                with urllib.request.urlopen(g_req) as resp:
                    self.assertEqual(json.loads(resp.read().decode("utf-8"))["scope"], "global")

                # 2) Register repo A and repo B via /api/projects
                add_a = urllib.request.Request(
                    f"{base}/api/projects",
                    data=json.dumps({"path": str(repo_a)}).encode("utf-8"),
                    headers={"Content-Type": "application/json", **auth},
                    method="POST",
                )
                with urllib.request.urlopen(add_a) as resp:
                    pa = json.loads(resp.read().decode("utf-8"))
                add_b = urllib.request.Request(
                    f"{base}/api/projects",
                    data=json.dumps({"path": str(repo_b)}).encode("utf-8"),
                    headers={"Content-Type": "application/json", **auth},
                    method="POST",
                )
                with urllib.request.urlopen(add_b) as resp:
                    pb = json.loads(resp.read().decode("utf-8"))

                # 3) Save memory & handoff into repo A only; verify repo B stays untouched and isolated
                mem_a = urllib.request.Request(
                    f"{base}/api/memories",
                    data=json.dumps({
                        "project_id": pa["id"],
                        "scope": "project",
                        "key": "only-a",
                        "title": "A 专属决策",
                        "content": "仅属于仓库 A",
                        "refs": ["alpha.py"],
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json", **auth},
                    method="POST",
                )
                with urllib.request.urlopen(mem_a) as resp:
                    self.assertEqual(json.loads(resp.read().decode("utf-8"))["key"], "only-a")

                task_a = urllib.request.Request(
                    f"{base}/api/tasks",
                    data=json.dumps({
                        "project_id": pa["id"],
                        "task": "task-a",
                        "summary": "A 进展",
                        "next": ["A 下一步"],
                        "refs": ["alpha.py"],
                    }).encode("utf-8"),
                    headers={"Content-Type": "application/json", **auth},
                    method="POST",
                )
                with urllib.request.urlopen(task_a) as resp:
                    self.assertEqual(json.loads(resp.read().decode("utf-8"))["task"], "task-a")

                # Verify repo B has 0 project memories, 0 tasks, and no .relaymemo created
                self.assertFalse((repo_b / DIR).exists())
                with urllib.request.urlopen(
                    urllib.request.Request(f"{base}/api/memories?scope=project&project_id={pb['id']}", headers=auth)
                ) as resp:
                    self.assertEqual(json.loads(resp.read().decode("utf-8"))["total"], 0)
                with urllib.request.urlopen(
                    urllib.request.Request(f"{base}/api/tasks?project_id={pb['id']}", headers=auth)
                ) as resp:
                    self.assertEqual(json.loads(resp.read().decode("utf-8"))["items"], [])

                # 4) Remove repo A from workspace list does NOT delete repo A's .relaymemo data
                rm_req = urllib.request.Request(
                    f"{base}/api/projects/{pa['id']}",
                    headers=auth,
                    method="DELETE",
                )
                with urllib.request.urlopen(rm_req) as resp:
                    self.assertTrue(json.loads(resp.read().decode("utf-8"))["removed"])
                self.assertTrue((repo_a / DIR / "state.sqlite3").is_file())
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
