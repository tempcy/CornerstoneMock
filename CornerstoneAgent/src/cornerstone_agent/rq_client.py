"""RQ 查询：优先 Bridge REST，404/未实现时回退 TCP（cornerstone_cli）。"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any
from urllib.parse import urlparse
from xml.etree import ElementTree as ET

from .bridge_client import BridgeClient, BridgeError
from .rq_catalog import RQ_REST


def bridge_host_port(bridge_base_url: str, *, cli_port: int = 54321) -> tuple[str, int]:
    u = urlparse(bridge_base_url)
    host = (u.hostname or "").strip() or "127.0.0.1"
    return host, int(cli_port)


def _xml_to_plain(el: ET.Element) -> Any:
    kids = list(el)
    text = (el.text or "").strip()
    attrs = {k: v for k, v in el.attrib.items()}
    tag = el.tag if isinstance(el.tag, str) else str(el.tag)
    if tag.startswith("{"):
        tag = tag.partition("}")[2] or tag
    if not kids and not attrs:
        return text
    if not kids:
        out: dict[str, Any] = dict(attrs)
        if text:
            out["_text"] = text
        out["_tag"] = tag
        return out
    # group children by tag
    grouped: dict[str, list[Any]] = {}
    for ch in kids:
        ct = ch.tag if isinstance(ch.tag, str) else str(ch.tag)
        if ct.startswith("{"):
            ct = ct.partition("}")[2] or ct
        grouped.setdefault(ct, []).append(_xml_to_plain(ch))
    node: dict[str, Any] = {"_tag": tag}
    if attrs:
        node["_attrs"] = attrs
    if text:
        node["_text"] = text
    for k, vals in grouped.items():
        node[k] = vals[0] if len(vals) == 1 else vals
    return node


def _parse_xml_response(xml: str) -> dict[str, Any]:
    s = (xml or "").strip()
    if not s:
        return {"ok": False, "error": "空应答", "rootTag": "", "data": None, "xmlPreview": ""}
    try:
        root = ET.fromstring(s)
    except ET.ParseError as e:
        return {
            "ok": False,
            "error": f"XML 解析失败: {e}",
            "rootTag": "",
            "data": None,
            "xmlPreview": s[:3000],
        }
    tag = root.tag if isinstance(root.tag, str) else str(root.tag)
    if tag.startswith("{"):
        tag = tag.partition("}")[2] or tag
    return {
        "ok": True,
        "error": "",
        "rootTag": tag,
        "data": _xml_to_plain(root),
        "xmlPreview": s[:4000] + ("..." if len(s) > 4000 else ""),
        "fetchedAt": time.time(),
    }


def build_rq_xml(alias: str, params: dict[str, Any] | None = None) -> str:
    """按别名构造 RQ XML（与 CLI 对齐）。"""
    from cornerstone_cli.cli import _build_attr_xml, _build_sets_ex_xml

    p = dict(params or {})
    a = (alias or "").strip().lower()

    simple = {
        "ambients": "<Ambients/>",
        "automation-status": "<AutomationStatus/>",
        "available-logs": "<AvailableLogs/>",
        "counters": "<Counters/>",
        "detectors": "<Detectors/>",
        "double-values": "<DoubleValues/>",
        "exception-directory": "<ExceptionDirectory/>",
        "fields": "<Fields/>",
        "filters": "<Filters/>",
        "gas-state": "<GasState/>",
        "instrument-info": "<InstrumentInfo/>",
        "log-directory": "<LogDirectory/>",
        "message-history": "<MessageHistory/>",
        "methods": "<Methods/>",
        "mondo-directory": "<MondoDirectory/>",
        "next-to-analyze": "<NextToAnalyze/>",
        "prerequisites": "<Prerequisites/>",
        "reports": "<Reports/>",
        "sequences": "<Sequences/>",
        "set-keys-ex2": "<SetKeysEx2/>",
        "solenoids": "<Solenoids/>",
        "standards": "<Standards/>",
        "string-values": "<StringValues/>",
        "switches": "<Switches/>",
        "system-parameters": "<SystemParameters/>",
        "transports": "<Transports/>",
        "valve-states": "<ValveStates/>",
    }
    if a in simple:
        return simple[a]
    if a == "status-check":
        return _build_attr_xml(
            "Status",
            {"IncludeSystemCheck": True, "IncludeLeakCheck": True, "IncludeGauges": False},
        )
    if a == "status-widgets":
        return _build_attr_xml("Status", {"IncludeGauges": True})
    if a == "ambient":
        return _build_attr_xml("Ambient", {"Key": str(p.get("key") or "")})
    if a == "counter":
        return _build_attr_xml("Counter", {"Key": str(p.get("key") or "")})
    if a == "double-value":
        return _build_attr_xml("DoubleValue", {"Key": str(p.get("key") or "")})
    if a == "string-value":
        return _build_attr_xml("StringValue", {"Key": str(p.get("key") or "")})
    if a == "field":
        return _build_attr_xml("Field", {"Key": str(p.get("key") or "")})
    if a == "method":
        return _build_attr_xml("Method", {"Key": str(p.get("key") or "")})
    if a == "standard":
        return _build_attr_xml("Standard", {"Key": str(p.get("key") or "")})
    if a == "transport":
        return _build_attr_xml("Transport", {"Key": str(p.get("key") or "")})
    if a == "prerequisite":
        return _build_attr_xml("Prerequisite", {"Key": str(p.get("key") or "")})
    if a == "report":
        return _build_attr_xml("Report", {"Key": str(p.get("key") or "")})
    if a == "set":
        return _build_attr_xml("Set", {"Key": str(p.get("key") or p.get("set_key") or "")})
    if a == "solenoid":
        return _build_attr_xml("Solenoid", {"Key": str(p.get("key") or "")})
    if a == "switch":
        return _build_attr_xml("Switch", {"Key": str(p.get("key") or "")})
    if a == "sequence":
        return _build_attr_xml("Sequence", {"Name": str(p.get("name") or p.get("key") or "")})
    if a == "qc-status":
        return _build_attr_xml("QCStatus", {"MethodKey": str(p.get("method_key") or "")})
    if a == "rep-detail":
        return _build_attr_xml(
            "RepDetail",
            {"SetKey": str(p.get("set_key") or ""), "Tag": str(p.get("tag") or "")},
        )
    if a == "rep-plot":
        return _build_attr_xml(
            "RepPlot",
            {"SetKey": str(p.get("set_key") or ""), "Tag": str(p.get("tag") or "")},
        )
    if a == "log-data":
        me = p.get("max_entries")
        return _build_attr_xml(
            "LogData",
            {
                "Log": str(p.get("log") or ""),
                "Start": str(p.get("start") or ""),
                "End": str(p.get("end") or ""),
                "MaxEntries": me if me is not None else 100,
            },
        )
    if a == "mondo-data":
        me = p.get("max_entries")
        return _build_attr_xml(
            "MondoData",
            {
                "PicId": str(p.get("pic_id") or ""),
                "Start": str(p.get("start") or ""),
                "End": str(p.get("end") or ""),
                "MaxEntries": me if me is not None else 100,
            },
        )
    if a == "sets-ex":
        keys = p.get("keys") or []
        if isinstance(keys, str):
            keys = [x.strip() for x in keys.split(",") if x.strip()]
        return _build_sets_ex_xml([str(x) for x in keys])
    if a == "sets":
        # 简化：默认窗口
        n = int(p.get("number") or 10)
        sa = int(p.get("start_at") if p.get("start_at") is not None else -1)
        fk = str(p.get("filter_key") if p.get("filter_key") is not None else "0")
        return (
            f'<Sets FilterKey="{fk}" Number="{n}" StartAt="{sa}"/>'
        )
    if a == "set-reps":
        return _build_attr_xml(
            "SetReps",
            {
                "SetKey": str(p.get("set_key") or ""),
                "IncludeDetail": bool(p.get("include_detail", False)),
                "Tag": int(p.get("tag") if p.get("tag") is not None else -1),
            },
        )
    raise ValueError(f"unsupported rq alias for TCP: {alias}")


async def _tcp_rq(
    host: str,
    port: int,
    username: str,
    password: str,
    command_xml: str,
    *,
    timeout_s: float,
) -> dict[str, Any]:
    from cornerstone_cli.cli import _tcp_ensure_logon
    from cornerstone_cli.communications.tcp_engine import AsyncTcpCommunicationEngine

    engine = AsyncTcpCommunicationEngine()
    ok = await engine.connect(host, port)
    if not ok:
        return {"ok": False, "error": f"TCP connect failed {host}:{port}", "rootTag": "", "data": None}
    try:
        if username and password:
            if not await _tcp_ensure_logon(engine, username, password, timeout_s=min(60.0, timeout_s)):
                return {"ok": False, "error": "Logon 失败", "rootTag": "", "data": None}
        resp = await engine.send_xml(command_xml, timeout_s=timeout_s) or ""
        out = _parse_xml_response(resp)
        out["transport"] = "tcp"
        out["host"] = host
        out["port"] = port
        return out
    finally:
        await engine.disconnect()


def tcp_rq(
    host: str,
    port: int,
    username: str,
    password: str,
    command_xml: str,
    *,
    timeout_s: float = 120.0,
) -> dict[str, Any]:
    return asyncio.run(
        _tcp_rq(host, port, username, password, command_xml, timeout_s=timeout_s)
    )


def rest_query(
    bridge: BridgeClient,
    alias: str,
    query: dict[str, Any] | None = None,
) -> dict[str, Any]:
    path = RQ_REST.get(alias)
    if not path:
        raise KeyError(alias)
    payload = bridge.get_json(path, query or None)
    if isinstance(payload, dict):
        payload = dict(payload)
        payload.setdefault("transport", "rest")
        payload.setdefault("path", path)
        return payload
    return {"ok": True, "data": payload, "transport": "rest", "path": path}


def query_rq(
    bridge: BridgeClient,
    alias: str,
    *,
    query: dict[str, Any] | None = None,
    xml_params: dict[str, Any] | None = None,
    cli: dict[str, Any] | None = None,
    timeout_s: float = 120.0,
) -> dict[str, Any]:
    """REST 优先；404/未实现则 TCP 回退（需 cli.username/password）。"""
    alias = (alias or "").strip().lower()
    try:
        return rest_query(bridge, alias, query)
    except BridgeError as e:
        if e.status not in (404, 405, 501) and e.status is not None:
            # 连接失败等也尝试 TCP（旧 Bridge 无路由常是 404）
            if e.status and e.status < 500 and e.status != 404:
                raise
        # fall through to TCP
        rest_err = str(e)
    except KeyError:
        rest_err = "no rest mapping"

    cli = dict(cli or {})
    user = str(cli.get("username") or "").strip()
    pwd = str(cli.get("password") or "")
    if not user or not pwd:
        return {
            "ok": False,
            "error": f"REST unavailable ({rest_err}); TCP fallback needs cli.username/password",
            "alias": alias,
            "transport": "none",
        }
    host, port = bridge_host_port(bridge.base_url, cli_port=int(cli.get("port") or 54321))
    xml = build_rq_xml(alias, xml_params if xml_params is not None else (query or {}))
    out = tcp_rq(host, port, user, pwd, xml, timeout_s=timeout_s)
    out["restError"] = rest_err
    out["alias"] = alias
    return out
