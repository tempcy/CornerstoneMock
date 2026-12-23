# Changelog

安装包版本（仓库根目录 `VERSION`）自 **1.2.4** 之后按三位规则递增，详见 [installer/README.md](installer/README.md)：

| 位 | 何时 +1 | 重置 |
| --- | --- | --- |
| 大版本 | 架构或界面大更新 | 中、小归 0 |
| 中版本 | 增加 Bridge 能力 | 小版本归 0 |
| 小版本 | Bug 修正 | 从 0 起累加 |

`CornerstoneAgent` 独立编号，不写入安装包 `VERSION`。

## [Unreleased]
## [1.3.2] - 2026-12-23

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 1.3.2 |
| cornerstone-web | 1.3.2 |
| cornerstone-cli | 1.3.2 |

- **TCP 结果转发**（`compac_result_target = "tcp"`，与 COMPAC 串口结果转发二选一）：仍监听仪器 SampleSet XML，按同一套格式预设/自定义格式/字段映射生成电文，经 TCP 发给 LIMS 等接收方。可选长连接或每条发完即断开（`result_tcp_connection_mode`）；只处理均值或只处理单点（`result_tcp_record_mode`，单点可选是否含排除点）；每条等待 ACK（可配 ACK/NAK 内容与超时）或固定延迟（`result_tcp_wait_mode` / `result_tcp_delay_ms`）；另有重发次数与间隔、连接超时、编码、前后缀（支持 `<STX>`/`<CR><LF>` 记号）、KeepAlive、TCP_NODELAY、空闲重连等。配置项见 `cornerstone-bridge.config.example.toml` 的 `result_tcp_*`，Bridge UI 配置页新增「TCP 结果转发」分组，REST `/api/compac/settings` 支持 `resultTarget` 与 `resultTcp*`。


- 项目说明已按当前版本重写：安装包 **1.3.2**，Agent **0.4.10**。README、计划、安装说明和 Agent 说明补上 COMPAC、软件更新、网桥控制台和 Agent 网关。

## [1.3.2] - 2026-12-23

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 1.3.2 |
| cornerstone-web | 1.3.2 |
| cornerstone-cli | 1.3.2 |

- **TCP 结果转发**（`compac_result_target = "tcp"`，与 COMPAC 串口结果转发二选一）：仍监听仪器 SampleSet XML，按同一套格式预设/自定义格式/字段映射生成电文，经 TCP 发给 LIMS 等接收方。可选长连接或每条发完即断开（`result_tcp_connection_mode`）；只处理均值或只处理单点（`result_tcp_record_mode`，单点可选是否含排除点）；每条等待 ACK（可配 ACK/NAK 内容与超时）或固定延迟（`result_tcp_wait_mode` / `result_tcp_delay_ms`）；另有重发次数与间隔、连接超时、编码、前后缀（支持 `<STX>`/`<CR><LF>` 记号）、KeepAlive、TCP_NODELAY、空闲重连等。配置项见 `cornerstone-bridge.config.example.toml` 的 `result_tcp_*`，Bridge UI 配置页新增「TCP 结果转发」分组，REST `/api/compac/settings` 支持 `resultTarget` 与 `resultTcp*`。

## [1.3.1] - 2026-12-21

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 1.3.1 |
| cornerstone-web | 1.3.1 |
| cornerstone-cli | 1.3.1 |

- **COMPAC 结果转发 · 智能拆单点**（`compac_result_both_mode = "smart_split"`）：只逐条发送包括状态的单点，排除状态的单点不发，超过 2 个包括单点时取最后 2 个；只有一个包括单点或只有均值时复制成两条，供只认单点的 LIMS 取两点平均。状态值兼容中文「已包括 / 已排除」及「包括」、英文 Included/Excluded 与 IsExcluded 布尔写法；支持 `<SampleRep>` 单点标签与 `OxygenConcentration`/`NitrogenConcentration`/`Mass` 字段映射。

## [1.3.0] - 2026-12-20

**定位**：增加 Bridge 能力。中版本 +1，小版本归 0。

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 1.3.0 |
| cornerstone-web | 1.3.0 |
| cornerstone-cli | 1.3.0 |

