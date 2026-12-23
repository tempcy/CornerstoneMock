from __future__ import annotations

import json
import mimetypes
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

from . import __version__
from .collector import TimeseriesScheduler, collect_once
from .config import (
    AgentConfig,
    _parse_timeseries,
    merge_config_from_ui,
    save_config_file,
    save_timeseries_config,
    zhibao_access_error,
)
from .dispatcher import ToolDispatcher
from .envelopes import make_uplink
from .registry import DEFAULT_CAPABILITIES, AgentRegistry
from .rules_audit import RulesAuditStore
from .rules_engine import load_rule_defs
from .rules_scheduler import RulesScheduler
from .timeseries import TimeseriesStore
from .operator_notices import OperatorNoticeAudit
from .ui_api import build_config_view, build_overview, ping_instrument, resolve_bridge_url

# 对端先关掉连接时，Windows 会在写响应体时抛出这些错误。
_CLIENT_DISCONNECT = (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)

UI_STATIC_DIR = Path(__file__).resolve().parent / "ui_static"


def _resolve_snapshot_dir(cfg: AgentConfig) -> str:
    return str(cfg.resolve_data_path(cfg.orchestrator.snapshot_dir, "acquisition_snapshots"))


def _resolve_timeseries_db(cfg: AgentConfig) -> str:
    return str(cfg.resolve_data_path(cfg.timeseries.db_path, "agent_timeseries.sqlite3"))


def _resolve_notice_audit_path(cfg: AgentConfig) -> str:
    return str(cfg.resolve_data_path("operator_notices.jsonl", "operator_notices.jsonl"))


def _resolve_rules_audit_path(cfg: AgentConfig) -> str:
    return str(cfg.resolve_data_path(cfg.rules.audit_path, "rules_audit.jsonl"))


def _resolve_rules_path(cfg: AgentConfig) -> str | None:
    """配置相对路径优先；不存在则 None（引擎回退内置/bundled）。"""
    raw = (cfg.rules.rules_path or "").strip()
    if not raw:
        return None
    p = cfg.resolve_data_path(raw, "rules/default.json")
    if p.is_file():
        return str(p)
    return None


def _qs_str(qs: dict[str, list[str]], key: str) -> str:
    raw = (qs.get(key) or [""])[0]
    return str(raw or "").strip()


def _qs_float(qs: dict[str, list[str]], key: str, default: float) -> float:
    raw = (qs.get(key) or [None])[0]
    if raw is None or str(raw).strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


class OrchestratorState:
    def __init__(
        self,
        cfg: AgentConfig,
        registry: AgentRegistry,
        dispatcher: ToolDispatcher,
        *,
        timeseries: TimeseriesStore | None = None,
        scheduler: TimeseriesScheduler | None = None,
        notice_audit: OperatorNoticeAudit | None = None,
        rules_audit: RulesAuditStore | None = None,
        rules_scheduler: RulesScheduler | None = None,
    ):
        self.cfg = cfg
        self.registry = registry
        self.dispatcher = dispatcher
        self.timeseries = timeseries
        self.scheduler = scheduler
        self.notice_audit = notice_audit
        self.rules_audit = rules_audit
        self.rules_scheduler = rules_scheduler
        self.heartbeater: LocalAgentHeartbeater | None = None
        self.started_at = time.time()


def _json_bytes(obj: Any, status: int = 200) -> tuple[int, bytes, str]:
    return status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8"


def _safe_ui_file(rel: str) -> Path | None:
    """Resolve path under ui_static; reject traversal."""
    rel = (rel or "").replace("\\", "/").lstrip("/")
    if not rel or ".." in rel.split("/"):
        return None
    root = UI_STATIC_DIR.resolve()
    target = (root / rel).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None
    if not target.is_file():
        return None
    return target


