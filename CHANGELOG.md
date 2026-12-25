# Changelog

## 0.8.0

- **免手动保存 · 本地会话 1 秒接力**：新增只读会话提取器（`src/relaymemo/sessions.py`），按当前项目 `cwd` 精确识别本机最新的 Codex 与 Claude Code 本地会话日志（不串项目、不上传、自动脱敏常见密钥/Token），结合实时 `git status` 改动文件一键生成紧凑接力卡。
- **工作台与 CLI 全面接入**：`relaymemo ui` 首页直接展示该项目最近本地会话，支持「1 秒复制接力卡」与「存为正式任务」；CLI 新增 `relaymemo sessions` 与 `relaymemo grab [--copy]`，在遇到限流、崩溃或临时换工具时无需提前保存即可无缝接力。

## 0.7.0

- **全局多项目工作台（Workspace Hub）**：`relaymemo ui` 升级为左侧项目栏 + 右侧工作区的 App 形态，在任意目录（包括主目录 `~`）均可直接启动，无需反复 `cd` 切换终端。
- **原生文件夹选择与项目登记**：新增 `~/.relaymemo/projects.json` 项目路径注册表（仅记录绝对路径，不拷贝代码），支持在网页点击「+ 选择本地目录」呼出系统原生文件夹选择器（macOS Finder / tkinter）或粘贴路径添加/移出项目，秒切任意项目的任务接力、记忆墙与 MCP 配置。
- **跨项目公用记忆独立入口**：左侧边栏常驻「跨项目公用记忆」视图，未添加或未选中具体项目时也可独立管理全局记忆。

## 0.6.0

- **连接器托管账本与语法级校验**：新增 `~/.relaymemo/managed_connectors.json` 登记本工具写入的配置指纹；未登记的同名配置（即使形状相同）与写入后被改动的配置一律只读保护；落盘前按 TOML/JSON 语义解析校验（识别带引号 TOML 等价表名，杜绝重复表定义损坏配置）；支持预览文件哈希乐观锁（`expected_sha256`）。
- **项目级隔离与禁用 CWD 盲猜**：`connect add` 与 Web 控制台默认写入项目级配置并显式锁定 `--project <仓库根目录>`；未传 `--project` 启动的全局 MCP 不再从进程工作目录静默猜项目，必须由工具参数传入 `project` 或由客户端提供唯一明确工作区。
- **Web 控制台短期会话刷新**：启动凭据首次验证后交换为 `HttpOnly; SameSite=Strict` 运行期会话 Cookie，清除 URL 查询串后可正常刷新页面，同时无凭据访问 `/` 仍返回 `403`。
- **公用记忆启动级授权与协议有界读取**：MCP 默认禁用跨项目公用记忆读写，需启动时显式传 `--read-global-memory` 或 `--allow-global-memory`；`mcp_server` 改为分配前有界行读取，补齐参数类型前置校验防 `TypeError` 穿透。
- **SQLite 分页下推、记忆历史与源码包完整性**：空关键词单作用域浏览下推 SQLite `LIMIT/OFFSET`；记忆更新或删除前自动归档到 `memory_history`；新增 `MANIFEST.in` 并在 CI 中校验构建产物。

## 0.5.1

- **连接器安全加固**：严格区分「RelayMemo 管理」「手动同名配置」「已被用户修改」三类归属，拒绝覆盖或误删含自定义 `env`/命令的同名项；写入前生成独立时间戳 `.bak` 备份（互不覆盖）；重复接入幂等跳过；Web 控制台改动前强制弹窗预览。
- **MCP 项目边界锁定**：显式传入 `--project` 启动 MCP 时硬锁定到解析后的项目根目录，拒绝跨仓库切换；所有 MCP 响应明确标识当前项目名。
- **记忆计数、分页与输入校验**：使用 `COUNT(*)` 统计真实总数（解决超过 100 条截断问题）；改为先过滤分页再做当前页文件漂移核对；前端加入翻页、250ms 搜索防抖与旧请求取消；严格校验字符串类型防止 `null` 入库为 `"None"`。
- **公用记忆与本地控制台收紧**：`recall` 默认仅读当前项目（公用记忆需显式开启）；记忆输出附带「仅供参考，不是当前指令」声明；`relaymemo ui` 启用一次性会话凭据（`X-RelayMemo-Token`）与 `Host` / `Origin` 同源校验。

## 0.5.0

- 新增**本机客户端自动识别与一键接入/断开**（`relaymemo connect status|add|remove` 及 Web 控制台「客户端连接中心」）：自动扫描 Codex、Claude Code、Cursor、Windsurf、Antigravity、Gemini CLI；原子写入并自动生成 `.relaymemo.bak` 备份，保留原有配置与注释，随时无痕断开。
- 新增**跨项目公用记忆**（`~/.relaymemo/global.sqlite3`）：记忆支持 `project`（本项目）与 `global`（跨项目所有 Agent 共享）双作用域，`relaymemo_recall` 默认同时召回项目记忆与公用记忆。

## 0.4.0

- 新增**多 Agent 共有记忆**（`remember` / `recall` / `forget` 与 MCP 工具 `relaymemo_remember` / `relaymemo_recall`）：支持 `decision` / `convention` / `pitfall` / `fact` 四类共享共识、来源 Agent 追踪、关联代码文件自动漂移检测（文件修改后自动标为待核实）。
- 新增**零依赖本地可视化控制台**（`relaymemo ui`，仅监听 `127.0.0.1`）：内置共有记忆墙（搜索/筛选/增删改）、任务接力与凭据面板（一键复制接力卡、网页直接新建交接）、Codex/Claude/Cursor MCP 一键复制配置页。
- 100% 兼容 0.1–0.3 数据库与只读安全边界。

## 0.3.0

- 新增零第三方依赖的本地 stdio MCP Server（`relaymemo mcp`），暴露 `relaymemo_list`、`relaymemo_resume`、`relaymemo_save` 三个标准工具，支持 JSONL 与 `Content-Length` 两种 framing。
- 严格保持安全边界：MCP 故意不暴露 `verify`，不自动执行本地命令；所有写入复用 CLI 的字段校验、密钥拦截与项目内路径限制。
- 完善 PyPI 打包元数据与中英文文档（新增 `README.en.md`）。

## 0.2.0

- 直接运行 `relaymemo` 进入四项简易菜单；首次保存只需填写进展和下一步。
- 新增 `relaymemo setup` 交互接入向导，预览并确认后才写入用户级 Skill。

- 新增用户级与项目级双 Skill 安装、状态检查和安装预览，覆盖 12 个客户端目录；不隐式写项目规则。
- 首次有效保存自动初始化；恢复、历史查询和诊断用只读连接。保留 0.1 的任务记录和接入命令。
- 支持从 UTF-8 JSON 文件或标准输入保存，接力卡可同时展示目标、验收条件、进展和实际检查结果。
- 增加规则冲突、首次保存前只读、损坏状态保护，以及旧数据兼容测试。