- **COMPAC 结果转发**：仪器经 TCP 推送 SampleSet XML，Bridge 解析后按可配格式从串口发出。
- 串口收到试样指令后入队，并按 Sample ID 回显 Sample Type。
- 输出格式支持正则命名组或占位符模板；内置氧氮 / 碳硫 / 氧氮氢协议定宽与 Compac 逗号分隔预设。
- 结果串口可与指令共用，或使用独立串口；握手、STX/ETX、BCT/CKS、长度校验均可配。
- XML 仅有均值则发均值，仅有重复则发重复；两者并存时可选发均值或逐条发重复。
- 格式所需字段在 XML 中缺失时填空；XML 多出的字段不输出。

### Agent (0.4.10)

- 控制台窗口、托盘和提示改为「Cornerstone Agent网关控制台」。
- 运维台标题和品牌改为「Cornerstone Agent网关」。

### Agent (0.4.0)

- 版本从 0.3.x 收到 **0.4.0**。`installer-agent\build-release.ps1` 打包前把同一版本号写入 `pyproject.toml` 和 `__version__`，安装包文件名与 `ProductVersion` 使用这个号。
- **A2 规则引擎首条**：`instrument.daily_maintenance_counters` — 每 4h（可配）经 Bridge `GET /api/instrument/counters` 检查未排除且 `IsExpired` 的维护项；命中写入 `rules_audit.jsonl`。
- 新增 `rules_eval` job / `eval_instrument_rules` tool、`cornerstone-agent rules eval` CLI、`/api/ui/rules` 查询；默认不自动 `post_operator_notice`。

### Agent (0.4.6)

- 编排先接受 `/health`，再探测 Bridge、再清理时序库。避免启动时整库删除堵住端口，更新窗口一直停在健康检查。
- 过期样本改为分批删除，单条 SQL 不再塞进全部 id。

### Agent (0.4.9)

- 仪器更新页「保存设置」改到工具栏主按钮，避免被表单网格拉成整行灰条，看起来像没有保存按钮。
- **安装/升级时一并配置服务启停权限**：`register-agent-service.ps1` 给交互用户 START/STOP；失败则安装报错。控制台普通权限即可重启；静默更新后也会再套一次。若仍被拒绝，控制台会弹一次 UAC 并顺便修好 ACL。

### Agent (0.4.8)

- 运维台读时序库不再等待清理用的写入锁。大库后台清理时，总览仍能列出仪器。

### Agent (0.4.7)

- 时序库清理改到后台线程，并在每批之间让出 CPU。0.4.6 安装包仍在主线程里整库清理，大库会把健康检查和运维台饿死。

---

## [1.2.4] - 2026-12-20

**定位**：界面名称表述。小版本 +1。

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 1.2.4 |
| cornerstone-web | 1.2.4 |
| cornerstone-cli | 1.2.4 |

- Bridge 控制台窗口、托盘和提示改为「Cornerstone Bridge 网桥控制台」。
- Web 页标题改为「Cornerstone Mock网桥」。

## [1.2.3] - 2026-12-17

**定位**：Bug 修正。升版原因：``-Bump patch``。

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 1.2.3 |
| cornerstone-web | 1.2.3 |
| cornerstone-cli | 1.2.3 |

- 修复 Bridge 控制台打开崩溃：软件更新页缺少 `QProgressBar` / `QApplication` 导入。

## [1.2.2] - 2026-12-17

**定位**：Bug 修正。升版原因：``-Bump patch``。

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 1.2.2 |
| cornerstone-web | 1.2.2 |
| cornerstone-cli | 1.2.2 |

- **加回仪器整包更新接口** `GET/POST /api/admin/software-update`（及 token/apply/dismiss）。1.2.0/1.2.1 源码树里 Bridge 侧丢失，运维台显示「无更新接口」。Agent 推送后仍为 pending，Bridge 控制台「软件更新」页确认安装。
- Web 代理转发 `X-Cornerstone-*` 头，推送经 8080 到达 Bridge。

## [1.2.1] - 2026-12-17

**定位**：Bug 修正。升版原因：``-Bump patch``。

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 1.2.1 |
| cornerstone-web | 1.2.1 |
| cornerstone-cli | 1.2.1 |

