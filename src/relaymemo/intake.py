"""Validate a handoff before any local project state is created."""
from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

from .core import RelayError, checked_text, ref_path

LIMIT = 32 * 1024
OPTIONAL = {"goal", "acceptance", "notes"}
KEYS = {"summary", "next", "refs"} | OPTIONAL


def utf8_json(source: str) -> dict:
    if source == "-":
        stream = getattr(sys.stdin, "buffer", sys.stdin)
        raw = stream.read(LIMIT + 1)
        if isinstance(raw, str):
            raw = raw.encode("utf-8")
    else:
        path = Path(source).expanduser()
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > LIMIT:
            raise RelayError("交接来源应为不超过 32 KiB 的普通 JSON 文件。")
        with path.open("rb") as handle:
            raw = handle.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise RelayError("交接输入超过 32 KiB，请删减后再试。")
    try:
        body = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeError, ValueError, RecursionError) as exc:
        raise RelayError("交接应为有效的 UTF-8 JSON 对象。") from exc
    if not isinstance(body, dict) or set(body).difference(KEYS):
        raise RelayError("JSON 支持 summary、next、goal、acceptance、notes、refs 字段。")
    return body


def validate_handoff(root: Path, item: dict) -> dict:
    if not isinstance(item, dict) or set(item).difference(KEYS):
        raise RelayError("交接内容仅支持 summary、next、goal、acceptance、notes、refs 字段。")
    summary = item.get("summary")
    steps = item.get("next")
    refs = item.get("refs", [])
    if not isinstance(summary, str):
        raise RelayError("需要进展说明：使用 --summary 或在 JSON 中提供 summary 文本。")
    if not isinstance(steps, list) or not 1 <= len(steps) <= 8 or not all(isinstance(s, str) for s in steps):
        raise RelayError("需要 1–8 条下一步：使用 --next 或在 JSON 中提供 next 字符串数组。")
    if not isinstance(refs, list) or len(refs) > 12 or not all(isinstance(p, str) for p in refs):
        raise RelayError("refs 应为项目内相对文件路径数组，最多 12 条。")
    result = {"summary": checked_text(summary, "进展", 4500),
              "next": [checked_text(s, "下一步", 450) for s in steps]}
    for field, title, limit in (("goal", "目标", 800), ("acceptance", "验收条件", 1200), ("notes", "备注", 4000)):
        value = item.get(field, "")
        if value is None:
            value = ""
        if not isinstance(value, str):
            raise RelayError(f"{title}应为文本。")
        result[field] = checked_text(value, title, limit) if value else ""
    result["refs"] = sorted({ref_path(root, p) for p in refs})
    return result


def save_data(root: Path, args) -> dict:
    if args.source is not None:
        if any(value is not None for value in (args.summary, args.next, args.goal, args.acceptance, args.notes, args.ref)):
            raise RelayError("使用 --from 时，把所有交接内容放在同一个 JSON 输入中。")
        item = utf8_json(args.source)
    else:
        item = {"summary": args.summary, "next": args.next, "refs": args.ref or [],
                "goal": args.goal or "", "acceptance": args.acceptance or "", "notes": args.notes or ""}
    return validate_handoff(root, item)
