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
<title>RelayMemo</title>
<style>
  :root {
    --bg: #ffffff;
    --surface: #fafafa;
    --sidebar: #f7f7f8;
    --hover: #f1f2f4;
    --active: #eceef2;
    --border: #e6e8ec;
    --border-strong: #d4d7de;
    --text: #18181b;
    --text-2: #52525b;
    --muted: #71717a;
    --ink: #18181b;
    --ok: #15803d;
    --warn: #b45309;
    --err: #b91c1c;
    --radius: 8px;
  }
  * { box-sizing: border-box; }
  html, body { margin: 0; padding: 0; background: var(--bg); color: var(--text); overflow-x: hidden; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", "PingFang SC", "Hiragino Sans GB", sans-serif;
    font-size: 13px; line-height: 1.5; -webkit-font-smoothing: antialiased;
    display: flex; min-height: 100vh;
  }

  /* Sidebar — Linear / Vercel light neutral tone */
  aside.sidebar {
    width: 244px; flex-shrink: 0; background: var(--sidebar);
    border-right: 1px solid var(--border);
    display: flex; flex-direction: column; height: 100vh; position: sticky; top: 0;
  }
  .sb-head {
    height: 48px; padding: 0 14px; display: flex; align-items: center; justify-content: space-between;
    border-bottom: 1px solid var(--border);
  }
  .sb-brand { display: flex; align-items: center; gap: 7px; font-weight: 600; font-size: 13.5px; letter-spacing: -0.01em; }
  .sb-dot { width: 8px; height: 8px; border-radius: 2px; background: var(--ink); }
  .sb-ver { font-size: 11px; color: var(--muted); font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }

  .sb-add { padding: 10px 10px 6px; display: flex; gap: 6px; }
  .sb-btn {
    flex: 1; height: 30px; border: 1px solid var(--border-strong); background: var(--bg); color: var(--text);
    border-radius: 6px; font-size: 12px; font-weight: 500; cursor: pointer;
    display: inline-flex; align-items: center; justify-content: center; gap: 4px;
  }
  .sb-btn:hover { background: var(--hover); }
  .sb-btn.icon { flex: 0 0 auto; padding: 0 9px; color: var(--text-2); }

  .sb-label { padding: 12px 14px 4px; font-size: 11px; font-weight: 500; color: var(--muted); }
  .sb-group { padding: 0 8px; }
  .sb-list { flex: 1; overflow-y: auto; padding: 0 8px 16px; display: flex; flex-direction: column; gap: 2px; }
  .sb-item {
    display: flex; align-items: center; justify-content: space-between; gap: 6px;
    padding: 7px 8px; border-radius: 6px; cursor: pointer; color: var(--text-2);
    transition: background .1s;
  }
  .sb-item:hover { background: var(--hover); color: var(--text); }
  .sb-item.active { background: var(--active); color: var(--text); font-weight: 500; }
  .sb-item-main { min-width: 0; flex: 1; }
  .sb-item-name { font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .sb-item-sub { font-size: 11px; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; margin-top: 1px; }
  .sb-rm {
    border: none; background: transparent; color: var(--muted); cursor: pointer;
    font-size: 14px; line-height: 1; padding: 2px 5px; border-radius: 4px; opacity: 0;
  }
  .sb-item:hover .sb-rm { opacity: 1; }
  .sb-rm:hover { background: rgba(0,0,0,0.06); color: var(--text); }

  /* Workspace */
  .workspace { flex: 1; min-width: 0; display: flex; flex-direction: column; background: var(--bg); }
  header.topbar {
    min-height: 48px; padding: 10px 24px; border-bottom: 1px solid var(--border);
    display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap;
    background: var(--bg); position: sticky; top: 0; z-index: 10;
  }
  .top-title { display: flex; align-items: baseline; gap: 10px; min-width: 0; flex: 1 1 200px; }
  .top-title h2 { margin: 0; font-size: 14px; font-weight: 600; white-space: nowrap; }
  .top-path {
    font-size: 12px; color: var(--muted); font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  }
  .meta { font-size: 12px; color: var(--muted); display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
  .stat { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; color: var(--text-2); }
  .dot { width: 6px; height: 6px; border-radius: 50%; background: var(--muted); display: inline-block; }
  .dot.ok { background: #16a34a; }
  .dot.warn { background: #d97706; }
  .dot.err { background: #dc2626; }

  nav.tabs {
    padding: 0 24px; border-bottom: 1px solid var(--border);
    display: flex; gap: 18px; background: var(--bg);
  }
  nav.tabs button {
    background: none; border: none; border-bottom: 2px solid transparent;
    padding: 9px 2px; font-size: 13px; font-weight: 500; color: var(--muted); cursor: pointer;
    margin-bottom: -1px;
  }
  nav.tabs button:hover { color: var(--text); }
  nav.tabs button.active { color: var(--text); border-bottom-color: var(--ink); }

  main { padding: 20px 24px 48px; max-width: 1040px; width: 100%; }
  .hidden { display: none !important; }

  .section-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; margin-bottom: 10px; }
  .section-title { font-size: 12px; font-weight: 600; color: var(--text-2); letter-spacing: 0.01em; }

  .toolbar { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; justify-content: space-between; margin-bottom: 14px; }
  .toolbar-left { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; flex: 1; min-width: 0; }

  input[type="text"], textarea, select {
    border: 1px solid var(--border-strong); border-radius: 6px; padding: 6px 9px; font-size: 13px;
    background: var(--bg); color: var(--text); font-family: inherit;
  }
  input[type="text"]:focus, textarea:focus, select:focus { outline: none; border-color: var(--ink); }
  input:disabled { background: var(--surface); color: var(--muted); }
  .search { min-width: 200px; flex: 1; max-width: 300px; }

  .btn {
    border: 1px solid var(--border-strong); background: var(--bg); color: var(--text);
    padding: 5px 11px; border-radius: 6px; font-size: 12.5px; font-weight: 500; cursor: pointer;
    line-height: 1.4;
  }
  .btn:hover:not(:disabled) { background: var(--hover); }
  .btn:disabled { opacity: 0.45; cursor: not-allowed; }
  .btn.primary { background: var(--ink); color: #fff; border-color: var(--ink); }
  .btn.primary:hover:not(:disabled) { background: #27272a; }
  .btn.ghost { border-color: transparent; background: transparent; color: var(--text-2); }
  .btn.ghost:hover:not(:disabled) { background: var(--hover); color: var(--text); }
  .btn.danger { color: var(--err); border-color: #fecaca; }
  .btn.danger:hover:not(:disabled) { background: #fef2f2; }
  .btn.sm { padding: 4px 9px; font-size: 12px; }

  .seg { display: inline-flex; background: var(--surface); border: 1px solid var(--border); border-radius: 6px; padding: 2px; gap: 2px; }
  .chip {
    border: none; background: transparent; color: var(--muted);
    padding: 3px 9px; border-radius: 4px; font-size: 12px; cursor: pointer; font-weight: 500;
  }
  .chip:hover { color: var(--text); }
  .chip.active { background: var(--bg); color: var(--text); box-shadow: 0 1px 2px rgba(0,0,0,0.06); }

  /* Clean bordered list for recent sessions */
  .sess-wrap { border: 1px solid var(--border); border-radius: var(--radius); overflow: hidden; margin-bottom: 22px; background: var(--bg); }
  .sess-row {
    display: flex; align-items: center; justify-content: space-between; gap: 14px;
    padding: 10px 14px; border-bottom: 1px solid var(--border);
  }
  .sess-row:last-child { border-bottom: none; }
  .sess-row:hover { background: var(--surface); }
  .sess-info { min-width: 0; flex: 1; }
  .sess-title { font-size: 13px; font-weight: 500; color: var(--text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
  .sess-meta { font-size: 11.5px; color: var(--muted); display: flex; gap: 8px; align-items: center; margin-top: 2px; flex-wrap: wrap; }
  .sess-acts { display: flex; gap: 6px; flex-shrink: 0; }

  .badge {
    font-size: 11px; padding: 1px 6px; border-radius: 4px; font-weight: 500;
    border: 1px solid var(--border); background: var(--surface); color: var(--text-2);
  }
  .badge.ok { color: var(--ok); border-color: #bbf7d0; background: #f0fdf4; }
  .badge.warn { color: var(--warn); border-color: #fde68a; background: #fffbeb; }
  .badge.err { color: var(--err); border-color: #fecaca; background: #fef2f2; }

  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(290px, 1fr)); gap: 12px; }
  .card {
    background: var(--bg); border: 1px solid var(--border); border-radius: var(--radius);
    padding: 14px 16px; display: flex; flex-direction: column; gap: 8px; min-width: 0; overflow: hidden;
  }
  .card.dim { opacity: 0.65; }
  .card-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }
  .card-title { margin: 0; font-size: 13.5px; font-weight: 600; word-break: break-word; }
  .card-content { margin: 0; font-size: 12.5px; color: var(--text-2); white-space: pre-wrap; word-break: break-word; }
  .card-meta { font-size: 11.5px; color: var(--muted); display: flex; flex-wrap: wrap; gap: 6px; align-items: center; min-width: 0; }
  .card-meta code { overflow-wrap: anywhere; word-break: break-all; white-space: normal; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11px; color: var(--text-2); }
  .card-actions { display: flex; gap: 6px; justify-content: flex-end; margin-top: auto; padding-top: 8px; border-top: 1px solid var(--border); }

  .ref-item { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11px; padding: 1px 5px; border-radius: 4px; background: var(--surface); border: 1px solid var(--border); color: var(--text-2); }
  .ref-item.stale { border-color: #fde68a; background: #fffbeb; color: var(--warn); }

  .pager { display: flex; align-items: center; justify-content: center; gap: 10px; margin-top: 16px; font-size: 12px; color: var(--muted); }
  .notice { padding: 8px 10px; border-radius: 6px; font-size: 12px; background: #fffbeb; color: var(--warn); border: 1px solid #fde68a; margin-bottom: 12px; }

  .split { display: grid; grid-template-columns: 240px 1fr; gap: 14px; }
  @media (max-width: 860px) {
    body { flex-direction: column; }
    aside.sidebar { width: 100%; height: auto; position: static; }
    .split { grid-template-columns: 1fr; }
  }
  .list-panel { background: var(--bg); border: 1px solid var(--border); border-radius: var(--radius); overflow: hidden; }
  .task-item { padding: 10px 12px; border-bottom: 1px solid var(--border); cursor: pointer; }
  .task-item:last-child { border-bottom: none; }
  .task-item:hover { background: var(--surface); }
  .task-item.active { background: var(--active); }
  .task-name { font-weight: 500; font-size: 13px; }
  .task-sub { font-size: 11.5px; color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; margin-top: 2px; }

  pre.code {
    background: var(--surface); color: var(--text); border: 1px solid var(--border);
    padding: 12px; border-radius: 6px; font-size: 12px; overflow-x: auto; white-space: pre-wrap; word-break: break-word; margin: 6px 0 0;
    font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  }
  .empty {
    background: var(--surface); border: 1px dashed var(--border-strong); border-radius: var(--radius);
    padding: 28px 20px; text-align: center; color: var(--muted); font-size: 13px;
  }
  details.manual { margin-top: 16px; border: 1px solid var(--border); border-radius: var(--radius); padding: 10px 14px; }
  details.manual summary { cursor: pointer; font-size: 12.5px; font-weight: 500; color: var(--text-2); }

  dialog {
    border: 1px solid var(--border); border-radius: 10px; padding: 20px; width: min(520px, 92vw);
    box-shadow: 0 16px 40px rgba(0,0,0,0.12);
  }
  dialog::backdrop { background: rgba(0,0,0,0.28); }
  .form-row { display: flex; flex-direction: column; gap: 4px; margin-bottom: 11px; }
  .form-row label { font-size: 12px; font-weight: 500; color: var(--text-2); }
  .form-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
  .toast {
    position: fixed; bottom: 18px; right: 18px; background: var(--ink); color: #fff;
    padding: 8px 13px; border-radius: 6px; font-size: 12.5px; opacity: 0; transition: opacity .18s;
    pointer-events: none; z-index: 99;
  }
  .toast.show { opacity: 1; }
</style>
</head>
<body>
<aside class="sidebar">
  <div class="sb-head">
    <div class="sb-brand"><span class="sb-dot"></span><span>RelayMemo</span></div>
    <span class="sb-ver" id="version">v0.8</span>
  </div>
  <div class="sb-add">
    <button class="sb-btn" id="btn-pick-folder">+ 添加项目</button>
    <button class="sb-btn icon" id="btn-add-path" title="手动输入路径">路径</button>
  </div>
  <div class="sb-label">全局</div>
  <div class="sb-group">
    <div class="sb-item" id="nav-global-mem">
      <div class="sb-item-main">
        <div class="sb-item-name">全局记忆</div>
        <div class="sb-item-sub" id="sb-global-sub">0 条</div>
      </div>
    </div>
  </div>
  <div class="sb-label">项目</div>
  <div class="sb-list" id="project-list"></div>
</aside>

<div class="workspace">
  <header class="topbar">
    <div class="top-title">
      <h2 id="top-name">RelayMemo</h2>
      <div class="top-path" id="top-path"></div>
    </div>
    <div class="meta" id="project-meta"></div>
  </header>

  <nav class="tabs" id="project-tabs">
    <button class="active" data-tab="handoffs">交接</button>
    <button data-tab="memories">记忆</button>
    <button data-tab="connect">集成</button>
  </nav>

  <main>
    <section id="tab-welcome" class="hidden">
      <div class="empty">
        <p style="margin:0 0 12px;color:var(--text);font-weight:500;">还没有添加项目目录</p>
        <p style="margin:0 0 14px;">从本地选择一个代码目录即可查看最近会话、交接记录和项目记忆。</p>
        <button class="btn primary" onclick="document.getElementById('btn-pick-folder').click()">+ 添加项目</button>
      </div>
    </section>

    <!-- TAB 1: HANDOFFS -->
    <section id="tab-handoffs" class="hidden">
      <div id="recent-sessions-box" class="hidden">
        <div class="section-head">
          <span class="section-title">最近会话</span>
          <button class="btn ghost sm" id="btn-refresh-sessions">刷新</button>
        </div>
        <div id="recent-sessions-list" class="sess-wrap"></div>
      </div>

      <div class="section-head">
        <span class="section-title">已保存的交接</span>
        <button class="btn primary sm" id="btn-new-task">+ 新建交接</button>
      </div>
      <div class="split">
        <div class="list-panel" id="task-list"></div>
        <div class="card" id="task-detail">
          <div class="empty" style="border:none;">选择左侧条目查看详情。</div>
        </div>
      </div>
    </section>

    <!-- TAB 2: MEMORIES -->
    <section id="tab-memories" class="hidden">
      <div class="toolbar">
        <div class="toolbar-left">
          <input class="search" id="mem-search" type="text" placeholder="搜索记忆…" />
          <div class="seg" id="scope-chips">
            <button class="chip active" data-scope="project">当前项目</button>
            <button class="chip" data-scope="global">全局</button>
            <button class="chip" data-scope="all">全部</button>
          </div>
          <div class="seg" id="cat-chips">
            <button class="chip active" data-cat="">全部</button>
            <button class="chip" data-cat="decision">决策</button>
            <button class="chip" data-cat="convention">约定</button>
            <button class="chip" data-cat="pitfall">踩坑</button>
            <button class="chip" data-cat="fact">事实</button>
          </div>
        </div>
        <button class="btn primary sm" id="btn-new-mem">+ 新建记忆</button>
      </div>
      <div id="mem-list" class="grid"></div>
      <div id="mem-pager" class="pager hidden"></div>
    </section>

    <!-- TAB 3: INTEGRATIONS -->
    <section id="tab-connect" class="hidden">
      <div class="toolbar">
        <div class="toolbar-left">
          <div class="seg" id="conn-scope-chips">
            <button class="chip active" data-cscope="project">项目配置</button>
            <button class="chip" data-cscope="user">用户配置</button>
          </div>
          <span id="conn-summary" style="font-size:12px;color:var(--muted);"></span>
        </div>
        <button class="btn ghost sm" id="btn-rescan">刷新</button>
      </div>
      <div class="grid" id="connector-grid"></div>
      <details class="manual">
        <summary>手动配置片段</summary>
        <div class="grid" id="manual-snippets" style="margin-top:10px;"></div>
      </details>
    </section>
  </main>
</div>

<!-- DIALOG: ADD PATH -->
<dialog id="dlg-add-path">
  <h3 style="margin:0 0 12px;font-size:14px;">添加本地项目目录</h3>
  <form id="form-add-path">
    <div class="form-row">
      <label>目录路径（仅登记路径，不复制文件）</label>
      <input type="text" id="p-path" required placeholder="/Users/name/projects/repo" />
    </div>
    <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:12px;">
      <button type="button" class="btn" onclick="document.getElementById('dlg-add-path').close()">取消</button>
      <button type="submit" class="btn primary">添加</button>
    </div>
  </form>
</dialog>

<!-- DIALOG: PREVIEW CONNECTOR -->
<dialog id="dlg-preview">
  <h3 style="margin:0 0 8px;font-size:14px;" id="dlg-prev-title">确认修改配置</h3>
  <div class="card-meta" style="margin-bottom:8px;"><code><span id="dlg-prev-path"></span></code></div>
  <div class="notice" id="dlg-prev-desc"></div>
  <pre class="code" id="dlg-prev-snippet"></pre>
  <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:14px;">
    <button type="button" class="btn" onclick="document.getElementById('dlg-preview').close()">取消</button>
    <button type="button" class="btn primary" id="btn-confirm-preview">确认</button>
  </div>
</dialog>

<!-- DIALOG: MEMORY -->
<dialog id="dlg-mem">
  <h3 style="margin:0 0 12px;font-size:14px;" id="dlg-mem-title">新建记忆</h3>
  <form id="form-mem">
    <div class="form-grid">
      <div class="form-row">
        <label>作用域</label>
        <select id="m-scope">
          <option value="project" selected>当前项目</option>
          <option value="global">全局（跨项目）</option>
        </select>
      </div>
      <div class="form-row">
        <label>分类</label>
        <select id="m-category">
          <option value="decision">决策</option>
          <option value="convention">约定</option>
          <option value="pitfall">踩坑</option>
          <option value="fact" selected>事实</option>
        </select>
      </div>
    </div>
    <div id="global-warn" class="notice hidden">全局记忆对开启了全局读取的项目可见，请勿写入密钥或敏感信息。</div>
    <div class="form-grid">
      <div class="form-row">
        <label>标题 *</label>
        <input type="text" id="m-title" required placeholder="简短标题" />
      </div>
      <div class="form-row">
        <label>来源</label>
        <input type="text" id="m-agent" value="user" placeholder="user / codex / claude" />
      </div>
    </div>
    <div class="form-row">
      <label>内容 *</label>
      <textarea id="m-content" rows="4" required placeholder="具体决策、约束或注意事项"></textarea>
    </div>
    <div class="form-grid">
      <div class="form-row">
        <label>Key（可选，同 Key 更新）</label>
        <input type="text" id="m-key" placeholder="如 api-auth" />
      </div>
      <div class="form-row">
        <label>标签（逗号分隔）</label>
        <input type="text" id="m-tags" placeholder="backend, auth" />
      </div>
    </div>
    <div class="form-row">
      <label>关联文件（相对路径，逗号分隔）</label>
      <input type="text" id="m-refs" placeholder="src/auth.py" />
    </div>
    <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:12px;">
      <button type="button" class="btn" onclick="document.getElementById('dlg-mem').close()">取消</button>
      <button type="submit" class="btn primary">保存</button>
    </div>
  </form>
</dialog>

<!-- DIALOG: TASK -->
<dialog id="dlg-task">
  <h3 style="margin:0 0 12px;font-size:14px;">新建交接</h3>
  <form id="form-task">
    <div class="form-row">
      <label>任务 ID *</label>
      <input type="text" id="t-task" required placeholder="如 stream-fix" />
    </div>
    <div class="form-row">
      <label>目标</label>
      <input type="text" id="t-goal" placeholder="要解决的问题" />
    </div>
    <div class="form-row">
      <label>验收条件</label>
      <input type="text" id="t-acceptance" placeholder="完成标准" />
    </div>
    <div class="form-row">
      <label>当前进展 *</label>
      <textarea id="t-summary" rows="4" required placeholder="已完成的内容和遗留问题"></textarea>
    </div>
    <div class="form-row">
      <label>下一步（每行一条）*</label>
      <textarea id="t-next" rows="3" required placeholder="补边界测试&#10;回归验证"></textarea>
    </div>
    <div class="form-row">
      <label>关联文件（相对路径，逗号分隔）</label>
      <input type="text" id="t-refs" placeholder="src/parser.py" />
    </div>
    <div class="form-row">
      <label>备注</label>
      <textarea id="t-notes" rows="2"></textarea>
    </div>
    <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:12px;">
      <button type="button" class="btn" onclick="document.getElementById('dlg-task').close()">取消</button>
      <button type="submit" class="btn primary">保存</button>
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

const CAT_LABELS = { decision: '决策', convention: '约定', pitfall: '踩坑', fact: '事实' };
const PAGE_SIZE = 20;

let projects = [];
let activeMode = 'project';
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
  setTimeout(() => el.classList.remove('show'), 2400);
}

function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

function fmtTime(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const now = new Date();
  const diffMin = Math.floor((now - d) / 60000);
  if (diffMin >= 0 && diffMin < 1) return '刚刚';
  if (diffMin >= 1 && diffMin < 60) return `${diffMin} 分钟前`;
  const pad = n => String(n).padStart(2, '0');
  const hhmm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  if (d.toDateString() === now.toDateString()) return `今天 ${hhmm}`;
  const yest = new Date(now); yest.setDate(now.getDate() - 1);
  if (d.toDateString() === yest.toDateString()) return `昨天 ${hhmm}`;
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${hhmm}`;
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

async function copyText(text, label = '已复制') {
  try {
    await navigator.clipboard.writeText(text);
    toast(label);
  } catch {
    toast('复制失败，请手动选中复制');
  }
}

window.switchTab = function(tabName) {
  activeTab = tabName;
  document.querySelectorAll('#project-tabs button').forEach(b => b.classList.toggle('active', b.dataset.tab === tabName));
  syncViewVisibility();
};

function renderSidebar() {
  document.getElementById('nav-global-mem').classList.toggle('active', activeMode === 'global');
  const wrap = document.getElementById('project-list');
  if (!projects.length) {
    wrap.innerHTML = `<div style="padding:10px 8px;font-size:12px;color:var(--muted);">暂无项目</div>`;
    return;
  }
  wrap.innerHTML = projects.map(p => `
    <div class="sb-item ${activeMode === 'project' && p.id === activeProjectId ? 'active' : ''}" onclick="selectProject('${esc(p.id)}')">
      <div class="sb-item-main">
        <div class="sb-item-name" title="${esc(p.path)}">${esc(p.name)}${p.exists ? '' : ' (已移除)'}</div>
        <div class="sb-item-sub">${p.in_git ? esc(p.branch || 'git') : '本地目录'} · ${p.task_count} 交接 · ${p.memory_count} 记忆</div>
      </div>
      <button class="sb-rm" title="从列表移除" onclick="event.stopPropagation(); removeProject('${esc(p.id)}', '${esc(p.name)}')">×</button>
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
    document.getElementById('top-name').textContent = '全局记忆';
    document.getElementById('top-path').textContent = '~/.relaymemo/global.sqlite3';
    document.getElementById('project-meta').innerHTML = '';
    return;
  }
  if (!activeProjectId) {
    tabsEl.classList.add('hidden');
    document.getElementById('tab-welcome').classList.remove('hidden');
    document.getElementById('tab-handoffs').classList.add('hidden');
    document.getElementById('tab-memories').classList.add('hidden');
    document.getElementById('tab-connect').classList.add('hidden');
    document.getElementById('top-name').textContent = 'RelayMemo';
    document.getElementById('top-path').textContent = '';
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
  document.getElementById('sb-global-sub').textContent = `${data.global_memory_count} 条`;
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
  await loadMemories();
});

window.removeProject = async function(pid, name) {
  if (!confirm(`从列表移除 "${name}"？（不会删除本地文件）`)) return;
  try {
    await api('/api/projects/' + encodeURIComponent(pid), { method: 'DELETE' });
    if (activeProjectId === pid) activeProjectId = '';
    await loadProjects();
    syncViewVisibility();
    if (activeMode === 'project' && activeProjectId) await refreshActiveWorkspace();
    toast(`已移除 ${name}`);
  } catch (err) {
    toast(err.message);
  }
};

document.getElementById('btn-pick-folder').addEventListener('click', async () => {
  const btn = document.getElementById('btn-pick-folder');
  btn.disabled = true;
  btn.textContent = '选择中…';
  try {
    const res = await api('/api/projects/pick', { method: 'POST', body: '{}' });
    if (!res.cancelled && res.project) {
      await loadProjects(res.project.id);
      await selectProject(res.project.id);
      toast(`已添加 ${res.project.name}`);
    }
  } catch (err) {
    toast(err.message);
  } finally {
    btn.disabled = false;
    btn.textContent = '+ 添加项目';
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
    toast(`已添加 ${res.name}`);
  } catch (err) {
    toast(err.message);
  }
});

document.querySelectorAll('#project-tabs button').forEach(btn => {
  btn.addEventListener('click', () => switchTab(btn.dataset.tab));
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
  searchTimer = setTimeout(() => { activePage = 0; loadMemories(); }, 250);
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
    <span class="stat"><span class="dot ${g.in_git ? 'ok' : 'warn'}"></span>${g.in_git ? esc(g.branch || 'detached') + ' · ' + esc((g.head || '').slice(0, 7)) : '非 Git 目录'}</span>
    <span class="stat">${ov.task_count} 交接</span>
    <span class="stat">${ov.project_memory_count} 记忆</span>
  `;
  renderManualSnippets(ov);
}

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
          <span class="badge">${esc(s.source_label)}</span>
          <span>${esc(fmtTime(s.updated_at))}</span>
          <span>${s.turn_count} 轮</span>
          ${s.last_reply ? '' : '<span class="badge warn">未完成</span>'}
        </div>
      </div>
      <div class="sess-acts">
        <button class="btn sm" onclick="grabSessionCard('${esc(s.source)}', '${esc(s.session_id)}')">复制上下文</button>
        <button class="btn ghost sm" onclick="convertSessionToTask('${esc(s.source)}', '${esc(s.session_id)}')">保存</button>
      </div>
    </div>
  `).join('');
}

window.grabSessionCard = async function(source, sid) {
  try {
    const data = await api(`/api/sessions/${encodeURIComponent(source)}/${encodeURIComponent(sid)}/handoff${pidParam('?')}`);
    await copyText(data.card, '已复制上下文');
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
  toast('已刷新');
});

async function loadConnectors() {
  if (!activeProjectId) return;
  const data = await api(`/api/connectors?target_scope=${encodeURIComponent(activeConnScope)}${pidParam('&')}`);
  currentConnectors = data.items;
  const managedCount = currentConnectors.filter(c => c.managed).length;
  document.getElementById('conn-summary').textContent = `已接入 ${managedCount} / ${currentConnectors.length}`;

  document.getElementById('connector-grid').innerHTML = currentConnectors.map(c => {
    let statusBadge = '<span class="badge">未检测到</span>';
    let actionBtn = `<button class="btn sm" onclick="openConnectorPreview('${esc(c.id)}', 'connect')">配置</button>`;
    if (c.ownership === 'managed') {
      statusBadge = '<span class="badge ok">已接入</span>';
      actionBtn = `<button class="btn sm danger" onclick="openConnectorPreview('${esc(c.id)}', 'disconnect')">移除</button>`;
    } else if (c.ownership === 'manual' || c.ownership === 'modified') {
      statusBadge = '<span class="badge warn">手动配置</span>';
      actionBtn = '<button class="btn sm" disabled>只读</button>';
    } else if (c.ownership === 'invalid') {
      statusBadge = '<span class="badge err">格式异常</span>';
      actionBtn = '<button class="btn sm" disabled>需修复</button>';
    } else if (c.detected) {
      statusBadge = '<span class="badge">未配置</span>';
    }
    return `
      <article class="card ${!c.detected && !c.connected ? 'dim' : ''}">
        <div class="card-head">
          <h3 class="card-title">${esc(c.name)}</h3>
          ${statusBadge}
        </div>
        <div class="card-meta"><code>${esc(c.config_path)}</code></div>
        ${c.note ? `<div class="card-meta" style="color:var(--warn);">${esc(c.note)}</div>` : ''}
        <div class="card-actions">${actionBtn}</div>
      </article>
    `;
  }).join('');
}

window.openConnectorPreview = async function(id, action) {
  try {
    const prev = await api(`/api/connectors/${encodeURIComponent(id)}/preview?action=${action}&target_scope=${encodeURIComponent(activeConnScope)}${pidParam('&')}`);
    document.getElementById('dlg-prev-title').textContent =
      action === 'connect' ? `写入 ${prev.name} 配置` : `移除 ${prev.name} 配置`;
    document.getElementById('dlg-prev-path').textContent = prev.config_path;
    document.getElementById('dlg-prev-desc').textContent = action === 'connect'
      ? '写入前会自动校验语法并生成时间戳 .bak 备份，不影响其他配置。'
      : '仅移除由 RelayMemo 写入的条目，不删除任何项目数据。';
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
        toast(action === 'connect' ? `已写入 ${res.name}` : `已移除 ${res.name}`);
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
  toast('已刷新');
});

function renderManualSnippets(ov) {
  const codexCfg = `[mcp_servers.relaymemo]\ncommand = "${ov.command}"\nargs = ["--project", "${ov.project}", "mcp"]`;
  const jsonCfg = JSON.stringify({ mcpServers: { relaymemo: { command: ov.command, args: ["--project", ov.project, "mcp"] } } }, null, 2);
  document.getElementById('manual-snippets').innerHTML = `
    <div class="card">
      <div class="card-head">
        <h4 class="card-title">TOML (Codex)</h4>
        <button class="btn sm" onclick='copyText(${JSON.stringify(codexCfg)}, "已复制")'>复制</button>
      </div>
      <pre class="code">${esc(codexCfg)}</pre>
    </div>
    <div class="card">
      <div class="card-head">
        <h4 class="card-title">JSON (Claude / Cursor)</h4>
        <button class="btn sm" onclick='copyText(${JSON.stringify(jsonCfg)}, "已复制")'>复制</button>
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
    wrap.innerHTML = `<div class="empty" style="grid-column:1/-1;">暂无记忆记录。</div>`;
    pager.classList.add('hidden');
    return;
  }
  wrap.innerHTML = currentMemories.map(item => `
    <article class="card">
      <div class="card-head">
        <h3 class="card-title">${esc(item.title)}</h3>
        <div style="display:flex;gap:4px;flex-shrink:0;">
          ${item.scope === 'global' ? '<span class="badge">全局</span>' : ''}
          <span class="badge ${item.stale ? 'warn' : ''}">${esc(CAT_LABELS[item.category] || item.category)}</span>
        </div>
      </div>
      <div class="card-meta">
        <code>${esc(item.key)}</code>
        <span>${esc(item.source_agent)}</span>
        <span>${esc(fmtTime(item.updated_at))}</span>
        ${item.stale ? '<span class="badge warn">关联文件已变</span>' : ''}
      </div>
      <p class="card-content">${esc(item.content)}</p>
      ${(item.tags.length || item.refs.length) ? `
        <div class="card-meta">
          ${item.tags.map(t => `<span class="badge">#${esc(t)}</span>`).join('')}
          ${item.refs.map(r => `<span class="ref-item ${item.stale_refs[r] ? 'stale' : ''}">${esc(r)}</span>`).join('')}
        </div>
      ` : ''}
      <div class="card-actions">
        <button class="btn ghost sm" onclick="editMemory('${esc(item.key)}', '${esc(item.scope)}')">编辑</button>
        <button class="btn ghost sm" style="color:var(--err);" onclick="deleteMemory('${esc(item.key)}', '${esc(item.scope)}')">删除</button>
      </div>
    </article>
  `).join('');

  const totalPages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  if (totalPages > 1) {
    pager.classList.remove('hidden');
    pager.innerHTML = `
      <button class="btn sm" ${activePage <= 0 ? 'disabled' : ''} onclick="goPage(${activePage - 1})">上一页</button>
      <span>${activePage + 1} / ${totalPages}（共 ${total} 条）</span>
      <button class="btn sm" ${activePage + 1 >= totalPages ? 'disabled' : ''} onclick="goPage(${activePage + 1})">下一页</button>
    `;
  } else {
    pager.classList.add('hidden');
  }
}

window.goPage = function(p) { activePage = Math.max(0, p); loadMemories(); };

window.editMemory = function(key, scope) {
  const item = currentMemories.find(m => m.key === key && m.scope === scope);
  if (!item) return;
  document.getElementById('dlg-mem-title').textContent = '编辑记忆';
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
  if (!confirm(`确定删除记忆 "${key}"？`)) return;
  try {
    const extraPid = scope === 'global' ? '' : pidParam('&');
    await api(`/api/memories/${encodeURIComponent(key)}?scope=${encodeURIComponent(scope)}${extraPid}`, { method: 'DELETE' });
    toast('已删除');
    await loadProjects(activeProjectId);
    await loadMemories();
    if (activeMode === 'project') await loadOverview();
  } catch (err) {
    toast(err.message);
  }
};

document.getElementById('btn-new-mem').addEventListener('click', () => {
  document.getElementById('dlg-mem-title').textContent = '新建记忆';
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
    toast('已保存');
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
    wrap.innerHTML = `<div class="empty" style="border:none;">暂无交接记录</div>`;
    document.getElementById('task-detail').innerHTML = `<div class="empty" style="border:none;">可以从上方「最近会话」直接保存，或点击「+ 新建交接」。</div>`;
    return;
  }
  if (!activeTask || !data.items.some(t => t.task === activeTask)) {
    activeTask = data.items[0].task;
  }
  wrap.innerHTML = data.items.map(t => `
    <div class="task-item ${t.task === activeTask ? 'active' : ''}" onclick="selectTask('${esc(t.task)}')">
      <div class="task-name">${esc(t.task)} <span style="font-weight:400;color:var(--muted);font-size:11.5px;">r${t.revision}</span></div>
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
  const stateMap = { passed: ['通过', 'ok'], failed: ['失败', 'err'], stale: ['已过期', 'warn'], unverified: ['待核验', ''], timeout: ['超时', 'err'] };
  document.getElementById('task-detail').innerHTML = `
    <div class="card-head">
      <div>
        <h3 class="card-title">${esc(ctx.task)} · r${ctx.revision}</h3>
        <div class="card-meta" style="margin-top:2px;">${esc(fmtTime(ctx.saved_at))} · 共 ${detail.history.length} 个版本</div>
      </div>
      <button class="btn primary sm" id="btn-copy-card">复制接力卡</button>
    </div>
    <div class="card-meta">
      ${receipts.length ? receipts.map(r => {
        const [label, cls] = stateMap[r.state] || [r.state, ''];
        return `<span class="badge ${cls}">${esc(r.label)} · ${label} (${r.duration_ms}ms)</span>`;
      }).join('') : '<span class="badge">暂无检查凭据</span>'}
    </div>
    <pre class="code">${esc(detail.card)}</pre>
  `;
  document.getElementById('btn-copy-card').onclick = () => copyText(detail.card, '已复制接力卡');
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