- 分析页文案：纳入/剔除改为**包括/排除**。
- 传送格式下拉加宽，完整显示 key 与名称。
- 修复包括/排除后单点状态不刷新：SetReps 真机字段是 ``IsExcluded``（原先只认 ``Excluded``），排除后重查仍显示包括。

---

## [1.2.0] - 2026-12-13

**定位**：Bridge 增加单点包括、排除和重发。发布线从已安装的 **1.1.8** 进一个中版本。

### 单点数据处理

- 分析页可选中一个重复样，包括、排除，或按传送格式重发。
- `POST /api/instrument/sample-point`。网页指令都带 Cookie。包括和排除的应答只回网页，即使 Cookie 对上上位机也不写回去。传送仍按 Cookie 回上位机。
- 仪器不在远程控制模式时，按钮禁用，接口不发令。已排除的点不进元素统计。
- CLI 单次与交互模式增加 `include-samples`、`exclude-samples`、`transmit-samples`。

---

## 0.1.17

**定位**：Bridge 增加操作员建议下行（Agent / 智宝 → 控制台对话框）。本版仍沿用 0.1.x 补丁号；**其后**安装包升版改用上文三位规则。

### Bridge

- **操作员建议 inbox**：REST `GET/POST /api/operator-notices`、单条查询与 `/ack` 确认；内存 + 可选 JSON 落盘；仅展示与确认，不写仪器。
- **控制台**：新增「运维建议」页签（列表、待确认计数、已读/已处理）；`reject` / `maintain` 级建议弹窗提醒。

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 0.1.17 |
| cornerstone-web | 0.1.17 |
| cornerstone-cli | 0.1.17 |

---

## 0.1.17

**定位**：Bridge 增加操作员建议下行（Agent / 智宝 → 控制台对话框）。本版仍沿用 0.1.x 补丁号；**其后**安装包升版改用上文三位规则。

### Bridge

- **操作员建议 inbox**：REST `GET/POST /api/operator-notices`、单条查询与 `/ack` 确认；内存 + 可选 JSON 落盘；仅展示与确认，不写仪器。
- **控制台**：新增「运维建议」页签（列表、待确认计数、已读/已处理）；`reject` / `maintain` 级建议弹窗提醒。

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 0.1.17 |
| cornerstone-web | 0.1.17 |
| cornerstone-cli | 0.1.17 |

---

## 0.1.16

**定位**：Bridge 兼容 ON836（Commands 6.x）小写 Sets XML；Logon `ErrorCode=2` 增加会话探针。

### Bridge

- **Sets / SystemParameters 解析**：本地标签大小写不敏感（`<sets>`/`<set>`/`<headerFields>`/`<field>` 与 CS844 的 PascalCase 同等处理）；无 `Id` 时用 `label` 作为字段键。修复 GO6/GO7 REST `items=[]`、`sections=[]`。
- **Logon ErrorCode=2**：不再直接视为「他处已登录、本连接可复用」；先发 `RemoteControlState` 探针，RQ 仍要求登录则拒绝，避免后续查询全是未授权。

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 0.1.16 |
| cornerstone-web | 0.1.16 |
| cornerstone-cli | 0.1.16 |

---

## 0.1.15

**定位**：Bridge 兼容 Cornerstone Commands 6.x（ON836）查询应答无 `ErrorCode` 属性。

### Bridge

- **RQ 成败判定**：`instrument_rq` 将根上 **空 / 缺失** 的 `ErrorCode` 与 `"0"` 同等视为成功（对齐 Heartbeat / RemoteControlState）；显式非 0（如未授权 `5`）仍失败。修复 GO6/GO7（Program 2.10 / Commands 6.1）经 REST 查 `system-parameters` / `status` / `sets` 时 `ok=false` 但 `rawPreview` 有正文的问题。
- **解析**：ErrorCode / ErrorMessage 同时支持根属性与同名子元素。
- **控制台标题**：版本优先读安装目录 `build-info.json`（与 `VERSION` 一致），避免 PyInstaller 打入过期的 `importlib.metadata`；打包脚本校验 metadata 与 VERSION 对齐。

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 0.1.15 |
| cornerstone-web | 0.1.15 |
| cornerstone-cli | 0.1.15 |

