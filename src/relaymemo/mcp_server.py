"""Zero-dependency stdio MCP server exposing read/write handoff and memory tools.

Security & reliability boundaries:
- Intentionally omits `verify`: agents cannot execute arbitrary local commands.
- Project isolation: never guesses from process CWD when `--project` is omitted;
  requires an explicit `project` argument, a locked `--project`, or a single
  unambiguous workspace root supplied by the client during initialization.
- Global memory opt-in: cross-project global memory read/write is disabled by
  default on MCP unless explicitly enabled via `--read-global-memory` or
  `--allow-global-memory`.
- Bounded stream reads: caps line and body allocations before buffering.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, BinaryIO

from . import __version__
from .core import DIR, RelayError, db, latest_tasks, locate, require_slug, save_note
from .intake import validate_handoff
from .memory import CATEGORIES, RECALL_SCOPES, SCOPES, format_memories, recall, remember

PROTOCOL_VERSION = "2024-11-05"
SUPPORTED_VERSIONS = {"2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25"}
MAX_MESSAGE_BYTES = 1024 * 1024
MAX_HEADER_LINE_BYTES = 4096
MAX_HEADER_LINES = 16

_READONLY_ANNOTATIONS = {
    "readOnlyHint": True,
    "destructiveHint": False,
    "idempotentHint": True,
    "openWorldHint": False,
}
_LOCAL_WRITE_ANNOTATIONS = {
    "readOnlyHint": False,
    "destructiveHint": False,
    "idempotentHint": False,
    "openWorldHint": False,
}

TOOLS = [
    {
        "name": "relaymemo_list",
        "description": (
            "Read-only. List saved RelayMemo handoff tasks and latest revisions in the project "
            "without creating any local state."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "project": {
                    "type": "string",
                    "description": "Path to the target project directory (required unless server is pinned to a project).",
                },
            },
            "additionalProperties": False,
        },
        "annotations": _READONLY_ANNOTATIONS,
    },
    {
        "name": "relaymemo_resume",
        "description": (
            "Read-only. Load a RelayMemo handoff card (or structured JSON) with live Git/workspace "
            "drift detection and verification receipt status. Never executes commands."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "task": {
                    "type": "string",
                    "description": "Task slug to resume. Omit to load the most recently saved task.",
                },
                "project": {
                    "type": "string",
                    "description": "Path to the target project directory (required unless server is pinned to a project).",
                },
                "format": {
                    "type": "string",
                    "enum": ["card", "json"],
                    "description": "Output format: 'card' (compact markdown, default) or 'json' (full structured data).",
                },
            },
            "additionalProperties": False,
        },
        "annotations": _READONLY_ANNOTATIONS,
    },
    {
        "name": "relaymemo_save",
        "description": (
            "Save a new versioned RelayMemo handoff revision for a task. Only call when the user "
            "explicitly asks to save/handoff progress. Rejects obvious secrets and paths outside the project."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "task": {
                    "type": "string",
                    "description": "Task slug (lowercase letters, digits, '_', '-', 1-64 chars).",
                },
                "summary": {
                    "type": "string",
                    "description": "Verified facts completed so far and current open issues.",
                },
                "next": {
                    "type": "array",
                    "items": {"type": "string"},
                    "minItems": 1,
                    "maxItems": 8,
                    "description": "1 to 8 concrete next steps.",
                },
                "goal": {
                    "type": "string",
                    "description": "Optional goal of this task.",
                },
                "acceptance": {
                    "type": "string",
                    "description": "Optional acceptance criteria.",
                },
                "notes": {
                    "type": "string",
                    "description": "Optional decisions, constraints, or caveats.",
                },
                "refs": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": 12,
                    "description": "Optional existing project-relative file paths as evidence (max 12).",
                },
                "project": {
                    "type": "string",
                    "description": "Path to the target project directory (required unless server is pinned to a project).",
                },
            },
            "required": ["task", "summary", "next"],
            "additionalProperties": False,
        },
        "annotations": _LOCAL_WRITE_ANNOTATIONS,
    },
    {
        "name": "relaymemo_recall",
        "description": (
            "Read-only. Recall shared project memories (decisions, conventions, pitfalls, facts) "
            "with live file-drift status for referenced files. Never creates local state."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Optional keywords to search across title, key, tags, content, and refs.",
                },
                "category": {
                    "type": "string",
                    "enum": list(CATEGORIES),
                    "description": "Optional category filter.",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 100,
                    "description": "Maximum memories to return (default 20).",
                },
                "format": {
                    "type": "string",
                    "enum": ["markdown", "json"],
                    "description": "Output format: 'markdown' (default) or 'json'.",
                },
                "scope": {
                    "type": "string",
                    "enum": list(RECALL_SCOPES),
                    "description": "Memory scope: 'project' (default). 'global'/'all' require server --read-global-memory.",
                },
                "project": {
                    "type": "string",
                    "description": "Path to the target project directory (required unless server is pinned to a project).",
                },
            },
            "additionalProperties": False,
        },
        "annotations": _READONLY_ANNOTATIONS,
    },
    {
        "name": "relaymemo_remember",
        "description": (
            "Save or update a shared project memory entry accessible to agents in this project. "
            "Rejects obvious secrets and paths outside the project."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {
                    "type": "string",
                    "description": "Short summary title for this memory (1-160 chars).",
                },
                "content": {
                    "type": "string",
                    "description": "Detailed decision, convention, pitfall, or fact (1-4000 chars).",
                },
                "category": {
                    "type": "string",
                    "enum": list(CATEGORIES),
                    "description": "Memory category: decision, convention, pitfall, or fact (default: fact).",
                },
                "key": {
                    "type": "string",
                    "description": "Optional stable slug key; reusing an existing key updates that memory (preserving history).",
                },
                "source_agent": {
                    "type": "string",
                    "description": "Name of the writing agent (e.g. codex, claude, cursor).",
                },
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": 8,
                    "description": "Optional short tags (max 8).",
                },
                "refs": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": 8,
                    "description": "Optional existing project-relative file paths (project scope only).",
                },
                "scope": {
                    "type": "string",
                    "enum": list(SCOPES),
                    "description": "Memory scope: 'project' (default). 'global' requires server --allow-global-memory.",
                },
                "project": {
                    "type": "string",
                    "description": "Path to the target project directory (required unless server is pinned to a project).",
                },
            },
            "required": ["title", "content"],
            "additionalProperties": False,
        },
        "annotations": _LOCAL_WRITE_ANNOTATIONS,
    },
]


def _text_result(text: str, *, is_error: bool = False) -> dict[str, Any]:
    payload: dict[str, Any] = {"content": [{"type": "text", "text": text}]}
    if is_error:
        payload["isError"] = True
    return payload


def _uri_to_path(uri_or_path: str) -> str | None:
    text = uri_or_path.strip()
    if not text:
        return None
    if text.startswith("file://"):
        parsed = urllib.parse.urlparse(text)
        if parsed.scheme != "file":
            return None
        local = urllib.request.url2pathname(parsed.path)
        return local or None
    if Path(text).is_absolute():
        return text
    return None


def extract_client_roots(params: Any) -> list[str]:
    """Extract workspace root paths supplied by an MCP client during initialize."""
    if not isinstance(params, dict):
        return []
    found: list[str] = []
    for key in ("workspaceFolders", "roots"):
        items = params.get(key)
        if isinstance(items, list):
            for entry in items:
                if isinstance(entry, dict):
                    raw = entry.get("uri") or entry.get("path")
                    if isinstance(raw, str):
                        conv = _uri_to_path(raw)
                        if conv and conv not in found:
                            found.append(conv)
    for single_key in ("rootUri", "rootPath"):
        raw = params.get(single_key)
        if isinstance(raw, str):
            conv = _uri_to_path(raw)
            if conv and conv not in found:
                found.append(conv)
    return found


def _resolve_project(
    arguments: dict[str, Any],
    default_project: str | None,
    *,
    locked: bool,
    client_roots: list[str] | None = None,
):
    raw = arguments.get("project")
    if raw is not None and not isinstance(raw, str):
        raise RelayError("project 应为路径字符串。")

    if locked:
        if not default_project:
            raise RelayError("MCP 服务处于锁定模式，但未配置有效项目路径。")
        locked_root, locked_git = locate(default_project)
        if raw:
            req_root, _ = locate(raw)
            if req_root != locked_root:
                raise RelayError(
                    f"当前 MCP 服务已锁定到项目 {locked_root.name}（{locked_root}），拒绝切换到其他项目 {req_root}。"
                )
        return locked_root, locked_git

    if raw:
        return locate(raw)
    if default_project:
        return locate(default_project)
    roots = client_roots or []
    if len(roots) == 1:
        return locate(roots[0])
    if len(roots) > 1:
        raise RelayError("检测到多个工作区目录，请在工具参数中显式传入 project 路径以避免串项目。")
    raise RelayError(
        "当前 MCP 服务未绑定固定项目，且客户端未提供明确工作区路径；请在调用时传入 project 路径，或以 --project <目录> 启动。"
    )


def _expect_opt_str(arguments: dict[str, Any], key: str, default: str | None = None) -> str | None:
    val = arguments.get(key, default)
    if val is None:
        return None
    if not isinstance(val, str):
        raise RelayError(f"{key} 应为字符串。")
    return val


def _call_tool(
    name: str,
    arguments: Any,
    default_project: str | None,
    *,
    locked: bool = False,
    allow_global_read: bool = False,
    allow_global_write: bool = False,
    client_roots: list[str] | None = None,
) -> dict[str, Any]:
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        return _text_result("工具参数应为 JSON 对象。", is_error=True)

    # Deferred import avoids circular dependency with cli.py.
    from .cli import card, get_context

    can_read_global = allow_global_read or allow_global_write

    try:
        if name == "relaymemo_list":
            root, _ = _resolve_project(arguments, default_project, locked=locked, client_roots=client_roots)
            if not (root / DIR / "state.sqlite3").is_file():
                return _text_result(f"项目 {root.name} 尚无 RelayMemo 交接记录（未创建本地状态）。")
            with db(root, readonly=True) as conn:
                rows = latest_tasks(conn, include_summary=True)
            if not rows:
                return _text_result(f"项目 {root.name} 暂无交接记录。")
            lines = [f"# 项目：{root.name}", *[f"{r['task']}  r{r['revision']}  {r['saved_at']}  {r['summary']}" for r in rows]]
            return _text_result("\n".join(lines))

        if name == "relaymemo_resume":
            root, in_git = _resolve_project(arguments, default_project, locked=locked, client_roots=client_roots)
            task = _expect_opt_str(arguments, "task")
            fmt = _expect_opt_str(arguments, "format", "card") or "card"
            if fmt not in {"card", "json"}:
                raise RelayError("format 仅支持 'card' 或 'json'。")
            data = get_context(root, in_git, task or None)
            if fmt == "json":
                return _text_result(json.dumps({"project": root.name, **data}, ensure_ascii=False, indent=2))
            return _text_result(f"项目：{root.name}\n\n" + card(data))

        if name == "relaymemo_save":
            root, in_git = _resolve_project(arguments, default_project, locked=locked, client_roots=client_roots)
            raw_task = arguments.get("task")
            if not isinstance(raw_task, str):
                raise RelayError("需要 task 字符串作为任务名。")
            task = require_slug(raw_task)
            payload = {k: v for k, v in arguments.items() if k not in {"task", "project"}}
            data = validate_handoff(root, payload)
            revision = save_note(root, in_git, task, data)
            return _text_result(f"已保存到项目 {root.name}：{task} / r{revision}。恢复：relaymemo resume {task}")

        if name == "relaymemo_recall":
            scope = _expect_opt_str(arguments, "scope", "project") or "project"
            if scope not in RECALL_SCOPES:
                raise RelayError(f"scope 仅支持：{', '.join(RECALL_SCOPES)}。")
            if scope in {"global", "all"} and not can_read_global:
                raise RelayError(
                    "当前 MCP 服务未开启公用记忆读取权限；仅允许 scope='project'。"
                    "如需读取跨项目公用记忆，请在启动参数中显式添加 --read-global-memory 或 --allow-global-memory。"
                )
            root, _ = _resolve_project(arguments, default_project, locked=locked, client_roots=client_roots)
            query = _expect_opt_str(arguments, "query", "") or ""
            category = _expect_opt_str(arguments, "category")
            limit = arguments.get("limit", 20)
            if not isinstance(limit, int) or isinstance(limit, bool):
                raise RelayError("limit 应为整数。")
            fmt = _expect_opt_str(arguments, "format", "markdown") or "markdown"
            if fmt not in {"markdown", "json"}:
                raise RelayError("format 仅支持 'markdown' 或 'json'。")
            items = recall(root, query=query, category=category or None, limit=limit, scope=scope)
            if fmt == "json":
                return _text_result(json.dumps({"project": root.name, "scope": scope, "items": items}, ensure_ascii=False, indent=2))
            return _text_result(format_memories(items, project_name=root.name))

        if name == "relaymemo_remember":
            scope = _expect_opt_str(arguments, "scope", "project") or "project"
            if scope not in SCOPES:
                raise RelayError(f"scope 仅支持：{', '.join(SCOPES)}。")
            if scope == "global" and not allow_global_write:
                raise RelayError(
                    "当前 MCP 服务未开启跨项目公用记忆写入权限；仅允许写入当前项目记忆（scope='project'）。"
                    "如需授权写入公用记忆，请在启动参数中显式添加 --allow-global-memory，或使用本地 CLI / Web 控制台管理。"
                )
            root, _ = _resolve_project(arguments, default_project, locked=locked, client_roots=client_roots)
            title = arguments.get("title")
            content = arguments.get("content")
            if not isinstance(title, str) or not isinstance(content, str):
                raise RelayError("需要 title 和 content 字符串。")
            category = _expect_opt_str(arguments, "category", "fact") or "fact"
            key = _expect_opt_str(arguments, "key")
            source_agent = _expect_opt_str(arguments, "source_agent", "agent") or "agent"
            item = remember(
                root,
                title=title,
                content=content,
                category=category,
                key=key or None,
                source_agent=source_agent,
                tags=arguments.get("tags"),
                refs=arguments.get("refs"),
                scope=scope,
            )
            verb = "已更新" if item["action"] == "updated" else "已记住"
            if item["scope"] == "global":
                return _text_result(
                    f"{verb}跨项目公用记忆 `{item['key']}`（{item['category']}）：{item['title']}。"
                    "提示：本机所有启用了公用记忆的项目均可读取该条目。"
                )
            return _text_result(f"{verb}项目 {root.name} 记忆 `{item['key']}`（{item['category']}）：{item['title']}")

        return _text_result(f"未知工具：{name}", is_error=True)
    except (RelayError, sqlite3.Error, OSError, ValueError, TypeError) as exc:
        return _text_result(f"relaymemo: {exc}", is_error=True)


def handle_request(
    message: Any,
    default_project: str | None = ".",
    *,
    locked: bool = False,
    allow_global_read: bool = False,
    allow_global_write: bool = False,
    client_roots: list[str] | None = None,
) -> dict[str, Any] | None:
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Request"}}

    method = message.get("method")
    msg_id = message.get("id")
    is_notification = "id" not in message

    if not isinstance(method, str):
        if is_notification:
            return None
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32600, "message": "Invalid Request"}}

    params = message.get("params")

    if method == "initialize":
        if client_roots is not None:
            discovered = extract_client_roots(params)
            if discovered:
                client_roots.clear()
                client_roots.extend(discovered)
        requested = params.get("protocolVersion") if isinstance(params, dict) else None
        version = requested if isinstance(requested, str) and requested in SUPPORTED_VERSIONS else PROTOCOL_VERSION
        result = {
            "protocolVersion": version,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "relaymemo", "version": __version__},
        }
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    if method in {"notifications/initialized", "notifications/cancelled", "notifications/roots/list_changed"}:
        return None

    if method == "ping":
        return None if is_notification else {"jsonrpc": "2.0", "id": msg_id, "result": {}}

    if method == "tools/list":
        if is_notification:
            return None
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}

    if method == "tools/call":
        if is_notification:
            return None
        if not isinstance(params, dict) or not isinstance(params.get("name"), str):
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32602, "message": "Invalid params"}}
        result = _call_tool(
            params["name"],
            params.get("arguments"),
            default_project,
            locked=locked,
            allow_global_read=allow_global_read,
            allow_global_write=allow_global_write,
            client_roots=client_roots,
        )
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    if is_notification:
        return None
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}


def _drain_oversized_line(stream: BinaryIO, initial: bytes) -> None:
    chunk = initial
    while chunk and not chunk.endswith(b"\n"):
        chunk = stream.readline(65536)


def read_message(stream: BinaryIO) -> tuple[Any | None, str]:
    """Bounded read of one JSON-RPC message (newline-delimited JSON or Content-Length framing)."""
    while True:
        line = stream.readline(MAX_MESSAGE_BYTES + 1)
        if not line:
            return None, "jsonl"
        if len(line) > MAX_MESSAGE_BYTES:
            _drain_oversized_line(stream, line)
            raise ValueError("Message size out of bounds")
        stripped = line.strip()
        if not stripped:
            continue
        lower = stripped.lower()
        if lower.startswith(b"content-length:"):
            if len(line) > MAX_HEADER_LINE_BYTES:
                raise ValueError("Header line too long")
            try:
                length = int(stripped.split(b":", 1)[1].strip())
            except ValueError as exc:
                raise ValueError("Invalid Content-Length header") from exc
            if length < 0 or length > MAX_MESSAGE_BYTES:
                raise ValueError("Message size out of bounds")
            headers_read = 0
            while True:
                if headers_read >= MAX_HEADER_LINES:
                    raise ValueError("Too many header lines")
                header_line = stream.readline(MAX_HEADER_LINE_BYTES + 1)
                if not header_line:
                    return None, "lsp"
                if len(header_line) > MAX_HEADER_LINE_BYTES:
                    _drain_oversized_line(stream, header_line)
                    raise ValueError("Header line too long")
                headers_read += 1
                if header_line in (b"\r\n", b"\n"):
                    break
            body = stream.read(length)
            if len(body) < length:
                return None, "lsp"
            return json.loads(body.decode("utf-8")), "lsp"
        return json.loads(stripped.decode("utf-8")), "jsonl"


def write_message(stream: BinaryIO, payload: dict[str, Any], framing: str) -> None:
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if framing == "lsp":
        header = f"Content-Length: {len(encoded)}\r\n\r\n".encode("ascii")
        stream.write(header + encoded)
    else:
        stream.write(encoded + b"\n")
    stream.flush()


def serve(
    default_project: str | None = None,
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | None = None,
    *,
    locked: bool = False,
    allow_global_read: bool = False,
    allow_global_write: bool = False,
) -> int:
    in_stream = stdin or sys.stdin.buffer
    out_stream = stdout or sys.stdout.buffer
    client_roots: list[str] = []
    while True:
        try:
            message, framing = read_message(in_stream)
        except (ValueError, UnicodeError) as exc:
            error_resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            write_message(out_stream, error_resp, "jsonl")
            continue
        except KeyboardInterrupt:
            return 0
        if message is None:
            return 0
        response = handle_request(
            message,
            default_project=default_project,
            locked=locked,
            allow_global_read=allow_global_read,
            allow_global_write=allow_global_write,
            client_roots=client_roots,
        )
        if response is not None:
            write_message(out_stream, response, framing)
