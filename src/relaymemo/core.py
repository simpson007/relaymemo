from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import subprocess
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path, PureWindowsPath


class RelayError(Exception):
    pass


DIR = ".relaymemo"
MAX_FILES = 250
MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_SNAPSHOT_BYTES = 32 * 1024 * 1024
SLUG = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
SENSITIVE = re.compile(
    r"-----BEGIN (?:[A-Z ]+ )?PRIVATE KEY-----"
    r"|\b(?:sk-(?:ant-)?[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[A-Z0-9]{16})(?![\w-])"
    r"|(?i:\bBearer)[ \t]+[A-Za-z0-9._~+/=-]{12,}"
    r"|(?i:(?:^|[\s\"'])(?:[A-Z][A-Z0-9_-]*[_-])?(?:API[_-]?KEY|(?:ACCESS[_-]?)?TOKEN|(?:CLIENT[_-]?)?SECRET|PASSWORD)\s*[\"']?\s*[:=]\s*[\"']?)[^\s\"'<>]{8,}",
    re.MULTILINE,
)
CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f\x1b]")


def require_slug(task: str) -> str:
    if not SLUG.fullmatch(task):
        raise RelayError("任务 ID 使用小写字母、数字、连字符或下划线（1–64 字符）。")
    return task


def checked_text(value: str, name: str, limit: int) -> str:
    value = value.replace("\r\n", "\n").strip()
    if not value or len(value) > limit or CONTROL.search(value):
        raise RelayError(f"{name}需要 1–{limit} 字符，且不含控制字符。")
    if SENSITIVE.search(value):
        raise RelayError(f"{name}疑似包含凭据，未保存；请移除密钥后再试。")
    return value


def is_sensitive_path(rel: str) -> bool:
    for p in rel.lower().split("/"):
        if (p == ".env" or p.startswith(".env.") or p in {".git", DIR, ".npmrc", ".netrc", ".ssh", ".aws", "id_rsa", "id_ed25519", "credentials.json"}
                or p.endswith((".pem", ".key", ".p12", ".pfx"))):
            return True
    return False


def ref_path(root: Path, item: str) -> str:
    item = checked_text(item, "证据路径", 800)
    if "\n" in item or "\t" in item:
        raise RelayError("证据路径不能含换行或制表符。")
    p = Path(item)
    if p.is_absolute() or PureWindowsPath(item).drive or ".." in p.parts or not p.parts:
        raise RelayError("证据应为项目根目录下的相对文件路径。")
    normalized = p.as_posix()
    if is_sensitive_path(normalized):
        raise RelayError("敏感路径不作为交接证据导出。")
    _, info = safe_stat(root, normalized)  # rejects symlinks, including intermediate directories
    if info is None or not stat.S_ISREG(info.st_mode):
        raise RelayError("证据路径应指向当前项目中存在的普通文件。")
    return normalized


def safe_stat(root: Path, rel: str):
    p = root
    parts = Path(rel).parts
    if not parts or Path(rel).is_absolute() or ".." in parts:
        raise RelayError("发现项目外路径。")
    for i, part in enumerate(parts):
        p = p / part
        try:
            info = p.lstat()
        except (FileNotFoundError, NotADirectoryError):
            return p, None
        if stat.S_ISLNK(info.st_mode):
            raise RelayError("不跟随项目中的符号链接。")
        if i != len(parts) - 1 and not stat.S_ISDIR(info.st_mode):
            return p, None
    return p, info