---

## 0.1.14

**定位**：Queue 列宽拖拽与 Windows 贴边吸附禁用。

### Queue

- **列标题栏**：可选显示「名称 / 说明」表头；中间分隔条可拖拽调整列宽，双击恢复自动测量；列宽持久化到配置。
- **贴边行为**：`SystemSnapDisabler` 禁用 Win+方向键半边吸附、标题栏双击最大化等系统吸附，避免与自定义边缘停靠冲突。
- **窗口**：最小尺寸统一为 280×200 DIP；关闭时保存窗口位置与列宽。
- **设置**：新增「显示列表列标题栏」开关；列表字号 / 界面字号 / 窗口记忆等与 0.1.12 行为一并纳入本包。

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 0.1.14 |
| cornerstone-web | 0.1.14 |
| cornerstone-cli | 0.1.14 |

---

## 0.1.13

**定位**：Bridge TCP 登录/查询 IP 策略改为白名单；Queue 取消默认 UAC 提权。

### Bridge

- **TCP 策略（破坏性变更）**：`blocked_logon_hosts` / `blocked_query_hosts` 弃用，改为 `allowed_logon_hosts` / `allowed_query_hosts`（白名单，默认为空 = 全部拒绝 Logon/Logoff 与 RQ 类查询）；`blocked_connect_hosts` 仍为连接黑名单。
- **REST / 控制台**：客户端策略操作改为 `allowLogon` / `disallowLogon` / `allowQuery` / `disallowQuery`；连接页与配置表单同步新字段。
- **配置**：载入旧版黑名单键时 stderr 提示迁移；`dev_web` 传参同步。

### Queue

- **UAC**：安装版 manifest 由 `requireAdministrator` 改为 `asInvoker`，日常启动不再强制弹 UAC（FlaUI 自动点击仍可在需要时以管理员运行）。

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 0.1.13 |
| cornerstone-web | 0.1.13 |
| cornerstone-cli | 0.1.13 |

---

## 0.1.12

**定位**：Queue 列表字号与列宽体验细化；Bridge 客户端 IP 策略测试补充。

### Queue

- **列表字号**：设置改为绝对磅值（8–72，默认 24），自动迁移旧版 `FontScalePercent` / `UiScalePercent`。
- **列宽**：名称列与描述列均按内容测量自适应；移除「窗体缩放」选项（窗口尺寸由位置/大小记忆承担）。
- **设置页**：「列表字号」NumberBox + 「界面字号」百分比下拉，与运行时分离。

### Bridge

- **测试**：补充 gateway 客户端 Logon/RQ 标签策略单元测试（`test_gateway_client_policy.py`）。

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 0.1.12 |
| cornerstone-web | 0.1.12 |
| cornerstone-cli | 0.1.12 |

---

## 0.1.11

**定位**：Bridge TCP 查询 IP 策略；Queue 窗口位置记忆与列表自适应宽度。

### Bridge

- **TCP 策略**：新增 `blocked_query_hosts`；来自列表内 IP 的 RQ 类指令（Status / Sets / Heartbeat 等）不转发、不应答；REST `/api/tcp/clients` 与控制台支持「阻止/解除阻止查询」。
- **登录阻止**：`blocked_logon_hosts` 同时拦截 `Logoff`（与 Logon 一致）。

### Queue

- **窗口**：记住上次位置与尺寸；启动时恢复；移动/缩放后自动持久化。
- **显示**：队列列表与状态/按钮字号分离缩放（`FontScalePercent` / `UiFontScalePercent`）；按内容自动扩展窗口宽度与名称列宽；列表项悬停/选中视觉状态。

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 0.1.11 |
| cornerstone-web | 0.1.11 |
| cornerstone-cli | 0.1.11 |

---

## 0.1.10

**定位**：Bridge 上游 Logon 与网关日志修复；控制台配置页与 API 重连体验。

### Bridge