def _activate_config(state: OrchestratorState, new_cfg: AgentConfig, old: AgentConfig) -> list[str]:
    """把已写入的配置应用到当前进程。监听端口和已打开的库文件不在这里重绑。"""
    extra: list[str] = []
    state.cfg = new_cfg
    state.dispatcher.redact_sample_names = new_cfg.privacy.redact_sample_names
    state.dispatcher.default_timeout_s = max(1, int(new_cfg.bridge.timeout_s))
    state.dispatcher.timeseries_cfg = new_cfg.timeseries if new_cfg.timeseries.enabled else None
    state.dispatcher.snapshot_dir = _resolve_snapshot_dir(new_cfg)
    state.registry.online_ttl_s = float(new_cfg.orchestrator.online_ttl_s)

    if (
        new_cfg.timeseries.db_path != old.timeseries.db_path
        and state.timeseries is not None
    ):
        extra.append("时序数据库路径在下次启动后生效")
    if new_cfg.timeseries.enabled and state.timeseries is None:
        state.timeseries = TimeseriesStore(_resolve_timeseries_db(new_cfg))
        state.dispatcher.timeseries_store = state.timeseries

    if state.timeseries is not None:
        if state.scheduler is None:
            state.scheduler = TimeseriesScheduler(
                new_cfg, state.timeseries, registry=state.registry
            )
            if new_cfg.timeseries.enabled:
                state.scheduler.start()
        else:
            state.scheduler.reload(new_cfg)

    want_embed = bool(new_cfg.orchestrator.embed_local_agent)
    heart = state.heartbeater
    if want_embed and heart is None:
        heart = LocalAgentHeartbeater(state)
        state.heartbeater = heart
        heart.start(immediate=False)
        heart.kick()
    elif want_embed and heart is not None:
        heart.kick()
    elif heart is not None:
        heart.stop()
        state.heartbeater = None
    return extra


def _commit_ui_config(
    state: OrchestratorState,
    body: dict[str, Any],
    *,
    create_only: bool,
) -> dict[str, Any]:
    from .config import config_write_target

    old = state.cfg
    new_cfg, reasons = merge_config_from_ui(old, body or {})
    target = config_write_target(old)
    created = not target.is_file()
    written = save_config_file(old, new_cfg, create_only=create_only)
    new_cfg.config_path = str(written)
    if Path(written).resolve() != Path(target).resolve():
        created = True
    reasons.extend(_activate_config(state, new_cfg, old))
    return {
        "ok": True,
        "created": created,
        "config_path": str(written),
        "restart_required": reasons,
        "config": build_config_view(new_cfg),
    }


