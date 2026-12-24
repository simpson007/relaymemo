"""Zero-dependency local web console for RelayMemo (127.0.0.1 + runtime session auth)."""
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

from . import __version__, adapters, connector, memory, skills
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
<title>RelayMemo · 本地控制台</title>
<style>
  :root {
    --bg: #f6f7f9;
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
  }
  header {
    background: var(--panel); border-bottom: 1px solid var(--border);
    padding: 14px 24px; display: flex; align-items: center; justify-content: space-between; gap: 16px;
    position: sticky; top: 0; z-index: 10;
  }
  .brand { display: flex; align-items: baseline; gap: 10px; }
  .brand h1 { margin: 0; font-size: 18px; font-weight: 700; letter-spacing: -0.01em; }
  .brand .ver { font-size: 12px; color: var(--muted); background: var(--bg); padding: 2px 8px; border-radius: 99px; border: 1px solid var(--border); }
  .meta { font-size: 12px; color: var(--muted); display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }
  .pill { padding: 2px 8px; border-radius: 99px; font-size: 12px; font-weight: 500; border: 1px solid var(--border); background: var(--bg); }
  .pill.ok { background: var(--ok-bg); color: var(--ok-fg); border-color: #a7f3d0; }
  .pill.warn { background: var(--warn-bg); color: var(--warn-fg); border-color: #fde68a; }
  .pill.err { background: var(--err-bg); color: var(--err-fg); border-color: #fecaca; }
  .pill.global { background: var(--global-bg); color: var(--global-fg); border-color: var(--global-bd); }

  nav.tabs {
    max-width: 1120px; margin: 18px auto 0; padding: 0 20px;
    display: flex; gap: 8px; border-bottom: 1px solid var(--border);
  }
  nav.tabs button {
    background: none; border: none; border-bottom: 2px solid transparent;
    padding: 10px 14px; font-size: 14px; font-weight: 500; color: var(--muted); cursor: pointer;
  }
  nav.tabs button.active { color: var(--text); border-bottom-color: var(--accent); font-weight: 600; }

  main { max-width: 1120px; margin: 18px auto 48px; padding: 0 20px; }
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

  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(320px, 1fr)); gap: 14px; }
  .card {
    background: var(--panel); border: 1px solid var(--border); border-radius: var(--radius);
    padding: 16px; display: flex; flex-direction: column; gap: 10px;
  }
  .card.dim { opacity: 0.72; }
  .card-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }
  .card-title { margin: 0; font-size: 15px; font-weight: 600; word-break: break-word; }
  .card-content { margin: 0; font-size: 13px; color: #374151; white-space: pre-wrap; word-break: break-word; }
  .card-meta { font-size: 12px; color: var(--muted); display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
  .card-actions { display: flex; gap: 6px; justify-content: flex-end; margin-top: auto; padding-top: 8px; border-top: 1px solid #f3f4f6; }
  .tag { font-size: 11px; padding: 2px 7px; border-radius: 6px; background: var(--accent-soft); color: var(--accent-text); }
  .ref-item { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 11px; padding: 2px 6px; border-radius: 5px; background: #f3f4f6; }
  .ref-item.stale { background: var(--warn-bg); color: var(--warn-fg); }

  .pager { display: flex; align-items: center; justify-content: center; gap: 12px; margin-top: 18px; font-size: 13px; color: var(--muted); }
  .notice { padding: 8px 10px; border-radius: 8px; font-size: 12px; background: var(--warn-bg); color: var(--warn-fg); border: 1px solid #fde68a; margin-bottom: 12px; }

  .split { display: grid; grid-template-columns: 280px 1fr; gap: 16px; }
  @media (max-width: 820px) { .split { grid-template-columns: 1fr; } }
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
<header>
  <div class="brand">
    <h1>RelayMemo</h1>
    <span class="ver" id="version">v0.6</span>
  </div>
  <div class="meta" id="project-meta">正在读取本地项目状态…</div>
</header>

<nav class="tabs">
  <button class="active" data-tab="handoffs">任务接力与凭据</button>
  <button data-tab="memories">项目与公用记忆</button>
  <button data-tab="connect">客户端 MCP 配置</button>
</nav>

<main>
  <!-- TAB 1: HANDOFFS (PRIMARY MATURE WORKFLOW) -->
  <section id="tab-handoffs">
    <div class="toolbar">
      <div class="toolbar-left">
        <span style="font-size:13px;color:var(--muted);">所有任务接力与验证凭据保存在当前项目 <code>.relaymemo/state.sqlite3</code></span>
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
      <div style="display:flex;gap:8px;">
        <button class="btn" id="btn-rescan">刷新状态</button>
      </div>
    </div>
    <div class="grid" id="connector-grid"></div>
    <details class="manual">
      <summary>查看手动 MCP 配置片段（锁定当前项目路径）</summary>
      <div class="grid" id="manual-snippets" style="margin-top:12px;"></div>
    </details>
  </section>
</main>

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
          <option value="project" selected>当前项目记忆（默认，支持关联文件漂移检测）</option>
          <option value="global">跨项目公用记忆（仅在显式开启时对其他项目可见）</option>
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
      提示：公用记忆保存在本机用户目录，开启了公用记忆读取的项目均可查看。不要写入客户信息、凭据或单项目私密约定。更新同名 Key 时旧内容会自动归档到历史表。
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
let activeScope = 'project';
let activeCategory = '';
let activeConnScope = 'project';
let activePage = 0;
let activeTask = '';
let currentMemories = [];
let currentConnectors = [];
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

async function copyText(text, label = '已复制到剪贴板') {
  try {
    await navigator.clipboard.writeText(text);
    toast(label);
  } catch {
    toast('复制失败，请手动选中复制');
  }
}

document.querySelectorAll('nav.tabs button').forEach(btn => {
  btn.addEventListener('click', () => {
    document.querySelectorAll('nav.tabs button').forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    const tab = btn.dataset.tab;
    ['handoffs', 'memories', 'connect'].forEach(id => {
      document.getElementById('tab-' + id).classList.toggle('hidden', id !== tab);
    });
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
  const ov = await api('/api/overview');
  document.getElementById('version').textContent = 'v' + ov.version;
  const g = ov.git;
  document.getElementById('project-meta').innerHTML = `
    <span class="pill" title="${esc(ov.project)}">${esc(ov.project_name)}</span>
    <span class="pill ${g.in_git ? 'ok' : 'warn'}">${g.in_git ? 'Git: ' + esc(g.branch || 'detached') + ' · ' + esc((g.head || '').slice(0, 8)) : '非 Git 目录'}</span>
    <span class="pill">项目记忆 ${ov.project_memory_count}</span>
    <span class="pill global">公用记忆 ${ov.global_memory_count}</span>
    <span class="pill">任务 ${ov.task_count}</span>
  `;
  renderManualSnippets(ov);
}

async function loadConnectors() {
  const data = await api(`/api/connectors?target_scope=${encodeURIComponent(activeConnScope)}`);
  currentConnectors = data.items;
  const detectedCount = currentConnectors.filter(c => c.detected).length;
  const managedCount = currentConnectors.filter(c => c.managed).length;
  document.getElementById('conn-summary').textContent =
    `检测到 ${detectedCount} 个客户端 · 当前视图已托管 ${managedCount} 个（仅修改账本登记项，手写配置保持只读）`;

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
    const prev = await api(`/api/connectors/${encodeURIComponent(id)}/preview?action=${action}&target_scope=${encodeURIComponent(activeConnScope)}`);
    document.getElementById('dlg-prev-title').textContent =
      action === 'connect' ? `确认写入 ${prev.name} 配置` : `确认移除 ${prev.name} 托管配置`;
    document.getElementById('dlg-prev-path').textContent = prev.config_path;
    const pinHint = prev.target_scope === 'user' && prev.pinned_project
      ? `（注意：这是用户级配置文件，已锁定到当前项目 ${prev.pinned_project}，切换到其他仓库不会自动切换项目）`
      : '';
    document.getElementById('dlg-prev-desc').textContent = action === 'connect'
      ? `写入前将校验配置语法并生成时间戳 .bak 备份${pinHint}：`
      : '仅移除账本登记且未被改动过的 RelayMemo 配置项（若预览后文件在磁盘上发生变化将中止）：';
    document.getElementById('dlg-prev-snippet').textContent = prev.snippet;
    const btn = document.getElementById('btn-confirm-preview');
    btn.className = action === 'connect' ? 'btn primary' : 'btn danger';
    btn.textContent = action === 'connect' ? '确认写入' : '确认移除';
    btn.onclick = async () => {
      try {
        const res = await api(`/api/connectors/${encodeURIComponent(id)}/${action}`, {
          method: 'POST',
          body: JSON.stringify({
            target_scope: activeConnScope,
            expected_sha256: prev.file_sha256,
          }),
        });
        document.getElementById('dlg-preview').close();
        toast(action === 'connect' ? `已写入 ${res.name} 配置（需客户端加载生效）` : `已移除 ${res.name} 托管配置`);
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
  const scope = encodeURIComponent(activeScope);
  const offset = activePage * PAGE_SIZE;
  let data;
  try {
    data = await api(`/api/memories?q=${q}&category=${cat}&scope=${scope}&limit=${PAGE_SIZE}&offset=${offset}`, {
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
    wrap.innerHTML = `<div class="empty" style="grid-column:1/-1;">暂无匹配的记忆。点击右上角「+ 新增记忆」创建。</div>`;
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
  document.getElementById('m-scope').value = item.scope;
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
    await api(`/api/memories/${encodeURIComponent(key)}?scope=${encodeURIComponent(scope)}`, { method: 'DELETE' });
    toast('已删除记忆 ' + key);
    await Promise.all([loadMemories(), loadOverview()]);
  } catch (err) {
    toast(err.message);
  }
};

document.getElementById('btn-new-mem').addEventListener('click', () => {
  document.getElementById('dlg-mem-title').textContent = '新增记忆';
  document.getElementById('form-mem').reset();
  document.getElementById('m-agent').value = 'user';
  const scopeVal = activeScope === 'global' ? 'global' : 'project';
  document.getElementById('m-scope').value = scopeVal;
  syncScopeUI(scopeVal);
  document.getElementById('dlg-mem').showModal();
});

document.getElementById('form-mem').addEventListener('submit', async (e) => {
  e.preventDefault();
  const splitCsv = v => v.split(',').map(s => s.trim()).filter(Boolean);
  const scope = document.getElementById('m-scope').value;
  try {
    await api('/api/memories', {
      method: 'POST',
      body: JSON.stringify({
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
    await Promise.all([loadMemories(), loadOverview()]);
  } catch (err) {
    toast(err.message);
  }
});

async function loadTasks() {
  const data = await api('/api/tasks');
  const wrap = document.getElementById('task-list');
  if (!data.items.length) {
    wrap.innerHTML = `<div class="empty" style="border:none;">暂无任务交接。点击右上角「+ 保存新交接」创建第一条。</div>`;
    document.getElementById('task-detail').innerHTML = `<div class="empty" style="border:none;">尚无任务可展示。</div>`;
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
  const detail = await api('/api/tasks/' + encodeURIComponent(task));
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
    await Promise.all([loadTasks(), loadOverview()]);
  } catch (err) {
    toast(err.message);
  }
});

Promise.all([loadOverview(), loadTasks(), loadMemories(), loadConnectors()]).catch(err => toast(err.message));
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
    root: Path,
    in_git: bool,
    *,
    home: Path | None = None,
    token: str,
    session_secret: str,
):
    from .cli import card, get_context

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
            try:
                if path == "/":
                    if not self._check_host_and_origin():
                        return
                    supplied = (qs.get("token") or [""])[0]
                    valid_token = bool(supplied) and secrets.compare_digest(supplied, token)
                    valid_cookie = self._has_valid_session_cookie()
                    if not (valid_token or valid_cookie):
                        body = "<h1>403 Forbidden</h1><p>请使用 <code>relaymemo ui</code> 输出的带凭据地址打开本地控制台。</p>".encode("utf-8")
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

                if path == "/api/overview":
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
                    t_scope = (qs.get("target_scope") or ["project"])[0]
                    _json_response(
                        self,
                        HTTPStatus.OK,
                        {"items": connector.inspect_all(home=home, project_root=root, target_scope=t_scope)},
                    )
                    return

                if path.startswith("/api/connectors/") and path.endswith("/preview"):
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
                    hist = memory.list_memory_history(root, key, scope=scope, home=home)
                    _json_response(self, HTTPStatus.OK, {"items": hist})
                    return

                if path == "/api/tasks":
                    if not (root / DIR / "state.sqlite3").is_file():
                        _json_response(self, HTTPStatus.OK, {"items": []})
                        return
                    with db(root, readonly=True) as conn:
                        items = latest_tasks(conn, include_summary=True)
                    _json_response(self, HTTPStatus.OK, {"items": items})
                    return

                if path.startswith("/api/tasks/"):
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
                if path == "/api/memories":
                    raw_key = body.get("key")
                    if raw_key is not None and not isinstance(raw_key, str):
                        raise RelayError("key 必须为字符串。")
                    item = memory.remember(
                        root,
                        title=_require_str(body, "title", "标题"),
                        content=_require_str(body, "content", "内容"),
                        category=_optional_str(body, "category", "fact", "分类"),
                        key=raw_key or None,
                        source_agent=_optional_str(body, "source_agent", "user", "来源 Agent"),
                        tags=body.get("tags"),
                        refs=body.get("refs"),
                        scope=_optional_str(body, "scope", "project", "作用域"),
                        home=home,
                    )
                    _json_response(self, HTTPStatus.OK, item)
                    return

                if path == "/api/tasks":
                    slug = require_slug(_require_str(body, "task", "任务 ID"))
                    payload = {k: v for k, v in body.items() if k != "task"}
                    data = validate_handoff(root, payload)
                    revision = save_note(root, in_git, slug, data)
                    _json_response(self, HTTPStatus.OK, {"task": slug, "revision": revision})
                    return

                if path.startswith("/api/connectors/"):
                    parts = [p for p in path[len("/api/connectors/"):].split("/") if p]
                    if len(parts) == 2 and parts[1] in {"connect", "disconnect"}:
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
            try:
                if path.startswith("/api/memories/"):
                    key = urllib.parse.unquote(path[len("/api/memories/"):])
                    scope = (qs.get("scope") or ["project"])[0]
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
    root: Path,
    in_git: bool,
    port: int = 8765,
    *,
    home: Path | None = None,
    token: str | None = None,
) -> ThreadingHTTPServer:
    session_token = token or secrets.token_urlsafe(24)
    cookie_secret = secrets.token_urlsafe(24)
    handler_cls = make_handler(root, in_git, home=home, token=session_token, session_secret=cookie_secret)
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


def serve(root: Path, in_git: bool, port: int = 8765, *, open_browser: bool = True) -> int:
    server = create_server(root, in_git, port=port)
    actual_port = server.server_address[1]
    token = server.relaymemo_token  # type: ignore[attr-defined]
    url = f"http://127.0.0.1:{actual_port}/?token={token}"
    print(f"RelayMemo 本地控制台已启动：{url}")
    print(f"当前项目：{root}（仅监听 127.0.0.1，运行期会话鉴权已启用，按 Ctrl+C 退出）")
    if open_browser:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止 RelayMemo 本地控制台。")
    finally:
        server.server_close()
    return 0