- **上游 Logon**：支持子元素 `ErrorCode`/`ErrorMessage`（含 `Success.`）；`ErrorCode=2` 视为已登录；配置 `--web-user` 时长连接模式下 TCP 客户端 Logon 合成，避免重复登录。
- **网关日志**：不再输出 Cookie；按指令显示 `user`、`name` 等可读摘要（不含 SetKey/Description/Comments）。
- **控制台**：配置页四等分网格与 ToolTip；Bridge 未启动时轮询静默失败；修复 `_MenuToolButtonSync` 样式递归。

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 0.1.10 |
| cornerstone-web | 0.1.10 |
| cornerstone-cli | 0.1.10 |

---

## 0.1.9

**定位**：Bridge COMPAC 串口协议（试样指令 / 状态查询）与 REST API。

### Bridge

- **COMPAC 串口**：协议解析（BCT/CKS、ENQ/ACK 握手）、试样发送、状态查询、仪器上行监听与待发队列；配置项见 `cornerstone-bridge.config.example.toml` `[compac_*]`。
- **REST**：`/api/compac/settings`、`/api/compac/listen`、`/api/compac/status`、`/api/compac/queue`、`/api/compac/send` 等。
- **串口驱动**：Linux 使用 termios；Windows/macOS 使用 **pyserial**（`COM3` 等）；测试可用 `memory://compac`。
- **控制台**：连接页展示 COMPAC 串口状态摘要。

### 依赖

- `cornerstone-bridge` 新增 `pyserial>=3.5`（COMPAC 串口）。

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 0.1.9 |
| cornerstone-web | 0.1.9 |
| cornerstone-cli | 0.1.9 |

---

## 0.1.8

**定位**：Bridge 控制台日志体验、TCP 网关 Logoff 行为与说明文档同步。

### Bridge

- **控制台 · 日志页**：支持按 DEBUG / INFO / WARNING / ERROR 级别筛选；向上查看历史时新日志不再强制滚到底部（仅在已处于底部时自动跟随）。
- **TCP 网关**：客户端 `<Logoff/>` 与 `<Logon>` 一致——上游会话已由网关持有时本地合成成功应答（`protocol._synthetic_logoff_success`），不再转发给仪器（避免误释放仪器会话）；合成后清除该 TCP 客户端登录状态（`on_client_logoff`）。
- **Hub**：`forward_client_frame` 对误入的 Logoff 打警告并丢弃；Logoff 不参与 TCP 转发超时 watcher（与 Heartbeat / Logon 相同）。

### 文档

- **README.md**：版本 **0.1.8**；Bridge 控制台（日志筛选/智能滚动、服务启停）；`logoff` CLI 集成列改为网关合成应答；`no_synthetic_logon` 与 `upstream_heartbeat_interval` 默认 **0**；安装包文件名格式；配置优先 `.toml`。
- **PLAN.md**：进度快照增加 Bridge 控制台；配置路径与 Gateway Logon/Logoff 合成职责；模块列表含 `ui/`、`bridge_logging.py`。
- **installer/README.md**：Bridge 控制台组件与目录树、登录自启动任务、JSON→TOML 升级说明、控制台 UAC。

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 0.1.8 |
| cornerstone-web | 0.1.8 |
| cornerstone-cli | 0.1.8 |

---

## 0.1.7

**定位**：Bridge 控制台服务管理与连接状态体验改进。

### Bridge

- **控制台**：轮询时始终刷新左下 Bridge REST 连接状态（与当前页签无关）；停止/重启服务前检测服务状态，已停止时可「启动服务」而非盲目 restart。
- **控制台**：服务启停通过 `sc`/`net` 隐藏子进程调用，避免 GUI 下弹出控制台窗口。
- **配置示例**：`upstream_heartbeat_interval` 默认 **0**（与禁用主动心跳的常见现场配置一致）。
- **上游心跳**：仅在上游静默达到 `upstream_heartbeat_interval` 秒时才主动发 Heartbeat；若仪器已对网关 TCP 客户端有应答（或其它上行报文），视为在线，跳过主动心跳。
- **配置格式**：Bridge / Web 均推荐使用 `.config.toml`（`#` 注释）；仍兼容旧版 `.json`。安装程序会将 Roaming 下旧 JSON **自动迁移为 TOML** 并合并 example（**样品队列 JSON 不转换**）。
- **Web**：示例与默认路径改为 `cornerstone-web.config.example.toml` / `cornerstone-web.config.toml`。

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 0.1.7 |
| cornerstone-web | 0.1.7 |
| cornerstone-cli | 0.1.7 |

