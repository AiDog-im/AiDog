<p align="center">
  <img width="140" src="site/assets/icons/icon-512.png" alt="I'm AiDog logo">
</p>

<h1 align="center">I'm AiDog（我是智能狗）</h1>

<p align="center">
  <em>您的忠实AI伙伴</em><br>
  <strong>为一个具体的人长出来的具身 AI · 但任何人都能跑起来</strong><br>
  宪法人格 + 策展记忆 + 自研核心，只效忠你一个人。<br>
  不是平台，不是助手农场——一个专属伙伴，长给你一个人，工程化到人人都能部署。
</p>

<p align="center">
  <a href="https://github.com/AiDog-im/AiDog/releases"><img src="https://img.shields.io/github/v/tag/AiDog-im/AiDog?sort=semver&style=flat-square" alt="最新版本"></a>
  <a href="https://aidog.im"><img src="https://img.shields.io/badge/website-aidog.im-2892ff?style=flat-square" alt="website"></a>
  <img src="https://img.shields.io/badge/core_tests-5985%2F5985-brightgreen?style=flat-square" alt="核心测试 5985/5985">
  <img src="https://img.shields.io/badge/console_smoke-1293%2F1293-brightgreen?style=flat-square" alt="控制台冒烟 1293/1293">
  <img src="https://img.shields.io/badge/permanently-free-ff6f00?style=flat-square" alt="永久免费">
</p>

<p align="center">
  <a href="#关于">关于</a> ·
  <a href="#核心能力">核心能力</a> ·
  <a href="#架构">架构</a> ·
  <a href="#快速开始">快速开始</a> ·
  <a href="#人工验收">人工验收</a> ·
  <a href="#质量闸">质量闸</a> ·
  <a href="#文档">文档</a> ·
  <a href="#路线图">路线图</a> ·
  <a href="#版本与升级">版本</a> ·
  <a href="#安全姿态如实">安全</a> ·
  <a href="#许可与定价">许可</a> ·
  <a href="README.md">English</a>
</p>

> 🌍 **公开仓库**（2026-10-27 转公）——issues / discussions / PR 已开放；
> 本仓即产品：源码、文档、部署与测试。
> 🟢 **永久免费，绝无例外**：无付费档、无按量计费、绝无任何功能设付费墙。

## 关于

I'm AiDog 是一个**跑在你自己机器上的个人具身 AI 伙伴**。（**aidog.im 只是本
文档站**——没有可登录的托管网页；产品是你自己 clone 并本地运行的开源仓库，控制台
只监听 `127.0.0.1`。）它构建在三个被大多数助手忽略的信条之上：

- **宪法即人格**：`SOUL.md` 位于每一轮回复上下文的最顶端。红线、语气、
  操作原则不是事后补的提示词——它们在**每一轮**都被强制执行。
- **策展记忆**：记忆是带硬预算的纯 Markdown（`MEMORY.md`、`USER.md`、
  归档分层）+ 数字记忆体协议：唯一真值、跨内核可恢复、每次 reflect 回写。
  没有你读不了、审不动的向量库。
- **自研核心**：运行时内核 `mycore` 从零自研——诚实的函数调用循环（停止
  原因明示）、**107 模块 ≈65.8k 代码行、5985 项测试**，换芯后零上游依赖。
  换的是内核，永远不换「我」。

它通过 **Telegram**、**回环 Web 控制台**、**桌面 HUD 壳**和**语音**与你
交谈——背后是 9 路渠道网关、带确定性预路由的技能系统、自然语言定时任务、
子代理、MCP，以及制度化的自进化闭环（`/learn`、`/reflect`、lint 把关写入）
——成熟度随使用积累。

**平台矩阵。** Linux 与 macOS 终端走 `install.sh`（原始参考路径）；
**Windows 10/11 原生路线**走便携 zip（`aidog-portable-windows.zip`，内置
Python 与语音运行时，**不需要 WSL2、系统 Python、Node 或管理员权限**）或
官方 PowerShell 安装器（`deploy/install.ps1`，按用户安装、创建开始菜单
快捷方式、升级保留数据）；macOS 已在 arm64 实测可用
（2026-11-12：Miniconda + conda tmux，不用 Homebrew/sudo）；iOS/Android
走聊天通道加官网——控制台只绑定在你自己机器的回环地址上，手机
访问走 SSH 隧道，设计上就没有云端控制台（[移动访问](docs/features/mobile_pwa.md)：可直接复制的配方、装到主屏的 HTTPS 前提、令牌从哪取）。WSL2 只是 Windows 上可选的 Linux 风格开发环境，不再是原生 Windows 产品的前置条件。诚实矩阵见官网 Platforms 段，
指南见 [docs/installation.md](docs/installation.md)。

