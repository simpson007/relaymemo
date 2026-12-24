"""Auto-detect coding agents and safely manage RelayMemo MCP entries.

Safety guarantees:
1. Ledger-verified ownership: An entry is only treated as `managed` if its exact
   digest is recorded in `~/.relaymemo/managed_connectors.json`. Pre-existing
   hand-written entries—even with identical `command` and `args`—are `manual`
   (read-only) and never overwritten or deleted.
2. Semantic validation before write: Candidate JSON and TOML files are parsed
   and validated (including quoted TOML table names / dotted keys) before
   touching disk, preventing duplicate table definitions or invalid configs.
3. Optimistic concurrency (`expected_sha256`): Rejects writes if the target file
   changed on disk after preview.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # pragma: no cover - Python 3.10 fallback
    tomllib = None  # type: ignore[assignment]

from .core import DIR, RelayError, stamp

TOML_START = "# >>> relaymemo >>>"
TOML_END = "# <<< relaymemo <<<"
_TOML_BLOCK_RE = re.compile(
    r"\n?" + re.escape(TOML_START) + r"\n(.*?)\n" + re.escape(TOML_END) + r"\n?",
    re.DOTALL,
)
ABSENT_SHA256 = "ABSENT"


@dataclass(frozen=True)
class ClientSpec:
    id: str
    name: str
    kind: str  # "toml" | "json"
    user_rel_config: str
    project_rel_config: str | None = None
    detect_dirs: tuple[str, ...] = ()
    detect_bins: tuple[str, ...] = ()
    detect_apps: tuple[str, ...] = ()


CLIENTS: tuple[ClientSpec, ...] = (
    ClientSpec(
        id="codex",
        name="Codex",
        kind="toml",
        user_rel_config=".codex/config.toml",
        project_rel_config=".codex/config.toml",
        detect_dirs=(".codex",),
        detect_bins=("codex",),
    ),
    ClientSpec(
        id="claude",
        name="Claude Code",
        kind="json",
        user_rel_config=".claude.json",
        project_rel_config=".mcp.json",
        detect_dirs=(".claude",),
        detect_bins=("claude",),
    ),
    ClientSpec(
        id="cursor",
        name="Cursor",
        kind="json",
        user_rel_config=".cursor/mcp.json",
        project_rel_config=".cursor/mcp.json",
        detect_dirs=(".cursor",),
        detect_bins=("cursor",),
        detect_apps=("/Applications/Cursor.app",),
    ),
    ClientSpec(
        id="windsurf",
        name="Windsurf",
        kind="json",
        user_rel_config=".codeium/windsurf/mcp_config.json",
        project_rel_config=None,
        detect_dirs=(".codeium/windsurf",),
        detect_bins=("windsurf",),
        detect_apps=("/Applications/Windsurf.app",),
    ),
    ClientSpec(
        id="antigravity",
        name="Antigravity",
        kind="json",
        user_rel_config=".gemini/antigravity/mcp_config.json",
        project_rel_config=None,
        detect_dirs=(".gemini/antigravity",),
    ),
    ClientSpec(
        id="gemini",
        name="Gemini CLI",
        kind="json",
        user_rel_config=".gemini/settings.json",
        project_rel_config=".gemini/settings.json",
        detect_dirs=(".gemini",),
        detect_bins=("gemini",),
    ),
)

CLIENT_MAP = {spec.id: spec for spec in CLIENTS}


def resolve_command() -> str:
    return shutil.which("relaymemo") or "relaymemo"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_sha256(path: Path) -> str:
    if not path.is_file():
        return ABSENT_SHA256
    return _sha256_bytes(path.read_bytes())


def _ledger_path(home: Path) -> Path:
    env_dir = os.environ.get("RELAYMEMO_GLOBAL_DIR")
    base_dir = Path(env_dir).expanduser().resolve() if env_dir and home == Path.home().resolve() else (home / DIR)
    return base_dir / "managed_connectors.json"


def _load_ledger(home: Path) -> dict[str, dict[str, Any]]:
    path = _ledger_path(home)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    entries = data.get("entries")
    return entries if isinstance(entries, dict) else {}


def _save_ledger(home: Path, entries: dict[str, dict[str, Any]]) -> None:
    path = _ledger_path(home)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    payload = json.dumps({"schema": 1, "entries": entries}, ensure_ascii=False, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=".ledger.", dir=str(path.parent))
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


def _json_entry_digest(entry: Any) -> str:
    canonical = json.dumps(entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return _sha256_bytes(canonical.encode("utf-8"))


def _toml_block_digest(body: str) -> str:
    normalized = "\n".join(line.strip() for line in body.strip().splitlines() if line.strip())
    return _sha256_bytes(normalized.encode("utf-8"))


# --- Lightweight TOML semantic helpers (supports Python 3.10+ and quoted keys) ---

def _split_toml_dotted_key(expr: str) -> list[str] | None:
    """Parse a TOML dotted key like `mcp_servers."relaymemo"` into ['mcp_servers', 'relaymemo']."""
    parts: list[str] = []
    i = 0
    n = len(expr)
    while i < n:
        while i < n and expr[i] in " \t":
            i += 1
        if i >= n:
            return None
        ch = expr[i]
        if ch == '"':
            i += 1
            buf: list[str] = []
            while i < n and expr[i] != '"':
                if expr[i] == "\\" and i + 1 < n:
                    nxt = expr[i + 1]
                    escapes = {'"': '"', "\\": "\\", "n": "\n", "t": "\t", "r": "\r"}
                    buf.append(escapes.get(nxt, nxt))
                    i += 2
                    continue
                buf.append(expr[i])
                i += 1
            if i >= n or expr[i] != '"':
                return None
            i += 1
            parts.append("".join(buf))
        elif ch == "'":
            i += 1
            start = i
            while i < n and expr[i] != "'":
                i += 1
            if i >= n or expr[i] != "'":
                return None
            parts.append(expr[start:i])
            i += 1
        else:
            start = i
            while i < n and (expr[i].isalnum() or expr[i] in "_-"):
                i += 1
            if start == i:
                return None
            parts.append(expr[start:i])
        while i < n and expr[i] in " \t":
            i += 1
        if i < n:
            if expr[i] != ".":
                return None
            i += 1
            if i >= n:
                return None
    return parts if parts else None


def _strip_toml_comment(line: str) -> str:
    in_quote: str | None = None
    escaped = False
    for idx, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if in_quote == '"' and ch == "\\":
            escaped = True
            continue
        if in_quote is not None:
            if ch == in_quote:
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
            continue
        if ch == "#":
            return line[:idx]
    return line


def _fallback_parse_toml_check(raw: str) -> tuple[bool, bool]:
    """Fallback for Python 3.10 when `tomllib` is unavailable.

    Returns (is_valid, has_mcp_servers_relaymemo).
    Checks duplicate table headers, balanced quotes/brackets in headers & assignments,
    and semantic presence of `mcp_servers.relaymemo` regardless of quoting style.
    """
    seen_tables: set[tuple[str, ...]] = set()
    seen_keys: set[tuple[str, ...]] = set()
    current_table: tuple[str, ...] = ()
    has_target = False
    in_multiline: str | None = None

    for raw_line in raw.splitlines():
        if in_multiline is not None:
            if in_multiline in raw_line:
                in_multiline = None
            continue
        for delim in ('"""', "'''"):
            if raw_line.count(delim) % 2 == 1:
                in_multiline = delim
                break
        if in_multiline is not None:
            continue

        line = _strip_toml_comment(raw_line).strip()
        if not line:
            continue
        if line.startswith("[[") and line.endswith("]]"):
            key_parts = _split_toml_dotted_key(line[2:-2].strip())
            if key_parts is None:
                return False, False
            current_table = tuple(key_parts)
            if current_table[:2] == ("mcp_servers", "relaymemo"):
                has_target = True
            continue
        if line.startswith("["):
            if not line.endswith("]"):
                return False, False
            key_parts = _split_toml_dotted_key(line[1:-1].strip())
            if key_parts is None:
                return False, False
            t_key = tuple(key_parts)
            if t_key in seen_tables or t_key in seen_keys:
                return False, False
            seen_tables.add(t_key)
            current_table = t_key
            if current_table[:2] == ("mcp_servers", "relaymemo"):
                has_target = True
            continue
        if "=" in line:
            lhs, rhs = line.split("=", 1)
            key_parts = _split_toml_dotted_key(lhs.strip())
            if key_parts is None or not rhs.strip():
                return False, False
            full_key = current_table + tuple(key_parts)
            if full_key in seen_keys or full_key in seen_tables:
                return False, False
            seen_keys.add(full_key)
            if full_key[:2] == ("mcp_servers", "relaymemo"):
                has_target = True
    if in_multiline is not None:
        return False, False
    return True, has_target