---

## 0.1.6

**定位**：上游僵死 TCP 回收/重连可靠性修复（建议现场升级安装包）。

### Bridge

- **上游回收/重连**：修复首次回收后不再重复回收、重连 worker 静默退出；回收时缩短持锁、读循环 cancel 超时；transport 已 down 时仍调度重连；僵死连接上 `instrument offline` 强制 drop 再连；转发超时 watcher 随回收代际失效；定时 activity_stale 巡检（默认 30s）。
- **配置**：新增 `upstream_heartbeat_wait_timeout`、`upstream_activity_stale_seconds`、`upstream_read_cancel_timeout`、`upstream_stale_check_interval`（控制台表单可编辑）。

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 0.1.6 |
| cornerstone-web | 0.1.6 |
| cornerstone-cli | 0.1.6 |

---

## 0.1.5

**定位**：0.1.4 后配置默认值与控制台标识小版本。

### Bridge

- **配置默认**：`upstream_recv_idle_clear` **5**、`upstream_client_forward_timeout` **10**（example、CLI/Hub 缺省、控制台表单回退一致）。
- **控制台**：窗口标题显示 `cornerstone-bridge` 版本与打包时间（`build-info.json`）。

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 0.1.5 |
| cornerstone-web | 0.1.5 |
| cornerstone-cli | 0.1.5 |

---

## 0.1.4

**定位**：0.1.3 现场联调修复（TCP 248 粘包尾段、合成 Logon、指令失败计数）。

### Bridge

- **修复**：`tcp_outer_len=248` 类布局（`inner152` Heartbeat + `RemoteControlState` 前缀）不再把 92 字节残缺 XML 当整包下发，避免 `truncated_tags` 断连。
- **修复**：上游 TCP 重连后 TCP 客户端 Logon 走合成应答（保留 `_logon_seen_upstream_success`）；Logon 转发超时不计入 `command_fail_streak`。
- **修复**：`should_synthesize_client_logon()` 统一合成 Logon 判定。

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 0.1.4 |
| cornerstone-web | 0.1.4 |
| cornerstone-cli | 0.1.4 |

### 配置默认值（example / 无配置项时）

- `upstream_recv_idle_clear`：`30` → **`5`**（与 `upstream_inner_reassembly_timeout` 同量级，减少断流后残留半包）
- `upstream_client_forward_timeout`：`120` → **`10`**（更快发现转发无应答，避免长时间挂死 Cookie 表）

---

## 0.1.3

**定位**：上游仪器报文解析与业务在线判定重构（Issue #2 粘包/分包、心跳误判断线）。安装包带 **build_id** 后缀。

### Bridge

- **UpstreamRecvBuffer**：全局 recv 缓冲 + `inner_len` 循环解包（粘包/拆包）；无 inner 头的整段 UTF-16 XML（如 Logon 应答）单独识别。
- **业务在线**：`instrumentOnline` / `businessOnline`；连续心跳失败（默认 2 次）或连续指令失败（默认 3 次）回收上游 TCP；入站 Heartbeat 不要求 Cookie 回显。
- **配置**：`upstream_recv_idle_clear`、`upstream_heartbeat_fail_max`、`upstream_command_fail_max`、`upstream_client_forward_timeout`。
- **API**：`/api/status`、`/api/monitor` 增加失败计数与 recv 缓冲诊断字段。

### Web / Queue

- 顶栏连接状态优先 `businessOnline`；Queue 状态行显示失败计数与缓冲字节。

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 0.1.3 |
| cornerstone-web | 0.1.3 |
| cornerstone-cli | 0.1.3 |

---

## 0.1.2

**定位**：在 0.1.1 基础上的小版本，增加 **Bridge 桌面控制台** 与连接/队列监控 API。组件与安装包统一为 **0.1.2**。

### Bridge