**Windows 下载该选哪个？** 两者运行同一套内核；都不需要 WSL2、系统 Python、Node.js 或管理员权限。

| 文件 | 它是什么 | 适合谁 |
|---|---|---|
| `aidog-desktop-<version>-win-x64.exe`（约 102 MB） | 桌面窗口/托盘/HUD 客户端；首次启动会把完整产品文件夹（约 82 MB）下载到 `%USERPROFILE%\AiDog`，之后原生启动控制台、服务与 watchdog，并支持应用内更新 | 想要一次双击、普通桌面应用体验的人（大多数小白用户推荐） |
| `aidog-portable-windows.zip`（约 82 MB） | 完整产品本体：Web 控制台、技能、记忆、服务、内置 Python + 语音运行时；解压运行 `Start AiDog.cmd`，或用 `deploy/install.ps1` 按用户安装并创建开始菜单快捷方式 | 想要便携文件夹、只用浏览器控制台，或不想多装 Electron 外壳的人 |

**桌面 HUD 壳。** 无边框 Electron 浮层（透明度滑杆、始终置顶、托盘）以
便携归档形式发在 [GitHub Releases 页](https://github.com/AiDog-im/AiDog/releases)
—— 无安装器、无注册表项、无遥测 —— Windows 上它是原生桌面客户端：自动发现
本地安装，原生启动该文件夹的控制台、服务与 watchdog，并在应用内自更新
（不需要 WSL2）。平台状态如实列出：**Windows** 原生桌面 exe 与便携 zip 均
已验证（含原生服务激活与任务栏图标）；**Linux** 已构建 + `--selftest` 跑绿；
**macOS** 桌面外壳已构建（未签名，首次需右键 → 打开），产品本体已在 macOS
上实测（2026-11-12）。细节与真机测试清单见
[docs/features/desktop_client.md](docs/features/desktop_client.md)。

**Web3，人在闸上。** 自 v0.5.38 起，9 家场所一表打尽，挂在六个
`exchange_*` 工具之下——公开行情无需任何凭据，账户与下单工具槽位门控
（槽未配置 → 工具根本不注册）。每笔订单都走 `prepare`（干跑存计划）→
所有者在控制台批准 → `execute(plan_id)`；帽默认 `0`、市价单永不自动
批准，提现与链上转账在代码层面根本不存在。

**免费是宪法条款**：无订阅、绝无付费功能门、**产品运行时零遥测**——唯一的
计数是可选的匿名用量账本（**默认关闭**，可在 Settings 开启）与官网公开的
访问计数（均已如实注明）。你带上一个模型密钥
（或走零密钥试用路径），整个产品即刻激活。

## 核心能力

|  | 能力 | 提供什么 |
|---|---|---|
| 🧬 | **自研核心** | `mycore`：诚实停止原因的 FC 循环、fail-closed（默认拒绝）服务、看门狗、doctor 体检——107 模块、5985 测试、零上游 |
| 🎭 | **宪法人格** | `SOUL.md` 在系统栈最顶端；红线与语气每轮生效，而非抽样自人设提示词 |
| 🧠 | **策展记忆** | 有界 Markdown 预算 + 归档分层 + 数字记忆体协议；`memory` 套件 58/58 |
| 🧩 | **技能 + 确定性路由** | `SKILL.md` frontmatter（业界标准字段），路由预筛先选 TOP3 **再**加载正文——37/37 |
| ⏰ | **自然语言定时** | `/cron 明早九点发周报` → 解析、校验、调度——默认 fail-closed 待启用 |
| 🤝 | **子代理与 execute_code** | ≤3 个隔离上下文并行委派；≤8 步折叠代码执行，写前打检查点 |
| 🔌 | **MCP 客户端** | stdio + HTTP 服务器、工具 allow/deny 过滤、凭据槽、进度流式透传 |
| 🔗 | **Web3 交易所·人工审批闸** | 9 家场所一表、六个 `exchange_*` 工具——行情免凭据，账户/下单工具槽位门控（槽未配置 → 工具不注册）；`prepare`（干跑存计划）→ 所有者在控制台批准 → `execute(plan_id)`——帽默认 `0`、市价单**永不**自动批准，提现与链上转账**代码级不存在** |
| 📡 | **渠道网关** | **9 路适配器路由 + 实接 Telegram**——Discord / Slack / Email / Webhook / 钉钉 / 飞书 / 微信 / WhatsApp / Signal 适配器，逐路诚实状态 |
| 🔑 | **零密钥上手** | 试用模型起手或自带密钥；密钥只住 `secrets.env`（0600）且**绝不回显**——只报槽名 |
| 💬 | **全链路流式** | 上游 SSE 流式、Telegram typing 心跳、控制台流式聊天卡片 |
| 🎛️ | **自适应菜单** | 17 条命令全部落在 Telegram 上限内，另有内联菜单页（模型 · 语言 · 声音 · 状态 · 帮助 · 版本 · 更多）；本地使用计数器把真实习惯变成 **常用** 快捷——默认只提议不代劳（`auto_add` 出厂关闭），只记计数与动作 id，不记你说了什么，也不上云 |
| ⚡ | **纯本地·可移植** | 核心仅用标准库（语音/图像为懒加载可选件），服务绑本地回环，SSE 流式贯穿全程，`execute_code` 把多步执行折叠成一轮往返 |
| 🖥️ | **回环 Web 控制台** | 十个视图——总览 · 聊天 · 技能 · 实时流 · Sniff · 交易所 · 社区 · 自进化 · 帮助 · 设置（用量与语音是卡片）：带修复深链的激活清单、凭据槽编辑器（37 槽——只显槽名与长度，绝不渲染值）、可删除的 cron 列表、能力总览网格、渠道表单带发信测试、钩子编辑器、自进化排程、Web3 帽、**连接**卡（Cloudflare + GitHub 令牌槽、逐条 scope 清单只读为默认姿态、真实只读测试调用）、**桥接**卡（你自己部署在自己账号上的反向代理——显式目标白名单、一键急停、每个被代理请求一行审计），另有**备份与恢复**卡（口令保护的 `.ckx` 导出：凭据 · 设置 · 记忆，浏览器内加密、下载前先做往返自检），其**智能体备份**分区把同一次加密运行交给内置 CKX CLI 定时执行——Node 探测、口令槽在场状态、本地调用计数与一键 MCP 开关全部读自服务端——默认绑 `127.0.0.1`，写操作需令牌 |
| 🖼️ | **媒体内建** | 本地 STT 语音会话 + 模糊唤醒、TTS 播报、BYOK 图像生成、Telegram 发图 |
| 🖥️ | **桌面 HUD 壳** | Electron 无边框壳：透明度滑杆、置顶、托盘——Windows 原生 exe 可原生启动控制台、服务与 watchdog（无需 WSL2）；Linux 打包已验证；macOS 外壳未签名 |
| 👥 | **多 profile 全隔离** | `AIDOG_PROFILE` 选择完全隔离的档案（设置/密钥/状态/身体层）——隔离闸 63/63 + 真机 E2E 18 腿 |
| 🩺 | **自愈运维** | `aidog doctor` 体检 + 控制台一键 **Run doctor** 按钮、重启看门狗、带脏树守卫的一键升级、在线后台**静默升级**（启动时 + 可配置小时数，空闲时自动执行），另有控制台内**重启 / 检查更新 / 应用更新**控件 |
| 🆓 | **永久免费** | 永久承诺：产品/文档/打包零付费触点——出现任何收费即视为缺陷 |

## 架构

```text
┌───────────────────────────────────────────────────────────────────┐
│  入口层                                                            │
│   Telegram · Web 控制台(127.0.0.1) · 桌面 HUD · 语音 · CLI          │
└──────────────────────────────┬────────────────────────────────────┘
                               │
┌──────────────────────────────▼────────────────────────────────────┐
│  内核层 — mycore（自研、可替换、零上游）                             │
│   loop · tools · memory · compact · scheduler · subagents · mcp    │
│   checkpoint · modeltier · channels(9) · exchanges                 │
│   stt/imagegen · browser                                           │
└──────────────────────────────┬────────────────────────────────────┘
                               │
┌──────────────────────────────▼────────────────────────────────────┐
│  身体层 — overlay/（本仓自持，与内核解耦）                           │
│   宪法(SOUL) · 记忆槽 · 技能 · 钩子 · 语言包                         │
└──────────────────────────────┬────────────────────────────────────┘
                               │
┌──────────────────────────────▼────────────────────────────────────┐
│  业务层 — adapters/ · web/ · desktop/ · deploy/                    │
│   模型供应商(BYOK) · 渠道凭据 · 控制台 · 桌面壳                      │
└───────────────────────────────────────────────────────────────────┘
```

三层分离就是重点：**换的是内核，永远不换「我」**。内核可替换，身体层与
业务资产归我们所有。

## 快速开始

> 🌍 **公开仓库：** `git clone` 无需任何凭据。机器级 `credential.helper`
> （如已登录的 `gh`）仍可能劫持其他远端的认证——详见
> [`docs/installation.md`](docs/installation.md)。

```bash
git clone https://github.com/AiDog-im/AiDog.git aidog && cd aidog  # 公开仓库
bash deploy/install.sh        # 一条命令：预检 + 建档 + 启动 + 自验
aidog setup                   # 交互向导：逐槽引导填写
```

`deploy/install.sh` 幂等（可安全重跑），并**只报缺失槽名、绝不回显值**：

| 退出码 | 含义 |
|---|---|
| `0` | 完全就绪——doctor 干净、服务已建档、控制台健康 |
| `2` | 已安装，但凭据/模型槽仍待补（fail-closed 设计内） |
| `1` | 硬失败（缺前置依赖、端口冲突、启动失败） |

`aidog setup` 是交互式续填：只提示仍为空的槽、隐藏输入、每次写入都读回
校验、绝不回显值。参数：`--check`（只读报告）、`--yes`（非交互）、
`--no-boot`（只建档不起服务）。

然后：

1. 打开控制台 **http://127.0.0.1:19167**
2. 设置面板 → 填模型端点 + 密钥、Telegram bot token + allowlist
   （或直接跑 `aidog setup`）
3. 聊天卡片发一句话——流式回复即模型链路通
4. Telegram → allowlist 内账号给 bot 发 `/help`

完整指南：[`docs/installation.md`](docs/installation.md)。

## 命令

**Telegram**（仅限 allowlist 内账号；含示例的完整参考：
[`docs/commands.md`](docs/commands.md)）：

| 命令 | 一句话 |
|---|---|
| `/help` | 列出全部命令 |
| `/reset` | 归档本聊天的会话、重新开始 |
| `/rewind [n]` · `/rewind`（回复消息时用） | 丢弃末尾 n 条消息，或从被回复消息起全部丢弃 |
| `/model [id]` | 查看或设置本聊天的模型 |
| `/status` | 轮数 · 模型 · 运行时长 |
| `/lang [code]` | 查看或切换回复语言 |
| `/learn memory <text>` / `/learn skill <slug> :: <描述> :: <正文>` | 记录一条经验（过 lint 闸） |
| `/reflect [daily\|weekly\|monthly]` | 生成周期 reflect 骨架（只写事实） |
| `/evolution` | 自进化循环状态 |
| `/cron [add [message\|prompt] <spec> :: <text> \| del <id> \| pause <id> \| resume <id> \| run <id> \| catchup <id> on|off]` | 自然语言 cron 任务 + 单任务 暂停/恢复/立即跑/错过补跑策略（0.5.84） |
| `/checkpoint [restore <id>]` | 文件检查点 + 回滚 |
| `/version` | 已装版本 vs 最新版本 |

**本机 CLI**：`bash deploy/install.sh`（置备 + 启动 + 校验）·
`aidog setup`（引导向导）· `aidog doctor`（体检闸）·
`aidog update apply`（升级；`aidog update` = 只读检查）。

完整参考：[`docs/commands.md`](docs/commands.md)。

## 人工验收

自动化 E2E 覆盖本机栈；**人工抽查**是验收的最后一环。速查：

```bash
python3 deploy/aidog_doctor.py       # 体检：13 checks · 0 FAIL · 20 SKIP
bash deploy/boot_services.sh status  # 控制台 + 服务 + 看门狗全绿
bash deploy/run_service.sh --check   # 就绪 rc=0
python3 deploy/aidog_update.py check # 版本通道：up to date
```

逐个走控制台视图（总览 → 设置写读回环 → 聊天卡片 → 实时流 → 交易所 →
自进化），给 Telegram 发一条 `/help`，并确认任何地方都看不到密钥原文。
完整清单（含全新机器安装路径）见
**[`docs/manual_verification.md`](docs/manual_verification.md)**。

## 质量闸

每次发版都在干净树上全绿才切：

| 套件 | 结果 |
|---|---|
| `mycore` 核心套件 | **5985/5985** |
| 控制台冒烟（真实 HTTP） | **1293/1293**（在一次性离线控制台上运行，模型与语音使用本地测试替身） |
| 技能路由 | **37/37** |
| 记忆持久化 | **58/58** |
| 安装向导 | **130/130** |
| 多 profile 隔离（离线 + 子进程对拍） | **63/63** |
| 桌面壳（`node --test`） | **23/23** |
| `aidog doctor` | **0 FAIL · 0 WARN**（出站全断时如实报环境 WARN） |
| 发布闸（deny-by-default 清单） | **READY** |
| 真机 E2E | profiles **18/18** · channels **12/12** · 国内渠道 **46/46** · 管线 **39/39** · web3 只读 **33/33** · web3 审批 **61/61** · 前端覆盖 **62/62** · 前端 UI **45/45** · 激活 **81/81** · 激活 UI **50/50** · 设置矩阵 **63/63** + UI **20/20** · 守夜任务 **65/65** · 编排看板 **63/63** · 审批挂起 **73/73** · 技能目录（结构检查通过，渲染腿需 Chromium） · 远端目录 **58/58** · 技能安装 API **65/65** · 技能 UI **23/23** · 技能一致 **124/124** · 网关 UI **26/26** · CKX 往返 **39/39** · 控制台 UI 探针 **21/21** + **22/22** · 区域 API **28/28** · 区域 UI **20/20** |

目录规模：**32 个注册工具** · **9 家交易所场所** · **28 套真机
E2E**——全部全绿。

语言包：`en`（默认）+ `zh` 各 **3373 键**，parity lint 把关；官网另有
**424 键**双语站包。

## 文档

- [`docs/installation.md`](docs/installation.md) — 安装、槽位、向导
- [`docs/features/`](docs/features/) — **88 份能力文档**，一项能力一档
  （渠道、记忆、定时、子代理、MCP、语音、桌面、profile、工具开关……），
  每份都写明诚实边界
- [`docs/manual_verification.md`](docs/manual_verification.md) — 人工验收清单
- [`docs/security_checklist.md`](docs/security_checklist.md) — 安全审查清单
- **[aidog.im](https://aidog.im)** — 产品官网（双语、PWA、AI 可读 `llms.txt`）

**52 份一览**（分八组，每组一行）：

- **代理循环与工具** — [`acp`](docs/features/acp.md)（ACP v1 stdio 服务器）· [`openai_api_server`](docs/features/openai_api_server.md)（OpenAI 兼容 `/v1` 网关）· [`terminal_backends`](docs/features/terminal_backends.md)（7 后端 `run_bash` 矩阵）· [`execute_code`](docs/features/execute_code.md) · [`subagents`](docs/features/subagents.md) · [`mcp`](docs/features/mcp.md) · [`tool_toggles`](docs/features/tool_toggles.md) · [`browser_automation`](docs/features/browser_automation.md) · [`model_failover`](docs/features/model_failover.md) · [`model_gateway`](docs/features/model_gateway.md)（结构化端点、轮询、限流、自计量）· [`missions`](docs/features/missions.md)（永不睡觉的任务守夜循环）· [`community_posting`](docs/features/community_posting.md)（站内讨论发帖 + 槽位检验） · [`durable_subagents`](docs/features/durable_subagents.md) · [`fleet_cards`](docs/features/fleet_cards.md) · [`fleet_daily_cap`](docs/features/fleet_daily_cap.md) · [`deep_research`](docs/features/deep_research.md)（有界多轮带引用研究，搜索开关 opt-in）
- **知识与记忆** — [`memory_and_routing`](docs/features/memory_and_routing.md) · [`checkpoints`](docs/features/checkpoints.md) · [`context_files`](docs/features/context_files.md)（项目指令文件）· [`evolution_loop`](docs/features/evolution_loop.md) · [`connectors`](docs/features/connectors.md)（只读 Linear/Notion 搜索） · [`memory_suppression`](docs/features/memory_suppression.md)
- **感知与主动发现** — [`sniff`](docs/features/sniff.md)（只读 SNIFF 扫描引擎：健康/家居/车辆/网页源、受限规则、发现记录、先开口投递） · [`owner_profiling`](docs/features/owner_profiling.md)（本机会话行为分析：兴趣关键词 + 四维归类 + 全证据展示，零模型 token）
- **获客增长** — [`pipeline`](docs/features/pipeline.md)（获客流水线：自有论坛信号 → 可联系度评分 → 可编辑草稿 → **你点一下才发**，开关 + 日上限 + 实体地址 + 永久退订）
- **渠道与媒体** — [`channels`](docs/features/channels.md) · [`channels_domestic`](docs/features/channels_domestic.md) · [`channel_evidence`](docs/features/channel_evidence.md) · [`channel_credentials`](docs/features/channel_credentials.md) · [`channel_topology`](docs/features/channel_topology.md) · [`shared_threads`](docs/features/shared_threads.md) · [`console_chat`](docs/features/console_chat.md) · [`voice_session`](docs/features/voice_session.md) · [`voice_announcements`](docs/features/voice_announcements.md) · [`tts_engines`](docs/features/tts_engines.md) · [`image_generation`](docs/features/image_generation.md) · [`tts_request_lifecycle`](docs/features/tts_request_lifecycle.md)
- **运维与控制台** — [`setup_wizard`](docs/features/setup_wizard.md) · [`regional_visibility`](docs/features/regional_visibility.md)（显式区域分层：交易所面隐藏、通道灰显、激活必填变化） · [`frontend_coverage`](docs/features/frontend_coverage.md) · [`focus_ring`](docs/features/focus_ring.md) · [`contrast`](docs/features/contrast.md) · [`capabilities`](docs/features/capabilities.md) · [`desktop_client`](docs/features/desktop_client.md) · [`profiles`](docs/features/profiles.md) · [`site_visibility`](docs/features/site_visibility.md) · [`zero_key_onboarding`](docs/features/zero_key_onboarding.md) · [`natural_language_cron`](docs/features/natural_language_cron.md) · [`cron_probe`](docs/features/cron_probe.md) · [`event_hooks`](docs/features/event_hooks.md) · [`display_currency`](docs/features/display_currency.md) · [`update_rollback`](docs/features/update_rollback.md) · [`security_hardening`](docs/features/security_hardening.md)
- **Web3** — [`exchanges`](docs/features/exchanges.md)（9 家场所，下单过人工审批闸） · [`x402`](docs/features/x402.md)（HTTP 402 只读付费调用干跑——解析挑战 + 审计报价，无发送路径） · [`endpoint_cooldown`](docs/features/endpoint_cooldown.md) · [`key_scope`](docs/features/key_scope.md)
- **技能生态** — [`skills_ecosystem`](docs/features/skills_ecosystem.md)（官方目录页、公开技能仓、双闸审核、远端目录 API）

本仓交付产品运行与验证所需的一切：源码、文档、部署与测试。

## 路线图

- **当前**——Web3 二期已上线：**W1 + W2 随 v0.5.38 交付**（9 家场所
  目录、`prepare` → 所有者审批 → `execute`）；同时持续做一致性
  加固与打磨——每个能力都带测试与诚实边界。
- **下一步**——Web3 剩余阶段（身份：ERC-8004 链上 agent 身份），
  已调研预置——排期后发布。**官方 MCP opt-in 挂载已随 v0.5.116 交付**
  （封闭注册表，仅限第一方服务器；社区 MCP 永久禁入），**x402 只读干跑已交付**
  （开关后解析挑战 + 审计报价；支付发送半故意不建）。

## 版本与升级

- 版本真值 = `VERSION`（semver）+ `release.json`（日期 + 说明），两者同车
  bump；每个版本打 tag `vX.Y.Z` 并发布 **GitHub Release**（发现通道）。
- 升级：`aidog update apply` → 脏树守卫 → fetch →
  `--ff-only` → 重启运行时。有新版本时控制台自动显示升级横幅。

## 安全姿态（如实）

- 默认回环绑定；控制台写操作需 bearer 令牌；密钥只住 `secrets.env`
  （0600）且**绝不回显**——日志/状态/错误里只有槽名。
- 该 fail-closed 的地方全 fail-closed：渠道 allowlist、profile 名、设置
  校验、升级守卫。
- 单主设计 = 陌生人不在攻击面内。
- **如实的局限**：暂无第三方审计与 CVE 披露通道——已公开、未审计。
  我们只声称「攻击面被设计得小」，绝不声称「已验证更安全」。

## 语言 / 国际化

- 源码、注释、Markdown 文档：**英文**（国际路线）；本文件是完整中文镜像，英文原文见 [`README.md`](README.md)。
- UI 字符串：`overlay/locales/` 语言包——默认 **`en`**，可切 **`zh`**，
  加语言 = 加包、零代码改动。

## 许可与定价

**永久免费，任何用途免费。** I'm AiDog 产品内**零付费触点**：无付费档、
无内购、无使用费、绝无功能设付费墙。向本产品加入任何收费都违反本产品的
永久承诺，一律视为缺陷。