def parse_and_check_toml(raw: str) -> tuple[bool, bool, str | None]:
    """Return (is_valid, has_relaymemo_server, error_message)."""
    if tomllib is not None:
        try:
            data = tomllib.loads(raw)
        except Exception as exc:
            return False, False, str(exc)
        servers = data.get("mcp_servers")
        has_entry = isinstance(servers, dict) and "relaymemo" in servers
        return True, has_entry, None
    valid, has_entry = _fallback_parse_toml_check(raw)
    return valid, has_entry, (None if valid else "TOML 语法或重复表定义无效")


def _config_path(spec: ClientSpec, *, target_scope: str, home: Path, project_root: Path | None) -> Path:
    if target_scope == "project":
        if not spec.project_rel_config:
            raise RelayError(f"{spec.name} 不支持项目级 MCP 配置文件，请改用用户级接入。")
        if project_root is None:
            raise RelayError("项目级接入需要指定当前项目目录。")
        return project_root / spec.project_rel_config
    if target_scope == "user":
        return home / spec.user_rel_config
    raise RelayError("target_scope 仅支持 'project' 或 'user'。")


def _is_detected(spec: ClientSpec, home: Path, *, check_system: bool) -> bool:
    if (home / spec.user_rel_config).exists():
        return True
    for rel in spec.detect_dirs:
        if (home / rel).exists():
            return True
    if check_system:
        for binary in spec.detect_bins:
            if shutil.which(binary):
                return True
        for app in spec.detect_apps:
            if Path(app).exists():
                return True
    return False