- **桌面控制台**（`cornerstone-bridge-ui`）：并入 `cornerstone_bridge.ui`（PySide6，可选依赖 `[ui]`）；系统托盘、配置编辑、日志尾随、连接与通讯队列监控。
- **REST**：`GET /api/monitor`（上游连接、TCP 客户端列表、队列概况）；Hub 记录 REST 实际监听地址 `api_listen_*`。
- **上游 TCP 分段拼接**：`upstream_inner_reassembly_timeout`（默认 5s）；当 inner 帧长度大于单条 TCP payload 时缓冲拼接后再解析；超时或异常时打 WARNING 并丢弃不完整帧（`0`= 不等待）。
- **修复**：控制台初始化时状态栏创建顺序（避免 `_status_config` 未定义）。

### Web

- **分析页谱图**：元素统计卡片内 RepPlot 曲线由 Canvas 手绘改为 **ECharts**（静态资源 `echarts.min.js` v5.5.1）；支持 tooltip、窗口/面板 resize；仍兼容旧版单序列与内嵌 PNG。
- **修复**：`cornerstone-web-dev` 启动 Bridge 时补传 `upstream_inner_reassembly_timeout`（此前缺参导致 `TypeError`）。

### 安装程序

- PyInstaller 在 `Bridge\` 目录同时输出 `cornerstone-bridge.exe` 与 `cornerstone-bridge-ui.exe`（共享 `_internal`）。
- 可选组件 **Bridge 控制台**、登录时启动托盘任务；开始菜单快捷方式指向 `Bridge\cornerstone-bridge-ui.exe`。

| 包 | 版本 |
| --- | --- |
| cornerstone-bridge | 0.1.2 |
| cornerstone-web | 0.1.2 |
| cornerstone-cli | 0.1.2 |

---

## 0.1.1

**定位**：在 0.1.0 可安装基线上的**现场联调 Bug 修正版**（非 0.2.0 功能分支）。组件与安装包统一为 **0.1.1**（`VERSION`、`cornerstone-bridge` / `cornerstone-web` / `cornerstone-cli`、`CornerstoneMock-Setup-0.1.1.exe`）。

### 网关 (Bridge)

- **并发与超时**：`instrument_rq` 长连接模式不再对整个请求全程持有 `_instrument_sidecar_lock`；仅上游 Web Logon 与短连接模式串行化，避免多个 `/api/instrument/*` 与 LIMS TCP 流量排队，导致 Web 代理 300s `TimeoutError`。
- **HTTP 断连**：Bridge REST 与上游转发在客户端提前断开时，对 `ConnectionResetError` / `BrokenPipeError` / WinError 64 等静默处理，不再刷 `Unhandled exception in client_connected_cb`。
- **分级日志**（`bridge_logging.py`）：
  - 统一格式：`时间戳` + `等级` + `[模块名]` + 消息。
  - **控制台**（NSSM `bridge-stdout.log`）：`StreamHandler` 显式绑定 **stdout**（修复此前默认 stderr 导致 stdout 为空、日志全进 stderr 的问题）。
  - **轮转文件** `bridge.log`：写入 INFO 及以上业务日志；**RQ 类**（`Status` / `Prerequisites` / `RemoteControlState` / `Sets` / `SetReps` 等）为 INFO 但**默认不写文件**；`log_verbose_gateway` 可在控制台查看 RQ。
  - 服务以 LocalSystem 运行时，`log_file` 中含 `%APPDATA%` 会错误落到 `systemprofile`；若通过 `-c` 指定用户配置目录，轮转日志改写到**该目录** `logs\bridge.log`。
  - `Heartbeat` 超时、上游重连失败等 WARNING **5 分钟限流**（`log_throttle_interval_s`，可配置）。
- **配置**：`cornerstone-bridge.config.json` 增加 `log_level`、`log_verbose_gateway`、`log_file`、`log_file_level`、`log_file_max_mb` 等项（example 已同步）。

### Web

- **代理超时**：转发 Bridge 超时返回 **504** JSON（`Bridge 应答超时`），不再未捕获 `TimeoutError` 导致安装/页面长时间无响应。
- **HTTP 断连**：代理回写与 `_http_send` 对客户端断开做与 Bridge 一致的处理。
- **启动**：恢复 `configure_stdio_utf8()`，修复合并冲突后控制台中文乱码风险；HTTP 回调外层捕获异常并写日志。

### CLI

- PyInstaller 入口与 Bridge/Web 一致，启动时调用 `configure_stdio_utf8()`。

### 安装程序

- **升级策略**：检测到同 AppId 已注册卸载项或仍存在 `Program Files\CornerstoneMock\Bridge\cornerstone-bridge.exe` 时，提示**先卸载**再继续；可选启动静默卸载（`InitializeSetup` 不使用 `IsUpgrade`，因该函数在 setup 早期不可用）。
- **卸载**（`uninstall-services.ps1`）：先 `Stop-Service` → NSSM stop/remove → 结束 `cornerstone-bridge` / `cornerstone-web` / `CornerstoneQueue` / `cornerstone-cli` 进程，再删除程序目录；**保留** `%APPDATA%\CornerstoneMock\` 下 JSON 与样品队列。
- **配置保留与合并**（`merge-config.ps1` + `post-install.ps1`）：
  - 首次或重装时，若存在 `%ProgramData%\CornerstoneMock\` 旧配置，迁移到 `%APPDATA%\CornerstoneMock\`。
  - 已有 Roaming 下 JSON 与 `*.example.json` **合并**（用户字段优先，模板仅补全新增键）。
- **安装卡住修复**：
  - `validate-install.ps1`：`-NonInteractive` 时**不再加载** `System.Windows.Forms`（隐藏会话会永久挂起）；端口检测改为 `TcpListener` 绑定，移除易挂起的 `Get-NetTCPConnection`。
  - `post-install.ps1`：不再嵌套隐藏子 PowerShell；安装最后一步 **显示 PowerShell 窗口**，分步输出 1/3 配置、2/3 校验、3/3 服务注册；失败时提示查看日志并按 Enter 关闭。
- **服务注册**：`install-services.ps1` 控制台输出 NSSM 步骤；删除旧服务等待缩短且超时不再阻断安装。
- **其它**：解决 `server.py` / `run_*.py` / `install-services.ps1` / `installer/README.md` 等合并冲突；安装脚本 UTF-8 BOM；`AppEnvironmentExtra` 设置 `PYTHONUTF8` / `PYTHONIOENCODING=utf-8`。

### 组件版本

| 组件 | 版本 |
|------|------|
| cornerstone-bridge | 0.1.1 |
| cornerstone-web | 0.1.1 |
| cornerstone-cli | 0.1.1 |
| CornerstoneQueue | 随安装包（无独立 semver） |

---

## 0.2.0

> 说明：仓库中曾短暂标为 0.2.0 的条目对应功能向迭代；**当前对外发布 Bug 修正版为 0.1.1**。下列内容保留作历史记录。

现场联调通过后的首个定稿安装包版本。

### 网关 (Bridge)

- 客户端 XML 无 `Cookie` 时自动注入并登记路由，修复 `Status` / `Prerequisites` / `RemoteControlState` 等应答被记为 `orphan upstream response`、无法回传客户端的问题。
- `AddSamples` 截留队列、多客户端 Logon 合成应答等行为与现场 LIMS 轮询兼容。

### Web

- 分析页「试样指令缓存」区域默认折叠，进入页面优先展示仪器样品记录。
- 仪器状态条默认折叠（与 0.1.x 一致）。

### 安装程序

- Inno Setup 安装包输出：`CornerstoneMock-Setup-0.2.0.exe`。
- 构建脚本从仓库根目录 `VERSION` 读取版本号；服务注册、管理员提升、UTF-8 无 BOM 等现场问题已在 0.1.x 迭代中收敛，本版作为安装程序定稿基线。

### 组件版本

- `cornerstone-bridge` / `cornerstone-web` / `cornerstone-cli` Python 包：**0.2.0**
- `CornerstoneQueue`（WinUI 悬浮窗）：随安装包分发，未单独 semver 标号

---

## 0.1.0

初始可安装版本：Bridge TCP 网关、Web 管理页、CLI、Queue 悬浮窗及 NSSM 服务安装脚本。
