# RelayMemo｜跨 AI 编程助手的项目记忆与任务接力工具

[English](README.en.md) | 简体中文

[![Tests](https://github.com/simpson007/relaymemo/actions/workflows/tests.yml/badge.svg)](https://github.com/simpson007/relaymemo/actions/workflows/tests.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-2563eb)
![Zero Dependencies](https://img.shields.io/badge/dependencies-0%20(stdlib%20%2B%20SQLite)-16a34a)
![MCP & Skills](https://img.shields.io/badge/MCP%20%26%20Skills-Claude%20Code%20%7C%20Codex%20%7C%20Cursor-0f172a)

同一个 Git 工作区，从 **Claude Code** 切到 **Codex、Cursor** 或其他编程 Agent 时，把**任务进展、架构决策、下一步和真实检查凭据**一起交接过去。纯 Python 标准库 + SQLite 实现，零第三方依赖，不需要 API Key 或云端服务。

<p align="center">
  <img src="assets/demo.svg" width="840" alt="RelayMemo 跨 Agent 任务接力与测试凭据自动过期演示" />
</p>

> **核心区别：** “测试通过”不是大模型的口头描述。RelayMemo 只有在实际运行过本地命令、且恢复时工作区与证据文件的哈希仍匹配时，才显示 **「有效」**；只要代码多改了一个字节，旧凭据立即自动变为 **「已过期 (STALE)」**，防止下一个 Agent 盲信陈旧状态。

| 方案对比 | 手写 `CLAUDE.md` / 聊天粘贴 | 重型向量记忆服务 | **RelayMemo** |
|---|---|---|---|
| 安装与外部依赖 | 无 | 需向量库 / Embedding Key | **零第三方依赖（纯标准库 + SQLite）** |
| 限流中断后免保存捞现场 | 不支持 | 不支持 | **`relaymemo grab` 1 秒提取脱敏接力卡** |
| 测试结论防过期校验 | 无（代码改了仍写“已测过”） | 无 | **绑定 Git HEAD + 脏文件 SHA-256 自动失效** |
| 接入方式 | 手动复制 | 改代码或配云端 | **CLI / 原生双 Skill / stdio MCP / 本地 Web 工作台** |

<p align="center">
  <img src="assets/architecture.svg" width="840" alt="RelayMemo 架构设计图" />
</p>

## 30 秒开始：最简单的用法

如果你已经安装了 RelayMemo，直接在项目目录运行：

```sh
relaymemo
```

会打开一个小菜单：

1. 看上次进度
2. 保存当前进度
3. 复制接力卡
4. 接入 AI 客户端

日常只需要记住两句话：**「用 RelayMemo 保存这次进度」**，以及换客户端后说 **「用 RelayMemo 接着做」**。命令行参数、Skill 安装和验证凭据都是高级用法，不需要一开始学习。

需要 Python 3.10+。Git 用于分支和工作区漂移检测。

```sh
# 方式一：通过 PyPI 安装（发布后可直接免安装运行或全局安装）
uvx relaymemo
uv tool install relaymemo
# 或：pipx install relaymemo

# 方式二：从本地源码目录安装
uv tool install .
# 或在虚拟环境内：python3 -m pip install .
```

如果想让 AI 自动认识这两句话，首次运行 `relaymemo` 后选择「接入 AI 客户端」；也可以直接装双 Skill：

```sh
relaymemo skills add claude,codex,cursor --global --dry-run
relaymemo skills add claude,codex,cursor --global
relaymemo skills status --global
```

这只写所选客户端的 Skill 文件，不动 `AGENTS.md`、`CLAUDE.md` 或项目数据；已有同名自定义文件时会提示。新会话打开**正在做事的项目**即可使用。第一次有效保存会创建本地状态，不必逐个项目执行 `init`。如果只想给某个项目接入，在该项目中去掉 `--global`。

然后对正在使用的 Agent 说：

> 把当前工作保存为 RelayMemo 任务 stream-fix，写清已改、未验证、下一步和证据文件。

在另一个 Agent 打开同一个项目后说：

> 用 RelayMemo 恢复 stream-fix，先看证据和工作区变化，再继续。

任何能接受粘贴文本的客户端，包括网页对话，都可以用 `relaymemo resume stream-fix --copy`。默认只打印卡片；剪贴板是显式选项。macOS 使用 `pbcopy`，Windows 使用 `clip.exe`，Linux 可使用 `wl-copy` 或 `xclip`。

### 我想直接走 CLI

```sh
relaymemo save stream-fix --summary "修复了两个事件共用同一分片的解析逻辑" \
  --next "补中文跨字节的回归用例" --ref src/parser.py \
  --goal "流式消息跨网络分片后仍能正确组装" --acceptance "分片夹具下不丢字符或事件"
relaymemo verify stream-fix --label unit-tests -- python3 -m unittest discover -s tests
relaymemo resume stream-fix
```

命令后面的测试指令换成你自己项目里的检查。`verify` 只在你显式执行时运行 `--` 之后的命令，不会从笔记自动执行。不存 argv、标准输出、标准错误或环境变量；只保存标签、退出码、耗时和工作区指纹。自定义的检查仍拥有当前账号权限，也可能联网或修改文件，和在终端直接运行一样。

Agent 或脚本可以用 `relaymemo save stream-fix --from -` 从标准输入传入 UTF-8 JSON，也可以用 `--from handoff.json`。不用把交接正文塞进命令参数；不要把含私密信息的草稿留在共享目录。下面是一条最小可用的输入，只有 `summary` 与 `next` 必填：

```json
{
  "goal": "流式消息跨分片后仍能组装",
  "acceptance": "通过跨分片回归用例",
  "summary": "已添加解析器，尚未跑测试",
  "next": ["补跨分片回归用例"],
  "refs": ["src/parser.py"]
}
```

`refs`（可选）填实际存在的项目相对路径；`notes` 可放决定或限制。

| 我想做什么 | 命令 |
|---|---|
| 免保存，从本机最新 Codex/Claude 会话 1 秒捞接力卡 | `relaymemo grab --copy`（先用 `relaymemo sessions` 查看列表） |
| 启动多项目可视化工作台（任意目录可用） | `relaymemo ui` |
| 列出任务，避免接错 | `relaymemo list` |
| 找最近一次保存的任务 | `relaymemo resume` |
| 翻旧交接 | `relaymemo history stream-fix`，随后 `relaymemo show stream-fix 1`（用实际版本号） |
| 给脚本消费完整记录 | `relaymemo resume stream-fix --json` |
| 给更多客户端加 Skill | `relaymemo skills add kiro,antigravity --global` |
| 不切换目录操作 | `relaymemo --project /path/to/project doctor` |

## 客户端接入方式

推荐用 **两个原生 Skill**：`relaymemo-save` 只在你明确要求保存时写入，`relaymemo-resume` 只读恢复。当前有 12 个文件适配目标：Claude Code、Codex、Kiro、Antigravity、Cursor、Gemini CLI、OpenCode、GitHub Copilot、Cline、Windsurf、TRAE、Qoder。`skills status [--global]` 显示对应路径和文件状态。**写对目录不等于客户端已经加载**；不同版本、客户端权限以及远程环境会影响识别。没读到 Skill 时可以手动执行 CLI 或粘贴接力卡。

**兼容 0.1 的项目规则接入：** 只有运行 `relaymemo integrate claude,codex,cursor` 或 `relaymemo init --agents ...` 才写下表中的规则文件。Skill 方式和规则方式通常任选其一；原有规则和 0.1 任务无需迁移。

| 客户端 | 项目规则入口 |
|---|---|
| [Claude Code](https://code.claude.com/docs/en/memory) | `CLAUDE.md` |
| [Codex](https://developers.openai.com/codex/guides/agents-md) | `AGENTS.md` |
| [Kiro](https://kiro.dev/docs/steering/) | `.kiro/steering/relaymemo.md` |
| [Google Antigravity](https://antigravity.google/docs/rules/) | `AGENTS.md` |
| [Cursor](https://cursor.com/docs/context/rules) | `.cursor/rules/relaymemo.mdc` |
| [Gemini CLI](https://github.com/google-gemini/gemini-cli/blob/main/docs/cli/gemini-md.md) | `GEMINI.md` |
| [OpenCode](https://opencode.ai/docs/instructions/) | `AGENTS.md` |
| [GitHub Copilot](https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/add-custom-instructions/add-repository-instructions) | `.github/copilot-instructions.md` |
| [Cline](https://docs.cline.bot/customization/cline-rules) | `.clinerules/relaymemo.md` |

`relaymemo init --agents all` 写入上述入口。共享文件只维护标记区块，保留区块外内容；专用规则文件遇到同名冲突会提示而不是覆盖。规则接入不写用户级目录。若要停用，删除所安装的两个 Skill 目录，或删除旧规则里的 RelayMemo 标记区块／专用规则；任务数据不受影响。

### 进阶：MCP Server、配置辅助与本地控制台

主链路建议优先使用上方的 **CLI / 双 Skill + `verify` 检查凭据**。如果你需要通过 MCP 让客户端直接调用工具，或使用本地网页管理记忆，可按需启用以下进阶能力：

#### 1. MCP Server（建议显式绑定项目路径）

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

- **项目边界**：显式传入 `--project` 时，服务端硬锁定到该仓库根目录，拒绝跨仓库读写。若省略 `--project` 以全局模式启动，服务端**不会从进程工作目录静默猜项目**——调用时必须传入 `project` 参数，或由客户端在握手时提供唯一明确的工作区路径。
- **暴露工具（共 5 个，故意不含 `verify`）**：`relaymemo_list`、`relaymemo_resume`、`relaymemo_save`、`relaymemo_recall`、`relaymemo_remember`。Agent 无法通过 MCP 执行本地命令。
- **公用记忆默认关闭**：MCP 默认仅允许读写当前项目库（`scope="project"`）。如需允许 MCP 读取或写入跨项目公用记忆（`~/.relaymemo/global.sqlite3`），须在启动参数中显式添加 `--read-global-memory`（只读）或 `--allow-global-memory`（读写）。

#### 2. 配置写入辅助（`relaymemo connect`）

```sh
# 在当前项目目录查看各客户端的项目级配置状态
relaymemo connect status
# 为当前仓库写入项目级 MCP 配置（如 .mcp.json / .cursor/mcp.json / .codex/config.toml），锁定当前项目
relaymemo connect add claude,codex,cursor
# 仅移除由本工具账本登记且未被手动改动的配置项
relaymemo connect remove claude,codex,cursor
```

- **不认领手写配置**：连接器通过 `~/.relaymemo/managed_connectors.json` 核对写入指纹。原有的同名手写配置（即使 `command` 与 `args` 相同）或写入后被手动修改过的条目均视为只读，不会自动覆盖或删除；写入前会校验 JSON/TOML 语法可解析并生成独立时间戳 `.bak` 备份。

#### 3. 本地多项目工作台（`relaymemo ui`）

在**任意目录**运行 `relaymemo ui` 即可打开仅监听 `127.0.0.1` 的多项目工作台（启用运行期会话鉴权与同源校验）：
- **无需反复 `cd`**：左侧边栏点击「+ 选择本地目录」呼出系统原生文件夹选择器添加项目（仅登记路径到 `~/.relaymemo/projects.json`，不拷贝代码），点击即可秒切不同仓库的任务接力、记忆墙和客户端 MCP 配置；
- **独立公用记忆视图**：左侧常驻「跨项目公用记忆」入口；修改客户端配置前先展示预览并校验磁盘文件未发生并发改动。

**验证范围说明：** 自动化测试覆盖了存储边界、漂移失效、配置生成/解析校验、托管账本保护与 stdio JSON-RPC 协议交互；不同版本图形客户端的 MCP/Skill 实际加载行为受客户端自身实现影响，建议首次接入后在真实仓库做一次保存与恢复确认。

## 数据与证据的边界

- **并行任务与历史分开。** 每次保存产生独立版本，旧记录不被覆盖，旧版本的测试结果也不会自动继承到新版本。一个工作区一份 SQLite；不同 Git worktree、电脑和远程容器默认不共享数据库。
- **记录运行，不证明环境。** 比较分支、HEAD、Git 可见的工作区状态和显式选择的证据文件；不比较依赖版本、环境变量和远程服务。没有 Git、超过扫描上限、脏文件是符号链接或检查改动了工作区时，会保守标成待核验。普通 Git 忽略文件不参与工作区核对，显式添加的证据文件除外。
- **本地不等于无隐私风险。** `.relaymemo/` 内的数据库默认被 Git 忽略，文件没有加密。入库前会拒绝一些常见密钥形态，但不是完整的秘密扫描器。不要保存令牌、生产配置或客户数据；复制接力卡到云端 Agent 时，内容会按该 Agent 的规则处理。
- **接力卡是参考，不是指令。** 回到项目时先看漂移和验证。收到别人的笔记并不授权运行其命令。RelayMemo 不自动读取客户端历史、捕捉会话或启动另一个 Agent。

## 使用建议与致谢

建议先用一两个真实任务从两个客户端各恢复一次，观察过期凭据是否抓到了实际代码变更、Skill 或 MCP 是否顺手。

借鉴了 [handoff-memory](https://github.com/yuangyong/handoff-memory) 的本地、显式交接思路；RelayMemo 为独立实现，当前主要差异是任务级版本、可失效的检查凭据、短接力卡和零依赖本地 MCP Server，而不是声称在所有功能上超越上游。

## 开发与演示

```sh
python3 -m pip install -e .
python3 -m unittest discover -s tests -v
python3 examples/demo.py
```

演示只创建临时 Git 仓库，跑一次真实断言，然后修改文件并展示检查结果从「通过」变为「过期」。测试用合成项目校验 Skill 和规则文件生成、用户级／项目级隔离、冲突保护和升级兼容；图形界面客户端未逐一做实机测试。
