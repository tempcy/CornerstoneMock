"""本机控制台探测：服务、健康检查、SQLite 与编排运行态。不依赖 Qt。"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlparse

from .config import AgentConfig, load_config
from .console_status import sqlite_file_status
from .updater import load_update_state
from .win_service import AGENT_SERVICE_NAME, windows_service_snapshot


def listen_http_host(host: str) -> str:
    text = (host or "").strip() or "127.0.0.1"
    if text in {"0.0.0.0", "::", "::0"}:
        return "127.0.0.1"
    return text


def fetch_json(url: str, timeout_s: float = 2.0) -> tuple[dict[str, Any] | None, str]:
    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        return None, f"HTTP {exc.code}"
    except Exception as exc:
        return None, str(exc)
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        return None, f"响应不是 JSON: {exc}"
    if not isinstance(data, dict):
        return None, "响应不是 JSON 对象"
    return data, ""


def overall_level(snap: dict[str, Any]) -> str:
    """ok / warn / error / off。"""
    service_state = (snap.get("service") or {}).get("state")
    health_ok = bool(snap.get("health_ok"))
    ts = snap.get("timeseries") or {}
    db = ts.get("db") or {}
    ts_enabled = bool(ts.get("enabled"))
    if service_state == "pending":
        return "warn"
    if health_ok and service_state == "running":
        if ts_enabled and db.get("exists") and not db.get("readable"):
            return "error"
        if ts_enabled and not db.get("exists"):
            return "warn"
        return "ok"
    if health_ok and service_state != "running":
        return "warn"
    if service_state == "running":
        return "error"
    return "off"


def _config_jobs(cfg: AgentConfig) -> list[dict[str, Any]]:
    rows = []
    for job in cfg.timeseries.jobs:
        rows.append(
            {
                "id": job.id,
                "label": job.label or job.id,
                "enabled": bool(job.enabled),
                "interval_s": job.interval_s,
                "finished_at": "",
                "instruments": None,
                "ok": None,
            }
        )
    return rows


def probe_runtime(cfg: AgentConfig | None = None) -> dict[str, Any]:
    loaded = cfg or load_config(None)
    host = listen_http_host(loaded.orchestrator.listen_host)
    port = int(loaded.orchestrator.listen_port)
    base = f"http://{host}:{port}"
    health, health_error = fetch_json(f"{base}/health")
    console, console_error = fetch_json(f"{base}/api/ui/console")
    health_ok = bool(health and health.get("ok"))
    api_ok = bool(console and console.get("ok"))

    if api_ok and isinstance(console, dict):
        timeseries = dict(console.get("timeseries") or {})
        rules = dict(console.get("rules") or {})
        heartbeat = dict(console.get("heartbeat") or {})
        jobs = dict(console.get("jobs") or {})
        version = str(console.get("version") or (health or {}).get("version") or "")
        uptime_s = console.get("uptime_s")
        pid = console.get("pid")
        config_path = str(console.get("config_path") or loaded.config_path)
        update_cfg = dict(console.get("update") or {})
    else:
        db = loaded.resolve_data_path(loaded.timeseries.db_path, "agent_timeseries.sqlite3")
        timeseries = {
            "enabled": bool(loaded.timeseries.enabled),
            "workers": 0,
            "inflight": 0,
            "db": sqlite_file_status(db),
            "jobs": _config_jobs(loaded),
            "available": False,
        }
        rules = {"enabled": bool(loaded.rules.enabled), "workers": 0, "rules": [], "available": False}
        heartbeat = {
            "running": False,
            "embed_local_agent": bool(loaded.orchestrator.embed_local_agent),
            "interval_s": loaded.orchestrator.heartbeat_interval_s,
            "last_tick_at": "",
            "last_error": "",
            "available": False,
        }
        jobs = {"available": False, "inflight": 0}
        version = str((health or {}).get("version") or "")
        uptime_s = None
        pid = None
        config_path = loaded.config_path
        update_cfg = {
            "enabled": loaded.update.enabled,
            "share_path": loaded.update.share_path,
            "username": loaded.update.username,
            "password_set": bool(loaded.update.password),
            "ftp_path_encoding": loaded.update.ftp_path_encoding,
            "check_interval_s": loaded.update.check_interval_s,
            "auto_apply": loaded.update.auto_apply,
            "apply_after": loaded.update.apply_after,
            "apply_before": loaded.update.apply_before,
        }

    service = windows_service_snapshot(AGENT_SERVICE_NAME)
    snap = {
        "ok": True,
        "health_ok": health_ok,
        "health_error": "" if health_ok else (health_error or "健康检查失败"),
        "api_ok": api_ok,
        "api_error": "" if api_ok else console_error,
        "version": version,
        "uptime_s": uptime_s,
        "pid": pid,
        "config_path": config_path,
        "listen": f"{host}:{port}",
        "web_url": f"{base}/ui/",
        "service": service,
        "timeseries": timeseries,
        "rules": rules,
        "heartbeat": heartbeat,
        "jobs": jobs,
        "update_config": update_cfg,
        "update_state": load_update_state(),
    }
    snap["level"] = overall_level(snap)
    return snap


def redact_url_host(url: str) -> str:
    """测试辅助：确认探测地址落在本机。"""
    parsed = urlparse(url)
    return parsed.hostname or ""
