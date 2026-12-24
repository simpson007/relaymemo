"""A complete handoff and a stale check in a disposable Git worktree."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path


def main() -> None:
    src = str(Path(__file__).resolve().parents[1] / "src")
    env = dict(os.environ)
    env["PYTHONPATH"] = src + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    with tempfile.TemporaryDirectory(prefix="relaymemo-demo-") as d:
        root = Path(d)
        file = root / "parser.txt"
        file.write_text("clean\n", encoding="utf-8")
        for args in (["init", "-q"], ["add", "parser.txt"],
                     ["-c", "user.name=RelayMemo Demo", "-c", "user.email=demo@example.invalid", "commit", "-qm", "Initial parser"]):
            subprocess.run(["git", *args], cwd=root, check=True)

        def relay(*args: str, payload: dict | None = None) -> None:
            stdin = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
            subprocess.run([sys.executable, "-m", "relaymemo", *args], cwd=root, env=env, input=stdin, check=True)

        relay("skills", "add", "codex,claude,kiro,antigravity,cursor")
        assert not (root / ".relaymemo").exists() and not (root / "AGENTS.md").exists()
        relay("save", "stream-fix", "--from", "-", payload={
            "goal": "流式解析跨分片不丢事件", "acceptance": "分片输入全部通过回归验证",
            "summary": "为流式解析准备了输入夹具。", "next": ["补一个多事件分片用例。"], "refs": ["parser.txt"],
        })
        relay("verify", "stream-fix", "--label", "fixture-content", "--", sys.executable, "-c",
              "from pathlib import Path; assert Path('parser.txt').read_text().strip() == 'clean'")
        print("\n>>> 检查后立刻切换 Agent", flush=True)
        relay("resume", "stream-fix")
        file.write_text("changed\n", encoding="utf-8")
        print("\n>>> 证据文件发生改变，再恢复", flush=True)
        relay("resume", "stream-fix")


if __name__ == "__main__":
    main()
