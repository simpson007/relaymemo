"""Read-only extractor for local Codex and Claude Code session logs.

Allows 1-click cross-agent handoff even when the user never ran `save` beforehand
(e.g. after rate limits, crashes, or abrupt tool switches). Strictly local,
read-only, project-scoped by `cwd`, and redacts obvious secrets before output.
"""
from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .core import SENSITIVE, RelayError, git, is_sensitive_path, snapshot

MAX_SCAN_FILES = 80
MAX_LINES_PER_FILE = 4000
MAX_FILE_READ_BYTES = 16 * 1024 * 1024
_XML_NOISE_RE = re.compile(
    r"^\s*(?:<environment_context>|<user_instructions>|<instructions>|<system-reminder>|<turn_aborted>|# AGENTS\.md instructions)",
    re.IGNORECASE,
)
_CODEX_REQUEST_MARKER = "## My request for Codex:"
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")


def _human_title(text: str, fallback: str) -> str:
    cleaned = _MD_LINK_RE.sub(r"\1", text)
    for line in cleaned.splitlines():
        s = line.strip()
        if not s or s.startswith("# Files mentioned") or s.startswith("## "):
            continue
        return _clip(s, 72)
    return fallback


def redact(text: str) -> str:
    return SENSITIVE.sub("[REDACTED]", text)


def _clip(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _is_under_project(cwd_raw: str | None, project_root: Path) -> bool:
    if not cwd_raw or not isinstance(cwd_raw, str):
        return False
    try:
        cwd = Path(cwd_raw).expanduser().resolve()
        root = project_root.expanduser().resolve()
        return cwd == root or root in cwd.parents
    except OSError:
        return False


def _clean_user_text(raw: str) -> str:
    text = raw.replace("\r\n", "\n").strip()
    if not text or _XML_NOISE_RE.match(text):
        return ""
    if _CODEX_REQUEST_MARKER in text:
        text = text.split(_CODEX_REQUEST_MARKER, 1)[1].strip()
    elif text.startswith("# Files mentioned by the user:"):
        # Drop auto-injected file list header if no explicit request marker follows
        lines = [ln for ln in text.splitlines() if not ln.strip().startswith(("# Files mentioned", "- ", "* ", "/"))]
        text = "\n".join(lines).strip()
    text = re.sub(r"<environment_context>.*?</environment_context>", "", text, flags=re.DOTALL).strip()
    text = re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.DOTALL).strip()
    if not text:
        return ""
    return redact(text)


def _extract_content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for block in content:
            if isinstance(block, dict):
                btype = block.get("type")
                if btype in {"text", "input_text", "output_text"} and isinstance(block.get("text"), str):
                    parts.append(block["text"])
            elif isinstance(block, str):
                parts.append(block)
        return "\n".join(parts)
    return ""


