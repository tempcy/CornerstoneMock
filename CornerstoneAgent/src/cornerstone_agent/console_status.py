"""控制台运行态快照。只描述 Agent 进程自身，不含仪器曲线或分析明细。"""

from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path
from typing import Any

from . import __version__


def _iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _alive_threads(threads: Any) -> int:
    count = 0
    for thread in list(threads or []):
        try:
            if thread.is_alive():
                count += 1
        except Exception:
            continue
    return count


def sqlite_file_status(path: Path) -> dict[str, Any]:
    """库文件是否存在、能否只读打开。不要求有独立数据库服务。"""
    info: dict[str, Any] = {
        "path": str(path),
        "exists": False,
        "size_bytes": 0,
        "mtime": "",
        "readable": False,
        "error": "",
    }
    try:
        if not path.is_file():
            return info
        stat = path.stat()
        info["exists"] = True
        info["size_bytes"] = int(stat.st_size)
        info["mtime"] = _iso(stat.st_mtime)
    except OSError as exc:
        info["error"] = str(exc)
        return info
    conn: sqlite3.Connection | None = None
    try:
        uri = path.resolve().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=1.0)
        conn.execute("SELECT 1")
        info["readable"] = True
    except sqlite3.Error as exc:
        info["error"] = str(exc)
    except OSError as exc:
        info["error"] = str(exc)
    finally:
        if conn is not None:
            conn.close()
    return info


def _tick_brief(raw: dict[str, Any] | None, *, hit_key: str) -> dict[str, Any]:
    src = raw or {}
    brief = {
        "finished_at": str(src.get("finished_at") or ""),
        "instruments": src.get("instruments"),
        hit_key: src.get(hit_key),
        "interval_s": src.get("interval_s"),
    }
    return brief


def build_console_status(state: Any) -> dict[str, Any]:
    """从编排进程内存拼控制台需要的运行态。"""
    cfg = state.cfg
    now = time.time()
    started = float(getattr(state, "started_at", now) or now)
    db_path = cfg.resolve_data_path(cfg.timeseries.db_path, "agent_timeseries.sqlite3")

    rules_sched = getattr(state, "rules_scheduler", None)
    rule_ticks: dict[str, Any] = {}
    rule_workers = 0
    rule_rows: list[dict[str, Any]] = []
    if rules_sched is not None:
        lock = getattr(rules_sched, "_tick_lock", None)
        if lock is not None:
            with lock:
                rule_ticks = dict(getattr(rules_sched, "last_ticks", {}) or {})
        else:
            rule_ticks = dict(getattr(rules_sched, "last_ticks", {}) or {})
        rule_workers = _alive_threads(getattr(rules_sched, "_threads", []))
        for rule in list(getattr(rules_sched, "rules", []) or []):
            tick = rule_ticks.get(getattr(rule, "id", ""), {})
            if not isinstance(tick, dict):
                tick = {}
            brief = _tick_brief(tick, hit_key="hits")
            rule_rows.append(
                {
                    "id": getattr(rule, "id", ""),
                    "enabled": bool(getattr(rule, "enabled", False)),
                    **brief,
                    "interval_s": getattr(rule, "interval_s", None),
                }
            )

    ts_sched = getattr(state, "scheduler", None)
    ts_ticks: dict[str, Any] = {}
    ts_workers = 0
    ts_inflight = 0
    if ts_sched is not None:
        lock = getattr(ts_sched, "_tick_lock", None)
        if lock is not None:
            with lock:
                ts_ticks = dict(getattr(ts_sched, "last_ticks", {}) or {})
                ts_inflight = int(getattr(ts_sched, "inflight", 0) or 0)
        else:
            ts_ticks = dict(getattr(ts_sched, "last_ticks", {}) or {})
            ts_inflight = int(getattr(ts_sched, "inflight", 0) or 0)
        ts_workers = _alive_threads(getattr(ts_sched, "_threads", []))

    job_rows: list[dict[str, Any]] = []
    for job in list(cfg.timeseries.jobs or []):
        tick = ts_ticks.get(job.id, {})
        if not isinstance(tick, dict):
            tick = {}
        brief = _tick_brief(tick, hit_key="ok")
        job_rows.append(
            {
                "id": job.id,
                "label": job.label or job.id,
                "enabled": bool(job.enabled),
                **brief,
                "interval_s": job.interval_s,
            }
        )

    heart = getattr(state, "heartbeat", None)
    heart_stop = getattr(heart, "_stop", None) if heart is not None else None
    heart_running = bool(
        heart is not None
        and getattr(heart, "running", False)
        and heart_stop is not None
        and not heart_stop.is_set()
    )

    dispatcher = getattr(state, "dispatcher", None)
    jobs_inflight = 0
    jobs_available = False
    if dispatcher is not None and hasattr(dispatcher, "jobs_inflight"):
        jobs_available = True
        lock = getattr(dispatcher, "_jobs_lock", None)
        if lock is not None:
            with lock:
                jobs_inflight = int(dispatcher.jobs_inflight or 0)
        else:
            jobs_inflight = int(dispatcher.jobs_inflight or 0)

    update = cfg.update
    return {
        "ok": True,
        "service": "cornerstone-agent-orchestrator",
        "version": __version__,
        "pid": os.getpid(),
        "started_at": _iso(started),
        "uptime_s": max(0, int(now - started)),
        "config_path": cfg.config_path,
        "listen_host": cfg.orchestrator.listen_host,
        "listen_port": cfg.orchestrator.listen_port,
        "listen": f"{cfg.orchestrator.listen_host}:{cfg.orchestrator.listen_port}",
        "heartbeat": {
            "running": heart_running,
            "embed_local_agent": bool(cfg.orchestrator.embed_local_agent),
            "interval_s": cfg.orchestrator.heartbeat_interval_s,
            "last_tick_at": str(getattr(heart, "last_tick_at", "") or "") if heart else "",
            "last_error": str(getattr(heart, "last_error", "") or "") if heart else "",
        },
        "rules": {
            "enabled": bool(cfg.rules.enabled),
            "workers": rule_workers,
            "rules": rule_rows,
        },
        "timeseries": {
            "enabled": bool(cfg.timeseries.enabled),
            "workers": ts_workers,
            "inflight": ts_inflight,
            "db": sqlite_file_status(db_path),
            "jobs": job_rows,
        },
        "jobs": {
            "available": jobs_available,
            "inflight": jobs_inflight,
        },
        "update": {
            "enabled": bool(update.enabled),
            "share_path": update.share_path,
            "check_interval_s": update.check_interval_s,
            "auto_apply": bool(update.auto_apply),
            "apply_after": update.apply_after,
            "apply_before": update.apply_before,
        },
        "fetched_at": _iso(now),
    }