def _read_connection_state(
    spec: ClientSpec,
    cfg: Path,
    ledger: dict[str, dict[str, Any]],
) -> tuple[bool, bool, str, str | None]:
    """Return (connected, managed, ownership, note).

    ownership: 'none' | 'managed' | 'manual' | 'modified' | 'invalid'
    """
    if not cfg.is_file():
        return False, False, "none", None
    try:
        raw = cfg.read_text(encoding="utf-8")
    except OSError as exc:
        return False, False, "invalid", f"无法读取配置：{exc}"

    cfg_key = str(cfg.resolve())
    record = ledger.get(cfg_key)

    if spec.kind == "toml":
        valid, has_entry, err = parse_and_check_toml(raw)
        if not valid:
            return False, False, "invalid", f"现有 TOML 配置无法解析（{err}），只读保护"
        match = _TOML_BLOCK_RE.search(raw)
        if not has_entry and not match:
            return False, False, "none", None
        if match and record is not None:
            # Verify no second definition exists outside the block and digest matches ledger
            without_block = _TOML_BLOCK_RE.sub("\n", raw)
            valid_without, still_has, _ = parse_and_check_toml(without_block)
            if valid_without and not still_has and _toml_block_digest(match.group(1)) == record.get("entry_sha256"):
                return True, True, "managed", None
            return True, False, "modified", "RelayMemo 配置在写入后已被手动改动，只读保护"
        return True, False, "manual", "检测到非本工具登记的同名配置（只读保护，不自动覆盖或删除）"

    stripped = raw.strip()
    if not stripped:
        return False, False, "none", None
    try:
        data = json.loads(stripped)
    except ValueError:
        return False, False, "invalid", "配置文件不是有效 JSON，请先手动修复"
    if not isinstance(data, dict):
        return False, False, "invalid", "配置文件顶层不是 JSON 对象"
    servers = data.get("mcpServers")
    if isinstance(servers, dict) and "relaymemo" in servers:
        if record is not None and _json_entry_digest(servers["relaymemo"]) == record.get("entry_sha256"):
            return True, True, "managed", None
        if record is not None:
            return True, False, "modified", "RelayMemo 配置在写入后已被手动改动，只读保护"
        return True, False, "manual", "检测到非本工具登记的同名配置（只读保护，不自动覆盖或删除）"
    return False, False, "none", None


