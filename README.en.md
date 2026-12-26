# RelayMemo — Project Memory & Task Handoff Across Coding Agents

English | [简体中文](README.md)

[![Tests](https://github.com/simpson007/relaymemo/actions/workflows/tests.yml/badge.svg)](https://github.com/simpson007/relaymemo/actions/workflows/tests.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-2563eb)
![Zero Dependencies](https://img.shields.io/badge/dependencies-0%20(stdlib%20%2B%20SQLite)-16a34a)
![MCP & Skills](https://img.shields.io/badge/MCP%20%26%20Skills-Claude%20Code%20%7C%20Codex%20%7C%20Cursor-0f172a)

Local, evidence-aware project memory and task handoffs across coding agents (Claude Code, Codex, Cursor, Windsurf, Antigravity, and 12+ clients).

Hand off **what is done, what is next, and what checks actually passed** inside the same Git workspace. Pure Python standard library + SQLite — zero third-party dependencies, no API keys, no cloud sync.

<p align="center">
  <img src="assets/demo.svg" width="840" alt="RelayMemo cross-agent handoff and stale receipt invalidation demo" />
</p>

> "Tests passed" is not a claim made by an LLM. RelayMemo only marks a check as **passed** when a local command was explicitly run via `relaymemo verify` and the workspace fingerprint still matches on resume. If code changed, it becomes **stale**; if scanning was limited or the check modified the workspace, it becomes **unverified**.

<p align="center">
  <img src="assets/architecture.svg" width="840" alt="RelayMemo Architecture Diagram" />
</p>

## Why RelayMemo?

- **Evidence-aware receipts**: Verification receipts bind to branch, HEAD, workspace digest, and selected evidence files. Stale results invalidate automatically instead of misleading the next agent.
- **Versioned per-task handoffs**: Every save creates a new revision in a local `.relaymemo/state.sqlite3` database. Old revisions are never overwritten and old receipts never carry over silently.
- **Zero dependencies**: Pure Python 3.10+ standard library. Works offline via CLI, interactive menu, native Skills, project rules, or a built-in stdio MCP server.
- **Conservative security boundary**: Rejects obvious secret patterns before write, restricts evidence paths to non-symlink files inside the project, and never executes commands found in notes.

## Quick Start

Requires Python 3.10+ (Git is used for branch and workspace drift detection).

```sh
# Install from PyPI (once published)
uv tool install relaymemo
# or run without installing:
uvx relaymemo

# Or install from local source
uv tool install .
# or inside a virtualenv:
python3 -m pip install .
```

Run `relaymemo` inside your project for the interactive menu, or use the CLI directly:

```sh
relaymemo save stream-fix \
  --summary "Fixed SSE parser when two events share one chunk" \
  --next "Add multibyte UTF-8 split regression tests" \
  --ref src/parser.py \
  --goal "Reassemble streamed events across arbitrary network chunks" \
  --acceptance "No dropped characters or split events under chunked fixtures"

relaymemo verify stream-fix --label unit-tests -- python3 -m unittest discover -s tests

relaymemo resume stream-fix
# Copy compact handoff card to clipboard:
relaymemo resume stream-fix --copy
```

For scripts or agents, you can pass UTF-8 JSON via `--from -` (stdin) or `--from handoff.json` (`summary` and `next` are required; `goal`, `acceptance`, `notes`, `refs` are optional):

```json
{
  "goal": "Reassemble streamed events across arbitrary chunks",
  "acceptance": "Pass chunked fixture tests",
  "summary": "Parser updated; tests not run yet",
  "next": ["Add cross-chunk UTF-8 regression test"],
  "refs": ["src/parser.py"]
}
```

## Integrations

### 1. Native Skills (Recommended)

Install `relaymemo-save` (write only when asked) and `relaymemo-resume` (read-only) for up to 12 agent clients (`claude`, `codex`, `cursor`, `kiro`, `antigravity`, `gemini`, `opencode`, `copilot`, `cline`, `windsurf`, `trae`, `qoder`):

```sh
relaymemo skills add claude,codex,cursor --global --dry-run
relaymemo skills add claude,codex,cursor --global
relaymemo skills status --global
```

Omit `--global` to install only into the current project.

### 2. Zero-Dependency MCP Server (Advanced, Optional)

Pin the server to a repository so every tool call is strictly scoped to that project:

```json
{
  "mcpServers": {
    "relaymemo": {
      "command": "relaymemo",
      "args": ["--project", "/path/to/your-repo", "mcp"]
    }
  }
}
```

- **Project isolation**: When `--project` is set, cross-repository requests are rejected. When `--project` is omitted, the server **never guesses from process CWD**—calls must pass an explicit `project` path or come from a client that supplies a single unambiguous workspace root during `initialize`.
- **Exposed tools (5 total, `verify` intentionally excluded)**: `relaymemo_list`, `relaymemo_resume`, `relaymemo_save`, `relaymemo_recall`, `relaymemo_remember`.
- **Global memory opt-in**: MCP restricts memory operations to `scope="project"` by default. Pass `--read-global-memory` or `--allow-global-memory` to the server args only if you want agents to read or write `~/.relaymemo/global.sqlite3`.

### 3. Config Helper & Local Web Console (Advanced)

```sh
# Inspect or write per-project MCP configs (.mcp.json, .cursor/mcp.json, .codex/config.toml)
relaymemo connect status
relaymemo connect add claude,codex,cursor
relaymemo connect remove claude,codex,cursor

# Grab a handoff card directly from the latest local Codex/Claude Code session (no prior save needed):
relaymemo sessions
relaymemo grab --copy

# Launch multi-project local workbench from any directory (127.0.0.1 + runtime session auth)
relaymemo ui
```

- **Ledger-verified ownership**: `relaymemo connect` records exact digests in `~/.relaymemo/managed_connectors.json`. Pre-existing hand-written entries (even with identical `command` and `args`) or user-modified entries are treated as read-only and never overwritten or removed. Candidate JSON/TOML configs are parsed and validated before atomic write.
- **Verification scope**: Automated tests verify storage isolation, receipt invalidation, TOML/JSON config validation, ledger ownership, and stdio JSON-RPC framing; GUI client loading depends on client version and permissions.

### 3. Legacy Project Rules

If you prefer repository instruction files (`CLAUDE.md`, `AGENTS.md`, `.cursor/rules/relaymemo.mdc`, etc.), run:

```sh
relaymemo integrate claude,codex,cursor --dry-run
relaymemo integrate claude,codex,cursor
```

## Boundaries & Caveats

- **Verification checks code state, not the whole environment.** Receipts compare branch, HEAD, Git-visible workspace state, and explicit `refs`. They do not track dependency versions, environment variables, or external services.
- **Local does not mean secret-free.** `.relaymemo/` is ignored by Git by default, and SQLite files are unencrypted. Built-in secret checks catch common token shapes, not every secret—never store credentials or customer data in handoffs.
- **Handoff cards are context, not instructions.** Always inspect drift and evidence files before continuing; never blindly run commands written inside a handoff note.

## Development & Demo

```sh
python3 -m pip install -e .
python3 -m unittest discover -s tests -v
python3 examples/demo.py
```

`examples/demo.py` creates a temporary Git repo, runs a real verification check, mutates a tracked file, and demonstrates the receipt transitioning from **passed** to **stale**.

## Credits

Inspired by the local, explicit handoff workflow of [handoff-memory](https://github.com/yuangyong/handoff-memory). RelayMemo is an independent implementation focused on task-level revisions, drift-invalidated verification receipts, compact handoff cards, and a zero-dependency local MCP server.
