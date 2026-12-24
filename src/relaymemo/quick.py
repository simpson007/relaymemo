"""Small, dependency-free prompts for people; the CLI stays scriptable."""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Callable

from . import adapters, skills
from .core import DIR, RelayError, checked_text, db, latest_tasks, note, safe_stat, save_note


AGENT_LABELS = {
    "claude": "Claude Code", "codex": "Codex", "cursor": "Cursor", "kiro": "Kiro",
    "antigravity": "Antigravity", "gemini": "Gemini CLI", "opencode": "OpenCode",
    "copilot": "GitHub Copilot", "cline": "Cline", "windsurf": "Windsurf", "trae": "TRAE", "qoder": "Qoder",
}


def interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def choose(prompt: str, allowed: set[str], default: str) -> str:
    while True:
        answer = input(prompt).strip().lower() or default
        if answer in allowed:
            return answer
        print("请从上面的选项中选择。")


def setup() -> None:
    """Install only after a user selects destinations and confirms the preview."""
    if not interactive():
        raise RelayError("接入向导请在终端运行 relaymemo setup。脚本可用 relaymemo skills add claude,codex --global。")
    print("选你平时用的 AI 客户端（只需接入一次）")
    names = list(AGENT_LABELS)
    for i, name in enumerate(names, 1):
        print(f"  {i:>2}. {AGENT_LABELS[name]}")
    while True:
        answer = input("输入编号，可多选（如 1 2）；回车退出：").strip()
        if not answer:
            print("已退出，未写入文件。")
            return
        tokens = re.split(r"[,，\s]+", answer)
        options = {str(i): name for i, name in enumerate(names, 1)}
        if not all(item in options for item in tokens):
            print("请输入列表里的编号。")
            continue
        selected = list(dict.fromkeys(options[item] for item in tokens))
        break
    home = Path.home().resolve()
    edits = skills.plan(home, selected, global_scope=True)
    if not edits:
        print("所选客户端已接入，无需再次安装。")
        return
    print(f"将安装 {len(edits)} 个 Skill 文件，仅写入以下用户目录，不改当前项目：")
    for folder in dict.fromkeys(path.parent.parent for path, _, _ in edits):
        print(f"  {folder}")
    if input("确认安装？[y/N] ").strip().lower() not in {"y", "yes", "是", "确认"}:
        print("已退出，未写入文件。")
        return
    adapters.write_edits(edits)
    print("已写入 Skill。新开一个 AI 会话，在目标项目中说「用 RelayMemo 保存这次进度」或「用 RelayMemo 接着做」。")


def menu_tasks(root: Path) -> list[dict]:
    if safe_stat(root, DIR)[1] is None:
        return []
    with db(root, readonly=True) as con:
        return latest_tasks(con, include_summary=True)


def select_task(rows: list[dict], *, creating: bool) -> str | None:
    if not rows:
        return "task-1" if creating else None
    if not creating and len(rows) == 1:
        return rows[0]["task"]
    options = {str(i): row["task"] for i, row in enumerate(rows, 1)}
    for i, row in enumerate(rows, 1):
        summary = " ".join(row["summary"].split())
        brief = summary if len(summary) <= 50 else summary[:49] + "…"
        print(f"  {i}. {brief}（{row['task']} · r{row['revision']}）")
    print("  0. 返回")
    if creating:
        print("  n. 另开一个任务")
    if creating and len(rows) == 1:
        print("回车给上面的任务保存一个新版本。")
    answer = choose("选任务：", set(options) | {"0"} | ({"n"} if creating else set()),
                    "1" if creating and len(rows) == 1 else "0")
    if answer == "0":
        return None
    if answer == "n":
        existing = set(options.values())
        index = 1
        while f"task-{index}" in existing:
            index += 1
        return f"task-{index}"
    return options[answer]


def quick_save(root: Path, in_git: bool, rows: list[dict]) -> None:
    task = select_task(rows, creating=True)
    if task is None:
        return
    print("只写两句，不要粘贴密码或令牌；留空或按 Ctrl+C 退出。")
    summary = input("做到哪了？ ").strip()
    if not summary:
        print("未保存。")
        return
    next_step = input("下一步做什么？ ").strip()
    if not next_step:
        print("未保存。")
        return
    # Keep deliberate choices from the active task while starting a new revision.
    prior = {}
    if any(row["task"] == task for row in rows):
        with db(root, readonly=True) as con:
            prior = note(con, task)
    fields = {"summary": checked_text(summary, "进展", 4500),
              "next": [checked_text(next_step, "下一步", 450)],
              "refs": list(prior.get("at_save", {}).get("refs", {})),
              **{key: prior.get(key, "") for key in ("goal", "acceptance", "notes")}}
    revision = save_note(root, in_git, task, fields)
    print(f"已保存为 {task} / r{revision}。换个 AI 后说：恢复 RelayMemo 的 {task}。")


def home_menu(root: Path, in_git: bool, *, render: Callable[[str], str], copy: Callable[[str], None]) -> None:
    print(f"RelayMemo · {root.name or root}\n项目：{root}")
    print("  1. 看上次进度\n  2. 保存当前进度\n  3. 复制接力卡\n  4. 接入 AI 客户端\n  0. 退出")
    action = choose("请选择：", {"0", "1", "2", "3", "4"}, "0")
    if action == "0":
        return
    if action == "4":
        setup()
        return
    rows = menu_tasks(root)
    if action == "2":
        quick_save(root, in_git, rows)
        return
    if not rows:
        print("还没有交接。运行 relaymemo 后选择「保存当前进度」。")
        return
    task = select_task(rows, creating=False)
    if task is None:
        return
    context = render(task)
    if action == "3":
        try:
            copy(context)
        except RelayError:
            print("剪贴板不可用，可以手动复制下面的接力卡。\n")
        else:
            print("已复制接力卡，粘贴到新 AI 会话即可。")
            return
    print(context, end="")
