"""Zero-dependency local multi-project web workbench for RelayMemo (127.0.0.1 + runtime session auth)."""
from __future__ import annotations

import html
import http.cookies
import json
import secrets
import sqlite3
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import __version__, adapters, connector, memory, registry, sessions, skills
from .core import DIR, RelayError, db, latest_tasks, require_slug, save_note, snapshot
from .intake import validate_handoff

MAX_BODY_BYTES = 64 * 1024
SESSION_COOKIE_NAME = "relaymemo_session"

HTML_TEMPLATE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<meta name="relaymemo-token" content="__RELAYMEMO_TOKEN__" />
<title>RelayMemo · 多 Agent 记忆与接力工作台</title>
<style>
  :root {
    --bg: #f6f7f9;
    --sidebar: #111827;
    --sidebar-hover: #1f2937;
    --sidebar-active: #2563eb;
    --sidebar-text: #e5e7eb;
    --sidebar-muted: #9ca3af;
    --panel: #ffffff;
    --border: #e5e7eb;
    --text: #111827;
    --muted: #6b7280;
    --accent: #111827;
    --accent-soft: #eef2ff;
    --accent-text: #1d4ed8;
    --global-bg: #f5f3ff; --global-fg: #6d28d9; --global-bd: #ddd6fe;
    --ok-bg: #ecfdf5; --ok-fg: #047857;
    --warn-bg: #fffbeb; --warn-fg: #b45309;
    --err-bg: #fef2f2; --err-fg: #b91c1c;
    --radius: 10px;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC", "Microsoft YaHei", sans-serif;
    background: var(--bg); color: var(--text); line-height: 1.5;
    display: flex; min-height: 100vh;
  }

  /* Left App Sidebar */
  aside.sidebar {
    width: 268px; flex-shrink: 0; background: var(--sidebar); color: var(--sidebar-text);
    display: flex; flex-direction: column; height: 100vh; position: sticky; top: 0;
    border-right: 1px solid #1f2937;
  }
  .sb-head { padding: 18px 16px 12px; display: flex; align-items: baseline; justify-content: space-between; }
  .sb-head h1 { margin: 0; font-size: 17px; font-weight: 700; color: #fff; letter-spacing: -0.01em; }
  .sb-head .ver { font-size: 11px; color: var(--sidebar-muted); background: #1f2937; padding: 2px 7px; border-radius: 99px; }
  .sb-actions { padding: 0 12px 12px; display: flex; gap: 6px; }
  .sb-btn {
    flex: 1; border: 1px solid #374151; background: #1f2937; color: #f9fafb;
    padding: 8px 10px; border-radius: 8px; font-size: 12px; font-weight: 600; cursor: pointer;
    text-align: center;
  }
  .sb-btn:hover { background: #374151; }
  .sb-btn.primary { background: #2563eb; border-color: #2563eb; }
  .sb-btn.primary:hover { background: #1d4ed8; }
  .sb-btn.icon { flex: 0 0 auto; padding: 8px 10px; font-weight: 500; }

  .sb-section { padding: 8px 14px 4px; font-size: 11px; color: var(--sidebar-muted); text-transform: uppercase; letter-spacing: 0.04em; }
  .sb-list { flex: 1; overflow-y: auto; padding: 4px 8px 16px; display: flex; flex-direction: column; gap: 4px; }
  .sb-item {
    display: flex; align-items: center; justify-content: space-between; gap: 8px;
    padding: 9px 10px; border-radius: 8px; cursor: pointer; color: var(--sidebar-text);
    transition: background .12s;
  }
  .sb-item:hover { background: var(--sidebar-hover); }
  .sb-item.active { background: var(--sidebar-active); color: #fff; }
  .sb-item-main { min-width: 0; flex: 1; }
  .sb-item-name { font-size: 13px; font-weight: 600; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .sb-item-sub { font-size: 11px; color: var(--sidebar-muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; margin-top: 2px; }
  .sb-item.active .sb-item-sub { color: #dbeafe; }
  .sb-rm {
    border: none; background: transparent; color: var(--sidebar-muted); cursor: pointer;
    font-size: 14px; line-height: 1; padding: 2px 5px; border-radius: 4px; opacity: 0;
  }
  .sb-item:hover .sb-rm { opacity: 1; }
  .sb-rm:hover { background: rgba(255,255,255,0.14); color: #fff; }

  /* Right Main Area */
  .workspace { flex: 1; min-width: 0; display: flex; flex-direction: column; }
  header.topbar {
    background: var(--panel); border-bottom: 1px solid var(--border);
    padding: 14px 24px; display: flex; align-items: center; justify-content: space-between; gap: 12px 16px;
    flex-wrap: wrap; position: sticky; top: 0; z-index: 10;
  }
  .top-title { display: flex; flex-direction: column; gap: 2px; min-width: 0; flex: 1 1 240px; }
  .top-title h2 { margin: 0; font-size: 16px; font-weight: 700; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .top-path { font-size: 12px; color: var(--muted); font-family: ui-monospace, SFMono-Regular, Menlo, monospace; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .meta { font-size: 12px; color: var(--muted); display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
  .pill { padding: 2px 8px; border-radius: 99px; font-size: 12px; font-weight: 500; border: 1px solid var(--border); background: var(--bg); }
  .pill.ok { background: var(--ok-bg); color: var(--ok-fg); border-color: #a7f3d0; }
  .pill.warn { background: var(--warn-bg); color: var(--warn-fg); border-color: #fde68a; }
  .pill.err { background: var(--err-bg); color: var(--err-fg); border-color: #fecaca; }
  .pill.global { background: var(--global-bg); color: var(--global-fg); border-color: var(--global-bd); }

  nav.tabs {
    padding: 0 24px; background: var(--panel); border-bottom: 1px solid var(--border);
    display: flex; gap: 8px;
  }
  nav.tabs button {
    background: none; border: none; border-bottom: 2px solid transparent;
    padding: 10px 14px; font-size: 13px; font-weight: 500; color: var(--muted); cursor: pointer;
  }
  nav.tabs button.active { color: var(--text); border-bottom-color: var(--accent); font-weight: 600; }

  main { padding: 20px 24px 48px; max-width: 1160px; width: 100%; }
  .hidden { display: none !important; }

  .toolbar { display: flex; gap: 10px; flex-wrap: wrap; align-items: center; justify-content: space-between; margin-bottom: 14px; }
  .toolbar-left { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; flex: 1; }
  input[type="text"], textarea, select {
    border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px; font-size: 13px;
    background: var(--panel); color: var(--text); font-family: inherit;
  }
  input[type="text"]:focus, textarea:focus, select:focus { outline: 2px solid #cbd5e1; border-color: #94a3b8; }
  input:disabled { background: #f3f4f6; color: var(--muted); }
  .search { min-width: 220px; flex: 1; max-width: 320px; }

  .btn {
    border: 1px solid var(--border); background: var(--panel); color: var(--text);
    padding: 7px 12px; border-radius: 8px; font-size: 13px; font-weight: 500; cursor: pointer;
  }
  .btn:hover:not(:disabled) { background: #f3f4f6; }
  .btn:disabled { opacity: 0.45; cursor: not-allowed; }
  .btn.primary { background: var(--accent); color: #fff; border-color: var(--accent); }
  .btn.primary:hover:not(:disabled) { background: #1f2937; }
  .btn.danger { color: var(--err-fg); border-color: #fecaca; }
  .btn.danger:hover:not(:disabled) { background: var(--err-bg); }
  .btn.sm { padding: 4px 10px; font-size: 12px; }

  .chip-group { display: flex; gap: 6px; flex-wrap: wrap; }
  .chip {
    border: 1px solid var(--border); background: var(--panel); color: var(--muted);
    padding: 5px 10px; border-radius: 99px; font-size: 12px; cursor: pointer;
  }
  .chip.active { background: var(--accent); color: #fff; border-color: var(--accent); }

  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 14px; }
  .card {
    background: var(--panel); border: 1px solid var(--border); border-radius: var(--radius);
    padding: 16px; display: flex; flex-direction: column; gap: 10px; min-width: 0; overflow: hidden;
  }
  .card.dim { opacity: 0.72; }
  .card-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }
  .card-title { margin: 0; font-size: 15px; font-weight: 600; word-break: break-word; }
  .card-content { margin: 0; font-size: 13px; color: #374151; white-space: pre-wrap; word-break: break-word; }
  .card-meta { font-size: 12px; color: var(--muted); display: flex; flex-wrap: wrap; gap: 8px; align-items: center; min-width: 0; }
  .card-meta code { overflow-wrap: anywhere; word-break: break-all; white-space: normal; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11.5px; color: #4b5563; }
  .guide-box { background: var(--panel); border: 1px solid var(--border); border-radius: var(--radius); padding: 18px 20px; }
  .guide-title { margin: 0 0 12px; font-size: 14px; font-weight: 700; color: var(--text); }
  .guide-steps { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 12px; }
  .guide-step { background: var(--bg); border: 1px solid var(--border); border-radius: 8px; padding: 12px; display: flex; flex-direction: column; gap: 8px; }
  .guide-step-num { font-size: 12px; font-weight: 700; color: var(--accent-text); }
  .guide-quote { font-size: 12px; color: #374151; background: var(--panel); border: 1px solid var(--border); border-radius: 6px; padding: 8px; line-height: 1.45; }
  .sess-box { background: var(--panel); border: 1px solid var(--border); border-radius: var(--radius); padding: 14px 16px; margin-bottom: 16px; }
  .sess-head { display: flex; justify-content: space-between; align-items: center; gap: 8px; margin-bottom: 10px; }
  .sess-list { display: flex; flex-direction: column; gap: 8px; }
  .sess-row { display: flex; justify-content: space-between; align-items: center; gap: 12px; padding: 10px 12px; background: var(--bg); border: 1px solid var(--border); border-radius: 8px; flex-wrap: wrap; }
  .sess-info { min-width: 0; flex: 1 1 260px; }
  .sess-title { font-size: 13px; font-weight: 600; color: var(--text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .sess-meta { font-size: 11.5px; color: var(--muted); display: flex; gap: 8px; align-items: center; margin-top: 3px; flex-wrap: wrap; }
  .sess-acts { display: flex; gap: 6px; flex-shrink: 0; }
  .card-actions { display: flex; gap: 6px; justify-content: flex-end; margin-top: auto; padding-top: 8px; border-top: 1px solid #f3f4f6; }
  .tag { font-size: 11px; padding: 2px 7px; border-radius: 6px; background: var(--accent-soft); color: var(--accent-text); }
  .ref-item { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11px; padding: 2px 6px; border-radius: 5px; background: #f3f4f6; }
  .ref-item.stale { background: var(--warn-bg); color: var(--warn-fg); }

  .pager { display: flex; align-items: center; justify-content: center; gap: 12px; margin-top: 18px; font-size: 13px; color: var(--muted); }
  .notice { padding: 8px 10px; border-radius: 8px; font-size: 12px; background: var(--warn-bg); color: var(--warn-fg); border: 1px solid #fde68a; margin-bottom: 12px; }

  .split { display: grid; grid-template-columns: 260px 1fr; gap: 16px; }
  @media (max-width: 900px) {
    body { flex-direction: column; }
    aside.sidebar { width: 100%; height: auto; position: static; }
    .split { grid-template-columns: 1fr; }
  }
  .list-panel { background: var(--panel); border: 1px solid var(--border); border-radius: var(--radius); overflow: hidden; }
  .task-item {
    padding: 12px 14px; border-bottom: 1px solid var(--border); cursor: pointer;
    display: flex; flex-direction: column; gap: 4px;
  }
  .task-item:last-child { border-bottom: none; }
  .task-item:hover { background: #f9fafb; }
  .task-item.active { background: #f3f4f6; border-left: 3px solid var(--accent); }
  .task-name { font-weight: 600; font-size: 14px; }
  .task-sub { font-size: 12px; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

  pre.code {
    background: #0f172a; color: #e2e8f0; padding: 14px; border-radius: 8px;
    font-size: 12px; overflow-x: auto; white-space: pre-wrap; word-break: break-word; margin: 8px 0 0;
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  }
  .empty {
    background: var(--panel); border: 1px dashed var(--border); border-radius: var(--radius);
    padding: 36px 20px; text-align: center; color: var(--muted); font-size: 14px;
  }
  details.manual { margin-top: 18px; background: var(--panel); border: 1px solid var(--border); border-radius: var(--radius); padding: 12px 16px; }
  details.manual summary { cursor: pointer; font-size: 13px; font-weight: 600; color: var(--muted); }

  dialog {
    border: 1px solid var(--border); border-radius: 12px; padding: 20px; width: min(560px, 92vw);
    box-shadow: 0 20px 50px rgba(0,0,0,0.16);
  }
  dialog::backdrop { background: rgba(15,23,42,0.45); }
  .form-row { display: flex; flex-direction: column; gap: 5px; margin-bottom: 12px; }
  .form-row label { font-size: 12px; font-weight: 600; color: #374151; }
  .form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
  .toast {
    position: fixed; bottom: 20px; right: 20px; background: #111827; color: #fff;
    padding: 10px 14px; border-radius: 8px; font-size: 13px; opacity: 0; transition: opacity .2s;
    pointer-events: none; z-index: 99;
  }
  .toast.show { opacity: 1; }
</style>
</head>
<body>
<aside class="sidebar">
  <div class="sb-head">
    <h1>RelayMemo</h1>
    <span class="ver" id="version">v0.7</span>
  </div>
  <div class="sb-actions">
    <button class="sb-btn primary" id="btn-pick-folder">+ 选择本地目录</button>
    <button class="sb-btn icon" id="btn-add-path" title="手动粘贴项目路径">粘贴</button>
  </div>
  <div class="sb-section">全局</div>
  <div style="padding: 2px 8px;">
    <div class="sb-item" id="nav-global-mem">
      <div class="sb-item-main">
        <div class="sb-item-name">跨项目公用记忆</div>
        <div class="sb-item-sub" id="sb-global-sub">~/.relaymemo/global.sqlite3</div>
      </div>
    </div>
  </div>
  <div class="sb-section">已添加项目</div>
  <div class="sb-list" id="project-list"></div>
</aside>

<div class="workspace">
  <header class="topbar">
    <div class="top-title">
      <h2 id="top-name">正在加载工作台…</h2>
      <div class="top-path" id="top-path"></div>
    </div>
    <div class="meta" id="project-meta"></div>
  </header>

  <nav class="tabs" id="project-tabs">
    <button class="active" data-tab="handoffs">任务接力与凭据</button>
    <button data-tab="memories">项目与公用记忆</button>
    <button data-tab="connect">客户端 MCP 配置</button>
  </nav>

  <main>
    <!-- EMPTY STATE WHEN NO PROJECT SELECTED -->
    <section id="tab-welcome" class="hidden">
      <div class="empty">
        <h3 style="margin:0 0 8px;color:var(--text);">还没有添加本地项目</h3>
        <p style="margin:0 0 16px;">点击左侧「+ 选择本地目录」把你的代码仓库加入工作台，即可集中管理跨 Agent 记忆、任务接力与 MCP 配置。</p>
        <button class="btn primary" onclick="document.getElementById('btn-pick-folder').click()">+ 选择本地项目目录</button>
      </div>
    </section>

    <!-- TAB 1: HANDOFFS -->
    <section id="tab-handoffs" class="hidden">
      <div id="recent-sessions-box" class="sess-box hidden">
        <div class="sess-head">
          <div>
            <strong style="font-size:14px;">最近本地会话（无需提前保存 · 1 秒接力）</strong>
            <span style="font-size:12px;color:var(--muted);margin-left:8px;">自动识别当前项目的 Codex / Claude Code 本地会话，限流或换工具时直接捞取现场</span>
          </div>
          <button class="btn sm" id="btn-refresh-sessions">刷新会话</button>
        </div>
        <div id="recent-sessions-list" class="sess-list"></div>
      </div>
      <div class="toolbar">
        <div class="toolbar-left">
          <span style="font-size:13px;color:var(--muted);">当前项目接力记录保存在 <code>.relaymemo/state.sqlite3</code>（不拷贝代码）</span>
        </div>
        <button class="btn primary" id="btn-new-task">+ 保存新交接</button>
      </div>
      <div class="split">
        <div class="list-panel" id="task-list"></div>
        <div class="card" id="task-detail">
          <div class="empty">选择左侧任务查看接力卡、Git 漂移和实测验证凭据。</div>
        </div>
      </div>
    </section>

    <!-- TAB 2: MEMORIES -->
    <section id="tab-memories" class="hidden">
      <div class="toolbar">
        <div class="toolbar-left">
          <input class="search" id="mem-search" type="text" placeholder="搜索标题、正文、标签或文件路径…" />
          <div class="chip-group" id="scope-chips">
            <button class="chip active" data-scope="project">仅当前项目</button>
            <button class="chip" data-scope="global">公用记忆</button>
            <button class="chip" data-scope="all">合并查看</button>
          </div>
          <div class="chip-group" id="cat-chips">
            <button class="chip active" data-cat="">全部分类</button>
            <button class="chip" data-cat="decision">架构决策</button>
            <button class="chip" data-cat="convention">协作约定</button>
            <button class="chip" data-cat="pitfall">踩坑记录</button>
            <button class="chip" data-cat="fact">项目事实</button>
          </div>
        </div>
        <button class="btn primary" id="btn-new-mem">+ 新增记忆</button>
      </div>
      <div id="mem-list" class="grid"></div>
      <div id="mem-pager" class="pager hidden"></div>
    </section>

    <!-- TAB 3: CONNECTORS -->
    <section id="tab-connect" class="hidden">
      <div class="toolbar">
        <div class="toolbar-left">
          <div class="chip-group" id="conn-scope-chips">
            <button class="chip active" data-cscope="project">项目级配置（推荐，按仓库隔离）</button>
            <button class="chip" data-cscope="user">用户级配置（锁定当前项目）</button>
          </div>
          <span id="conn-summary" style="font-size:12px;color:var(--muted);">正在读取配置状态…</span>
        </div>
        <button class="btn" id="btn-rescan">刷新状态</button>
      </div>
      <div class="grid" id="connector-grid"></div>
      <div class="guide-box" style="margin-top:16px;">
        <div class="guide-title">接入完成后，平时直接跟 AI 对话即可（不用回网页手填）</div>
        <div class="guide-steps">
          <div class="guide-step">
            <div class="guide-step-num">换 AI 或下班前 · 让当前 AI 保存</div>
            <div class="guide-quote" id="q-save">用 RelayMemo 保存这次开发进度和下一步，再把关键决策记到项目记忆里。</div>
            <div><button class="btn sm" onclick="copyPrompt('save')">复制这句话</button></div>
          </div>
          <div class="guide-step">
            <div class="guide-step-num">打开另一个 AI 后 · 让它自动接力</div>
            <div class="guide-quote" id="q-resume">先用 RelayMemo 读取本项目的记忆和上次交接进度，核对文件变化后继续。</div>
            <div><button class="btn sm" onclick="copyPrompt('resume')">复制这句话</button></div>
          </div>
        </div>
      </div>
      <details class="manual">
        <summary>查看手动 MCP 配置片段（锁定当前选中项目）</summary>
        <div class="grid" id="manual-snippets" style="margin-top:12px;"></div>
      </details>
    </section>
  </main>
</div>

<!-- DIALOG: ADD PATH MANUALLY -->
<dialog id="dlg-add-path">
  <h3 style="margin:0 0 12px;">添加本地项目目录</h3>
  <form id="form-add-path">
    <div class="form-row">
      <label>本地目录绝对路径（自动定位 Git 根目录，仅登记路径不拷贝文件）</label>
      <input type="text" id="p-path" required placeholder="/Users/yourname/projects/my-repo" />
    </div>
    <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:12px;">
      <button type="button" class="btn" onclick="document.getElementById('dlg-add-path').close()">取消</button>
      <button type="submit" class="btn primary">添加项目</button>
    </div>
  </form>
</dialog>

<!-- DIALOG: PREVIEW CONNECTOR CHANGE -->
<dialog id="dlg-preview">
  <h3 style="margin:0 0 10px;" id="dlg-prev-title">确认修改客户端配置</h3>
  <div class="card-meta" style="margin-bottom:8px;">目标文件：<code id="dlg-prev-path"></code></div>
  <div class="notice" id="dlg-prev-desc"></div>
  <pre class="code" id="dlg-prev-snippet"></pre>
  <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:14px;">
    <button type="button" class="btn" onclick="document.getElementById('dlg-preview').close()">取消</button>
    <button type="button" class="btn primary" id="btn-confirm-preview">确认执行</button>
  </div>
</dialog>

<!-- DIALOG: MEMORY -->
<dialog id="dlg-mem">
  <h3 style="margin:0 0 14px;" id="dlg-mem-title">新增记忆</h3>
  <form id="form-mem">
    <div class="form-grid">
      <div class="form-row">
        <label>作用域</label>
        <select id="m-scope">
          <option value="project" selected>当前项目记忆（支持关联文件漂移检测）</option>
          <option value="global">跨项目公用记忆（显式开启后对其他项目可见）</option>
        </select>
      </div>
      <div class="form-row">
        <label>分类</label>
        <select id="m-category">
          <option value="decision">架构决策 (decision)</option>
          <option value="convention">协作约定 (convention)</option>
          <option value="pitfall">踩坑记录 (pitfall)</option>
          <option value="fact" selected>项目事实 (fact)</option>
        </select>
      </div>
    </div>
    <div id="global-warn" class="notice hidden">
      提示：公用记忆保存在本机用户目录，开启了公用记忆读取的项目均可查看。不要写入客户信息、凭据或单项目私密约定。
    </div>
    <div class="form-grid">
      <div class="form-row">
        <label>标题 *</label>
        <input type="text" id="m-title" required placeholder="例如：保持零第三方依赖" />
      </div>
      <div class="form-row">
        <label>来源标识</label>
        <input type="text" id="m-agent" value="user" placeholder="user / codex / claude / cursor" />
      </div>
    </div>
    <div class="form-row">
      <label>内容 *</label>
      <textarea id="m-content" rows="5" required placeholder="写清约定、决策原因或踩坑详情（自动拦截常见密钥形态）"></textarea>
    </div>
    <div class="form-grid">
      <div class="form-row">
        <label>稳定 Key（可选，复用即更新并保留旧版历史）</label>
        <input type="text" id="m-key" placeholder="如 zero-deps" />
      </div>
      <div class="form-row">
        <label>标签（逗号分隔，最多 8 个）</label>
        <input type="text" id="m-tags" placeholder="architecture, policy" />
      </div>
    </div>
    <div class="form-row">
      <label>关联文件（仅当前项目记忆支持，项目相对路径逗号分隔）</label>
      <input type="text" id="m-refs" placeholder="src/relaymemo/mcp_server.py" />
    </div>
    <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:14px;">
      <button type="button" class="btn" onclick="document.getElementById('dlg-mem').close()">取消</button>
      <button type="submit" class="btn primary">保存记忆</button>
    </div>
  </form>
</dialog>

<!-- DIALOG: TASK HANDOFF -->
<dialog id="dlg-task">
  <h3 style="margin:0 0 14px;">保存新任务交接</h3>
  <form id="form-task">
    <div class="form-row">
      <label>任务 ID（小写字母/数字/-/_）*</label>
      <input type="text" id="t-task" required placeholder="例如：stream-fix" />
    </div>
    <div class="form-row">
      <label>目标（可选）</label>
      <input type="text" id="t-goal" placeholder="这次任务要解决什么问题" />
    </div>
    <div class="form-row">
      <label>验收条件（可选）</label>
      <input type="text" id="t-acceptance" placeholder="做到什么算完成" />
    </div>
    <div class="form-row">
      <label>已完成进展与当前问题 *</label>
      <textarea id="t-summary" rows="4" required placeholder="写清已经核实完成的事实和尚未解决的问题"></textarea>
    </div>
    <div class="form-row">
      <label>下一步（每行一条，1–8 条）*</label>
      <textarea id="t-next" rows="3" required placeholder="在另一个客户端恢复并核对证据&#10;运行全量 unittest"></textarea>
    </div>
    <div class="form-row">
      <label>证据文件（项目相对路径，逗号分隔，可选）</label>
      <input type="text" id="t-refs" placeholder="src/relaymemo/connector.py" />
    </div>
    <div class="form-row">
      <label>决策 / 注意事项（可选）</label>
      <textarea id="t-notes" rows="2"></textarea>
    </div>
    <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:14px;">
      <button type="button" class="btn" onclick="document.getElementById('dlg-task').close()">取消</button>
      <button type="submit" class="btn primary">保存交接</button>
    </div>
  </form>
</dialog>

<div class="toast" id="toast"></div>

<script>
const metaToken = document.querySelector('meta[name="relaymemo-token"]')?.getAttribute('content') || '';
const urlToken = new URLSearchParams(window.location.search).get('token') || '';
const SESSION_TOKEN = metaToken || urlToken;
if (window.location.search.includes('token=')) {
  window.history.replaceState({}, document.title, window.location.pathname);
}

const CAT_LABELS = { decision: '架构决策', convention: '协作约定', pitfall: '踩坑记录', fact: '项目事实' };
const PAGE_SIZE = 20;

let projects = [];
let activeMode = 'project'; // 'project' | 'global'
let activeProjectId = '';
let activeTab = 'handoffs';
let activeScope = 'project';
let activeCategory = '';
let activeConnScope = 'project';
let activePage = 0;
let activeTask = '';
let currentMemories = [];
let currentConnectors = [];
let currentSessions = [];
let memAbort = null;
let searchTimer = null;

function toast(msg) {
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.classList.add('show');
  setTimeout(() => el.classList.remove('show'), 2800);
}

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

function pidParam(prefix = '?') {
  return activeProjectId ? `${prefix}project_id=${encodeURIComponent(activeProjectId)}` : '';
}

async function api(url, opts = {}) {
  const res = await fetch(url, {
    credentials: 'same-origin',
    headers: {
      'Content-Type': 'application/json',
      'X-RelayMemo-Token': SESSION_TOKEN,
      ...(opts.headers || {}),
    },
    ...opts,
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || '请求失败');
  return data;
}

const PROMPTS = {
  save: '用 RelayMemo 保存这次开发进度和下一步，再把关键决策记到项目记忆里。',
  resume: '先用 RelayMemo 读取本项目的记忆和上次交接进度，核对文件变化后继续。',
};

window.copyPrompt = function(kind) {
  copyText(PROMPTS[kind], '已复制话术，直接粘贴发给 AI 即可');
};

window.switchTab = function(tabName) {
  activeTab = tabName;
  document.querySelectorAll('#project-tabs button').forEach(b => b.classList.toggle('active', b.dataset.tab === tabName));
  syncViewVisibility();
};

function renderQuickGuide(emptyLabel) {
  const connectedCount = currentConnectors.filter(c => c.connected).length;
  const step1Action = connectedCount > 0
    ? `<span class="pill ok">已接入 ${connectedCount} 个客户端</span>`
    : `<button class="btn sm primary" onclick="switchTab('connect')">去接入 AI 客户端 →</button>`;
  return `
    <div class="guide-box" style="grid-column:1/-1;">
      <div class="guide-title">${esc(emptyLabel)} — 3 步让多个 AI 共享本项目记忆</div>
      <div class="guide-steps">
        <div class="guide-step">
          <div class="guide-step-num">第 1 步 · 给本项目接上 AI（只做一次）</div>
          <div style="font-size:12px;color:var(--muted);">把 Claude Code / Codex / Cursor 等客户端绑定到当前目录。</div>
          <div>${step1Action}</div>
        </div>
        <div class="guide-step">
          <div class="guide-step-num">第 2 步 · 写完代码让 AI 自己存</div>
          <div class="guide-quote">${esc(PROMPTS.save)}</div>
          <div><button class="btn sm" onclick="copyPrompt('save')">复制发给当前 AI</button></div>
        </div>
        <div class="guide-step">
          <div class="guide-step-num">第 3 步 · 换另一个 AI 自动接着干</div>
          <div class="guide-quote">${esc(PROMPTS.resume)}</div>
          <div><button class="btn sm" onclick="copyPrompt('resume')">复制发给新 AI</button></div>
        </div>
      </div>
    </div>
  `;
}

async function copyText(text, label = '已复制到剪贴板') {
  try {
    await navigator.clipboard.writeText(text);
    toast(label);
  } catch {
    toast('复制失败，请手动选中复制');
  }
}

function renderSidebar() {
  document.getElementById('nav-global-mem').classList.toggle('active', activeMode === 'global');
  const wrap = document.getElementById('project-list');
  if (!projects.length) {
    wrap.innerHTML = `<div style="padding:12px 10px;font-size:12px;color:var(--sidebar-muted);">暂无已添加项目，点上方「+ 选择本地目录」开始。</div>`;
    return;
  }
  wrap.innerHTML = projects.map(p => `
    <div class="sb-item ${activeMode === 'project' && p.id === activeProjectId ? 'active' : ''}" onclick="selectProject('${esc(p.id)}')">
      <div class="sb-item-main">
        <div class="sb-item-name" title="${esc(p.path)}">${esc(p.name)}${p.exists ? '' : ' (已缺失)'}</div>
        <div class="sb-item-sub">${p.in_git ? esc(p.branch || 'git') + ' · ' : ''}记忆 ${p.memory_count} · 任务 ${p.task_count}</div>
      </div>
      <button class="sb-rm" title="从工作台移出（不删除本地文件）" onclick="event.stopPropagation(); removeProject('${esc(p.id)}', '${esc(p.name)}')">×</button>
    </div>
  `).join('');
}

function syncViewVisibility() {
  const tabsEl = document.getElementById('project-tabs');
  const scopeChips = document.getElementById('scope-chips');
  if (activeMode === 'global') {
    tabsEl.classList.add('hidden');
    scopeChips.classList.add('hidden');
    document.getElementById('tab-welcome').classList.add('hidden');
    document.getElementById('tab-handoffs').classList.add('hidden');
    document.getElementById('tab-connect').classList.add('hidden');
    document.getElementById('tab-memories').classList.remove('hidden');
    document.getElementById('top-name').textContent = '跨项目公用记忆';
    document.getElementById('top-path').textContent = '~/.relaymemo/global.sqlite3 · 不绑定单一仓库';
    return;
  }
  if (!activeProjectId) {
    tabsEl.classList.add('hidden');
    document.getElementById('tab-welcome').classList.remove('hidden');
    document.getElementById('tab-handoffs').classList.add('hidden');
    document.getElementById('tab-memories').classList.add('hidden');
    document.getElementById('tab-connect').classList.add('hidden');
    document.getElementById('top-name').textContent = 'RelayMemo 工作台';
    document.getElementById('top-path').textContent = '请选择或添加一个本地项目目录';
    document.getElementById('project-meta').innerHTML = '';
    return;
  }
  tabsEl.classList.remove('hidden');
  scopeChips.classList.remove('hidden');
  document.getElementById('tab-welcome').classList.add('hidden');
  ['handoffs', 'memories', 'connect'].forEach(id => {
    document.getElementById('tab-' + id).classList.toggle('hidden', id !== activeTab);
  });
}

async function loadProjects(preferredId = '') {
  const data = await api('/api/projects');
  projects = data.items || [];
  document.getElementById('version').textContent = 'v' + data.version;
  document.getElementById('sb-global-sub').textContent = `共 ${data.global_memory_count} 条公用记忆`;
  if (preferredId && projects.some(p => p.id === preferredId)) {
    activeProjectId = preferredId;
  } else if (activeProjectId && projects.some(p => p.id === activeProjectId)) {
    // keep current
  } else if (data.default_project_id && projects.some(p => p.id === data.default_project_id)) {
    activeProjectId = data.default_project_id;
  } else {
    activeProjectId = projects.length ? projects[0].id : '';
  }
  renderSidebar();
}

window.selectProject = async function(pid) {
  activeMode = 'project';
  activeProjectId = pid;
  activeTask = '';
  activePage = 0;
  activeScope = 'project';
  document.querySelectorAll('#scope-chips .chip').forEach(c => c.classList.toggle('active', c.dataset.scope === 'project'));
  renderSidebar();
  syncViewVisibility();
  await refreshActiveWorkspace();
};

document.getElementById('nav-global-mem').addEventListener('click', async () => {
  activeMode = 'global';
  activeScope = 'global';
  activePage = 0;
  renderSidebar();
  syncViewVisibility();
  document.getElementById('project-meta').innerHTML = '<span class="pill global">全局视图</span>';
  await loadMemories();
});

window.removeProject = async function(pid, name) {
  if (!confirm(`从工作台列表移出项目 "${name}" 吗？（不会删除你的代码或 .relaymemo 数据）`)) return;
  try {
    await api('/api/projects/' + encodeURIComponent(pid), { method: 'DELETE' });
    if (activeProjectId === pid) activeProjectId = '';
    await loadProjects();
    syncViewVisibility();
    if (activeMode === 'project' && activeProjectId) {
      await refreshActiveWorkspace();
    }
    toast(`已移出 ${name}`);
  } catch (err) {
    toast(err.message);
  }
};

document.getElementById('btn-pick-folder').addEventListener('click', async () => {
  const btn = document.getElementById('btn-pick-folder');
  btn.disabled = true;
  btn.textContent = '请在弹窗中选择…';
  try {
    const res = await api('/api/projects/pick', { method: 'POST', body: '{}' });
    if (res.cancelled) {
      toast('已取消选择');
    } else if (res.project) {
      await loadProjects(res.project.id);
      await selectProject(res.project.id);
      toast(`已添加项目：${res.project.name}`);
    }
  } catch (err) {
    toast(err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = '+ 选择本地目录';
  }
});

document.getElementById('btn-add-path').addEventListener('click', () => {
  document.getElementById('form-add-path').reset();
  document.getElementById('dlg-add-path').showModal();
});

document.getElementById('form-add-path').addEventListener('submit', async (e) => {
  e.preventDefault();
  try {
    const res = await api('/api/projects', {
      method: 'POST',
      body: JSON.stringify({ path: document.getElementById('p-path').value.trim() }),
    });
    document.getElementById('dlg-add-path').close();
    await loadProjects(res.id);
    await selectProject(res.id);
    toast(`已添加项目：${res.name}`);
  } catch (err) {
    toast(err.message);
  }
});

document.querySelectorAll('#project-tabs button').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('#project-tabs button').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    activeTab = btn.dataset.tab;
    syncViewVisibility();
  });
});

document.querySelectorAll('#conn-scope-chips .chip').forEach(chip => {
  chip.addEventListener('click', () => {
    document.querySelectorAll('#conn-scope-chips .chip').forEach(c => c.classList.remove('active'));
    chip.classList.add('active');
    activeConnScope = chip.dataset.cscope;
    loadConnectors();
  });
});

document.querySelectorAll('#scope-chips .chip').forEach(chip => {
  chip.addEventListener('click', () => {
    document.querySelectorAll('#scope-chips .chip').forEach(c => c.classList.remove('active'));
    chip.classList.add('active');
    activeScope = chip.dataset.scope;
    activePage = 0;
    loadMemories();
  });
});

document.querySelectorAll('#cat-chips .chip').forEach(chip => {
  chip.addEventListener('click', () => {
    document.querySelectorAll('#cat-chips .chip').forEach(c => c.classList.remove('active'));
    chip.classList.add('active');
    activeCategory = chip.dataset.cat;
    activePage = 0;
    loadMemories();
  });
});

document.getElementById('mem-search').addEventListener('input', () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    activePage = 0;
    loadMemories();
  }, 250);
});

function syncScopeUI(scopeVal) {
  const isGlobal = scopeVal === 'global';
  const refsInput = document.getElementById('m-refs');
  refsInput.disabled = isGlobal;
  if (isGlobal) refsInput.value = '';
  document.getElementById('global-warn').classList.toggle('hidden', !isGlobal);
}
document.getElementById('m-scope').addEventListener('change', e => syncScopeUI(e.target.value));

async function loadOverview() {
  if (!activeProjectId) return;
  const ov = await api('/api/overview' + pidParam('?'));
  document.getElementById('version').textContent = 'v' + ov.version;
  document.getElementById('top-name').textContent = ov.project_name;
  document.getElementById('top-path').textContent = ov.project;
  const g = ov.git;
  document.getElementById('project-meta').innerHTML = `
    <span class="pill ${g.in_git ? 'ok' : 'warn'}">${g.in_git ? 'Git: ' + esc(g.branch || 'detached') + ' · ' + esc((g.head || '').slice(0, 8)) : '非 Git 目录'}</span>
    <span class="pill">项目记忆 ${ov.project_memory_count}</span>
    <span class="pill global">公用记忆 ${ov.global_memory_count}</span>
    <span class="pill">任务 ${ov.task_count}</span>
  `;
  renderManualSnippets(ov);
}

async function loadConnectors() {
  if (!activeProjectId) return;
  const data = await api(`/api/connectors?target_scope=${encodeURIComponent(activeConnScope)}${pidParam('&')}`);
  currentConnectors = data.items;
  const detectedCount = currentConnectors.filter(c => c.detected).length;
  const managedCount = currentConnectors.filter(c => c.managed).length;
  document.getElementById('conn-summary').textContent =
    `检测到 ${detectedCount} 个客户端 · 当前视图已托管 ${managedCount} 个（手写配置只读保护）`;

  document.getElementById('connector-grid').innerHTML = currentConnectors.map(c => {
    let statusPill = '<span class="pill">未检测到</span>';
    let actionBtn = `<button class="btn sm primary" onclick="openConnectorPreview('${esc(c.id)}', 'connect')">预览并写入</button>`;
    if (c.ownership === 'managed') {
      statusPill = '<span class="pill ok">已托管</span>';
      actionBtn = `<button class="btn sm danger" onclick="openConnectorPreview('${esc(c.id)}', 'disconnect')">预览并移除</button>`;
    } else if (c.ownership === 'manual' || c.ownership === 'modified') {
      statusPill = '<span class="pill warn">手写/已改（只读）</span>';
      actionBtn = '<button class="btn sm" disabled title="非本工具登记或已被手动修改，只读保护">只读保护</button>';
    } else if (c.ownership === 'invalid') {
      statusPill = '<span class="pill err">配置无法解析</span>';
      actionBtn = '<button class="btn sm" disabled>需先修复</button>';
    } else if (c.detected) {
      statusPill = '<span class="pill warn">已发现 · 未配置</span>';
    }
    const scopeHint = (activeConnScope === 'project' && !c.supports_project_scope)
      ? '<div class="card-meta">注：该客户端无仓库级 MCP 文件，将写入用户级配置并锁定当前项目路径。</div>'
      : '';
    return `
      <article class="card ${!c.detected && !c.connected ? 'dim' : ''}">
        <div class="card-head">
          <h3 class="card-title">${esc(c.name)}</h3>
          ${statusPill}
        </div>
        <div class="card-meta"><code>${esc(c.config_path)}</code></div>
        ${scopeHint}
        ${c.note ? `<div class="card-meta" style="color:var(--warn-fg);">${esc(c.note)}</div>` : ''}
        <div class="card-actions">${actionBtn}</div>
      </article>
    `;
  }).join('');
}

window.openConnectorPreview = async function(id, action) {
  try {
    const prev = await api(`/api/connectors/${encodeURIComponent(id)}/preview?action=${action}&target_scope=${encodeURIComponent(activeConnScope)}${pidParam('&')}`);
    document.getElementById('dlg-prev-title').textContent =
      action === 'connect' ? `确认写入 ${prev.name} 配置` : `确认移除 ${prev.name} 托管配置`;
    document.getElementById('dlg-prev-path').textContent = prev.config_path;
    const pinHint = prev.target_scope === 'user' && prev.pinned_project
      ? `（注意：这是用户级配置文件，已锁定到项目 ${prev.pinned_project}）`
      : '';
    document.getElementById('dlg-prev-desc').textContent = action === 'connect'
      ? `写入前将校验配置语法并生成时间戳 .bak 备份${pinHint}：`
      : '仅移除账本登记且未被改动过的 RelayMemo 配置项：';
    document.getElementById('dlg-prev-snippet').textContent = prev.snippet;
    const btn = document.getElementById('btn-confirm-preview');
    btn.className = action === 'connect' ? 'btn primary' : 'btn danger';
    btn.textContent = action === 'connect' ? '确认写入' : '确认移除';
    btn.onclick = async () => {
      try {
        const res = await api(`/api/connectors/${encodeURIComponent(id)}/${action}`, {
          method: 'POST',
          body: JSON.stringify({
            project_id: activeProjectId || undefined,
            target_scope: activeConnScope,
            expected_sha256: prev.file_sha256,
          }),
        });
        document.getElementById('dlg-preview').close();
        toast(action === 'connect' ? `已写入 ${res.name} 配置` : `已移除 ${res.name} 托管配置`);
        await loadConnectors();
      } catch (err) {
        toast(err.message);
      }
    };
    document.getElementById('dlg-preview').showModal();
  } catch (err) {
    toast(err.message);
  }
};

document.getElementById('btn-rescan').addEventListener('click', async () => {
  await loadConnectors();
  toast('已刷新客户端配置状态');
});

function renderManualSnippets(ov) {
  const codexCfg = `[mcp_servers.relaymemo]\ncommand = "${ov.command}"\nargs = ["--project", "${ov.project}", "mcp"]`;
  const jsonCfg = JSON.stringify({ mcpServers: { relaymemo: { command: ov.command, args: ["--project", ov.project, "mcp"] } } }, null, 2);
  document.getElementById('manual-snippets').innerHTML = `
    <div class="card">
      <div class="card-head">
        <h4 class="card-title">TOML（锁定当前项目）</h4>
        <button class="btn sm" onclick='copyText(${JSON.stringify(codexCfg)}, "已复制 TOML 配置")'>复制</button>
      </div>
      <pre class="code">${esc(codexCfg)}</pre>
    </div>
    <div class="card">
      <div class="card-head">
        <h4 class="card-title">JSON（锁定当前项目）</h4>
        <button class="btn sm" onclick='copyText(${JSON.stringify(jsonCfg)}, "已复制 JSON 配置")'>复制</button>
      </div>
      <pre class="code">${esc(jsonCfg)}</pre>
    </div>
  `;
}

async function loadMemories() {
  if (memAbort) memAbort.abort();
  memAbort = new AbortController();
  const q = encodeURIComponent(document.getElementById('mem-search').value.trim());
  const cat = encodeURIComponent(activeCategory);
  const scope = activeMode === 'global' ? 'global' : encodeURIComponent(activeScope);
  const offset = activePage * PAGE_SIZE;
  const extraPid = activeMode === 'global' ? '' : pidParam('&');
  let data;
  try {
    data = await api(`/api/memories?q=${q}&category=${cat}&scope=${scope}&limit=${PAGE_SIZE}&offset=${offset}${extraPid}`, {
      signal: memAbort.signal,
    });
  } catch (err) {
    if (err.name === 'AbortError') return;
    throw err;
  }
  currentMemories = data.items;
  const total = data.total;
  const wrap = document.getElementById('mem-list');
  const pager = document.getElementById('mem-pager');
  if (!currentMemories.length) {
    wrap.innerHTML = activeMode === 'global'
      ? `<div class="empty" style="grid-column:1/-1;">暂无跨项目公用记忆。点击右上角「+ 新增记忆」记录你的个人开发习惯或通用约定。</div>`
      : renderQuickGuide('本项目还没有记忆');
    pager.classList.add('hidden');
    return;
  }
  wrap.innerHTML = currentMemories.map(item => `
    <article class="card">
      <div class="card-head">
        <h3 class="card-title">${esc(item.title)}</h3>
        <div style="display:flex;gap:5px;flex-shrink:0;">
          <span class="pill ${item.scope === 'global' ? 'global' : ''}">${item.scope === 'global' ? '公用' : '项目'}</span>
          <span class="pill ${item.stale ? 'warn' : ''}">${esc(CAT_LABELS[item.category] || item.category)}</span>
        </div>
      </div>
      <div class="card-meta">
        <span><code>${esc(item.key)}</code></span>
        <span>来源：${esc(item.source_agent)}</span>
        <span>${esc(item.updated_at.replace('T',' ').replace('+00:00',' UTC'))}</span>
        ${item.stale ? '<span class="pill warn">关联文件已变化</span>' : ''}
      </div>
      <p class="card-content">${esc(item.content)}</p>
      ${(item.tags.length || item.refs.length) ? `
        <div class="card-meta">
          ${item.tags.map(t => `<span class="tag">#${esc(t)}</span>`).join('')}
          ${item.refs.map(r => `<span class="ref-item ${item.stale_refs[r] ? 'stale' : ''}">${esc(r)}${item.stale_refs[r] ? ' (' + esc(item.stale_refs[r]) + ')' : ''}</span>`).join('')}
        </div>
      ` : ''}
      <div class="card-actions">
        <button class="btn sm" onclick="editMemory('${esc(item.key)}', '${esc(item.scope)}')">编辑</button>
        <button class="btn sm danger" onclick="deleteMemory('${esc(item.key)}', '${esc(item.scope)}')">删除</button>
      </div>
    </article>
  `).join('');

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  if (totalPages > 1) {
    pager.classList.remove('hidden');
    pager.innerHTML = `
      <button class="btn sm" ${activePage <= 0 ? 'disabled' : ''} onclick="goPage(${activePage - 1})">上一页</button>
      <span>第 ${activePage + 1} / ${totalPages} 页（共 ${total} 条）</span>
      <button class="btn sm" ${activePage + 1 >= totalPages ? 'disabled' : ''} onclick="goPage(${activePage + 1})">下一页</button>
    `;
  } else {
    pager.classList.add('hidden');
  }
}

window.goPage = function(p) {
  activePage = Math.max(0, p);
  loadMemories();
};

window.editMemory = function(key, scope) {
  const item = currentMemories.find(m => m.key === key && m.scope === scope);
  if (!item) return;
  document.getElementById('dlg-mem-title').textContent = '编辑记忆 · ' + item.key;
  const scopeSel = document.getElementById('m-scope');
  scopeSel.value = item.scope;
  scopeSel.disabled = activeMode === 'global';
  document.getElementById('m-category').value = item.category;
  document.getElementById('m-agent').value = item.source_agent;
  document.getElementById('m-title').value = item.title;
  document.getElementById('m-content').value = item.content;
  document.getElementById('m-key').value = item.key;
  document.getElementById('m-tags').value = item.tags.join(', ');
  syncScopeUI(item.scope);
  document.getElementById('m-refs').value = item.refs.join(', ');
  document.getElementById('dlg-mem').showModal();
};

window.deleteMemory = async function(key, scope) {
  if (!confirm(`确定删除${scope === 'global' ? '公用' : '项目'}记忆 "${key}" 吗？（旧内容仍归档在历史表中）`)) return;
  try {
    const extraPid = scope === 'global' ? '' : pidParam('&');
    await api(`/api/memories/${encodeURIComponent(key)}?scope=${encodeURIComponent(scope)}${extraPid}`, { method: 'DELETE' });
    toast('已删除记忆 ' + key);
    await loadProjects(activeProjectId);
    await loadMemories();
    if (activeMode === 'project') await loadOverview();
  } catch (err) {
    toast(err.message);
  }
};

document.getElementById('btn-new-mem').addEventListener('click', () => {
  document.getElementById('dlg-mem-title').textContent = '新增记忆';
  document.getElementById('form-mem').reset();
  document.getElementById('m-agent').value = 'user';
  const scopeSel = document.getElementById('m-scope');
  const scopeVal = (activeMode === 'global' || activeScope === 'global') ? 'global' : 'project';
  scopeSel.value = scopeVal;
  scopeSel.disabled = activeMode === 'global';
  syncScopeUI(scopeVal);
  document.getElementById('dlg-mem').showModal();
});

document.getElementById('form-mem').addEventListener('submit', async (e) => {
  e.preventDefault();
  const splitCsv = v => v.split(',').map(s => s.trim()).filter(Boolean);
  const scope = activeMode === 'global' ? 'global' : document.getElementById('m-scope').value;
  try {
    await api('/api/memories', {
      method: 'POST',
      body: JSON.stringify({
        project_id: scope === 'global' ? undefined : (activeProjectId || undefined),
        scope,
        category: document.getElementById('m-category').value,
        source_agent: document.getElementById('m-agent').value.trim() || 'user',
        title: document.getElementById('m-title').value,
        content: document.getElementById('m-content').value,
        key: document.getElementById('m-key').value.trim() || null,
        tags: splitCsv(document.getElementById('m-tags').value),
        refs: scope === 'global' ? [] : splitCsv(document.getElementById('m-refs').value),
      }),
    });
    document.getElementById('dlg-mem').close();
    toast(scope === 'global' ? '已保存公用记忆' : '已保存当前项目记忆');
    await loadProjects(activeProjectId);
    await loadMemories();
    if (activeMode === 'project') await loadOverview();
  } catch (err) {
    toast(err.message);
  }
});

async function loadTasks() {
  if (!activeProjectId) return;
  const data = await api('/api/tasks' + pidParam('?'));
  const wrap = document.getElementById('task-list');
  if (!data.items.length) {
    wrap.innerHTML = `<div class="empty" style="border:none;">暂无任务交接。<br/>平时由 AI 自动写入，也可点右上角「+ 保存新交接」手动建一条。</div>`;
    document.getElementById('task-detail').innerHTML = renderQuickGuide('本项目还没有任务交接');
    return;
  }
  if (!activeTask || !data.items.some(t => t.task === activeTask)) {
    activeTask = data.items[0].task;
  }
  wrap.innerHTML = data.items.map(t => `
    <div class="task-item ${t.task === activeTask ? 'active' : ''}" onclick="selectTask('${esc(t.task)}')">
      <div class="task-name">${esc(t.task)} <span style="font-weight:400;color:var(--muted);font-size:12px;">r${t.revision}</span></div>
      <div class="task-sub">${esc(t.summary)}</div>
    </div>
  `).join('');
  await selectTask(activeTask);
}

window.selectTask = async function(task) {
  activeTask = task;
  document.querySelectorAll('.task-item').forEach(el => {
    el.classList.toggle('active', el.querySelector('.task-name').textContent.startsWith(task + ' '));
  });
  const detail = await api('/api/tasks/' + encodeURIComponent(task) + pidParam('?'));
  const ctx = detail.context;
  const receipts = ctx.receipts || [];
  const stateMap = { passed: ['通过', 'ok'], failed: ['失败', 'err'], stale: ['过期', 'warn'], unverified: ['待核验', ''], timeout: ['超时', 'err'] };
  document.getElementById('task-detail').innerHTML = `
    <div class="card-head">
      <div>
        <h3 class="card-title">${esc(ctx.task)} · r${ctx.revision}</h3>
        <div class="card-meta" style="margin-top:4px;">保存于 ${esc(ctx.saved_at)} · 历史版本数：${detail.history.length}</div>
      </div>
      <button class="btn primary sm" id="btn-copy-card">复制接力卡</button>
    </div>
    <div class="card-meta">
      ${receipts.length ? receipts.map(r => {
        const [label, cls] = stateMap[r.state] || [r.state, ''];
        return `<span class="pill ${cls}">${esc(r.label)}：${label} (${r.duration_ms}ms)</span>`;
      }).join('') : '<span class="pill">尚无 verify 实测凭据</span>'}
    </div>
    <pre class="code">${esc(detail.card)}</pre>
  `;
  document.getElementById('btn-copy-card').onclick = () => copyText(detail.card, '接力卡已复制，粘贴给目标 Agent 即可');
};

document.getElementById('btn-new-task').addEventListener('click', () => {
  document.getElementById('form-task').reset();
  document.getElementById('dlg-task').showModal();
});

document.getElementById('form-task').addEventListener('submit', async (e) => {
  e.preventDefault();
  const nextSteps = document.getElementById('t-next').value.split('\n').map(s => s.trim()).filter(Boolean);
  const refs = document.getElementById('t-refs').value.split(',').map(s => s.trim()).filter(Boolean);
  try {
    const res = await api('/api/tasks', {
      method: 'POST',
      body: JSON.stringify({
        project_id: activeProjectId || undefined,
        task: document.getElementById('t-task').value.trim(),
        goal: document.getElementById('t-goal').value,
        acceptance: document.getElementById('t-acceptance').value,
        summary: document.getElementById('t-summary').value,
        next: nextSteps,
        refs,
        notes: document.getElementById('t-notes').value,
      }),
    });
    document.getElementById('dlg-task').close();
    activeTask = res.task;
    toast(`已保存 ${res.task} / r${res.revision}`);
    await loadProjects(activeProjectId);
    await Promise.all([loadTasks(), loadOverview()]);
  } catch (err) {
    toast(err.message);
  }
});

async function loadSessions() {
  if (!activeProjectId) return;
  const box = document.getElementById('recent-sessions-box');
  const wrap = document.getElementById('recent-sessions-list');
  try {
    const data = await api('/api/sessions' + pidParam('?'));
    currentSessions = data.items || [];
  } catch {
    currentSessions = [];
  }
  if (!currentSessions.length) {
    box.classList.add('hidden');
    return;
  }
  box.classList.remove('hidden');
  wrap.innerHTML = currentSessions.map(s => `
    <div class="sess-row">
      <div class="sess-info">
        <div class="sess-title" title="${esc(s.title)}">${esc(s.title)}</div>
        <div class="sess-meta">
          <span class="pill ${s.source === 'codex' ? 'ok' : 'global'}">${esc(s.source_label)}</span>
          <span>${esc(s.updated_at.replace('T', ' ').replace('+00:00', ' UTC'))}</span>
          <span>${s.turn_count} 轮对话</span>
          ${s.last_reply ? '' : '<span class="pill warn">未收到回复（可能中断/限流）</span>'}
        </div>
      </div>
      <div class="sess-acts">
        <button class="btn sm primary" onclick="grabSessionCard('${esc(s.source)}', '${esc(s.session_id)}')">1 秒复制接力卡</button>
        <button class="btn sm" onclick="convertSessionToTask('${esc(s.source)}', '${esc(s.session_id)}')">存为正式任务</button>
      </div>
    </div>
  `).join('');
}

window.grabSessionCard = async function(source, sid) {
  try {
    const data = await api(`/api/sessions/${encodeURIComponent(source)}/${encodeURIComponent(sid)}/handoff${pidParam('?')}`);
    await copyText(data.card, '已复制会话接力卡，直接粘贴给另一个 AI 即可接着干');
  } catch (err) {
    toast(err.message);
  }
};

window.convertSessionToTask = async function(source, sid) {
  try {
    const data = await api(`/api/sessions/${encodeURIComponent(source)}/${encodeURIComponent(sid)}/handoff${pidParam('?')}`);
    const d = data.draft;
    document.getElementById('form-task').reset();
    document.getElementById('t-task').value = d.task || '';
    document.getElementById('t-goal').value = d.goal || '';
    document.getElementById('t-summary').value = d.summary || '';
    document.getElementById('t-next').value = (d.next || []).join('\n');
    document.getElementById('t-refs').value = (d.refs || []).join(', ');
    document.getElementById('t-notes').value = d.notes || '';
    document.getElementById('dlg-task').showModal();
  } catch (err) {
    toast(err.message);
  }
};

document.getElementById('btn-refresh-sessions').addEventListener('click', async () => {
  await loadSessions();
  toast('已刷新本机最近会话');
});

async function refreshActiveWorkspace() {
  if (activeMode !== 'project' || !activeProjectId) return;
  await Promise.all([loadOverview(), loadConnectors(), loadSessions()]);
  await Promise.all([loadTasks(), loadMemories()]);
}

(async () => {
  try {
    await loadProjects();
    syncViewVisibility();
    if (activeProjectId) {
      await refreshActiveWorkspace();
    }
  } catch (err) {
    toast(err.message);
  }
})();
</script>
</body>
</html>
"""


def _render_html(token: str) -> bytes:
    safe_token = html.escape(token, quote=True)
    return HTML_TEMPLATE.replace("__RELAYMEMO_TOKEN__", safe_token).encode("utf-8")


def _json_response(handler: BaseHTTPRequestHandler, status: int, payload: Any) -> None:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", "application/json; charset=utf-8")
    handler.send_header("Content-Length", str(len(body)))
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


def _read_json_body(handler: BaseHTTPRequestHandler) -> dict[str, Any]:
    ctype = (handler.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
    if ctype != "application/json":
        raise RelayError("请求必须使用 Content-Type: application/json。")
    try:
        length = int(handler.headers.get("Content-Length") or "0")
    except ValueError as exc:
        raise RelayError("无效的 Content-Length。") from exc
    if length < 0 or length > MAX_BODY_BYTES:
        raise RelayError("请求体超过 64 KiB 限制。")
    if length == 0:
        return {}
    raw = handler.rfile.read(length)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeError, ValueError) as exc:
        raise RelayError("请求体不是有效的 UTF-8 JSON。") from exc
    if not isinstance(data, dict):
        raise RelayError("请求体应为 JSON 对象。")
    return data


def _require_str(body: dict[str, Any], key: str, label: str) -> str:
    val = body.get(key)
    if not isinstance(val, str):
        raise RelayError(f"{label}必须为字符串。")
    return val


def _optional_str(body: dict[str, Any], key: str, default: str, label: str) -> str:
    val = body.get(key)
    if val is None:
        return default
    if not isinstance(val, str):
        raise RelayError(f"{label}必须为字符串。")
    return val


def make_handler(
    default_root: Path | None,
    default_in_git: bool,
    *,
    home: Path | None = None,
    token: str,
    session_secret: str,
    default_project_id: str | None = None,
):
    from .cli import card, get_context

    def _resolve_target(pid: str | None) -> tuple[Path, bool]:
        if pid:
            return registry.resolve_project_by_id(pid, home=home)
        if default_root is not None:
            return default_root, default_in_git
        items = registry.list_projects(home=home)
        for item in items:
            if item["exists"]:
                return registry.resolve_project_by_id(item["id"], home=home)
        raise RelayError("尚未选择项目目录，请先在左侧添加本地项目。")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _check_host_and_origin(self) -> bool:
            port = self.server.server_address[1]
            host = (self.headers.get("Host") or "").strip().lower()
            allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}", "127.0.0.1", "localhost"}
            if host and host not in allowed_hosts:
                _json_response(self, HTTPStatus.FORBIDDEN, {"error": "拒绝非本机 Host 访问。"})
                return False
            origin = (self.headers.get("Origin") or "").strip().lower()
            if origin and origin not in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}:
                _json_response(self, HTTPStatus.FORBIDDEN, {"error": "拒绝跨站 Origin 请求。"})
                return False
            return True

        def _has_valid_session_cookie(self) -> bool:
            raw_cookie = self.headers.get("Cookie")
            if not raw_cookie:
                return False
            jar = http.cookies.SimpleCookie()
            try:
                jar.load(raw_cookie)
            except http.cookies.CookieError:
                return False
            morsel = jar.get(SESSION_COOKIE_NAME)
            if morsel is None or not morsel.value:
                return False
            return secrets.compare_digest(morsel.value, session_secret)

        def _check_api_auth(self) -> bool:
            if not self._check_host_and_origin():
                return False
            supplied = (self.headers.get("X-RelayMemo-Token") or "").strip()
            if not supplied or not secrets.compare_digest(supplied, token):
                _json_response(self, HTTPStatus.FORBIDDEN, {"error": "缺少或无效的本地会话凭据（X-RelayMemo-Token）。"})
                return False
            return True

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)
            pid = (qs.get("project_id") or [""])[0] or None
            try:
                if path == "/":
                    if not self._check_host_and_origin():
                        return
                    supplied = (qs.get("token") or [""])[0]
                    valid_token = bool(supplied) and secrets.compare_digest(supplied, token)
                    valid_cookie = self._has_valid_session_cookie()
                    if not (valid_token or valid_cookie):
                        body = "<h1>403 Forbidden</h1><p>请使用 <code>relaymemo ui</code> 输出的带凭据地址打开本地工作台。</p>".encode("utf-8")
                        self.send_response(HTTPStatus.FORBIDDEN)
                        self.send_header("Content-Type", "text/html; charset=utf-8")
                        self.send_header("Content-Length", str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    body = _render_html(token)
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    if valid_token and not valid_cookie:
                        self.send_header(
                            "Set-Cookie",
                            f"{SESSION_COOKIE_NAME}={session_secret}; HttpOnly; SameSite=Strict; Path=/",
                        )
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if not self._check_api_auth():
                    return

                if path == "/api/projects":
                    items = registry.list_projects(home=home)
                    glob_count = memory.count_memories(Path.home(), scope="global", home=home)
                    _json_response(
                        self,
                        HTTPStatus.OK,
                        {
                            "version": __version__,
                            "items": items,
                            "default_project_id": default_project_id,
                            "global_memory_count": glob_count,
                        },
                    )
                    return

                if path == "/api/overview":
                    root, in_git = _resolve_target(pid)
                    snap = snapshot(root, in_git, [])
                    initialized = (root / DIR / "state.sqlite3").is_file()
                    proj_count = memory.count_memories(root, scope="project", home=home)
                    glob_count = memory.count_memories(root, scope="global", home=home)
                    tasks: list[dict[str, Any]] = []
                    if initialized:
                        with db(root, readonly=True) as conn:
                            tasks = latest_tasks(conn, include_summary=True)
                    _json_response(
                        self,
                        HTTPStatus.OK,
                        {
                            "version": __version__,
                            "project_id": registry.project_id_for(root),
                            "project": str(root),
                            "project_name": root.name,
                            "command": connector.resolve_command(),
                            "initialized": initialized,
                            "git": {
                                "in_git": in_git,
                                "branch": snap["branch"],
                                "head": snap["head"],
                                "dirty_count": snap["dirty_count"],
                            },
                            "memory_count": proj_count + glob_count,
                            "project_memory_count": proj_count,
                            "global_memory_count": glob_count,
                            "task_count": len(tasks),
                            "agents": adapters.inspect(root),
                            "project_skills": skills.inspect(root, list(skills.ROOTS), global_scope=False),
                        },
                    )
                    return

                if path == "/api/connectors":
                    root, _ = _resolve_target(pid)
                    t_scope = (qs.get("target_scope") or ["project"])[0]
                    _json_response(
                        self,
                        HTTPStatus.OK,
                        {"items": connector.inspect_all(home=home, project_root=root, target_scope=t_scope)},
                    )
                    return

                if path.startswith("/api/connectors/") and path.endswith("/preview"):
                    root, _ = _resolve_target(pid)
                    cid = urllib.parse.unquote(path[len("/api/connectors/") : -len("/preview")].strip("/"))
                    action = (qs.get("action") or ["connect"])[0]
                    t_scope = (qs.get("target_scope") or ["project"])[0]
                    _json_response(
                        self,
                        HTTPStatus.OK,
                        connector.preview_change(
                            cid, action, home=home, project_root=root, target_scope=t_scope, pin_project=True
                        ),
                    )
                    return

                if path == "/api/memories":
                    q = (qs.get("q") or [""])[0]
                    cat = (qs.get("category") or [""])[0] or None
                    scope = (qs.get("scope") or ["project"])[0]
                    limit = int((qs.get("limit") or ["20"])[0])
                    offset = int((qs.get("offset") or ["0"])[0])
                    root = Path.home() if scope == "global" else _resolve_target(pid)[0]
                    items, total = memory.query_memories(
                        root, query=q, category=cat, limit=limit, offset=offset, scope=scope, home=home
                    )
                    _json_response(
                        self,
                        HTTPStatus.OK,
                        {"items": items, "total": total, "limit": limit, "offset": offset},
                    )
                    return

                if path.startswith("/api/memories/") and path.endswith("/history"):
                    key = urllib.parse.unquote(path[len("/api/memories/") : -len("/history")].strip("/"))
                    scope = (qs.get("scope") or ["project"])[0]
                    root = Path.home() if scope == "global" else _resolve_target(pid)[0]
                    hist = memory.list_memory_history(root, key, scope=scope, home=home)
                    _json_response(self, HTTPStatus.OK, {"items": hist})
                    return

                if path == "/api/sessions":
                    root, _ = _resolve_target(pid)
                    src = (qs.get("source") or [""])[0] or None
                    limit = int((qs.get("limit") or ["8"])[0])
                    items = sessions.list_project_sessions(root, home=home, source=src, limit=limit)
                    _json_response(self, HTTPStatus.OK, {"items": items})
                    return

                if path.startswith("/api/sessions/") and path.endswith("/handoff"):
                    root, in_git = _resolve_target(pid)
                    middle = path[len("/api/sessions/") : -len("/handoff")].strip("/")
                    parts = middle.split("/", 1)
                    if len(parts) != 2:
                        _json_response(self, HTTPStatus.NOT_FOUND, {"error": "Not found"})
                        return
                    src, sid = urllib.parse.unquote(parts[0]), urllib.parse.unquote(parts[1])
                    candidates = sessions.list_project_sessions(root, home=home, source=src, limit=30)
                    matched = next((c for c in candidates if c["session_id"] == sid), None)
                    if matched is None:
                        _json_response(self, HTTPStatus.NOT_FOUND, {"error": "未找到对应的本机会话记录。"})
                        return
                    _json_response(self, HTTPStatus.OK, sessions.build_session_handoff(root, in_git, matched))
                    return

                if path == "/api/tasks":
                    root, _ = _resolve_target(pid)
                    if not (root / DIR / "state.sqlite3").is_file():
                        _json_response(self, HTTPStatus.OK, {"items": []})
                        return
                    with db(root, readonly=True) as conn:
                        items = latest_tasks(conn, include_summary=True)
                    _json_response(self, HTTPStatus.OK, {"items": items})
                    return

                if path.startswith("/api/tasks/"):
                    root, in_git = _resolve_target(pid)
                    task = urllib.parse.unquote(path[len("/api/tasks/"):])
                    slug = require_slug(task)
                    ctx = get_context(root, in_git, slug)
                    with db(root, readonly=True) as conn:
                        history = [
                            dict(r)
                            for r in conn.execute(
                                "SELECT id AS revision, saved_at FROM notes WHERE task=? ORDER BY id DESC",
                                (slug,),
                            )
                        ]
                    _json_response(
                        self,
                        HTTPStatus.OK,
                        {"context": ctx, "card": card(ctx), "history": history},
                    )
                    return

                _json_response(self, HTTPStatus.NOT_FOUND, {"error": "Not found"})
            except (RelayError, sqlite3.Error, OSError, ValueError) as exc:
                _json_response(self, HTTPStatus.BAD_REQUEST, {"error": str(exc)})

        def do_POST(self) -> None:
            if not self._check_api_auth():
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            try:
                body = _read_json_body(self)

                if path == "/api/projects":
                    proj = registry.add_project(_require_str(body, "path", "项目路径"), home=home)
                    _json_response(self, HTTPStatus.OK, proj)
                    return

                if path == "/api/projects/pick":
                    chosen = registry.pick_directory()
                    if not chosen:
                        _json_response(self, HTTPStatus.OK, {"cancelled": True})
                        return
                    proj = registry.add_project(chosen, home=home)
                    _json_response(self, HTTPStatus.OK, {"cancelled": False, "project": proj})
                    return

                raw_pid = body.get("project_id")
                if raw_pid is not None and not isinstance(raw_pid, str):
                    raise RelayError("project_id 必须为字符串。")
                pid = raw_pid or None

                if path == "/api/memories":
                    scope = _optional_str(body, "scope", "project", "作用域")
                    raw_key = body.get("key")
                    if raw_key is not None and not isinstance(raw_key, str):
                        raise RelayError("key 必须为字符串。")
                    root = Path.home() if scope == "global" else _resolve_target(pid)[0]
                    item = memory.remember(
                        root,
                        title=_require_str(body, "title", "标题"),
                        content=_require_str(body, "content", "内容"),
                        category=_optional_str(body, "category", "fact", "分类"),
                        key=raw_key or None,
                        source_agent=_optional_str(body, "source_agent", "user", "来源 Agent"),
                        tags=body.get("tags"),
                        refs=body.get("refs"),
                        scope=scope,
                        home=home,
                    )
                    _json_response(self, HTTPStatus.OK, item)
                    return

                if path == "/api/sessions":
                    root, _ = _resolve_target(pid)
                    src = (qs.get("source") or [""])[0] or None
                    limit = int((qs.get("limit") or ["8"])[0])
                    items = sessions.list_project_sessions(root, home=home, source=src, limit=limit)
                    _json_response(self, HTTPStatus.OK, {"items": items})
                    return

                if path.startswith("/api/sessions/") and path.endswith("/handoff"):
                    root, in_git = _resolve_target(pid)
                    middle = path[len("/api/sessions/") : -len("/handoff")].strip("/")
                    parts = middle.split("/", 1)
                    if len(parts) != 2:
                        _json_response(self, HTTPStatus.NOT_FOUND, {"error": "Not found"})
                        return
                    src, sid = urllib.parse.unquote(parts[0]), urllib.parse.unquote(parts[1])
                    candidates = sessions.list_project_sessions(root, home=home, source=src, limit=30)
                    matched = next((c for c in candidates if c["session_id"] == sid), None)
                    if matched is None:
                        _json_response(self, HTTPStatus.NOT_FOUND, {"error": "未找到对应的本机会话记录。"})
                        return
                    _json_response(self, HTTPStatus.OK, sessions.build_session_handoff(root, in_git, matched))
                    return

                if path == "/api/tasks":
                    root, in_git = _resolve_target(pid)
                    slug = require_slug(_require_str(body, "task", "任务 ID"))
                    payload = {k: v for k, v in body.items() if k not in {"task", "project_id"}}
                    data = validate_handoff(root, payload)
                    revision = save_note(root, in_git, slug, data)
                    _json_response(self, HTTPStatus.OK, {"task": slug, "revision": revision})
                    return

                if path.startswith("/api/connectors/"):
                    parts = [p for p in path[len("/api/connectors/"):].split("/") if p]
                    if len(parts) == 2 and parts[1] in {"connect", "disconnect"}:
                        root, _ = _resolve_target(pid)
                        cid, op = urllib.parse.unquote(parts[0]), parts[1]
                        t_scope = _optional_str(body, "target_scope", "project", "配置级别")
                        exp_sha = body.get("expected_sha256")
                        if exp_sha is not None and not isinstance(exp_sha, str):
                            raise RelayError("expected_sha256 必须为字符串。")
                        if op == "connect":
                            res = connector.connect_client(
                                cid,
                                home=home,
                                project_root=root,
                                target_scope=t_scope,
                                pin_project=True,
                                expected_sha256=exp_sha,
                            )
                        else:
                            res = connector.disconnect_client(
                                cid,
                                home=home,
                                project_root=root,
                                target_scope=t_scope,
                                expected_sha256=exp_sha,
                            )
                        _json_response(self, HTTPStatus.OK, res)
                        return

                _json_response(self, HTTPStatus.NOT_FOUND, {"error": "Not found"})
            except (RelayError, sqlite3.Error, OSError, ValueError) as exc:
                _json_response(self, HTTPStatus.BAD_REQUEST, {"error": str(exc)})

        def do_DELETE(self) -> None:
            if not self._check_api_auth():
                return
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)
            pid = (qs.get("project_id") or [""])[0] or None
            try:
                if path.startswith("/api/projects/"):
                    target_pid = urllib.parse.unquote(path[len("/api/projects/"):])
                    removed = registry.remove_project(target_pid, home=home)
                    if not removed:
                        _json_response(self, HTTPStatus.NOT_FOUND, {"error": "未找到该项目。"})
                        return
                    _json_response(self, HTTPStatus.OK, {"removed": True, "id": target_pid})
                    return

                if path.startswith("/api/memories/"):
                    key = urllib.parse.unquote(path[len("/api/memories/"):])
                    scope = (qs.get("scope") or ["project"])[0]
                    root = Path.home() if scope == "global" else _resolve_target(pid)[0]
                    deleted = memory.forget(root, key, scope=scope, home=home)
                    if not deleted:
                        _json_response(self, HTTPStatus.NOT_FOUND, {"error": "未找到该共享记忆。"})
                        return
                    _json_response(self, HTTPStatus.OK, {"deleted": True, "key": key, "scope": scope})
                    return
                _json_response(self, HTTPStatus.NOT_FOUND, {"error": "Not found"})
            except (RelayError, sqlite3.Error, OSError, ValueError) as exc:
                _json_response(self, HTTPStatus.BAD_REQUEST, {"error": str(exc)})

    return Handler


def create_server(
    root: Path | None = None,
    in_git: bool = False,
    port: int = 8765,
    *,
    home: Path | None = None,
    token: str | None = None,
) -> ThreadingHTTPServer:
    session_token = token or secrets.token_urlsafe(24)
    cookie_secret = secrets.token_urlsafe(24)
    default_pid: str | None = None
    if root is not None:
        resolved = root.expanduser().resolve()
        home_resolved = Path.home().resolve()
        if resolved != home_resolved and resolved != resolved.parent and resolved.is_dir():
            try:
                registered = registry.add_project(str(resolved), home=home)
                default_pid = registered["id"]
            except RelayError:
                pass
    handler_cls = make_handler(
        root,
        in_git,
        home=home,
        token=session_token,
        session_secret=cookie_secret,
        default_project_id=default_pid,
    )
    if port == 0:
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
        server.relaymemo_token = session_token  # type: ignore[attr-defined]
        return server
    for candidate in range(port, port + 20):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", candidate), handler_cls)
            server.relaymemo_token = session_token  # type: ignore[attr-defined]
            return server
        except OSError:
            continue
    raise RelayError(f"端口 {port}–{port + 19} 均被占用，请用 --port 指定其他端口。")


def serve(
    root: Path | None = None,
    in_git: bool = False,
    port: int = 8765,
    *,
    open_browser: bool = True,
) -> int:
    server = create_server(root, in_git, port=port)
    actual_port = server.server_address[1]
    token = server.relaymemo_token  # type: ignore[attr-defined]
    url = f"http://127.0.0.1:{actual_port}/?token={token}"
    print(f"RelayMemo 多项目工作台已启动：{url}")
    if root is not None:
        print(f"当前已自动选中项目：{root}")
    else:
        print("全局模式：可在左侧点击「+ 选择本地目录」添加任意项目。")
    print("（仅监听 127.0.0.1，运行期会话鉴权已启用，按 Ctrl+C 退出）")
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止 RelayMemo 多项目工作台。")
    finally:
        server.server_close()
    return 0