def make_handler(state: OrchestratorState):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt: str, *args: Any) -> None:
            print(f"[orch] {self.address_string()} {fmt % args}")

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            if not raw:
                return {}
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("JSON body must be object")
            return data

        def _send(self, status: int, body: bytes, content_type: str) -> None:
            try:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
            except _CLIENT_DISCONNECT:
                return

        def _send_json(self, obj: Any, status: int = 200) -> None:
            st, body, ct = _json_bytes(obj, status)
            self._send(st, body, ct)

        def _deny_zhibao(self) -> bool:
            message = zhibao_access_error(state.cfg.privacy, self.headers)
            if not message:
                return False
            self._send_json(
                {"ok": False, "error": "unauthorized", "message": message},
                status=401,
            )
            return True

        def _send_redirect(self, location: str, status: int = 302) -> None:
            body = b""
            self.send_response(status)
            self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            self.end_headers()
            self.wfile.write(body)

        def _serve_ui_file(self, rel: str) -> bool:
            path = _safe_ui_file(rel)
            if path is None:
                return False
            data = path.read_bytes()
            ctype, _ = mimetypes.guess_type(str(path))
            if not ctype:
                ctype = "application/octet-stream"
            if ctype.startswith("text/") or ctype in (
                "application/javascript",
                "application/json",
            ):
                ctype = f"{ctype}; charset=utf-8"
            self._send(200, data, ctype)
            return True

        def _save_timeseries_jobs(self, body: dict[str, Any]) -> None:
            raw_ts = dict(body.get("timeseries") or body)
            if "jobs" not in raw_ts:
                self._send_json({"ok": False, "error": "jobs required"}, status=400)
                return
            raw_ts.setdefault("enabled", state.cfg.timeseries.enabled)
            raw_ts.setdefault("db_path", state.cfg.timeseries.db_path)
            raw_ts.setdefault("timeout_s", state.cfg.timeseries.timeout_s)
            try:
                new_ts = _parse_timeseries(raw_ts)
            except Exception as e:  # noqa: BLE001
                self._send_json(
                    {"ok": False, "error": "invalid_timeseries", "message": str(e)},
                    status=400,
                )
                return
            new_ts.db_path = state.cfg.timeseries.db_path
            try:
                existed = False
                from .config import config_write_target

                target = config_write_target(state.cfg)
                existed = target.is_file()
                written = save_timeseries_config(state.cfg, new_ts)
            except FileNotFoundError as e:
                self._send_json({"ok": False, "error": "config_missing", "message": str(e)}, status=400)
                return
            except OSError as e:
                self._send_json({"ok": False, "error": "config_write_failed", "message": str(e)}, status=500)
                return
            state.cfg.timeseries = new_ts
            state.cfg.config_path = str(written)
            if state.scheduler is not None:
                state.scheduler.reload(state.cfg)
            elif new_ts.enabled and state.timeseries is not None:
                state.scheduler = TimeseriesScheduler(
                    state.cfg, state.timeseries, registry=state.registry
                )
                state.scheduler.start()
            self._send_json(
                {
                    "ok": True,
                    "created": not existed,
                    "config_path": str(written),
                    "timeseries": {
                        "enabled": new_ts.enabled,
                        "db_path": new_ts.db_path,
                        "timeout_s": new_ts.timeout_s,
                        "jobs": [j.to_mapping() for j in new_ts.jobs],
                    },
                    "reloaded": True,
                }
            )

        def _save_ui_config(self, body: dict[str, Any], *, create_only: bool) -> None:
            try:
                payload = _commit_ui_config(state, body, create_only=create_only)
            except FileExistsError as e:
                self._send_json(
                    {
                        "ok": False,
                        "error": "config_exists",
                        "message": f"配置文件已存在: {e}",
                        "config_path": str(e),
                    },
                    status=409,
                )
                return
            except ValueError as e:
                self._send_json(
                    {"ok": False, "error": "invalid_config", "message": str(e)},
                    status=400,
                )
                return
            except OSError as e:
                self._send_json(
                    {"ok": False, "error": "config_write_failed", "message": str(e)},
                    status=500,
                )
                return
            self._send_json(payload)

        def do_PUT(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json()
            except (ValueError, json.JSONDecodeError) as e:
                self._send_json({"ok": False, "error": "invalid_json", "message": str(e)}, status=400)
                return
            if path in ("/api/ui/timeseries/jobs", "/api/ui/timeseries/config"):
                self._save_timeseries_jobs(body)
                return
            if path == "/api/ui/config":
                self._save_ui_config(body, create_only=False)
                return
            self._send_json({"ok": False, "error": "not_found", "path": path}, status=404)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if path in ("/", "/ui"):
                self._send_redirect("/ui/")
                return

            if path == "/ui/" or path == "/ui/index.html":
                if self._serve_ui_file("index.html"):
                    return
                self._send_json({"ok": False, "error": "ui_missing"}, status=500)
                return

            if path.startswith("/ui/"):
                rel = unquote(path[len("/ui/") :])
                if self._serve_ui_file(rel):
                    return
                self._send_json({"ok": False, "error": "not_found", "path": path}, status=404)
                return

            if path in ("/health", "/v1/health"):
                self._send_json(
                    {
                        "ok": True,
                        "service": "cornerstone-agent-orchestrator",
                        "version": __version__,
                    }
                )
                return

            if path == "/api/ui/console":
                from .console_status import build_console_status

                self._send_json(build_console_status(state))
                return

            if path == "/api/ui/instrument-update":
                from .instrument_push import overview as instrument_update_overview

                self._send_json(instrument_update_overview(state.cfg))
                return

            if path == "/api/ui/overview":
                last_tick = None
                job_ticks = None
                if state.scheduler is not None:
                    with state.scheduler._tick_lock:
                        if state.scheduler.last_tick:
                            last_tick = dict(state.scheduler.last_tick)
                        job_ticks = {
                            key: {
                                field: value
                                for field, value in (item or {}).items()
                                if field != "results"
                            }
                            for key, item in state.scheduler.last_ticks.items()
                        }
                payload = build_overview(
                    state.cfg,
                    state.registry,
                    started_at=state.started_at,
                    timeseries_store=state.timeseries,
                    timeseries_last_tick=last_tick,
                )
                if job_ticks is not None:
                    payload["orchestrator"]["timeseries"]["last_ticks"] = job_ticks
                self._send_json(payload)
                return

            if path == "/api/ui/timeseries/metrics":
                if state.timeseries is None:
                    self._send_json({"ok": False, "error": "timeseries_disabled"}, status=503)
                    return
                iid = (qs.get("instrument_id") or [""])[0].strip()
                hours = _qs_float(qs, "hours", 24.0)
                job_id = _qs_str(qs, "job_id") or None
                if not iid:
                    self._send_json({"ok": False, "error": "instrument_id required"}, status=400)
                    return
                self._send_json(
                    {
                        "ok": True,
                        "instrument_id": iid,
                        "hours": hours,
                        "job_id": job_id or "",
                        "metrics": state.timeseries.list_metrics(iid, hours=hours, job_id=job_id),
                    }
                )
                return

            if path == "/api/ui/timeseries/export.csv":
                if state.timeseries is None:
                    self._send_json({"ok": False, "error": "timeseries_disabled"}, status=503)
                    return
                iid = (qs.get("instrument_id") or [""])[0].strip()
                hours = _qs_float(qs, "hours", 24.0)
                metric = (qs.get("metric") or [""])[0].strip() or None
                job_id = _qs_str(qs, "job_id") or None
                if not iid:
                    self._send_json({"ok": False, "error": "instrument_id required"}, status=400)
                    return
                csv_body = state.timeseries.export_csv(iid, hours=hours, metric=metric, job_id=job_id)
                raw = csv_body.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header(
                    "Content-Disposition",
                    f'attachment; filename="{iid}-timeseries.csv"',
                )
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)
                return

            if path == "/api/ui/timeseries/sample":
                if state.timeseries is None:
                    self._send_json({"ok": False, "error": "timeseries_disabled"}, status=503)
                    return
                raw_id = (qs.get("sample_id") or [""])[0].strip()
                try:
                    sid = int(raw_id)
                except ValueError:
                    self._send_json({"ok": False, "error": "sample_id required"}, status=400)
                    return
                bundle = state.timeseries.sample_values(sid)
                if not bundle.get("sample"):
                    self._send_json({"ok": False, "error": "sample_not_found"}, status=404)
                    return
                self._send_json({"ok": True, **bundle})
                return

            if path == "/api/ui/timeseries":
                if state.timeseries is None:
                    self._send_json({"ok": False, "error": "timeseries_disabled"}, status=503)
                    return
                iid = (qs.get("instrument_id") or [""])[0].strip()
                hours = _qs_float(qs, "hours", 24.0)
                metric = (qs.get("metric") or [""])[0].strip()
                job_id = _qs_str(qs, "job_id") or None
                if not iid:
                    self._send_json({"ok": False, "error": "instrument_id required"}, status=400)
                    return
                latest = state.timeseries.latest_values(iid, job_id=job_id)
                jobs = [j.to_mapping() for j in state.cfg.timeseries.jobs]
                payload: dict[str, Any] = {
                    "ok": True,
                    "instrument_id": iid,
                    "hours": hours,
                    "job_id": job_id or "",
                    "stats": state.timeseries.sample_stats(iid, hours=hours, job_id=job_id),
                    "samples": state.timeseries.list_samples(iid, hours=hours, limit=200, job_id=job_id),
                    "metrics": state.timeseries.list_metrics(iid, hours=hours, job_id=job_id),
                    "latest": latest,
                    "interval_s": state.cfg.timeseries.interval_s,
                    "enabled": state.cfg.timeseries.enabled,
                    "jobs": jobs,
                }
                if metric:
                    payload["metric"] = metric
                    payload["series"] = state.timeseries.query_series(
                        iid, metric, hours=hours, job_id=job_id
                    )
                self._send_json(payload)
                return

            if path == "/api/ui/config":
                self._send_json(build_config_view(state.cfg))
                return

            if path == "/api/ui/setup/network":
                from .setup_wizard import network_snapshot

                port = int(state.cfg.orchestrator.listen_port)
                raw_port = (qs.get("port") or [None])[0]
                if raw_port not in (None, ""):
                    try:
                        port = int(raw_port)
                    except (TypeError, ValueError):
                        self._send_json(
                            {"ok": False, "error": "invalid_port", "message": "端口必须是整数"},
                            status=400,
                        )
                        return
                try:
                    snap = network_snapshot(
                        listen_host=state.cfg.orchestrator.listen_host,
                        listen_port=port,
                    )
                except ValueError as e:
                    self._send_json({"ok": False, "error": "invalid_port", "message": str(e)}, status=400)
                    return
                self._send_json(snap)
                return

            if path == "/api/ui/operator-notices":
                audit = state.notice_audit
                if audit is None:
                    self._send_json({"ok": True, "items": [], "pendingCount": 0})
                    return
                pending_only = (qs.get("pending_only") or ["false"])[0].lower() in (
                    "1",
                    "true",
                    "yes",
                )
                try:
                    limit = int((qs.get("limit") or ["100"])[0])
                except ValueError:
                    limit = 100
                items = audit.list(pending_only=pending_only, limit=limit)
                pending = len(audit.list(pending_only=True, limit=500))
                self._send_json(
                    {"ok": True, "items": items, "pendingCount": pending}
                )
                return

            if path == "/api/ui/rules":
                audit = state.rules_audit
                try:
                    limit = int((qs.get("limit") or ["50"])[0])
                except ValueError:
                    limit = 50
                iid = _qs_str(qs, "instrument_id")
                hit_only = (qs.get("hit_only") or ["false"])[0].lower() in (
                    "1",
                    "true",
                    "yes",
                )
                items = (
                    audit.list_recent(limit=limit, instrument_id=iid, hit_only=hit_only)
                    if audit is not None
                    else []
                )
                last_ticks = {}
                if state.rules_scheduler is not None:
                    with state.rules_scheduler._tick_lock:
                        last_ticks = dict(state.rules_scheduler.last_ticks)
                self._send_json(
                    {
                        "ok": True,
                        "enabled": state.cfg.rules.enabled,
                        "items": items,
                        "last_ticks": last_ticks,
                        "post_notice": state.cfg.rules.post_notice,
                    }
                )
                return

            if path == "/v1/instruments":
                if self._deny_zhibao():
                    return
                lab = (qs.get("lab_id") or [None])[0]
                online_only = (qs.get("online_only") or ["true"])[0].lower() not in (
                    "0",
                    "false",
                    "no",
                )
                self._send_json(
                    state.dispatcher.list_instruments(
                        {"lab_id": lab, "online_only": online_only}
                    )
                )
                return

            self._send_json({"ok": False, "error": "not_found", "path": path}, status=404)

        def do_POST(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json()
            except (ValueError, json.JSONDecodeError) as e:
                self._send_json({"ok": False, "error": "invalid_json", "message": str(e)}, status=400)
                return

            if path == "/api/ui/instruments/ping":
                instrument_id = str(body.get("instrument_id") or "").strip()
                if not instrument_id:
                    self._send_json(
                        {"ok": False, "error": "instrument_id required"},
                        status=400,
                    )
                    return
                out = ping_instrument(state.cfg, state.registry, instrument_id)
                status = 200 if out.get("ok") else 404
                self._send_json(out, status=status)
                return

            if path == "/api/ui/config/generate":
                self._save_ui_config(body, create_only=True)
                return

            if path == "/api/ui/setup/firewall":
                from .setup_wizard import open_listen_firewall

                try:
                    port = int(body.get("port") if body.get("port") not in (None, "") else state.cfg.orchestrator.listen_port)
                    result = open_listen_firewall(port)
                except ValueError as e:
                    self._send_json({"ok": False, "error": "invalid_port", "message": str(e)}, status=400)
                    return
                status = 200 if result.get("ok") else 403
                self._send_json(result, status=status)
                return

            if path == "/api/ui/setup/probe":
                from .setup_wizard import probe_bridge

                try:
                    result = probe_bridge(str(body.get("bridge_url") or ""))
                except ValueError as e:
                    self._send_json({"ok": False, "error": "invalid_url", "message": str(e)}, status=400)
                    return
                self._send_json(result)
                return

            if path == "/api/ui/timeseries/collect-once":
                if state.timeseries is None:
                    self._send_json({"ok": False, "error": "timeseries_disabled"}, status=503)
                    return
                instrument_id = str(body.get("instrument_id") or "").strip()
                if not instrument_id:
                    self._send_json({"ok": False, "error": "instrument_id required"}, status=400)
                    return
                from .bridge_client import BridgeClient

                url = resolve_bridge_url(state.cfg, state.registry, instrument_id)
                if not url:
                    self._send_json(
                        {
                            "ok": False,
                            "error": "instrument_not_found",
                            "instrument_id": instrument_id,
                        },
                        status=404,
                    )
                    return
                lab_id = state.cfg.identity.lab_id
                agent_id = ""
                for ep in state.cfg.local_instruments():
                    if ep.instrument_id == instrument_id:
                        lab_id = ep.lab_id
                        agent_id = ep.agent_id
                        break
                job_id = str(body.get("job_id") or "").strip()
                jobs = []
                if job_id:
                    job = state.cfg.timeseries.job_by_id(job_id)
                    if job is None:
                        self._send_json(
                            {"ok": False, "error": "unknown_job", "job_id": job_id},
                            status=400,
                        )
                        return
                    jobs = [job]
                else:
                    jobs = [
                        j
                        for j in state.cfg.timeseries.enabled_jobs()
                        if j.matches_instrument(instrument_id)
                    ]
                if not jobs:
                    self._send_json(
                        {
                            "ok": False,
                            "error": "no_matching_job",
                            "instrument_id": instrument_id,
                        },
                        status=400,
                    )
                    return
                timeout = min(float(state.cfg.timeseries.timeout_s), state.cfg.bridge.timeout_s)
                results = []
                for job in jobs:
                    out = collect_once(
                        bridge=BridgeClient(url, timeout_s=timeout),
                        store=state.timeseries,
                        instrument_id=instrument_id,
                        lab_id=lab_id,
                        agent_id=agent_id,
                        endpoints=job.endpoints,
                        job_id=job.id,
                    )
                    results.append(out)
                ok = all(r.get("ok") for r in results)
                first = results[0]
                self._send_json(
                    {
                        "ok": ok,
                        "instrument_id": instrument_id,
                        "point_count": sum(int(r.get("point_count") or 0) for r in results),
                        "duration_ms": sum(int(r.get("duration_ms") or 0) for r in results),
                        "error": "" if ok else (first.get("error") or "collect failed"),
                        "results": results,
                    },
                    status=200 if ok else 502,
                )
                return

            if path in ("/api/ui/timeseries/jobs", "/api/ui/timeseries/config"):
                self._save_timeseries_jobs(body)
                return

            if path == "/api/ui/instrument-update/check":
                from .instrument_push import check_mock_release, overview as instrument_update_overview

                report = check_mock_release(state.cfg)
                out = instrument_update_overview(state.cfg)
                out["check"] = report
                self._send_json(out, status=200 if report.get("ok") else 502)
                return

            if path == "/api/ui/instrument-update/push":
                from .instrument_push import start_push

                ids = body.get("instrument_ids")
                if ids is not None and not isinstance(ids, list):
                    self._send_json({"ok": False, "error": "instrument_ids must be list"}, status=400)
                    return
                result = start_push(
                    state.cfg,
                    instrument_ids=[str(x) for x in (ids or [])],
                    confirm=bool(body.get("confirm")),
                )
                status = 202 if result.get("ok") else 400
                if result.get("error") == "busy":
                    status = 409
                self._send_json(result, status=status)
                return

            if path == "/api/ui/instrument-update/retry":
                from .instrument_push import retry_failed

                result = retry_failed(state.cfg, confirm=bool(body.get("confirm")))
                status = 202 if result.get("ok") else 400
                self._send_json(result, status=status)
                return

            if path == "/api/ui/instrument-update/tokens":
                from .config import load_config
                from .instrument_push import set_instrument_tokens

                tokens_raw = body.get("tokens")
                if not isinstance(tokens_raw, dict):
                    self._send_json({"ok": False, "error": "tokens must be object"}, status=400)
                    return
                tokens = {str(k): str(v or "") for k, v in tokens_raw.items()}
                result = set_instrument_tokens(
                    tokens,
                    cfg=state.cfg,
                    replace=bool(body.get("replace")),
                )
                if result.get("ok"):
                    state.cfg = load_config(state.cfg.config_path or None)
                self._send_json(result, status=200 if result.get("ok") else 400)
                return

            if path == "/api/ui/operator-notices/sync":
                # 从指定仪器 Bridge 拉取 inbox，回写本地 ack 审计
                audit = state.notice_audit
                if audit is None:
                    self._send_json({"ok": False, "error": "notice_audit_unavailable"}, status=503)
                    return
                lab_id = str(body.get("lab_id") or "").strip()
                instrument_id = str(body.get("instrument_id") or "").strip()
                if not lab_id or not instrument_id:
                    self._send_json(
                        {"ok": False, "error": "lab_id and instrument_id required"},
                        status=400,
                    )
                    return
                url = resolve_bridge_url(state.cfg, state.registry, instrument_id)
                if not url:
                    self._send_json({"ok": False, "error": "bridge_url_not_found"}, status=404)
                    return
                try:
                    from .bridge_client import BridgeClient, BridgeError

                    client = BridgeClient(url, timeout_s=15.0)
                    data = client.get_json("/api/operator-notices")
                    items = list((data or {}).get("items") or [])
                    updated = audit.sync_from_bridge_items(items)
                    self._send_json(
                        {
                            "ok": True,
                            "bridge_ok": bool((data or {}).get("ok", True)),
                            "synced": updated,
                            "bridge_count": len(items),
                            "pendingCount": len(audit.list(pending_only=True, limit=500)),
                        }
                    )
                except BridgeError as e:
                    self._send_json(
                        {"ok": False, "error": "bridge_error", "message": str(e)},
                        status=502,
                    )
                return

            if path == "/v1/agents/register":
                lab_id = str(body.get("lab_id") or "").strip()
                instrument_id = str(body.get("instrument_id") or "").strip()
                if not lab_id or not instrument_id:
                    self._send_json(
                        {"ok": False, "error": "lab_id and instrument_id required"},
                        status=400,
                    )
                    return
                rec = state.registry.register(
                    agent_id=str(body.get("agent_id") or "") or None,
                    org_id=str(body.get("org_id") or state.cfg.identity.org_id),
                    lab_id=lab_id,
                    instrument_id=instrument_id,
                    bridge_url=str(body.get("bridge_url") or ""),
                    capabilities=list(body.get("capabilities") or DEFAULT_CAPABILITIES),
                    bridge_reachable=bool(body.get("bridge_reachable", False)),
                    versions=dict(body.get("versions") or {}),
                )
                self._send_json(
                    {
                        "ok": True,
                        "agent": rec.to_public(online=True),
                        "uplink": make_uplink(
                            "register",
                            agent_id=rec.agent_id,
                            org_id=rec.org_id,
                            lab_id=rec.lab_id,
                            instrument_id=rec.instrument_id,
                            bridge_reachable=rec.bridge_reachable,
                            capabilities=rec.capabilities,
                            versions=rec.versions,
                        ),
                    }
                )
                return

            if path == "/v1/agents/heartbeat":
                agent_id = str(body.get("agent_id") or "").strip()
                rec = state.registry.heartbeat(
                    agent_id,
                    bridge_reachable=body.get("bridge_reachable"),
                    capabilities=body.get("capabilities"),
                    versions=body.get("versions"),
                )
                if rec is None:
                    self._send_json(
                        {"ok": False, "error": "unknown_agent", "agent_id": agent_id},
                        status=404,
                    )
                    return
                self._send_json(
                    {
                        "ok": True,
                        "agent": rec.to_public(online=True),
                        "uplink": make_uplink(
                            "heartbeat",
                            agent_id=rec.agent_id,
                            org_id=rec.org_id,
                            lab_id=rec.lab_id,
                            instrument_id=rec.instrument_id,
                            bridge_reachable=rec.bridge_reachable,
                            capabilities=rec.capabilities,
                            versions=rec.versions,
                        ),
                    }
                )
                return

            if path.startswith("/v1/tools/"):
                if self._deny_zhibao():
                    return
                name = path[len("/v1/tools/") :].strip("/")
                if not name:
                    self._send_json({"ok": False, "error": "missing tool name"}, status=400)
                    return
                out = state.dispatcher.dispatch_tool(name, body)
                status = 200 if out.get("ok") else 400
                err = (out.get("error") or {}) if isinstance(out.get("error"), dict) else {}
                code = err.get("code")
                if code in ("instrument_not_found", "agent_offline", "sample_not_found"):
                    status = 404
                if code == "timeseries_disabled":
                    status = 503
                self._send_json(out, status=status)
                return

            if path == "/v1/jobs":
                if self._deny_zhibao():
                    return
                lab_id = str(body.get("lab_id") or "").strip()
                instrument_id = str(body.get("instrument_id") or "").strip()
                job = body.get("job")
                if not isinstance(job, dict):
                    self._send_json({"ok": False, "error": "job object required"}, status=400)
                    return
                result = state.dispatcher.dispatch_job_raw(
                    job, lab_id=lab_id, instrument_id=instrument_id
                )
                self._send_json({"ok": result.get("status") == "ok", "result": result})
                return

            self._send_json({"ok": False, "error": "not_found", "path": path}, status=404)

    return Handler


def create_server(cfg: AgentConfig) -> tuple[ThreadingHTTPServer, OrchestratorState]:
    registry = AgentRegistry(
        cfg.registry_file(),
        online_ttl_s=cfg.orchestrator.online_ttl_s,
    )
    ts_store: TimeseriesStore | None = None
    if cfg.timeseries.enabled:
        ts_store = TimeseriesStore(_resolve_timeseries_db(cfg))
    notice_audit = OperatorNoticeAudit(_resolve_notice_audit_path(cfg))
    rules_audit = RulesAuditStore(_resolve_rules_audit_path(cfg))
    dispatcher = ToolDispatcher(
        registry,
        redact_sample_names=cfg.privacy.redact_sample_names,
        snapshot_dir=_resolve_snapshot_dir(cfg),
        timeseries_store=ts_store,
        timeseries_cfg=cfg.timeseries if cfg.timeseries.enabled else None,
        notice_audit=notice_audit,
        rules_audit=rules_audit,
        cli=cfg.cli.to_mapping(),
    )
    state = OrchestratorState(
        cfg,
        registry,
        dispatcher,
        timeseries=ts_store,
        notice_audit=notice_audit,
        rules_audit=rules_audit,
    )
    handler = make_handler(state)
    server = ThreadingHTTPServer(
        (cfg.orchestrator.listen_host, cfg.orchestrator.listen_port),
        handler,
    )
    return server, state


class LocalAgentHeartbeater:
    """嵌入式本地 Agent：启动时 register，周期 heartbeat + Bridge ping。"""

    def __init__(self, state: OrchestratorState):
        self.state = state
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self, *, immediate: bool = True) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        if immediate:
            self._tick(force_register=True)
        self._thread = threading.Thread(
            target=self._loop,
            name="local-agent-heartbeat",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def kick(self) -> None:
        """按当前配置重新注册，不阻塞 HTTP 请求。"""
        threading.Thread(
            target=self._tick,
            kwargs={"force_register": True},
            name="local-agent-reregister",
            daemon=True,
        ).start()

    def _loop(self) -> None:
        while True:
            interval = max(5.0, float(self.state.cfg.orchestrator.heartbeat_interval_s))
            if self._stop.wait(interval):
                break
            self._tick(force_register=False)

    def _tick(self, *, force_register: bool) -> None:
        try:
            self._tick_inner(force_register=force_register)
        except Exception as exc:  # noqa: BLE001 — 心跳失败不得拖垮编排进程
            print(f"[agent] heartbeat tick failed: {exc}")

    def _tick_inner(self, *, force_register: bool) -> None:
        from .bridge_client import BridgeClient, extract_bridge_version

        cfg = self.state.cfg
        for ep in cfg.local_instruments():
            bridge = BridgeClient(ep.bridge_url, timeout_s=min(10.0, cfg.bridge.timeout_s))
            reachable, status = bridge.probe_status()
            versions = {"agent": __version__}
            # Bridge 版本为可选；旧包无字段时不写入，不阻断心跳
            bv = extract_bridge_version(status)
            if bv:
                versions["bridge"] = bv
            if force_register or self.state.registry.get(ep.agent_id) is None:
                rec = self.state.registry.register(
                    agent_id=ep.agent_id,
                    org_id=ep.org_id,
                    lab_id=ep.lab_id,
                    instrument_id=ep.instrument_id,
                    bridge_url=ep.bridge_url,
                    capabilities=list(DEFAULT_CAPABILITIES),
                    bridge_reachable=reachable,
                    versions=versions,
                )
                print(
                    f"[agent] registered {rec.agent_id} "
                    f"{rec.lab_id}/{rec.instrument_id} bridge_ok={reachable}"
                )
            else:
                rec = self.state.registry.heartbeat(
                    ep.agent_id,
                    bridge_reachable=reachable,
                    capabilities=list(DEFAULT_CAPABILITIES),
                    versions=versions,
                )
                if rec:
                    print(
                        f"[agent] heartbeat {rec.agent_id} bridge_ok={reachable} "
                        f"at {rec.last_seen}"
                    )


def _start_sidecars(cfg: AgentConfig, state: OrchestratorState) -> LocalAgentHeartbeater | None:
    """心跳、时序清理和规则都在 HTTP 开始接请求之后跑，避免堵住 /health。"""
    heart: LocalAgentHeartbeater | None = None
    if cfg.orchestrator.embed_local_agent:
        heart = LocalAgentHeartbeater(state)
        state.heartbeater = heart
        heart.start(immediate=False)
        heart.kick()
    if state.timeseries is not None and cfg.timeseries.enabled:
        state.scheduler = TimeseriesScheduler(cfg, state.timeseries, registry=state.registry)
        state.scheduler.start()
        print(
            f"[ts] scheduler jobs="
            + ",".join(
                f"{j.id}:{int(j.interval_s)}s/{j.retention_days}d"
                for j in cfg.timeseries.enabled_jobs()
            )
            + f" db={_resolve_timeseries_db(cfg)}"
        )
    if cfg.rules.enabled and state.rules_audit is not None:
        rules = load_rule_defs(_resolve_rules_path(cfg))
        state.rules_scheduler = RulesScheduler(
            cfg,
            state.rules_audit,
            registry=state.registry,
            rules=rules,
        )
        state.rules_scheduler.start()
        print(
            "[rules] scheduler "
            + ",".join(f"{r.id}:{int(r.interval_s)}s" for r in rules if r.enabled)
            + f" audit={_resolve_rules_audit_path(cfg)}"
        )
    return heart


def serve_forever(cfg: AgentConfig) -> None:
    server, state = create_server(cfg)
    http_thread = threading.Thread(
        target=server.serve_forever,
        name="orch-http",
        daemon=True,
    )
    http_thread.start()
    host, port = cfg.orchestrator.listen_host, cfg.orchestrator.listen_port
    print(
        f"[orch] listening http://{host}:{port}/  config={cfg.config_path}  "
        f"registry={state.registry.path}"
    )
    print(
        "[orch] endpoints: /ui/ /api/ui/* /health /v1/instruments "
        "/v1/agents/register|heartbeat /v1/tools/*"
    )
    heart: LocalAgentHeartbeater | None = None
    try:
        heart = _start_sidecars(cfg, state)
        while http_thread.is_alive():
            http_thread.join(timeout=0.5)
    except KeyboardInterrupt:
        print("\n[orch] shutting down")
    finally:
        server.shutdown()
        http_thread.join(timeout=5)
        if heart:
            heart.stop()
        if state.scheduler:
            state.scheduler.stop()
        if state.rules_scheduler:
            state.rules_scheduler.stop()
        if state.timeseries:
            state.timeseries.close()
        server.server_close()