def inspect_all(
    *,
    home: Path | None = None,
    project_root: Path | None = None,
    target_scope: str = "project",
    check_system: bool | None = None,
) -> list[dict[str, Any]]:
    base = (home or Path.home()).expanduser().resolve()
    proj = project_root.expanduser().resolve() if project_root is not None else None
    sys_check = (home is None) if check_system is None else check_system
    ledger = _load_ledger(base)
    results: list[dict[str, Any]] = []
    for spec in CLIENTS:
        effective_scope = target_scope
        supports_project = spec.project_rel_config is not None
        if target_scope == "project" and (not supports_project or proj is None):
            effective_scope = "user"
        cfg = _config_path(spec, target_scope=effective_scope, home=base, project_root=proj)
        detected = _is_detected(spec, base, check_system=sys_check)
        connected, managed, ownership, note = _read_connection_state(spec, cfg, ledger)
        results.append(
            {
                "id": spec.id,
                "name": spec.name,
                "kind": spec.kind,
                "target_scope": effective_scope,
                "supports_project_scope": supports_project,
                "config_path": str(cfg),
                "file_sha256": file_sha256(cfg),
                "detected": detected,
                "connected": connected,
                "managed": managed,
                "ownership": ownership,
                "note": note,
            }
        )
    return results


def _unique_backup_path(path: Path) -> Path:
    stamp_str = datetime.now().strftime("%Y%m%d-%H%M%S")
    base = path.with_name(f"{path.name}.relaymemo.{stamp_str}.bak")
    if not base.exists():
        return base
    for idx in range(1, 1000):
        candidate = path.with_name(f"{path.name}.relaymemo.{stamp_str}.{idx}.bak")
        if not candidate.exists():
            return candidate
    raise RelayError("无法创建唯一备份文件名。")