def git(root: Path, *args: str) -> subprocess.CompletedProcess[bytes] | None:
    env = {k: v for k, v in os.environ.items() if k not in {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"}}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    try:
        return subprocess.run(
            ["git", "-c", "core.fsmonitor=false", "-C", str(root), *args],
            capture_output=True, timeout=8, env=env, check=False,
        )
    except FileNotFoundError:
        return None
    except subprocess.TimeoutExpired as exc:
        raise RelayError("Git 状态检查超时。") from exc


def locate(path: str) -> tuple[Path, bool]:
    start = Path(path).expanduser().resolve()
    if not start.is_dir():
        raise RelayError("项目路径不是目录。")
    result = git(start, "rev-parse", "--show-toplevel")
    if result is not None and result.returncode == 0:
        return Path(os.fsdecode(result.stdout.removesuffix(b"\n"))).resolve(), True
    for candidate in (start, *start.parents):
        if (candidate / DIR / "state.sqlite3").is_file():
            return candidate, False
    return start, False


def git_required(root: Path, *args: str) -> bytes:
    result = git(root, *args)
    if result is None or result.returncode:
        raise RelayError("读取 Git 状态失败；未把工作区标记为已验证。")
    return result.stdout


def stamp() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def snapshot(root: Path, in_git: bool, refs: list[str]) -> dict:
    h = hashlib.sha256()  # local change detection only
    used = 0
    limited = not in_git
    files = set(refs)
    fingerprints = {}
    branch, head = None, None
    dirty = set()
    if in_git:
        res = git(root, "symbolic-ref", "--quiet", "--short", "HEAD")
        branch = os.fsdecode(res.stdout.rstrip(b"\n")) if res and not res.returncode else "(detached)"
        res = git(root, "rev-parse", "--verify", "HEAD")
        head = res.stdout.decode("ascii").strip() if res and not res.returncode else "(unborn)"
        porcelain = git_required(root, "status", "--porcelain=v1", "-z", "--no-renames", "--ignore-submodules=none", "--untracked-files=all")
        index = git_required(root, "diff", "--cached", "--raw", "-z", "--no-renames", "--no-ext-diff", "--abbrev=64")
        for part in porcelain.split(b"\0"):
            if part:
                dirty.add(os.fsdecode(part[3:]))
        h.update(porcelain)
        h.update(b"\0index\0" + index)
        files.update(dirty)
    if len(files) > MAX_FILES:
        limited = True
    # Evidence files take precedence when a large checkout exceeds the scan bound.
    sorted_files = sorted(refs) + sorted(files.difference(refs))
    for rel in sorted_files[:MAX_FILES]:
        try:
            if is_sensitive_path(rel):
                limited = True
                continue
            path, info = safe_stat(root, rel)
            if info is None:
                token = "missing"
            elif not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE_BYTES or used + info.st_size > MAX_SNAPSHOT_BYTES:
                limited, token = True, "unverified"
            else:
                with path.open("rb") as f:
                    payload = f.read(min(MAX_FILE_BYTES, MAX_SNAPSHOT_BYTES - used) + 1)
                used += len(payload)
                if used > MAX_SNAPSHOT_BYTES or len(payload) != info.st_size:
                    limited, token = True, "unverified"
                else:
                    token = f"{stat.S_IMODE(info.st_mode):o}:" + hashlib.sha256(payload).hexdigest()
        except (OSError, RelayError):
            limited, token = True, "unverified"
        h.update(os.fsencode(rel) + b"\0" + token.encode() + b"\0")
        if rel in refs:
            fingerprints[rel] = token
    return {"branch": branch, "head": head, "digest": h.hexdigest(), "limited": limited,
            "refs": fingerprints, "dirty_count": len(dirty)}


def delta(before: dict, now: dict) -> dict:
    refs = {k: ("missing" if now["refs"].get(k) == "missing" else "unverified" if now["refs"].get(k) == "unverified" else "changed")
            for k, value in before["refs"].items()
            if now["refs"].get(k) != value or value in {"missing", "unverified"}}
    return {"branch": before["branch"] != now["branch"], "head": before["head"] != now["head"],
            "workspace": before["digest"] != now["digest"], "limited": before["limited"] or now["limited"], "refs": refs}


@contextmanager
def db(root: Path, init: bool = False, *, readonly: bool = False):
    folder = root / DIR
    filename = folder / "state.sqlite3"
    _, folder_info = safe_stat(root, DIR)
    created = False
    if init and folder_info is None:
        if root == Path.home().resolve() or root == root.parent:
            raise RelayError("请指定实际项目目录，而不是主目录或文件系统根目录。")
        try:
            folder.mkdir(mode=0o700)
            created = True
        except FileExistsError:
            pass  # another first save may have just created the directory
    if created:
        with (folder / ".gitignore").open("x", encoding="utf-8") as f:
            f.write("*\n")
        os.close(os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    _, info = safe_stat(root, f"{DIR}/state.sqlite3")
    if info is None:
        if folder.exists():
            raise RelayError("本地状态目录不完整；未修改现有文件。首次保存并发时请稍后重试。")
        raise RelayError("这个项目还没有交接。第一次执行 save 时会初始化。")
    if not stat.S_ISREG(info.st_mode):
        raise RelayError("本地数据库不是普通文件。")
    if not readonly:
        ignore, meta = safe_stat(root, f"{DIR}/.gitignore")
        if meta is None or not stat.S_ISREG(meta.st_mode) or meta.st_size > 16 or ignore.read_text(encoding="utf-8") != "*\n":
            raise RelayError("本地状态的忽略文件缺失或已修改；为保护交接数据，未写入。")
    mode = "ro" if readonly else "rw"
    connection = sqlite3.connect(f"{filename.as_uri()}?mode={mode}", uri=True, timeout=5)
    connection.row_factory = sqlite3.Row
    try:
        with connection:
            if created:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute("CREATE TABLE notes (id INTEGER PRIMARY KEY, task TEXT NOT NULL, saved_at TEXT NOT NULL, data TEXT NOT NULL)")
                connection.execute("CREATE INDEX note_task ON notes(task,id)")
                connection.execute("CREATE TABLE receipts (id INTEGER PRIMARY KEY, note_id INTEGER NOT NULL, stamp TEXT NOT NULL, data TEXT NOT NULL)")
                connection.execute("CREATE INDEX receipt_note ON receipts(note_id,id)")
            try:
                connection.execute("SELECT id, task, saved_at, data FROM notes LIMIT 0")
                connection.execute("SELECT id, note_id, stamp, data FROM receipts LIMIT 0")
            except sqlite3.DatabaseError as exc:
                raise RelayError("本地数据库不完整或暂不可用；未自动修复。") from exc
            yield connection
    finally:
        connection.close()


def encode(data: dict) -> str:
    return json.dumps(data, ensure_ascii=True, separators=(",", ":"))


def save_note(root: Path, in_git: bool, task: str, data: dict) -> int:
    task = require_slug(task)
    fields = dict(data)
    fields["at_save"] = snapshot(root, in_git, fields.pop("refs"))
    with db(root, init=True) as conn:
        cur = conn.execute("INSERT INTO notes(task,saved_at,data) VALUES(?,?,?)", (task, stamp(), encode(fields)))
        revision = cur.lastrowid
    return revision


def latest_tasks(connection, *, include_summary: bool = False) -> list[dict]:
    fields = "id AS revision, task, saved_at" + (", data" if include_summary else "")
    rows = [dict(row) for row in connection.execute(
        f"SELECT {fields} FROM notes WHERE id IN (SELECT max(id) FROM notes GROUP BY task) ORDER BY id DESC"
    )]
    if include_summary:
        for row in rows:
            row["summary"] = json.loads(row.pop("data"))["summary"]
    return rows


def note(connection, task: str | None = None, revision: int | None = None) -> dict:
    if revision is not None:
        row = connection.execute("SELECT * FROM notes WHERE task=? AND id=?", (task, revision)).fetchone()
    elif task:
        row = connection.execute("SELECT * FROM notes WHERE task=? ORDER BY id DESC LIMIT 1", (task,)).fetchone()
    else:
        row = connection.execute("SELECT * FROM notes ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        raise RelayError("没有匹配的交接。运行 relaymemo list 查看任务。")
    return {"revision": row["id"], "task": row["task"], "saved_at": row["saved_at"], **json.loads(row["data"])}


def receipts(connection, revision: int) -> list[dict]:
    # A newly failed run supersedes an older pass under the same label.
    latest = {}
    for row in connection.execute("SELECT * FROM receipts WHERE note_id=? ORDER BY id DESC", (revision,)):
        item = {"at": row["stamp"], **json.loads(row["data"])}
        latest.setdefault(item["label"], item)
        if len(latest) == 6:
            break
    return list(latest.values())


def receipt_status(entry: dict, current: dict) -> str:
    if entry["result"] != "passed":
        return entry["result"]
    if not entry["stable"] or entry["scope"]["limited"] or current["limited"]:
        return "unverified"
    if any(entry["scope"][k] != current[k] for k in ("head", "branch", "digest")):
        return "stale"
    return "passed"
