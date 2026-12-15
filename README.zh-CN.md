# Codex CLI Delegate

[English](README.md)

由 Codex 规划任务、通过本机 MCP 委派 Claude Code／Kimi Code／OpenCode／Pi／Qoder／独立 Codex 会话执行，并独立验收结果的社区 skill。Claude 使用 Agent SDK 保持连接，返工复用同一进程，停止后仍可恢复原会话；Kimi/OpenCode/Pi/Codex/Qoder 保留原生 CLI 后端。包含同会话返工、通知、完成证据核验、额度预警与中断恢复，也支持向 Windows 上的 Codex 或 Kimi 派发有界任务（Kimi 可在同一会话返工），并观察已有的 Windows Codex 轮次。

## 何时委派

本 skill 只在自己启动外部任务后接管该任务；原生 worker 的路由仍由宿主 Codex 的路由 skill 决定。新开外部任务需要同时满足：用户明确要求 Claude／Kimi／OpenCode／Pi；并且是一份完整、连贯、可在可接受协调成本下交付的职责（调查、实现、针对性验证，以及与之紧密耦合的必要文档）。两个条件缺一不可。续接本 skill 已启动的外部任务，或在其中断、进程丢失或上下文丢失后恢复它，都是允许的处置路径，不需要新的明确要求。

派单前先把正式名称和已建立别名解析成 canonical backend。对于同一项职责，解析到同一 backend 的重复名称合并，每个不同 backend 最多启动一个 job。只有从启动记录或状态中确认保存的 `backend` 匹配后，才可以汇报点名路线已经启动或满足；模型和 effort 还要等待原生完成证据核验。协调 Codex 不得把任何 worker 标记或汇报成与其保存 backend 不符的外部路线，原生 worker 不能满足该路线。

若用户明确点名多个不同的外部路线，每个 backend 分别派发一个匹配 job，并给每个 job 一项自身完整的职责。多个只读审查者可以检查同一对象，但每个尚未释放预订的 job 都会占用 checkout，不区分只读或写入。并发 job 即使都是只读审查，也必须使用互不重叠的 worktree 或 clone；同一 checkout 及其父子路径会冲突。这些是用户点名的参与者，不属于默认追加外部审查者。

以下情况不要新开外部任务：要求只用原生 worker；用户明确要求独立完成；只是闲聊式解释；任务极小；或工作已接近完成。使用一个 worker 承担紧密耦合的职责；有新约束要及时转达；返工继续沿用同一 worker、同一 job，不要创建以阶段命名的 job。Codex 的独立验收始终必需；默认不要引入第二个外部审查者，仅在用户要求或风险需要时选择对抗性审查。worktree、受限设置和工具允许清单是具体控制手段，不是操作系统沙箱，也不能作为沙箱的证明。

没有明确的外部路由时，本 skill 不宣称路由优先级，也不新开外部任务；但它仍必须恢复并处置自己先前启动的外部任务。仅在这种未点名外部路线的情况下，宿主路由 skill 可以选择原生 worker，本仓库既不观察也不控制该 worker。一旦本 skill 启动了外部任务，其 job／轮次／恢复／验收规则会一直生效到释放预订为止。若明确要求的外部路由不可用，应如实报告，绝不静默改用其他路由、模型或账号，也不能改用原生 worker 顶替。参见[外部委派策略](skill/references/delegation-policy.md)。

明确要求给 Windows 上的 Codex 或 Kimi 派单时，使用独立的 [Windows 远程 Codex / Kimi](skill/references/remote-codex.md) 入口。每单是一个有界的 `codex exec` 或 Kimi `-p` 任务，不属于本机 Claude/Kimi/OpenCode/Pi 后端，不是通用远程 shell、桌面队列或可脱离服务。host、cwd、模型、effort、Codex 沙箱（含额外可写目录）或 Kimi 工具、Windows 原生沙箱实现和超时均由私有白名单固定。Kimi 在 Windows 上没有沙箱。

## 安装和使用