def _atomic_write(path: Path, content: str) -> Path | None:
    if path.is_file():
        existing = path.read_text(encoding="utf-8")
        if existing == content:
            return None
    path.parent.mkdir(parents=True, exist_ok=True)
    backup: Path | None = None
    if path.is_file():
        backup = _unique_backup_path(path)
        shutil.copy2(path, backup)
    fd, tmp_name = tempfile.mkstemp(prefix=".relaymemo.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return backup


def _toml_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _build_args(
    *,
    locked_project: Path | None,
    allow_global_read: bool = False,
    allow_global_write: bool = False,
) -> list[str]:
    args: list[str] = []
    if locked_project is not None:
        args.extend(["--project", str(locked_project)])
    args.append("mcp")
    if allow_global_write:
        args.append("--allow-global-memory")
    elif allow_global_read:
        args.append("--read-global-memory")
    return args


def _toml_block_body(command: str, args: list[str]) -> str:
    args_str = ", ".join(f'"{_toml_escape(a)}"' for a in args)
    return (
        "[mcp_servers.relaymemo]\n"
        f'command = "{_toml_escape(command)}"\n'
        f"args = [{args_str}]"
    )


def _toml_block(command: str, args: list[str]) -> str:
    return f"{TOML_START}\n{_toml_block_body(command, args)}\n{TOML_END}\n"


def _resolve_target(
    spec: ClientSpec,
    *,
    target_scope: str,
    home: Path,
    project_root: Path | None,
    pin_project: bool,
) -> tuple[Path, Path | None, str]:
    """Return (config_path, locked_project_for_args, effective_scope)."""
    proj = project_root.expanduser().resolve() if project_root is not None else None
    if target_scope == "project":
        if spec.project_rel_config is not None:
            if proj is None:
                raise RelayError("项目级接入需要提供当前项目目录。")
            cfg = _config_path(spec, target_scope="project", home=home, project_root=proj)
            return cfg, proj, "project"
        # Client has no per-repo config file; fall back to user config pinned to current project
        if proj is None:
            raise RelayError(f"{spec.name} 需要指定要绑定的项目目录。")
        cfg = _config_path(spec, target_scope="user", home=home, project_root=proj)
        return cfg, proj, "user"

    if target_scope == "user":
        cfg = _config_path(spec, target_scope="user", home=home, project_root=proj)
        locked = proj if (pin_project and proj is not None) else None
        return cfg, locked, "user"

    raise RelayError("target_scope 仅支持 'project' 或 'user'。")


def preview_change(
    client_id: str,
    action: str,
    *,
    home: Path | None = None,
    project_root: Path | None = None,
    target_scope: str = "project",
    pin_project: bool = True,
    command: str | None = None,
    allow_global_read: bool = False,
    allow_global_write: bool = False,
) -> dict[str, Any]:
    spec = CLIENT_MAP.get(client_id)
    if spec is None:
        raise RelayError(f"不支持的客户端：{client_id}")
    if action not in {"connect", "disconnect"}:
        raise RelayError("action 仅支持 connect 或 disconnect。")
    base = (home or Path.home()).expanduser().resolve()
    cfg, locked_proj, effective_scope = _resolve_target(
        spec, target_scope=target_scope, home=base, project_root=project_root, pin_project=pin_project
    )
    cmd = command or resolve_command()
    ledger = _load_ledger(base)
    connected, managed, ownership, note = _read_connection_state(spec, cfg, ledger)
    args = _build_args(
        locked_project=locked_proj,
        allow_global_read=allow_global_read,
        allow_global_write=allow_global_write,
    )
    snippet = _toml_block(cmd, args) if spec.kind == "toml" else json.dumps(
        {"mcpServers": {"relaymemo": {"command": cmd, "args": args}}},
        ensure_ascii=False,
        indent=2,
    )
    return {
        "id": spec.id,
        "name": spec.name,
        "action": action,
        "target_scope": effective_scope,
        "pinned_project": str(locked_proj) if locked_proj else None,
        "config_path": str(cfg),
        "file_sha256": file_sha256(cfg),
        "connected": connected,
        "managed": managed,
        "ownership": ownership,
        "note": note,
        "snippet": snippet,
    }


def _verify_expected_sha(cfg: Path, expected_sha256: str | None) -> None:
    if expected_sha256 is None:
        return
    current = file_sha256(cfg)
    if current != expected_sha256:
        raise RelayError("目标配置文件在预览后已被外部修改，请重新预览确认后再执行。")


def connect_client(
    client_id: str,
    *,
    home: Path | None = None,
    project_root: Path | None = None,
    target_scope: str = "project",
    pin_project: bool = True,
    command: str | None = None,
    project: str | None = None,
    allow_global_read: bool = False,
    allow_global_write: bool = False,
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    spec = CLIENT_MAP.get(client_id)
    if spec is None:
        raise RelayError(f"不支持的客户端：{client_id}（可选：{', '.join(CLIENT_MAP)}）")
    base = (home or Path.home()).expanduser().resolve()
    explicit_proj = Path(project).expanduser().resolve() if project else project_root
    # Backward-compatible default: if caller didn't pass project_root and asked for user scope or default
    if explicit_proj is None and target_scope == "project":
        target_scope = "user"
        pin_project = False

    cfg, locked_proj, effective_scope = _resolve_target(
        spec, target_scope=target_scope, home=base, project_root=explicit_proj, pin_project=pin_project
    )
    _verify_expected_sha(cfg, expected_sha256)

    cmd = command or resolve_command()
    ledger = _load_ledger(base)
    connected, managed, ownership, note = _read_connection_state(spec, cfg, ledger)
    if ownership in {"manual", "modified"}:
        raise RelayError(
            f"{cfg} 中已存在非本工具登记或已被手动修改的 relaymemo 配置，为保护你的配置已拒绝覆盖。"
        )
    if ownership == "invalid":
        raise RelayError(f"{cfg} 格式无效（{note or '解析失败'}），已取消写入以防破坏原配置。")

    args = _build_args(
        locked_project=locked_proj,
        allow_global_read=allow_global_read,
        allow_global_write=allow_global_write,
    )
    cfg_key = str(cfg.resolve()) if cfg.exists() else str(cfg.parent.resolve() / cfg.name) if cfg.parent.exists() else str(cfg)

    if spec.kind == "toml":
        existing = cfg.read_text(encoding="utf-8") if cfg.is_file() else ""
        body = _toml_block_body(cmd, args)
        block = f"{TOML_START}\n{body}\n{TOML_END}\n"
        if connected and managed and _TOML_BLOCK_RE.search(existing):
            updated = _TOML_BLOCK_RE.sub("\n" + block, existing).lstrip("\n")
        else:
            sep = "" if (not existing or existing.endswith("\n\n")) else ("\n" if existing.endswith("\n") else "\n\n")
            updated = existing + sep + block
        valid_after, has_after, err_after = parse_and_check_toml(updated)
        if not valid_after or not has_after:
            raise RelayError(f"生成的候选 TOML 未通过语法校验（{err_after or '缺少目标表'}），未修改原文件。")
        entry_digest = _toml_block_digest(body)
        if cfg.is_file() and updated == existing and ledger.get(cfg_key, {}).get("entry_sha256") == entry_digest:
            return {
                "id": spec.id,
                "name": spec.name,
                "target_scope": effective_scope,
                "pinned_project": str(locked_proj) if locked_proj else None,
                "config_path": str(cfg),
                "connected": True,
                "changed": False,
                "backup_path": None,
                "command": cmd,
            }
        backup = _atomic_write(cfg, updated)
        changed = (backup is not None) or (existing == "")
    else:
        existing_raw = cfg.read_text(encoding="utf-8") if cfg.is_file() else ""
        data: dict[str, Any] = json.loads(existing_raw) if existing_raw.strip() else {}
        servers = data.get("mcpServers")
        if servers is None:
            servers = {}
            data["mcpServers"] = servers
        elif not isinstance(servers, dict):
            raise RelayError(f"{cfg} 中的 mcpServers 不是对象，已取消写入。")
        desired = {"command": cmd, "args": args}
        entry_digest = _json_entry_digest(desired)
        if connected and managed and servers.get("relaymemo") == desired:
            return {
                "id": spec.id,
                "name": spec.name,
                "target_scope": effective_scope,
                "pinned_project": str(locked_proj) if locked_proj else None,
                "config_path": str(cfg),
                "connected": True,
                "changed": False,
                "backup_path": None,
                "command": cmd,
            }
        servers["relaymemo"] = desired
        updated = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        # Validate candidate JSON before touching disk
        json.loads(updated)
        backup = _atomic_write(cfg, updated)
        changed = updated != existing_raw

    resolved_key = str(cfg.resolve())
    ledger[resolved_key] = {
        "client_id": spec.id,
        "config_path": resolved_key,
        "target_scope": effective_scope,
        "pinned_project": str(locked_proj) if locked_proj else None,
        "entry_sha256": entry_digest,
        "updated_at": stamp(),
    }
    _save_ledger(base, ledger)

    return {
        "id": spec.id,
        "name": spec.name,
        "target_scope": effective_scope,
        "pinned_project": str(locked_proj) if locked_proj else None,
        "config_path": str(cfg),
        "connected": True,
        "changed": changed,
        "backup_path": str(backup) if backup else None,
        "command": cmd,
    }


def disconnect_client(
    client_id: str,
    *,
    home: Path | None = None,
    project_root: Path | None = None,
    target_scope: str = "project",
    expected_sha256: str | None = None,
) -> dict[str, Any]:
    spec = CLIENT_MAP.get(client_id)
    if spec is None:
        raise RelayError(f"不支持的客户端：{client_id}（可选：{', '.join(CLIENT_MAP)}）")
    base = (home or Path.home()).expanduser().resolve()
    if project_root is None and target_scope == "project":
        target_scope = "user"
    effective_scope = "user" if (target_scope == "project" and spec.project_rel_config is None) else target_scope
    proj = project_root.expanduser().resolve() if project_root is not None else None
    cfg = _config_path(spec, target_scope=effective_scope, home=base, project_root=proj)
    _verify_expected_sha(cfg, expected_sha256)

    if not cfg.is_file():
        return {"id": spec.id, "name": spec.name, "config_path": str(cfg), "connected": False, "changed": False, "backup_path": None}

    ledger = _load_ledger(base)
    connected, managed, ownership, note = _read_connection_state(spec, cfg, ledger)
    if ownership in {"manual", "modified"}:
        raise RelayError(
            f"{cfg} 中的 relaymemo 配置非本工具创建或已被用户修改，请手动移除以防误删你的配置。"
        )
    if ownership == "invalid":
        raise RelayError(f"{cfg} 格式无效（{note or '解析失败'}），已取消修改。")
    if not connected or not managed:
        return {"id": spec.id, "name": spec.name, "config_path": str(cfg), "connected": False, "changed": False, "backup_path": None}

    resolved_key = str(cfg.resolve())

    if spec.kind == "toml":
        existing = cfg.read_text(encoding="utf-8")
        cleaned = _TOML_BLOCK_RE.sub("\n", existing).strip()
        updated = (cleaned + "\n") if cleaned else ""
        if updated:
            valid_after, has_after, err_after = parse_and_check_toml(updated)
            if not valid_after or has_after:
                raise RelayError(f"移除后的候选 TOML 校验未通过（{err_after or '仍残留同名项'}），未修改原文件。")
        backup = _atomic_write(cfg, updated)
    else:
        data = json.loads(cfg.read_text(encoding="utf-8"))
        data["mcpServers"].pop("relaymemo", None)
        updated = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
        json.loads(updated)
        backup = _atomic_write(cfg, updated)

    ledger.pop(resolved_key, None)
    _save_ledger(base, ledger)

    return {
        "id": spec.id,
        "name": spec.name,
        "target_scope": effective_scope,
        "config_path": str(cfg),
        "connected": False,
        "changed": True,
        "backup_path": str(backup) if backup else None,
    }
