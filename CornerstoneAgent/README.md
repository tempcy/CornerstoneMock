# CornerstoneAgent

当前版本 **0.4.10**。仪器驻场**边缘网关**：编排（P0/P1 tools）、**A1 长周期 SQLite 时序**、A2 规则、运维台、仪器整包推送。运维台标题为「Cornerstone Agent网关」，控制台为「Cornerstone Agent网关控制台」。

- 架构：[AGENT.md](AGENT.md)、[ENTERPRISE.md](ENTERPRISE.md)
- **接口表**：[INTERFACE.md](INTERFACE.md)
- **已实现功能测试**：[TESTING.md](TESTING.md)（二炼钢 GC8 Bridge `<GC8_IP>:8080` / CLI `54321`）
- 本地 LLM 开发：[LOCAL-DEV.md](LOCAL-DEV.md)
- **二炼钢网络 / pfSense**：[docs/二炼钢实验室网络.md](../docs/二炼钢实验室网络.md)

## C1 快速开始

```bash
cd CornerstoneAgent
python3 -m pip install -e .
# 使用本机 cornerstone-agent.config.json（含现场 Bridge 地址，不入库；示例见 *.example.json）
python3 -m cornerstone_agent run
```

| 地址 | 说明 |
|------|------|
| `http://<GC8_IP>:8080` | GC8 Bridge REST（仪器数据面；见网络说明 §3.1） |
| `<GC8_IP>:54321` | GC8 CLI TCP 网关（连通性 / 排故） |
| `http://127.0.0.1:8090/health` | 编排健康检查 |
| `http://127.0.0.1:8090/ui/` | 运维台（状态 + 时序 + 配置/采集任务） |
| `GET /api/ui/overview` | 状态总览 JSON |
| `GET /api/ui/config` | 当前配置（可在页面生成并修改） |
| `POST /api/ui/config/generate` | 按页面内容生成配置文件（文件已存在则拒绝覆盖） |
| `PUT /api/ui/config` | 保存身份 / Bridge / 仪器 / 编排 / 采集任务并热加载 |
| `GET /api/ui/timeseries` | A1 时序查询（`instrument_id`、`hours`、可选 `metric` / `job_id`） |
| `GET /api/ui/timeseries/export.csv` | 时序 CSV 导出 |
| `POST /api/ui/timeseries/collect-once` | 立即采集一票写入 SQLite（可选 `job_id`） |
| `PUT /api/ui/timeseries/jobs` | 只保存采集任务并热加载（无配置文件时会先生成） |
| `POST /api/ui/instruments/ping` | 探测单台 Bridge |
| `POST /v1/agents/register` | Agent 注册 |
| `POST /v1/agents/heartbeat` | 心跳 |
| `GET /v1/instruments` | 注册表仪器列表 |
| `POST /v1/tools/{name}` | P0/P1 tools（见 INTERFACE） |

默认 `embed_local_agent=true`：进程内按配置 identity 自动 register + 周期 heartbeat，并对配置中的 Bridge（`<GC8_IP>:8080`）执行 job。

BaoClaw 技能：`BaoClaw/skills/cornerstone_instrument/`（schema 与 `schemas/baoclaw-tools.v1.json` 一致）。

冒烟：`python3 scripts/smoke_c1.py`（步骤详见 [TESTING.md](TESTING.md)）

**当前阶段**：C1 查数、A1 时序、A2 规则首条、操作员建议下行、仪器 Mock 整包推送和 Agent 安装包更新已落地。`log_tail` 与更多规则未启动。

安装包由 `installer-agent\build-release.ps1` 生成 `CornerstoneAgent-Setup-0.4.10-<构建标识码>.exe`。仪器侧 Mock 整包推送见 [docs/仪器软件推送更新.md](docs/仪器软件推送更新.md)。

### A2 规则（首条）

```powershell
# 立即评估（命中写入 rules_audit.jsonl）
python -m cornerstone_agent rules eval --instrument-id GC8
# 或经编排 tool
python -m cornerstone_agent tool eval_instrument_rules --lab-id lab-2lg --instrument-id GC8
```

- 规则定义：`rules/default.json`
- 审计：配置 `rules.audit_path`（默认 `rules_audit.jsonl`）
- 调度：`cornerstone-agent run` 时按规则 `interval_s`（默认 14400=4h）轮询
- 默认 **不** 自动 `post_operator_notice`（`rules.post_notice: false`）；先落盘验证