从本仓库根目录，按 [英文 README 的安装步骤](README.md#install)，将完整 `skill/` 文件夹安装为 `${CODEX_HOME:-~/.codex}/skills/codex-cli-delegate`。已有版本先备份并检查差异，不直接覆盖。

MCP/SDK 需要 Python 3.12+ 和 `skill/requirements.txt` 中的固定依赖；旧 CLI 路径仍支持 Python 3.9+，不需要 SDK 依赖。需要已有所选 CLI 及其登录；Windows 远程派单/观察需要现有 SSH、Windows PowerShell 和 Node.js。本项目不安装模型客户端、不复制凭据、不配置代理。Kimi 的三条托管 hooks 需按专用参考从最终安装路径安装；Pi 需按 [Pi 与 OpenRouter 参考](skill/references/pi.md)确认精确模型可用；Claude 和 OpenCode 使用任务配置。Claude SDK 接入任务级 hooks，不自动继承全局或项目自定义 hooks。

完整复制 Skill 后，在最终安装位置创建虚拟环境并安装依赖，再按 [MCP 连接说明](skill/references/mcp.md#install-and-connect) 配置服务器及现有 Claude 可执行文件。刷新连接后，在实际 Codex 任务里调用 `delegate_list` 确认可用。配置存在不等于工具已经加载。

在 Codex 中可说：

> 使用 $codex-cli-delegate，让 OpenCode 只读审查这次修改；等待完成后，逐项核验它的结论。

MCP 入口为 `scripts/delegate_mcp.py`，旧命令入口 `scripts/delegate.py` 继续保留。Skill 主文负责委派与验收规则，原命令流程移到 [CLI 参考](skill/references/cli-workflow.md)。内部模块 `claude_task.py`、状态目录 `~/.codex/claude-delegate` 暂保留原名，用于保持任务锁、旧任务和 hook 兼容。日常已有任务不会自动迁移；不要同时启用两份重复 skill，也不要搬走运行中的状态目录。

原地升级前先备份 Skill 和配置，结束或停止运行中及空闲待续接的 SDK job；虚拟环境应在最终目录创建，不搬动已有环境。

改名或搬迁已有安装时，Kimi hooks 的绝对路径需要迁移：等当前 Kimi 轮次结束，备份配置，保留旧目录；先用旧目录的 `kimi_hooks.py remove` 移除，再用新目录的 `install` 安装、`check` 核验。三步使用同一 Kimi 配置目录。详见 [迁移步骤](skill/references/kimi.md#改名或更换安装路径)。不要直接删掉被用户修改过的托管块；无需搬迁共享任务状态。Kimi hooks 还要求 `/usr/bin/python3 --version` 可正常执行。

本机委派默认不设整轮硬超时；明确指定时限时才到点停止。旧任务可在原会话恢复时取消旧时限。MCP 单次等待上限不等于任务运行上限；不限时任务的通知程序也不会按旧时间退出。

## 后台执行与自动回传

每次派单或返工后，用 `delegate_notify` 为准确的 job 和 round 挂接通知。确认独立观察程序启动后，Codex 可以结束本轮；普通程序在完成、失败或需要检查时发 macOS 通知。传 `wake_codex=true` 可在终态通过官方 `codex queue` 回传原任务，让 Codex 读取当前证据后独立验收，必要时原会话返工并为新轮重新挂接。传 `false` 只弹通知；省略保留本轮设置，新订阅默认关闭自动回传。等待期间不调用模型，继续验收会正常使用 Codex 额度。

系统弹窗已在 macOS 上实际确认可见；另用 SDK 协议模拟任务验证了调用方退出后仍完成并提交通知。普通进度和暂时的工具错误不刷屏，每轮重新挂接。旧 MCP 尚未加载第八个工具时，可使用等价脚本，不需重派任务。详见 [后台通知说明](skill/references/notifications.md)。

## 当前边界

- 本机多提供方委派以 macOS 为已验证平台。将文件复制到 Windows 不等于完整 Windows 本机运行时可用；Mac 向 Windows 上的 Codex 或 Kimi 进行有界 SSH 派单（以及观察 Codex 轮次）是另一项独立能力。
- Windows 派单只允许策略白名单中的单任务。SSH 是全程保活载荷；Mac 睡眠或断网可能终止远端任务并留下部分修改，不支持脱离续跑、远程队列、多 agent 或远程 stop。
- 默认配置：Claude `claude-opus-5-5/max`，Kimi `kimi-code/k3-256k/max`，OpenCode `deepseek/deepseek-flash/high`（V4.1 Flash 正式调用名），Pi `openrouter/stealth/union-alpha/off`，Codex `gpt-6.2-sol/xhigh`。Codex 和 Pi 另有几个固定档案可以按单选择：Codex 用 `codex_model` 选 `gpt-6.3-astra/xhigh`、`gpt-6.1-sol/xhigh`、`gpt-5.6-luna/max` 或 `gpt-6-luna/max`，Pi 用 `pi_model` 选 `xai/grok-4.7/xhigh`。Qoder 默认 `Qwen4-Max/xhigh`，可用 `qoder_model` 选 `GLM-5.4/high`、`Step-5/high`、`GLM-5.3-Flash/high` 或 `DeepSeek-Flash/max`。每个模型只对应一个推理档位，模型与校验逻辑一起固定，没有任意模型选择，档案之间也不回退。
- OpenCode 以 CLI 1.18.30 为历史实测参考，已取消精确版本白名单；启动前检查所需参数，运行后核验原生记录，版本号变化本身不拦截。Kimi 要求已有思考配置；具体见 [后端参考](skill/references/kimi.md)。
- 默认只读的后端只有明确授权后才加入编辑或 shell。工具选择不是 OS 沙箱；Kimi/OpenCode/Pi 的 Bash 或 PowerShell 允许整个工具，不能冒充 Claude 的命令级规则。Codex 始终有沙箱内 shell，`codex_tools` 选择只读或 workspace-write 沙箱及是否联网，审批固定为 never。
- idle 或完成 hook 不代表通过验收。SDK 在本轮原生 result 到达后检查会话、本轮、模型和正式输出，旧 CLI 则在进程退出后核验，再由 Codex 检查实际文件与测试。
- 默认不限返工次数，保留超时和异常检查。Claude 任一可靠额度窗口达到 90% 后暂停后续派单，当前轮继续完成；数据未知时不显示为零，也不保证账户永不越线。DeepSeek、Kimi 与 Pi（OpenRouter 或 xAI）额度尚未接入；Codex 每轮在回执 `quota` 报告原生额度快照，但不暂停派单；Qoder 每轮在回执 `qoder_credits` 报告实扣积分，也不暂停派单。
- 派单和返工带稳定请求 ID，断线后原参数重试不会重复派单；等待在程序内完成，不通过模型反复查状态。验收后关闭空闲 SDK 连接并释放目录锁。
- ACP 和 OpenCode Server 尚未实现。不承诺唤醒已经结束的 Codex 任务。任务原文、思考、账号配置、运行日志和私人测试记录不随源码发布。

当前统一测试结果为 **410 项 Python 和 34 项 JavaScript 全部通过**：可移植组 324 项 Python + 34 项 JavaScript，macOS 进程身份组 86 项 Python 且无跳过。使用 [统一测试入口](run_tests.py) 可输出机器可读汇总；进程身份测试需要读取系统进程信息，受限环境中的拒绝不能当成功。具体命令见[英文 README](README.md#tests)，不会调用付费模型。

历史分项数量统一保留在[更新记录](CHANGELOG.md)，不再与当前总数混排。已有 macOS 真实 SDK、通知和提供方验证属于不同证据类别，不能代替其他机器、后续 CLI 版本或 CI 的验证。详见[公开合同](docs/CONTRACTS.md)和[验证边界](docs/VALIDATION.md)。

## 来源与许可证

作者 Ruller_Lulu。部分事件处理和 hook 共存设计与 [clawd-on-desk](https://github.com/rullerzhou-afk/clawd-on-desk) 一同演进；使用本 skill 不依赖桌宠应用。

采用 [MIT 许可证](LICENSE)。这是独立社区项目，与所支持的模型及 CLI 厂商没有官方从属关系。

### 2026-09-13：原任务补授权、补资料与验收后续接

Claude 返工可追加 `allow_tools`、`read_dirs` 和 `required_files`；需要时自动刷新空闲 SDK 连接并保留原 session。已验收任务可以继续修改，旧验收记录保留，新一轮重新检查目录占用并验收。命令规则改用 JSON 数组传递，支持长路径和逗号。旧 MCP 可用安装目录虚拟环境运行 `scripts/delegate.py revise`，无需重派任务。

对应的历史测试数量见[更新记录](CHANGELOG.md)。真实 Claude 测试第一轮通过，第二轮在执行新增授权命令前被服务端以 `reasoning_extraction` 拒绝；新增授权真实执行与验收后续接标为 **NOT TESTED**，没有用模拟测试冒充真实通过，也没有换模型、账号或会话重试拒绝。日常用户/项目授权和自定义 hooks 仍不自动继承，配套 SDK 依赖保持固定安装。

自动回传的历史测试数量见[更新记录](CHANGELOG.md)；一条隔离终态事件已实际回到原 Codex 活跃任务，并核对入队回执。该检查不调用外部模型；未测试空闲任务、关闭应用或重启恢复。需本机 Codex CLI 提供 `queue --thread --message`。回传不代表自动验收通过，仍需核对当前轮次、证据和用户授权。

### 工具能力补全（2026-09-13）

Kimi 默认增加 ReadMediaFile，支持图片/视频；可选 WebSearch、FetchURL、TodoList。Claude 增加 NotebookEdit 和按任务授权的 WebFetch/WebSearch；OpenCode 增加 webfetch/websearch/todowrite/lsp，write/apply_patch 输入归一到 edit 权限。Pi 默认只开 read/grep/find/ls，委派进程禁用扩展、skills、提示模板、主题和项目上下文文件。CLI 与 MCP 共用清单，`scripts/delegate.py capabilities` 可离线查询。[能力与旧会话边界](skill/references/tools.md)。

相关历史测试数量见[更新记录](CHANGELOG.md)。一次真实 Kimi 0.42.0 任务调用 ReadMediaFile，工具返回图片内容，并正确识别自制图片的颜色形状，没有给 Bash。新增网页/Notebook/LSP 尚未做真实提供方调用验证。更新不会给旧 Kimi 会话更换已保存的工具 profile。

### 本机 Codex 后端（2026-09-23）

新增 `codex` 后端：派给一个独立的本机 `codex exec` 会话，固定 `gpt-6-sol` / `xhigh`，返工用 `codex exec resume` 续接同一线程。委派时不加载用户的 `config.toml` 和规则文件，因此不会带上用户的 MCP（包括本委派工具本身）、notify 程序或 hooks 信任状态；只跟随用户的 `respect_system_proxy` 设置。完成与否以原生 rollout 中带本轮标记的那一轮为准核验：模型、推理深度、目录、沙箱、审批和最终回复必须一致。每轮回执报告额度快照。它主要给 Claude Code 等非 Codex 协调方使用，Claude Code 的启动器和唤醒方式见 [Codex 参考](skill/references/codex.md)。

一次真实 macOS 两轮冒烟由 Claude Code 发起，使用 ChatGPT 桌面端运行时 0.155.0-alpha.9.2：第一轮只读查询，第二轮在同一线程改写上一轮回答。同一台机器上，独立 CLI 0.154.0 跑不了 `gpt-6-sol`，0.156.0 的模型目录已包含它。

### 模型档案、Codex Fast 与恢复修复（2026-11-18）

- `codex` 后端改为从固定档案表里选模型。默认 `gpt-6.2-sol` / `xhigh`；MCP `codex_model` 或 CLI `--codex-model` 可选 `gpt-6.1-sol` / `xhigh`、`gpt-5.6-luna` / `max` 或 `gpt-6-luna` / `max`。job 保存所选档案，返工和原生核验都按保存的值；表外的模型在建 job 前就被拒绝。保存为旧固定模型 `gpt-6-sol` 的 job 不能再返工。
- Codex 可选 Fast 档（`codex_fast` / `--codex-fast`），这一单改用 `service_tier="priority"`。默认关闭，派单前对照模型目录检查；Codex 把档位从请求里剔除时，该轮进入 `needs_attention`。
- Codex 默认运行时的查找顺序跟上 ChatGPT 桌面端的新目录（`codex-cli/CodexCLI.app`），找不到再用旧位置，最后用 `PATH` 里的 `codex`。
- `pi` 后端可用 `pi_model` 选 `xai/grok-4.7`，thinking 固定 `xhigh`；默认的 OpenRouter 档案不变。启动前按所选 provider 检查登录和模型目录的 thinking 支持。
- 恢复：已完成的历史轮次可以凭两次稳定观察证明记录的 PID 已被复用；当前或未结束的轮次、身份不确定的进程仍然拦截，stop 与发信号的检查不变。只因占位记录核验失败的 Claude SDK 轮次，可以依据已保存的成功 SDK result 重新核验。

真实 macOS 运行均由 Claude Code 发起：`gpt-6.2-sol` / `xhigh` 首轮只读加一轮同会话返工（桌面端运行时 0.169.0-alpha.11.1），`gpt-5.6-luna` / `max` 一轮只读（0.162.0-alpha.17.2），Pi 1.3.0 的 `xai/grok-4.7` / `xhigh` 首轮加一轮返工。Fast 在 `gpt-6.1-sol` 的日常任务里用过，但没有留下验证记录；`gpt-6-luna` 以及 MCP 的 `codex_model` / `pi_model` 通道只有模拟测试覆盖。

### 本机 Qoder 后端（2026-12-02）

- 新增 `qoder` 后端：调用本机 Qoder CLI（国际版 `qodercli`），每轮跑一次 `--print --output-format stream-json`，返工用 `--resume` 续接保存的会话。
- 固定档案：默认 `Qwen4-Max` / `xhigh`，可用 MCP `qoder_model` 或 CLI `--qoder-model` 选 `GLM-5.4`、`Step-5`、`GLM-5.3-Flash`（`high`）。表外的模型在建 job 前被拒绝；启动前检查当前登录账号的模型列表里有这个模型。
- 隔离：`dont_ask` 权限模式，只提供并预先允许所选内置工具（默认 Read/Glob/Grep），不加载任何 settings 来源和 MCP，禁掉新版 CLI 额外提供的内置 MCP 代理工具，本次运行关闭自动更新和 AI 代码统计。
- 核验：stream 一侧要是档案的 CLI 名字，Qoder 自己的会话记录和计费一侧要是该档案的内部模型 key，并核对实际用上的推理档位；档位不受支持时 Qoder 记为空，所以档位对得上就说明真的用上了。

真实 macOS 运行均由 Claude Code 发起：qodercli 1.1.73 上四个档案各一轮只读，另有一轮同会话返工；1.1.103 上 Qwen4-Max 一轮加返工、GLM-5.3-Flash 一轮，以及经 MCP 的一轮。全部核验通过，每轮 5–9 秒、0.06–0.57 credits。

### Codex 可选档案 gpt-6.3-astra（2026-12-14）

- MCP `codex_model` 或 CLI `--codex-model` 现在也可以选 `gpt-6.3-astra`，effort 固定 `xhigh`。默认不变，仍是 `gpt-6.2-sol` / `xhigh`。
- Codex 0.177 的模型目录里，这个模型还有 `ultra`（自动再派子任务）和新的 `persistent`（24 小时预算、每 12 小时续期，并会主动做额外的后续任务）。两者都不符合固定、单轮可核验的派单，所以只开 `xhigh`。

真实 macOS 运行由 Claude Code 发起，桌面端运行时 0.177.4：首轮只读加一轮同会话返工，另经安装副本派了一单只读，核验到的都是 `gpt-6.3-astra` / `xhigh`。MCP 通道上的这个档案只有模拟测试覆盖。

### 只限 Claude 的输入参数：报错更清楚（2026-12-14）

- `read_dirs` 和 `required_files`（`--read-dir` / `--require-file`）只用于 Claude 后端。其他后端照旧在建 job 前以 `wrong_backend` 拒绝，报错文字现在写明这一点，并建议把执行方能读到的绝对路径写进任务文本。
- MCP 的 `delegate_start`、`delegate_revise` 说明里注明了这个限制。这条拒绝在 MCP 错误结果里多一个 `hint`：去掉这两个参数，用新的 `request_id` 重新提交（被拒的请求已经占用了原 ID，改了输入再用原 ID 会报 `request_conflict`）；只有之前的调用结果不确定时，才用原 ID 原样重试。CLI 的报错不带这段提示。

### Qoder 可选档案 DeepSeek-Flash（2026-12-15）

- MCP `qoder_model` 或 CLI `--qoder-model` 现在也可以选 `DeepSeek-Flash`，effort 固定 `max`。默认不变，仍是 `Qwen4-Max` / `xhigh`。
- `DeepSeek-Flash` 是 Qoder 给 DeepSeek 当前 Flash 正式版起的不带版本号的名字；2026-12-15 Qoder 的模型说明写的是 DeepSeek-V4.1-Flash-1214。Qoder 记录里的内部 key 是 `dfmodel`，不带版本号，所以核验只能证明用的是 Qoder 的 DeepSeek-Flash，证明不了具体版本。
- 它和 `opencode` 后端的 DeepSeek 模型是两条路线：只有同时点名 Qoder 和 DeepSeek 才选它，两条路线不互相顶替。

真实 macOS 运行由 Claude Code 发起，qodercli 1.1.103：一次直跑探测，首轮只读加一轮同会话返工，另经安装副本派了一单只读，核验到的都是 `dfmodel` / `max`。MCP 通道上的这个档案只有模拟测试覆盖。
