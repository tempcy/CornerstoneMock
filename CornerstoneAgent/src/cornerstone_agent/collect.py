"""P1 collect：profile → Bridge 只读 endpoint 白名单。"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

# endpoint 别名 → (path, 默认 query)
ENDPOINT_SPECS: Dict[str, Tuple[str, Dict[str, Any]]] = {
    "status": ("/api/status", {}),
    "system-parameters": ("/api/instrument/system-parameters", {}),
    "counters": ("/api/instrument/counters", {}),
    "automation-status": ("/api/instrument/automation-status", {}),
    "instrument-info": ("/api/instrument/instrument-info", {}),
    "status-check": ("/api/diagnostic/status-check", {}),
    "status-widgets": ("/api/instrument/status-widgets", {}),
    "digital-io": ("/api/diagnostic/digital-io", {}),
    "ambients": ("/api/environment/ambients", {}),
    "sets": ("/api/instrument/sets", {"number": 10, "start_at": -1, "filter_key": "0"}),
    "set-stats": ("/api/instrument/set-stats", {}),
    "set-reps": ("/api/instrument/set-reps", {"include_detail": "false", "tag": -1}),
    "queue": ("/api/queue", {}),
    # P0–P2 RQ 扩展（Bridge 新路由；旧 Bridge 由域 tool TCP 回退）
    "gas-state": ("/api/instrument/gas-state", {}),
    "next-to-analyze": ("/api/instrument/next-to-analyze", {}),
    "qc-status": ("/api/instrument/qc-status", {}),
    "available-logs": ("/api/instrument/available-logs", {}),
    "log-directory": ("/api/instrument/log-directory", {}),
    "log-data": ("/api/instrument/log-data", {}),
    "message-history": ("/api/instrument/message-history", {}),
    "exception-directory": ("/api/instrument/exception-directory", {}),
    "mondo-directory": ("/api/instrument/mondo-directory", {}),
    "mondo-data": ("/api/instrument/mondo-data", {}),
    "set": ("/api/instrument/set", {}),
    "set-keys-ex2": ("/api/instrument/set-keys-ex2", {}),
    "prerequisites": ("/api/instrument/prerequisites", {}),
    "detectors": ("/api/instrument/detectors", {}),
    "rep-plot": ("/api/instrument/rep-plot", {}),
    "rep-detail": ("/api/instrument/rep-detail", {}),
    "methods": ("/api/settings/methods", {}),
    "standards": ("/api/settings/standards", {}),
    "transports": ("/api/settings/transports", {}),
    "sequences": ("/api/settings/sequences", {}),
    "reports": ("/api/settings/reports", {}),
    "filters": ("/api/settings/filters", {}),
    "fields": ("/api/settings/fields", {}),
    "double-values": ("/api/instrument/double-values", {}),
    "string-values": ("/api/instrument/string-values", {}),
    "valve-states": ("/api/instrument/valve-states", {}),
}

PROFILE_ENDPOINTS: Dict[str, List[str]] = {
    "status_light": ["status", "status-check"],
    "analysis_recent": ["status", "sets", "set-stats"],
    "troubleshoot": [
        "status",
        "system-parameters",
        "status-check",
        "counters",
        "set-stats",
    ],
    "custom": [],
}

# 需要 set_key 的别名
_SET_KEY_ENDPOINTS = frozenset({"set-stats", "set-reps"})

# 采集清单：与 CLI tcp 查询命令 / Bridge 只读 GET 对齐
_QUERY_META: Dict[str, Dict[str, Any]] = {
    "status": {
        "command": "status",
        "xml": "<Status/>",
        "label": "连接与队列状态",
        "timeseries_ok": True,
    },
    "status-widgets": {
        "command": "status",
        "xml": '<Status IncludeGauges="true"/>',
        "label": "实时仪表 Widgets",
        "timeseries_ok": True,
    },
    "ambients": {
        "command": "ambients",
        "xml": "<Ambients/>",
        "label": "环境 Ambients",
        "timeseries_ok": True,
    },
    "system-parameters": {
        "command": "system-parameters",
        "xml": "<SystemParameters/>",
        "label": "系统参数",
        "timeseries_ok": True,
    },
    "status-check": {
        "command": "status",
        "xml": '<Status IncludeSystemCheckResults="true"/>',
        "label": "系统检查 / 漏气",
        "timeseries_ok": True,
    },
    "counters": {
        "command": "counters",
        "xml": "<Counters/>",
        "label": "Counters",
        "timeseries_ok": True,
    },
    "automation-status": {
        "command": "automation-status",
        "xml": "<AutomationStatus/>",
        "label": "自动化状态",
        "timeseries_ok": False,
    },
    "instrument-info": {
        "command": "instrument-info",
        "xml": "<InstrumentInfo/>",
        "label": "仪器信息",
        "timeseries_ok": False,
    },
    "digital-io": {
        "command": "solenoids / switches",
        "xml": "<Solenoids/> / <Switches/>",
        "label": "数字 IO",
        "timeseries_ok": False,
    },
    "sets": {
        "command": "sets",
        "xml": "<Sets/>",
        "label": "分析 Set 列表",
        "timeseries_ok": False,
    },
    "set-stats": {
        "command": "set-stats",
        "xml": "<SetStats/>",
        "label": "Set 统计",
        "timeseries_ok": False,
    },
    "set-reps": {
        "command": "set-reps",
        "xml": "<SetReps/>",
        "label": "Set 重复样",
        "timeseries_ok": False,
    },
    "queue": {
        "command": "queue",
        "xml": "",
        "label": "分析队列",
        "timeseries_ok": False,
    },
}


def list_query_catalog() -> List[Dict[str, Any]]:
    """可配置采集项：来自白名单查询命令。"""
    out: List[Dict[str, Any]] = []
    for alias, (path, _q) in ENDPOINT_SPECS.items():
        meta = _QUERY_META.get(alias) or {}
        out.append(
            {
                "alias": alias,
                "command": str(meta.get("command") or alias),
                "xml": str(meta.get("xml") or ""),
                "rest": path,
                "label": str(meta.get("label") or alias),
                "timeseries_ok": bool(meta.get("timeseries_ok", False)),
            }
        )
    return out


def resolve_endpoint_aliases(profile: str, endpoints: Optional[Sequence[str]]) -> List[str]:
    profile = (profile or "").strip()
    if profile not in PROFILE_ENDPOINTS:
        raise ValueError(
            f"invalid profile '{profile}'; "
            f"expected one of {sorted(PROFILE_ENDPOINTS)}"
        )
    if profile == "custom":
        aliases = [str(x).strip() for x in (endpoints or []) if str(x).strip()]
        if not aliases:
            raise ValueError("profile=custom requires non-empty endpoints[]")
    else:
        aliases = list(PROFILE_ENDPOINTS[profile])

    unknown = [a for a in aliases if a not in ENDPOINT_SPECS]
    if unknown:
        raise ValueError(
            f"unknown endpoint aliases: {unknown}; "
            f"allowed={sorted(ENDPOINT_SPECS)}"
        )
    # 去重且保序
    seen = set()
    out: List[str] = []
    for a in aliases:
        if a not in seen:
            seen.add(a)
            out.append(a)
    return out


def _first_set_key(sets_payload: Any) -> Optional[str]:
    if not isinstance(sets_payload, dict):
        return None
    items = sets_payload.get("items")
    if not isinstance(items, list):
        items = sets_payload.get("sets")
    if not isinstance(items, list):
        return None
    for row in items:
        if not isinstance(row, dict):
            continue
        for k in ("setKey", "set_key", "Key", "key"):
            v = row.get(k)
            if v is not None and str(v).strip():
                return str(v).strip()
    return None


def build_endpoint_queries(
    aliases: Sequence[str],
    params: Mapping[str, Any],
    *,
    sets_payload: Any = None,
) -> Dict[str, Dict[str, Any]]:
    """为每个别名生成 query；set-stats/set-reps 补 set_key。"""
    set_key = str(params.get("set_key") or "").strip() or None
    if set_key is None and sets_payload is not None:
        set_key = _first_set_key(sets_payload)

    queries: Dict[str, Dict[str, Any]] = {}
    for alias in aliases:
        path, base_q = ENDPOINT_SPECS[alias]
        q = dict(base_q)
        if alias == "sets":
            if params.get("number") is not None:
                q["number"] = int(params["number"])
            if params.get("start_at") is not None:
                q["start_at"] = int(params["start_at"])
            if params.get("filter_key") is not None:
                q["filter_key"] = str(params["filter_key"])
        if alias in _SET_KEY_ENDPOINTS:
            if not set_key:
                # 调用方应先拉 sets；仍缺则标记为空 query，由 fetch 层记 error
                q["set_key"] = ""
            else:
                q["set_key"] = set_key
            if alias == "set-reps":
                if params.get("include_detail") is not None:
                    q["include_detail"] = str(bool(params["include_detail"])).lower()
                if params.get("tag") is not None:
                    q["tag"] = int(params["tag"])
        queries[alias] = q
        _ = path  # path used by caller via ENDPOINT_SPECS
    return queries
