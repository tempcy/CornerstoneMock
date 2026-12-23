"""RQ 指令分组与 Bridge REST / TCP XML 对照（智宝域 API 用）。"""

from __future__ import annotations

from typing import Any


# alias -> (rest_path, needs_key_query_name | None)
# query 参数由调用方按命令组装
RQ_REST: dict[str, str] = {
    # G1
    "instrument-info": "/api/instrument/instrument-info",
    # G2
    "status": "/api/status",
    "status-check": "/api/diagnostic/status-check",
    "automation-status": "/api/instrument/automation-status",
    "gas-state": "/api/instrument/gas-state",
    "next-to-analyze": "/api/instrument/next-to-analyze",
    "qc-status": "/api/instrument/qc-status",
    # G3
    "ambients": "/api/environment/ambients",
    "ambient": "/api/environment/ambient",
    "status-widgets": "/api/instrument/status-widgets",
    # G4
    "counters": "/api/instrument/counters",
    "counter": "/api/instrument/counter",
    "prerequisites": "/api/instrument/prerequisites",
    "prerequisite": "/api/instrument/prerequisite",
    "digital-io": "/api/diagnostic/digital-io",
    "detectors": "/api/instrument/detectors",
    "solenoid": "/api/diagnostic/solenoid",
    "switch": "/api/diagnostic/switch",
    "valve-states": "/api/instrument/valve-states",
    # G5
    "sets": "/api/instrument/sets",
    "set": "/api/instrument/set",
    "set-keys-ex2": "/api/instrument/set-keys-ex2",
    "sets-ex": "/api/instrument/sets-ex",
    "set-reps": "/api/instrument/set-reps",
    "set-stats": "/api/instrument/set-stats",
    "rep-plot": "/api/instrument/rep-plot",
    "rep-detail": "/api/instrument/rep-detail",
    # G6
    "system-parameters": "/api/instrument/system-parameters",
    "methods": "/api/settings/methods",
    "method": "/api/settings/method",
    "standards": "/api/settings/standards",
    "standard": "/api/settings/standard",
    "transports": "/api/settings/transports",
    "transport": "/api/settings/transport",
    "sequences": "/api/settings/sequences",
    "sequence": "/api/settings/sequence",
    "reports": "/api/settings/reports",
    "report": "/api/settings/report",
    "filters": "/api/settings/filters",
    "fields": "/api/settings/fields",
    "field": "/api/settings/field",
    # G7
    "double-values": "/api/instrument/double-values",
    "double-value": "/api/instrument/double-value",
    "string-values": "/api/instrument/string-values",
    "string-value": "/api/instrument/string-value",
    # G8
    "available-logs": "/api/instrument/available-logs",
    "log-directory": "/api/instrument/log-directory",
    "log-data": "/api/instrument/log-data",
    "message-history": "/api/instrument/message-history",
    "exception-directory": "/api/instrument/exception-directory",
    "mondo-directory": "/api/instrument/mondo-directory",
    "mondo-data": "/api/instrument/mondo-data",
}

RQ_GROUPS: list[dict[str, Any]] = [
    {
        "id": "G1",
        "name": "identity",
        "label": "身份与会话",
        "commands": ["instrument-info"],
    },
    {
        "id": "G2",
        "name": "runtime",
        "label": "运行状态",
        "commands": [
            "status",
            "status-check",
            "automation-status",
            "gas-state",
            "next-to-analyze",
            "qc-status",
        ],
    },
    {
        "id": "G3",
        "name": "environment",
        "label": "环境与仪表",
        "commands": ["ambients", "ambient", "status-widgets"],
    },
    {
        "id": "G4",
        "name": "maintenance_io",
        "label": "维护与 IO",
        "commands": [
            "counters",
            "counter",
            "prerequisites",
            "prerequisite",
            "digital-io",
            "detectors",
            "solenoid",
            "switch",
            "valve-states",
        ],
    },
    {
        "id": "G5",
        "name": "analysis",
        "label": "分析结果",
        "commands": [
            "sets",
            "set",
            "set-keys-ex2",
            "sets-ex",
            "set-reps",
            "set-stats",
            "rep-plot",
            "rep-detail",
        ],
    },
    {
        "id": "G6",
        "name": "configuration",
        "label": "方法与配置",
        "commands": [
            "system-parameters",
            "methods",
            "method",
            "standards",
            "standard",
            "transports",
            "transport",
            "sequences",
            "sequence",
            "reports",
            "report",
            "filters",
            "fields",
            "field",
        ],
    },
    {
        "id": "G7",
        "name": "registers",
        "label": "寄存器",
        "commands": ["double-values", "double-value", "string-values", "string-value"],
    },
    {
        "id": "G8",
        "name": "logs",
        "label": "日志与 Mondo",
        "commands": [
            "available-logs",
            "log-directory",
            "log-data",
            "message-history",
            "exception-directory",
            "mondo-directory",
            "mondo-data",
        ],
    },
]


def catalog_payload() -> dict[str, Any]:
    return {
        "groups": RQ_GROUPS,
        "rest": dict(RQ_REST),
        "command_count": len(RQ_REST),
    }