def _iso_from_mtime(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat(timespec="seconds")


def _parse_codex_header_cwd(path: Path) -> tuple[str | None, str | None]:
    """Quickly read the first few lines to get (cwd, session_id) without scanning megabytes."""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for idx, line in enumerate(fh):
                if idx > 15:
                    break
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(obj, dict):
                    continue
                if obj.get("type") == "session_meta" and isinstance(obj.get("payload"), dict):
                    payload = obj["payload"]
                    cwd = payload.get("cwd")
                    sid = payload.get("session_id") or payload.get("id") or path.stem
                    return (cwd if isinstance(cwd, str) else None), str(sid)
                if obj.get("type") == "turn_context" and isinstance(obj.get("payload"), dict):
                    cwd = obj["payload"].get("cwd")
                    if isinstance(cwd, str):
                        return cwd, path.stem
    except OSError:
        return None, None
    return None, None


def _parse_codex_session(path: Path) -> dict[str, Any] | None:
    cwd, sid = _parse_codex_header_cwd(path)
    if not cwd or not sid:
        return None
    user_msgs: list[str] = []
    assistant_msgs: list[str] = []
    branch: str | None = None
    try:
        if path.stat().st_size > MAX_FILE_READ_BYTES:
            # Read head + tail safely if huge
            raw_bytes = path.read_bytes()
            text = raw_bytes[:512 * 1024].decode("utf-8", errors="replace") + "\n" + raw_bytes[-2 * 1024 * 1024:].decode("utf-8", errors="replace")
            lines = text.splitlines()
        else:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None

    for line in lines[:MAX_LINES_PER_FILE]:
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        otype = obj.get("type")
        payload = obj.get("payload") if isinstance(obj.get("payload"), dict) else {}
        if otype == "response_item" and payload.get("type") == "message":
            role = payload.get("role")
            txt = _extract_content_text(payload.get("content"))
            if role == "user":
                cleaned = _clean_user_text(txt)
                if cleaned:
                    user_msgs.append(cleaned)
            elif role == "assistant":
                cleaned = redact(txt.strip())
                if cleaned:
                    assistant_msgs.append(cleaned)
        elif otype == "event_msg" and payload.get("type") == "task_complete":
            last_msg = payload.get("last_agent_message")
            if isinstance(last_msg, str) and last_msg.strip():
                cleaned = redact(last_msg.strip())
                if not assistant_msgs or assistant_msgs[-1] != cleaned:
                    assistant_msgs.append(cleaned)

    if not user_msgs and not assistant_msgs:
        return None
    return {
        "source": "codex",
        "source_label": "Codex",
        "session_id": sid,
        "file_path": str(path),
        "cwd": cwd,
        "branch": branch,
        "updated_at": _iso_from_mtime(path),
        "title": _human_title(user_msgs[-1], "Codex 会话") if user_msgs else "Codex 会话",
        "user_prompts": [_clip(m, 500) for m in user_msgs[-3:]],
        "last_reply": _clip(assistant_msgs[-1], 1200) if assistant_msgs else "",
        "turn_count": len(user_msgs),
    }


def _parse_claude_session(path: Path, project_root: Path) -> dict[str, Any] | None:
    cwd: str | None = None
    sid: str = path.stem
    branch: str | None = None
    user_msgs: list[str] = []
    assistant_msgs: list[str] = []
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None

    for line in lines[:MAX_LINES_PER_FILE]:
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        if not cwd and isinstance(obj.get("cwd"), str):
            cwd = obj["cwd"]
        if isinstance(obj.get("sessionId"), str) and obj["sessionId"]:
            sid = obj["sessionId"]
        if not branch and isinstance(obj.get("gitBranch"), str) and obj["gitBranch"]:
            branch = obj["gitBranch"]
        otype = obj.get("type")
        if otype == "user" and not obj.get("isSidechain"):
            msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
            cleaned = _clean_user_text(_extract_content_text(msg.get("content")))
            if cleaned:
                user_msgs.append(cleaned)
        elif otype == "assistant" and not obj.get("isSidechain"):
            msg = obj.get("message") if isinstance(obj.get("message"), dict) else {}
            cleaned = redact(_extract_content_text(msg.get("content")).strip())
            if cleaned:
                assistant_msgs.append(cleaned)

    if not _is_under_project(cwd, project_root):
        return None
    if not user_msgs and not assistant_msgs:
        return None
    return {
        "source": "claude",
        "source_label": "Claude Code",
        "session_id": sid,
        "file_path": str(path),
        "cwd": cwd,
        "branch": branch,
        "updated_at": _iso_from_mtime(path),
        "title": _human_title(user_msgs[-1], "Claude Code 会话") if user_msgs else "Claude Code 会话",
        "user_prompts": [_clip(m, 500) for m in user_msgs[-3:]],
        "last_reply": _clip(assistant_msgs[-1], 1200) if assistant_msgs else "",
        "turn_count": len(user_msgs),
    }


def list_project_sessions(
    project_root: Path,
    *,
    home: Path | None = None,
    source: str | None = None,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """List recent Codex / Claude Code sessions belonging strictly to `project_root`."""
    base = (home or Path.home()).expanduser().resolve()
    root = project_root.expanduser().resolve()
    if source and source not in {"codex", "claude"}:
        raise RelayError("source 仅支持 'codex' 或 'claude'。")
    limit = max(1, min(int(limit), 30))
    found: list[dict[str, Any]] = []

    if source in {None, "codex"}:
        codex_dir = base / ".codex" / "sessions"
        if codex_dir.is_dir():
            candidates = sorted(
                codex_dir.rglob("*.jsonl"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )[:MAX_SCAN_FILES]
            for path in candidates:
                cwd, _ = _parse_codex_header_cwd(path)
                if not _is_under_project(cwd, root):
                    continue
                parsed = _parse_codex_session(path)
                if parsed:
                    found.append(parsed)
                if len(found) >= limit * 2:
                    break

    if source in {None, "claude"}:
        claude_dir = base / ".claude" / "projects"
        if claude_dir.is_dir():
            candidates = sorted(
                claude_dir.rglob("*.jsonl"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )[:MAX_SCAN_FILES]
            for path in candidates:
                parsed = _parse_claude_session(path, root)
                if parsed:
                    found.append(parsed)

    found.sort(key=lambda item: item["updated_at"], reverse=True)
    return found[:limit]


def _dirty_project_files(project_root: Path, in_git: bool) -> list[str]:
    if not in_git:
        return []
    res = git(project_root, "status", "--porcelain=v1", "-z", "--no-renames")
    if res is None or res.returncode != 0:
        return []
    files: list[str] = []
    for part in res.stdout.split(b"\0"):
        if not part or len(part) < 4:
            continue
        rel = os.fsdecode(part[3:])
        if is_sensitive_path(rel):
            continue
        if (project_root / rel).is_file():
            files.append(rel)
    return sorted(set(files))[:12]


def build_session_handoff(
    project_root: Path,
    in_git: bool,
    session: dict[str, Any],
) -> dict[str, Any]:
    """Generate a compact handoff card and pre-filled task draft from a captured session."""
    snap = snapshot(project_root, in_git, [])
    dirty_files = _dirty_project_files(project_root, in_git)

    lines = [
        f"# RelayMemo · 会话接力（{project_root.name}）",
        "",
        f"- 来源会话：{session['source_label']}（`{session['session_id'][:16]}`）",
        f"- 会话时间：{session['updated_at']}",
        f"- 当前 Git：{snap['branch'] or '非 Git 目录'} · {(snap['head'] or '—')[:12]}",
        "",
        "以下内容从本机历史会话自动提取，仅供参考；继续前请先核对当前文件和实际运行结果。",
        "",
        "## 最近的用户目标 / 指令",
    ]
    if session["user_prompts"]:
        for idx, p in enumerate(session["user_prompts"], 1):
            lines.append(f"{idx}. {p.replace(chr(10), ' ')}")
    else:
        lines.append("- （未提取到明确用户指令）")

    lines.append("")
    lines.append("## 上一个 Agent 的最新进展 / 回复")
    lines.append(session["last_reply"] or "（上一轮尚未产生回复，可能遭遇限流、中断或超时，请直接承接上方用户目标。）")

    if dirty_files:
        lines.extend(["", "## 当前工作区改动文件（实时检测）"])
        lines.extend(f"- {rel}" for rel in dirty_files[:10])

    lines.extend([
        "",
        "## 接力要求",
        "- 请先快速核对上述目标与当前工作区文件状态，确认未完成部分后直接接着推进。",
    ])
    card_text = "\n".join(lines) + "\n"

    # Build a ready-to-save task draft
    summary_parts = []
    if session["user_prompts"]:
        summary_parts.append(f"来自 {session['source_label']} 会话，最近目标：{_clip(session['user_prompts'][-1], 240)}")
    if session["last_reply"]:
        summary_parts.append(f"上一 Agent 最新回复：{_clip(session['last_reply'], 500)}")
    else:
        summary_parts.append("上一 Agent 未返回完整回复（可能中断或限流），待新 Agent 接手。")

    slug_base = f"{session['source']}-{session['session_id'][:8]}".lower()
    slug_clean = re.sub(r"[^a-z0-9_-]+", "-", slug_base).strip("-_")[:40] or "session-handoff"

    draft = {
        "task": slug_clean,
        "goal": _clip(session["user_prompts"][-1], 200) if session["user_prompts"] else session["title"],
        "summary": "\n".join(summary_parts),
        "next": ["核对当前工作区改动并承接上一会话未完成目标"],
        "refs": dirty_files[:8],
        "notes": f"自动提取自本机 {session['source_label']} 会话 {session['session_id']}（{session['updated_at']}）。",
    }
    return {"session": session, "card": card_text, "draft": draft, "dirty_files": dirty_files}
