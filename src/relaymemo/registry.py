"""Local project registry and native folder picker for RelayMemo Workspace Hub."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from . import memory
from .core import DIR, RelayError, db, latest_tasks, locate, snapshot, stamp

REGISTRY_FILE = "projects.json"


def _registry_path(home: Path | None = None) -> Path:
    return memory.global_store_dir(home) / REGISTRY_FILE


def project_id_for(root: Path) -> str:
    return hashlib.sha256(str(root.resolve()).encode("utf-8")).hexdigest()[:12]


def _load_entries(home: Path | None = None) -> list[dict[str, Any]]:
    path = _registry_path(home)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    items = data.get("projects")
    return [it for it in items if isinstance(it, dict) and isinstance(it.get("path"), str)] if isinstance(items, list) else []


def _save_entries(entries: list[dict[str, Any]], home: Path | None = None) -> None:
    path = _registry_path(home)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    payload = json.dumps({"schema": 1, "projects": entries}, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".projects.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _validate_project_root(raw_path: str) -> tuple[Path, bool]:
    if not isinstance(raw_path, str) or not raw_path.strip():
        raise RelayError("项目路径不能为空。")
    root, in_git = locate(raw_path.strip())
    home_resolved = Path.home().resolve()
    if root == home_resolved or root == root.parent:
        raise RelayError("请选择具体的项目目录，不能将用户主目录或系统根目录添加为项目。")
    return root, in_git


def _summarize_entry(entry: dict[str, Any], *, home: Path | None = None) -> dict[str, Any]:
    path = Path(entry["path"])
    exists = path.is_dir()
    pid = entry.get("id") or project_id_for(path)
    name = entry.get("name") or path.name
    in_git = False
    branch: str | None = None
    mem_count = 0
    task_count = 0
    if exists:
        try:
            resolved, in_git = locate(str(path))
            if in_git:
                snap = snapshot(resolved, True, [])
                branch = snap.get("branch")
            mem_count = memory.count_memories(resolved, scope="project", home=home)
            if (resolved / DIR / "state.sqlite3").is_file():
                with db(resolved, readonly=True) as conn:
                    task_count = len(latest_tasks(conn))
        except Exception:
            pass
    return {
        "id": pid,
        "name": name,
        "path": str(path),
        "added_at": entry.get("added_at", ""),
        "exists": exists,
        "in_git": in_git,
        "branch": branch,
        "memory_count": mem_count,
        "task_count": task_count,
    }


def list_projects(*, home: Path | None = None) -> list[dict[str, Any]]:
    return [_summarize_entry(e, home=home) for e in _load_entries(home)]


def add_project(raw_path: str, *, home: Path | None = None) -> dict[str, Any]:
    root, _ = _validate_project_root(raw_path)
    pid = project_id_for(root)
    entries = _load_entries(home)
    for existing in entries:
        if existing.get("id") == pid or Path(existing["path"]).resolve() == root:
            existing["id"] = pid
            existing["path"] = str(root)
            existing["name"] = root.name
            _save_entries(entries, home)
            return _summarize_entry(existing, home=home)
    record = {
        "id": pid,
        "name": root.name,
        "path": str(root),
        "added_at": stamp(),
    }
    entries.insert(0, record)
    _save_entries(entries, home)
    return _summarize_entry(record, home=home)


def remove_project(pid: str, *, home: Path | None = None) -> bool:
    entries = _load_entries(home)
    kept = [e for e in entries if e.get("id") != pid]
    if len(kept) == len(entries):
        return False
    _save_entries(kept, home)
    return True


def resolve_project_by_id(pid: str, *, home: Path | None = None) -> tuple[Path, bool]:
    for entry in _load_entries(home):
        if entry.get("id") == pid:
            path = Path(entry["path"])
            if not path.is_dir():
                raise RelayError(f"项目目录已不存在：{path}")
            return locate(str(path))
    raise RelayError(f"未找到已登记的项目：{pid}")


def pick_directory() -> str | None:
    """Open OS native folder chooser dialog. Returns selected absolute path or None if cancelled."""
    if sys.platform == "darwin":
        script = 'POSIX path of (choose folder with prompt "选择要加入 RelayMemo 的本地项目目录")'
        try:
            proc = subprocess.run(
                ["osascript", "-e", script],
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RelayError(f"无法打开系统文件夹选择器：{exc}") from exc
        if proc.returncode != 0:
            # User pressed Cancel (-128)
            if "-128" in proc.stderr or "User canceled" in proc.stderr:
                return None
            raise RelayError(proc.stderr.strip() or "打开文件夹选择器失败，请使用手动输入路径。")
        chosen = proc.stdout.strip()
        return chosen or None

    # Fallback for Windows / Linux via standard library tkinter
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        chosen = filedialog.askdirectory(title="选择要加入 RelayMemo 的本地项目目录")
        root.destroy()
        return chosen or None
    except Exception as exc:
        raise RelayError(f"当前环境不支持弹窗选目录（{exc}），请直接输入项目路径。") from exc
