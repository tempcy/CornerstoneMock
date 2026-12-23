from __future__ import annotations

import hmac
import json
import os
import re
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence


def _as_dict(v: Any, default: dict | None = None) -> dict:
    return dict(v) if isinstance(v, dict) else (default or {})


_JOB_ID_SAFE = re.compile(r"^[A-Za-z0-9._-]{1,40}$")


def _clamp_interval(raw: Any, default: float = 300.0) -> float:
    try:
        interval = float(raw if raw is not None else default)
    except (TypeError, ValueError):
        interval = default
    if interval < 5:
        return 5.0
    if interval > 86400:
        return 86400.0
    return interval


def _clamp_retention(raw: Any, default: int = 30) -> int:
    try:
        days = int(raw if raw is not None else default)
    except (TypeError, ValueError):
        days = default
    if days < 1:
        return 1
    if days > 3650:
        return 3650
    return days


def _parse_job(raw: Any, *, fallback_id: str) -> TimeseriesJobConfig | None:
    if not isinstance(raw, dict):
        return None
    jid = str(raw.get("id") or fallback_id).strip()
    if not _JOB_ID_SAFE.match(jid):
        jid = fallback_id
    endpoints: list[str] = []
    if isinstance(raw.get("endpoints"), list):
        endpoints = [str(x).strip() for x in raw["endpoints"] if str(x).strip()]
    if not endpoints:
        return None
    from .collect import ENDPOINT_SPECS

    endpoints = [a for a in endpoints if a in ENDPOINT_SPECS]
    if not endpoints:
        return None
    scope = str(raw.get("scope") or "all").strip().lower()
    if scope not in ("all", "single"):
        scope = "all"
    ids: list[str] = []
    if isinstance(raw.get("instrument_ids"), list):
        ids = [str(x).strip() for x in raw["instrument_ids"] if str(x).strip()]
    enabled = True if "enabled" not in raw else bool(raw.get("enabled"))
    return TimeseriesJobConfig(
        id=jid,
        enabled=enabled,
        label=str(raw.get("label") or jid).strip() or jid,
        endpoints=endpoints,
        interval_s=_clamp_interval(raw.get("interval_s"), 300.0),
        retention_days=_clamp_retention(raw.get("retention_days"), 30),
        scope=scope,
        instrument_ids=ids,
    )


def default_timeseries_jobs() -> list[TimeseriesJobConfig]:
    return [
        TimeseriesJobConfig(
            id="widgets",
            enabled=True,
            label="实时仪表 Widgets",
            endpoints=["status-widgets"],
            interval_s=10.0,
            retention_days=3,
            scope="all",
        ),
        TimeseriesJobConfig(
            id="ambients",
            enabled=True,
            label="环境 Ambients",
            endpoints=["ambients"],
            interval_s=300.0,
            retention_days=90,
            scope="all",
        ),
    ]


def _parse_timeseries(ts: dict[str, Any]) -> TimeseriesConfig:
    timeout = float(ts.get("timeout_s") or 90)
    if timeout < 5:
        timeout = 5.0
    enabled = True if "enabled" not in ts else bool(ts.get("enabled"))
    jobs: list[TimeseriesJobConfig] = []
    if "jobs" in ts:
        raw_jobs = ts.get("jobs")
        if isinstance(raw_jobs, list):
            seen: set[str] = set()
            for i, item in enumerate(raw_jobs):
                job = _parse_job(item, fallback_id=f"job-{i + 1}")
                if job is None:
                    continue
                if job.id in seen:
                    job.id = f"{job.id}-{i + 1}"
                seen.add(job.id)
                jobs.append(job)
    else:
        jobs = default_timeseries_jobs()
    return TimeseriesConfig(
        enabled=enabled,
        db_path=str(ts.get("db_path") or "agent_timeseries.sqlite3"),
        timeout_s=timeout,
        jobs=jobs,
    )


def timeseries_to_mapping(ts: "TimeseriesConfig") -> dict[str, Any]:
    return {
        "enabled": ts.enabled,
        "db_path": ts.db_path,
        "timeout_s": ts.timeout_s,
        "jobs": [j.to_mapping() for j in ts.jobs],
    }


def _is_example_config(path: Path) -> bool:
    return ".example." in path.name.lower()


def user_config_path() -> Path:
    """安装目录不可写时的配置落点（Windows 用 %APPDATA%）。"""
    appdata = (os.environ.get("APPDATA") or "").strip()
    if appdata:
        return Path(appdata) / "CornerstoneAgent" / "cornerstone-agent.config.json"
    xdg = (os.environ.get("XDG_CONFIG_HOME") or "").strip()
    if xdg:
        return Path(xdg) / "cornerstone-agent" / "cornerstone-agent.config.json"
    return Path.home() / ".cornerstone-agent" / "cornerstone-agent.config.json"


def package_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _parent_writable(path: Path) -> bool:
    parent = path.parent
    try:
        return parent.is_dir() and os.access(parent, os.W_OK)
    except OSError:
        return False


def config_write_target(cfg: "AgentConfig") -> Path:
    """正式配置文件路径。示例文件不会被原地覆盖。"""
    current = Path(cfg.config_path).expanduser() if (cfg.config_path or "").strip() else None
    if current is not None and not _is_example_config(current):
        return current
    if current is not None and _is_example_config(current):
        sibling = current.with_name("cornerstone-agent.config.json")
        if _parent_writable(sibling):
            return sibling
        return user_config_path()
    cwd = Path.cwd() / "cornerstone-agent.config.json"
    if _parent_writable(cwd):
        return cwd
    return user_config_path()


def config_file_status(cfg: "AgentConfig") -> dict[str, Any]:
    target = config_write_target(cfg)
    loaded = Path(cfg.config_path).expanduser() if (cfg.config_path or "").strip() else None
    exists = target.is_file()
    return {
        "config_path": str(target),
        "loaded_from": str(loaded) if loaded else "",
        "config_exists": exists,
        "loaded_example": bool(loaded and _is_example_config(loaded) and not exists),
        "needs_generate": not exists,
    }


def agent_config_to_mapping(cfg: "AgentConfig") -> dict[str, Any]:
    return {
        "identity": {
            "org_id": cfg.identity.org_id,
            "lab_id": cfg.identity.lab_id,
            "instrument_id": cfg.identity.instrument_id,
            "agent_id": cfg.identity.agent_id,
        },
        "bridge": {
            "base_url": cfg.bridge.base_url,
            "timeout_s": cfg.bridge.timeout_s,
        },
        "instruments": [
            {
                "instrument_id": ep.instrument_id,
                "agent_id": ep.agent_id,
                "lab_id": ep.lab_id,
                "org_id": ep.org_id,
                "bridge_url": ep.bridge_url.rstrip("/"),
            }
            for ep in cfg.instruments
            if (ep.instrument_id or "").strip() and (ep.bridge_url or "").strip()
        ],
        "orchestrator": {
            "listen_host": cfg.orchestrator.listen_host,
            "listen_port": cfg.orchestrator.listen_port,
            "registry_path": cfg.orchestrator.registry_path,
            "snapshot_dir": cfg.orchestrator.snapshot_dir,
            "heartbeat_interval_s": cfg.orchestrator.heartbeat_interval_s,
            "online_ttl_s": cfg.orchestrator.online_ttl_s,
            "embed_local_agent": cfg.orchestrator.embed_local_agent,
        },
        "privacy": {
            "redact_sample_names": cfg.privacy.redact_sample_names,
            "zhibao_require_key": cfg.privacy.zhibao_require_key,
            "zhibao_api_key": cfg.privacy.zhibao_api_key,
        },
        "timeseries": timeseries_to_mapping(cfg.timeseries),
        "rules": {
            "enabled": cfg.rules.enabled,
            "rules_path": cfg.rules.rules_path,
            "audit_path": cfg.rules.audit_path,
            "post_notice": cfg.rules.post_notice,
            "record_ok": cfg.rules.record_ok,
        },
        "cli": cfg.cli.to_mapping(),
        "update": {
            "enabled": cfg.update.enabled,
            "share_path": cfg.update.share_path,
            "username": cfg.update.username,
            "password": cfg.update.password,
            "ftp_path_encoding": cfg.update.ftp_path_encoding,
            "check_interval_s": cfg.update.check_interval_s,
            "auto_apply": cfg.update.auto_apply,
            "apply_after": cfg.update.apply_after,
            "apply_before": cfg.update.apply_before,
        },
        "instrument_update": {
            "enabled": cfg.instrument_update.enabled,
            "share_path": cfg.instrument_update.share_path,
            "username": cfg.instrument_update.username,
            "password": cfg.instrument_update.password,
            "ftp_path_encoding": cfg.instrument_update.ftp_path_encoding,
            "update_token": cfg.instrument_update.update_token,
            "update_tokens": dict(cfg.instrument_update.update_tokens),
            "auto_push": cfg.instrument_update.auto_push,
            "max_retries": cfg.instrument_update.max_retries,
            "retry_delay_s": cfg.instrument_update.retry_delay_s,
            "apply_after": cfg.instrument_update.apply_after,
            "apply_before": cfg.instrument_update.apply_before,
            "push_timeout_s": cfg.instrument_update.push_timeout_s,
            "poll_interval_s": cfg.instrument_update.poll_interval_s,
        },
    }


def _atomic_write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _read_config_object(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict):
        raise ValueError("config root must be object")
    return raw


def _write_config_document(path: Path, cfg: "AgentConfig") -> None:
    if _is_example_config(path):
        raise ValueError(f"refuse to overwrite example config: {path}")
    raw = _read_config_object(path)
    raw.update(agent_config_to_mapping(cfg))
    _atomic_write_json(path, raw)


def save_config_file(cfg: "AgentConfig", new_cfg: "AgentConfig", *, create_only: bool = False) -> Path:
    """写入正式配置。目标已存在且 create_only 时拒绝覆盖。目录不可写则改写到用户目录。"""
    path = config_write_target(cfg)
    if _is_example_config(path):
        path = user_config_path()
    if create_only and path.is_file():
        raise FileExistsError(str(path))
    try:
        _write_config_document(path, new_cfg)
        return path
    except PermissionError:
        fallback = user_config_path()
        if Path(path).resolve() == fallback.resolve():
            raise
        if create_only and fallback.is_file():
            raise FileExistsError(str(fallback))
        _write_config_document(fallback, new_cfg)
        return fallback


def save_timeseries_config(cfg: "AgentConfig", ts: "TimeseriesConfig") -> Path:
    """只改正式配置文件里的 timeseries，保留 instruments[] 等其它字段。文件不存在时生成完整配置。"""
    path = config_write_target(cfg)
    if _is_example_config(path):
        path = user_config_path()
    if not path.is_file():
        cloned = agent_config_to_mapping(cfg)
        cloned["timeseries"] = timeseries_to_mapping(ts)
        if _is_example_config(path):
            raise ValueError(f"refuse to overwrite example config: {path}")
        _atomic_write_json(path, cloned)
        return path
    raw = _read_config_object(path)
    raw["timeseries"] = timeseries_to_mapping(ts)
    _atomic_write_json(path, raw)
    return path


_HTTP_URL = re.compile(r"^https?://\S+$", re.IGNORECASE)


def _require_http_url(url: str, label: str) -> str:
    text = (url or "").strip().rstrip("/")
    if not _HTTP_URL.match(text):
        raise ValueError(f"{label} 须以 http:// 或 https:// 开头")
    return text


def _clean_share_path(raw: Any) -> str:
    text = str(raw or "").strip()
    if any(ch in text for ch in "\r\n"):
        raise ValueError("更新地址不能换行")
    return text


def _clean_storage_path(raw: Any, default: str, label: str) -> str:
    text = str(raw if raw is not None else "").strip() or default
    if any(part == ".." for part in Path(text).parts):
        raise ValueError(f"{label} 不能包含 ..")
    return text


def _parse_instrument_rows(raw: Any) -> list[dict[str, str]]:
    if not isinstance(raw, list):
        raise ValueError("instruments 必须是数组")
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for i, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise ValueError(f"第 {i} 台仪器不是对象")
        iid = str(item.get("instrument_id") or "").strip()
        url = str(item.get("bridge_url") or item.get("base_url") or "").strip()
        if not iid or not url:
            raise ValueError(f"第 {i} 台仪器需要 instrument_id 和 bridge_url")
        url = _require_http_url(url, f"{iid} 的 bridge_url")
        if iid in seen:
            raise ValueError(f"instrument_id 重复: {iid}")
        seen.add(iid)
        out.append(
            {
                "instrument_id": iid,
                "agent_id": str(item.get("agent_id") or "").strip(),
                "lab_id": str(item.get("lab_id") or "").strip(),
                "org_id": str(item.get("org_id") or "").strip(),
                "bridge_url": url,
            }
        )
    return out


def merge_config_from_ui(cfg: "AgentConfig", body: dict[str, Any]) -> tuple["AgentConfig", list[str]]:
    """用配置页提交的字段覆盖当前配置。未出现的段保持原值。"""
    if not isinstance(body, dict):
        raise ValueError("body must be object")
    data = agent_config_to_mapping(cfg)
    reasons: list[str] = []

    if "identity" in body:
        ident = body.get("identity")
        if not isinstance(ident, dict):
            raise ValueError("identity 必须是对象")
        org = str(ident.get("org_id") or "").strip()
        lab = str(ident.get("lab_id") or "").strip()
        iid = str(ident.get("instrument_id") or "").strip()
        posted_aid = ident.get("agent_id")
        aid = str(posted_aid if posted_aid is not None else data["identity"]["agent_id"]).strip()
        if not org or not lab or not iid:
            raise ValueError("org_id、lab_id、instrument_id 不能为空")
        if not aid:
            aid = str(data["identity"].get("agent_id") or "")
        data["identity"] = {
            "org_id": org,
            "lab_id": lab,
            "instrument_id": iid,
            "agent_id": aid,
        }

    if "bridge" in body:
        br = body.get("bridge")
        if not isinstance(br, dict):
            raise ValueError("bridge 必须是对象")
        url = _require_http_url(str(br.get("base_url") or ""), "bridge.base_url")
        try:
            timeout = float(
                br.get("timeout_s") if br.get("timeout_s") not in (None, "") else data["bridge"]["timeout_s"]
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("bridge.timeout_s 必须是数字") from exc
        if timeout < 1 or timeout > 600:
            raise ValueError("bridge.timeout_s 须在 1–600 之间")
        data["bridge"] = {"base_url": url, "timeout_s": timeout}

    if "instruments" in body:
        data["instruments"] = _parse_instrument_rows(body.get("instruments"))

    if "privacy" in body:
        priv = body.get("privacy")
        if not isinstance(priv, dict):
            raise ValueError("privacy 必须是对象")
        prev_priv = dict(data["privacy"])
        prev_priv["redact_sample_names"] = bool(priv.get("redact_sample_names", True))
        if "zhibao_require_key" in priv:
            prev_priv["zhibao_require_key"] = bool(priv.get("zhibao_require_key"))
        posted_key = priv.get("zhibao_api_key")
        if posted_key not in (None, ""):
            prev_priv["zhibao_api_key"] = str(posted_key).strip()
        if prev_priv.get("zhibao_require_key") and not str(prev_priv.get("zhibao_api_key") or "").strip():
            raise ValueError("开启智宝密钥后必须填写密钥")
        data["privacy"] = prev_priv

    if "update" in body:
        upd = body.get("update")
        if not isinstance(upd, dict):
            raise ValueError("update 必须是对象")
        prev_upd = dict(data["update"])
        if "share_path" in upd:
            prev_upd["share_path"] = _clean_share_path(upd.get("share_path"))
        if "username" in upd:
            prev_upd["username"] = str(upd.get("username") or "").strip()
        if "ftp_path_encoding" in upd:
            enc = str(upd.get("ftp_path_encoding") or "gbk").strip() or "gbk"
            prev_upd["ftp_path_encoding"] = enc
        posted_pw = upd.get("password")
        if posted_pw not in (None, ""):
            prev_upd["password"] = str(posted_pw)
        if "enabled" in upd:
            prev_upd["enabled"] = bool(upd.get("enabled"))
        if "auto_apply" in upd:
            prev_upd["auto_apply"] = bool(upd.get("auto_apply"))
        if "check_interval_s" in upd and str(upd.get("check_interval_s") if upd.get("check_interval_s") is not None else "").strip() != "":
            prev_upd["check_interval_s"] = _clamp_check_interval(upd.get("check_interval_s"))
        if "apply_after" in upd:
            prev_upd["apply_after"] = _require_hhmm(upd.get("apply_after"), "维护窗口起")
        if "apply_before" in upd:
            prev_upd["apply_before"] = _require_hhmm(upd.get("apply_before"), "维护窗口止")
        data["update"] = prev_upd

    if "instrument_update" in body:
        iu = body.get("instrument_update")
        if not isinstance(iu, dict):
            raise ValueError("instrument_update 必须是对象")
        prev_iu = dict(data["instrument_update"])
        if "share_path" in iu:
            prev_iu["share_path"] = _clean_share_path(iu.get("share_path"))
        if "username" in iu:
            prev_iu["username"] = str(iu.get("username") or "").strip()
        if "ftp_path_encoding" in iu:
            enc = str(iu.get("ftp_path_encoding") or "gbk").strip() or "gbk"
            prev_iu["ftp_path_encoding"] = enc
        posted_pw = iu.get("password")
        if posted_pw not in (None, ""):
            prev_iu["password"] = str(posted_pw)
        if "enabled" in iu:
            prev_iu["enabled"] = bool(iu.get("enabled"))
        data["instrument_update"] = prev_iu

    if "orchestrator" in body:
        orch_in = body.get("orchestrator")
        if not isinstance(orch_in, dict):
            raise ValueError("orchestrator 必须是对象")
        prev = data["orchestrator"]
        host = str(orch_in.get("listen_host") or prev["listen_host"]).strip()
        if not host or any(ch.isspace() for ch in host):
            raise ValueError("listen_host 无效")
        try:
            port = int(
                orch_in.get("listen_port")
                if orch_in.get("listen_port") not in (None, "")
                else prev["listen_port"]
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("listen_port 必须是整数") from exc
        if port < 1 or port > 65535:
            raise ValueError("listen_port 须在 1–65535")
        try:
            hb = float(
                orch_in.get("heartbeat_interval_s")
                if orch_in.get("heartbeat_interval_s") not in (None, "")
                else prev["heartbeat_interval_s"]
            )
            ttl = float(
                orch_in.get("online_ttl_s")
                if orch_in.get("online_ttl_s") not in (None, "")
                else prev["online_ttl_s"]
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("心跳间隔或在线阈值必须是数字") from exc
        if hb < 5 or hb > 86400:
            raise ValueError("heartbeat_interval_s 须在 5–86400")
        if ttl < hb:
            raise ValueError("online_ttl_s 不能小于 heartbeat_interval_s")
        reg = _clean_storage_path(orch_in.get("registry_path"), str(prev["registry_path"]), "registry_path")
        snap = _clean_storage_path(orch_in.get("snapshot_dir"), str(prev["snapshot_dir"]), "snapshot_dir")
        embed = bool(orch_in.get("embed_local_agent", prev["embed_local_agent"]))
        data["orchestrator"] = {
            "listen_host": host,
            "listen_port": port,
            "registry_path": reg,
            "snapshot_dir": snap,
            "heartbeat_interval_s": hb,
            "online_ttl_s": ttl,
            "embed_local_agent": embed,
        }
        if host != cfg.orchestrator.listen_host or port != int(cfg.orchestrator.listen_port):
            reasons.append("监听地址在下次启动后生效")
        if reg != cfg.orchestrator.registry_path:
            reasons.append("注册表路径在下次启动后生效")

    if "timeseries" in body and isinstance(body.get("timeseries"), dict):
        ts_body = dict(body["timeseries"])
        ts_body.setdefault("enabled", cfg.timeseries.enabled)
        ts_body.setdefault("db_path", cfg.timeseries.db_path)
        ts_body.setdefault("timeout_s", cfg.timeseries.timeout_s)
        if "jobs" not in ts_body:
            ts_body["jobs"] = [j.to_mapping() for j in cfg.timeseries.jobs]
        parsed = _parse_timeseries(ts_body)
        parsed.db_path = _clean_storage_path(ts_body.get("db_path"), cfg.timeseries.db_path, "db_path")
        data["timeseries"] = timeseries_to_mapping(parsed)

    new = AgentConfig.from_mapping(data, config_path=cfg.config_path)
    return new, reasons


@dataclass
class IdentityConfig:
    org_id: str = "acme"
    lab_id: str = "lab-local-01"
    instrument_id: str = "CS-LOCAL-01"
    agent_id: str = ""

    def ensure_agent_id(self) -> str:
        if not self.agent_id:
            self.agent_id = f"agent-{uuid.uuid4().hex[:12]}"
        return self.agent_id


@dataclass
class BridgeConfig:
    base_url: str = "http://127.0.0.1:8081"
    timeout_s: float = 60.0


@dataclass
class CliConfig:
    """TCP RQ 回退（旧 Bridge 无新 REST 时）：连仪器 Bridge ``:54321``。"""

    port: int = 54321
    username: str = ""
    password: str = ""

    def to_mapping(self) -> dict[str, Any]:
        return {
            "port": int(self.port),
            "username": self.username,
            "password": self.password,
        }


@dataclass
class InstrumentEndpoint:
    """同机编排下的一台仪器（注册表一条 + 独立 Bridge URL）。"""

    instrument_id: str
    bridge_url: str
    agent_id: str = ""
    lab_id: str = ""
    org_id: str = ""

    def resolve(
        self,
        *,
        default_org: str,
        default_lab: str,
    ) -> "InstrumentEndpoint":
        lab = (self.lab_id or default_lab).strip()
        org = (self.org_id or default_org).strip()
        iid = self.instrument_id.strip()
        aid = (self.agent_id or "").strip()
        if not aid and lab and iid:
            # agent-2lg-gc8 风格：lab 去掉 lab- 前缀
            lab_slug = lab[4:] if lab.startswith("lab-") else lab
            aid = f"agent-{lab_slug}-{iid.lower()}"
        return InstrumentEndpoint(
            instrument_id=iid,
            bridge_url=self.bridge_url.rstrip("/"),
            agent_id=aid,
            lab_id=lab,
            org_id=org,
        )


@dataclass
class OrchestratorConfig:
    listen_host: str = "127.0.0.1"
    listen_port: int = 8090
    registry_path: str = "agent_registry.json"
    snapshot_dir: str = "acquisition_snapshots"
    heartbeat_interval_s: float = 30.0
    online_ttl_s: float = 90.0
    embed_local_agent: bool = True


@dataclass
class PrivacyConfig:
    redact_sample_names: bool = True
    zhibao_require_key: bool = False
    zhibao_api_key: str = ""


def zhibao_access_error(privacy: PrivacyConfig, headers: Any) -> str | None:
    """智宝调用工具接口时的密钥校验。未开启时不拦截。"""
    if not privacy.zhibao_require_key:
        return None
    expected = (privacy.zhibao_api_key or "").strip()
    if not expected:
        return "已开启智宝密钥，但尚未设置密钥"
    presented = ""
    getter = getattr(headers, "get", None)
    if callable(getter):
        auth = str(getter("Authorization") or "").strip()
        if auth.lower().startswith("bearer "):
            presented = auth[7:].strip()
        if not presented:
            presented = str(getter("X-Api-Key") or "").strip()
    if not presented:
        return "智宝访问密钥不正确"
    try:
        matched = hmac.compare_digest(presented, expected)
    except (TypeError, ValueError):
        matched = False
    if not matched:
        return "智宝访问密钥不正确"
    return None


@dataclass
class RulesConfig:
    """A2 规则引擎：周期评估 + JSONL 审计。"""

    enabled: bool = True
    rules_path: str = "rules/default.json"
    audit_path: str = "rules_audit.jsonl"
    # 默认不自动弹 Bridge 运维建议；首条规则以落盘记录为主
    post_notice: bool = False
    # 无命中且无错误时是否也写审计（默认否，避免 4h 一次的通过刷屏）
    record_ok: bool = False


DEFAULT_TIMESERIES_ENDPOINTS = (
    "status-widgets",
    "ambients",
)


@dataclass
class TimeseriesJobConfig:
    """一条独立采集任务：查询命令列表 + 周期 + 有效期 + 仪器范围。"""

    id: str
    endpoints: list[str]
    enabled: bool = True
    label: str = ""
    interval_s: float = 300.0
    retention_days: int = 30
    scope: str = "all"
    instrument_ids: list[str] = field(default_factory=list)

    def to_mapping(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "enabled": self.enabled,
            "label": self.label or self.id,
            "endpoints": list(self.endpoints),
            "interval_s": self.interval_s,
            "retention_days": self.retention_days,
            "scope": self.scope,
            "instrument_ids": list(self.instrument_ids),
        }

    def matches_instrument(self, instrument_id: str) -> bool:
        iid = (instrument_id or "").strip()
        if not iid:
            return False
        if self.scope != "single":
            return True
        wanted = {x.strip() for x in self.instrument_ids if str(x).strip()}
        return iid in wanted


@dataclass
class TimeseriesConfig:
    """A1 长周期采集：多任务 SQLite 时序。"""

    enabled: bool = True
    db_path: str = "agent_timeseries.sqlite3"
    timeout_s: float = 90.0
    jobs: list[TimeseriesJobConfig] = field(default_factory=default_timeseries_jobs)

    def enabled_jobs(self) -> list[TimeseriesJobConfig]:
        return [j for j in self.jobs if j.enabled and j.endpoints]

    def job_by_id(self, job_id: str) -> TimeseriesJobConfig | None:
        jid = (job_id or "").strip()
        if not jid:
            return None
        for job in self.jobs:
            if job.id == jid:
                return job
        return None

    @property
    def interval_s(self) -> float:
        jobs = self.enabled_jobs()
        if not jobs:
            return 300.0
        return min(j.interval_s for j in jobs)

    @property
    def retention_days(self) -> int:
        jobs = self.jobs or default_timeseries_jobs()
        return max((j.retention_days for j in jobs), default=30)

    @property
    def endpoints(self) -> list[str]:
        out: list[str] = []
        for job in self.enabled_jobs():
            for alias in job.endpoints:
                if alias not in out:
                    out.append(alias)
        return out

    def select_instruments(
        self,
        job: TimeseriesJobConfig,
        instruments: Sequence[InstrumentEndpoint],
    ) -> list[InstrumentEndpoint]:
        if job.scope == "single":
            wanted = {x.strip() for x in job.instrument_ids if str(x).strip()}
            if not wanted:
                return []
            return [ep for ep in instruments if ep.instrument_id in wanted]
        return list(instruments)


def _parse_rules(raw: dict[str, Any]) -> RulesConfig:
    return RulesConfig(
        enabled=True if "enabled" not in raw else bool(raw.get("enabled")),
        rules_path=str(raw.get("rules_path") or "rules/default.json"),
        audit_path=str(raw.get("audit_path") or "rules_audit.jsonl"),
        post_notice=bool(raw.get("post_notice", False)),
        record_ok=bool(raw.get("record_ok", False)),
    )


@dataclass
class RulesConfig:
    """A2 规则引擎：周期评估 + JSONL 审计。"""

    enabled: bool = True
    rules_path: str = "rules/default.json"
    audit_path: str = "rules_audit.jsonl"
    # 默认不自动弹 Bridge 运维建议；首条规则以落盘记录为主
    post_notice: bool = False
    # 无命中且无错误时是否也写审计（默认否，避免 4h 一次的通过刷屏）
    record_ok: bool = False


DEFAULT_TIMESERIES_ENDPOINTS = (
    "status-widgets",
    "ambients",
)


@dataclass
class TimeseriesJobConfig:
    """一条独立采集任务：查询命令列表 + 周期 + 有效期 + 仪器范围。"""

    id: str
    endpoints: list[str]
    enabled: bool = True
    label: str = ""
    interval_s: float = 300.0
    retention_days: int = 30
    scope: str = "all"
    instrument_ids: list[str] = field(default_factory=list)

    def to_mapping(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "enabled": self.enabled,
            "label": self.label or self.id,
            "endpoints": list(self.endpoints),
            "interval_s": self.interval_s,
            "retention_days": self.retention_days,
            "scope": self.scope,
            "instrument_ids": list(self.instrument_ids),
        }

    def matches_instrument(self, instrument_id: str) -> bool:
        iid = (instrument_id or "").strip()
        if not iid:
            return False
        if self.scope != "single":
            return True
        wanted = {x.strip() for x in self.instrument_ids if str(x).strip()}
        return iid in wanted


@dataclass
class TimeseriesConfig:
    """A1 长周期采集：多任务 SQLite 时序。"""

    enabled: bool = True
    db_path: str = "agent_timeseries.sqlite3"
    timeout_s: float = 90.0
    jobs: list[TimeseriesJobConfig] = field(default_factory=default_timeseries_jobs)

    def enabled_jobs(self) -> list[TimeseriesJobConfig]:
        return [j for j in self.jobs if j.enabled and j.endpoints]

    def job_by_id(self, job_id: str) -> TimeseriesJobConfig | None:
        jid = (job_id or "").strip()
        if not jid:
            return None
        for job in self.jobs:
            if job.id == jid:
                return job
        return None

    @property
    def interval_s(self) -> float:
        jobs = self.enabled_jobs()
        if not jobs:
            return 300.0
        return min(j.interval_s for j in jobs)

    @property
    def retention_days(self) -> int:
        jobs = self.jobs or default_timeseries_jobs()
        return max((j.retention_days for j in jobs), default=30)

    @property
    def endpoints(self) -> list[str]:
        out: list[str] = []
        for job in self.enabled_jobs():
            for alias in job.endpoints:
                if alias not in out:
                    out.append(alias)
        return out

    def select_instruments(
        self,
        job: TimeseriesJobConfig,
        instruments: Sequence[InstrumentEndpoint],
    ) -> list[InstrumentEndpoint]:
        if job.scope == "single":
            wanted = {x.strip() for x in job.instrument_ids if str(x).strip()}
            if not wanted:
                return []
            return [ep for ep in instruments if ep.instrument_id in wanted]
        return list(instruments)


def _parse_rules(raw: dict[str, Any]) -> RulesConfig:
    return RulesConfig(
        enabled=True if "enabled" not in raw else bool(raw.get("enabled")),
        rules_path=str(raw.get("rules_path") or "rules/default.json"),
        audit_path=str(raw.get("audit_path") or "rules_audit.jsonl"),
        post_notice=bool(raw.get("post_notice", False)),
        record_ok=bool(raw.get("record_ok", False)),
    )


_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _clamp_check_interval(raw: Any, default: float = 3600.0) -> float:
    try:
        value = float(raw if raw is not None else default)
    except (TypeError, ValueError):
        value = default
    if value < 60:
        return 60.0
    if value > 7 * 86400:
        return float(7 * 86400)
    return value


def _parse_hhmm(raw: Any) -> str:
    text = str(raw or "").strip()
    if _HHMM.match(text):
        return text
    return ""


def _require_hhmm(raw: Any, label: str) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    if not _HHMM.match(text):
        raise ValueError(f"{label} 须为 HH:MM")
    return text


@dataclass
class UpdateConfig:
    """自动更新。``share_path`` 为空时只允许手动检查。"""

    enabled: bool = True
    share_path: str = ""
    username: str = ""
    password: str = ""
    ftp_path_encoding: str = "gbk"
    check_interval_s: float = 3600.0
    auto_apply: bool = False
    apply_after: str = ""
    apply_before: str = ""


def _parse_update(raw: dict[str, Any]) -> UpdateConfig:
    enc = str(raw.get("ftp_path_encoding") or "gbk").strip() or "gbk"
    return UpdateConfig(
        enabled=True if "enabled" not in raw else bool(raw.get("enabled")),
        share_path=str(raw.get("share_path") or "").strip(),
        username=str(raw.get("username") or "").strip(),
        password=str(raw.get("password") or ""),
        ftp_path_encoding=enc,
        check_interval_s=_clamp_check_interval(raw.get("check_interval_s")),
        auto_apply=False if "auto_apply" not in raw else bool(raw.get("auto_apply")),
        apply_after=_parse_hhmm(raw.get("apply_after")),
        apply_before=_parse_hhmm(raw.get("apply_before")),
    )


@dataclass
class InstrumentUpdateConfig:
    """仪器整包推送：从更新源取 CornerstoneMock Setup，经 Bridge REST 推送。"""

    enabled: bool = True
    share_path: str = ""
    username: str = ""
    password: str = ""
    ftp_path_encoding: str = "gbk"
    update_token: str = ""
    update_tokens: dict[str, str] = field(default_factory=dict)
    auto_push: bool = False
    max_retries: int = 2
    retry_delay_s: float = 30.0
    apply_after: str = ""
    apply_before: str = ""
    push_timeout_s: float = 600.0
    poll_interval_s: float = 5.0

    def resolve_update_token(self, instrument_id: str) -> str:
        """仅使用仪器专属 Token（不再回退全局 update_token）。"""
        iid = (instrument_id or "").strip()
        if not iid:
            return ""
        return (self.update_tokens.get(iid) or "").strip()


def _parse_update_tokens(raw: Any) -> dict[str, str]:
    out: dict[str, str] = {}
    if not isinstance(raw, dict):
        return out
    for key, val in raw.items():
        iid = str(key or "").strip()
        tok = str(val or "").strip()
        if iid and tok:
            out[iid] = tok
    return out


def _parse_instrument_update(raw: dict[str, Any]) -> InstrumentUpdateConfig:
    enc = str(raw.get("ftp_path_encoding") or "gbk").strip() or "gbk"
    try:
        max_retries = int(raw.get("max_retries", 2))
    except (TypeError, ValueError):
        max_retries = 2
    try:
        retry_delay = float(raw.get("retry_delay_s", 30))
    except (TypeError, ValueError):
        retry_delay = 30.0
    try:
        push_timeout = float(raw.get("push_timeout_s", 600))
    except (TypeError, ValueError):
        push_timeout = 600.0
    try:
        poll_interval = float(raw.get("poll_interval_s", 5))
    except (TypeError, ValueError):
        poll_interval = 5.0
    return InstrumentUpdateConfig(
        enabled=True if "enabled" not in raw else bool(raw.get("enabled")),
        share_path=str(raw.get("share_path") or "").strip(),
        username=str(raw.get("username") or "").strip(),
        password=str(raw.get("password") or ""),
        ftp_path_encoding=enc,
        update_token=str(raw.get("update_token") or "").strip(),
        update_tokens=_parse_update_tokens(raw.get("update_tokens")),
        auto_push=False if "auto_push" not in raw else bool(raw.get("auto_push")),
        max_retries=max(0, min(10, max_retries)),
        retry_delay_s=max(1.0, min(600.0, retry_delay)),
        apply_after=_parse_hhmm(raw.get("apply_after")),
        apply_before=_parse_hhmm(raw.get("apply_before")),
        push_timeout_s=max(60.0, min(3600.0, push_timeout)),
        poll_interval_s=max(1.0, min(60.0, poll_interval)),
    )


def save_instrument_update_tokens(
    cfg: "AgentConfig",
    tokens: dict[str, str],
    *,
    replace: bool = False,
) -> Path:
    """合并写入 ``instrument_update.update_tokens``。空字符串表示删除该仪器 Token。"""
    path = Path(cfg.config_path)
    if not path.is_file():
        raise FileNotFoundError(f"config file not found: {path}")
    if _is_example_config(path):
        raise ValueError(f"refuse to overwrite example config: {path}")
    raw = _read_config_object(path)
    iu = raw.get("instrument_update")
    if not isinstance(iu, dict):
        iu = {}
        raw["instrument_update"] = iu
    current = {} if replace else _parse_update_tokens(iu.get("update_tokens"))
    for key, val in (tokens or {}).items():
        iid = str(key or "").strip()
        if not iid:
            continue
        tok = str(val or "").strip()
        if tok:
            current[iid] = tok
        else:
            current.pop(iid, None)
    iu["update_tokens"] = current
    _atomic_write_json(path, raw)
    cfg.instrument_update.update_tokens = dict(current)
    return path


@dataclass
class AgentConfig:
    identity: IdentityConfig = field(default_factory=IdentityConfig)
    bridge: BridgeConfig = field(default_factory=BridgeConfig)
    cli: CliConfig = field(default_factory=CliConfig)
    orchestrator: OrchestratorConfig = field(default_factory=OrchestratorConfig)
    privacy: PrivacyConfig = field(default_factory=PrivacyConfig)
    timeseries: TimeseriesConfig = field(default_factory=TimeseriesConfig)
    rules: RulesConfig = field(default_factory=RulesConfig)
    update: UpdateConfig = field(default_factory=UpdateConfig)
    instrument_update: InstrumentUpdateConfig = field(default_factory=InstrumentUpdateConfig)
    instruments: list[InstrumentEndpoint] = field(default_factory=list)
    config_path: str = ""

    def resolve_data_path(self, raw: str, default_name: str) -> Path:
        """相对路径相对配置文件目录（无配置则 CWD）。"""
        p = Path((raw or default_name).strip() or default_name)
        if p.is_absolute():
            return p
        base = Path(self.config_path).resolve().parent if self.config_path else Path.cwd()
        return (base / p).resolve()

    def registry_file(self) -> Path:
        """注册表落在配置目录，避免相对路径写到安装目录。"""
        return self.resolve_data_path(self.orchestrator.registry_path, "agent_registry.json")

    def local_instruments(self) -> list[InstrumentEndpoint]:
        """嵌入式注册/心跳目标：优先 ``instruments[]``，否则 identity+bridge。"""
        if self.instruments:
            return [
                ep.resolve(default_org=self.identity.org_id, default_lab=self.identity.lab_id)
                for ep in self.instruments
                if (ep.instrument_id or "").strip() and (ep.bridge_url or "").strip()
            ]
        return [
            InstrumentEndpoint(
                instrument_id=self.identity.instrument_id,
                bridge_url=self.bridge.base_url,
                agent_id=self.identity.agent_id,
                lab_id=self.identity.lab_id,
                org_id=self.identity.org_id,
            ).resolve(default_org=self.identity.org_id, default_lab=self.identity.lab_id)
        ]

    @classmethod
    def from_mapping(cls, data: dict[str, Any], config_path: str = "") -> "AgentConfig":
        ident = _as_dict(data.get("identity"))
        br = _as_dict(data.get("bridge"))
        cli_raw = _as_dict(data.get("cli"))
        orch = _as_dict(data.get("orchestrator"))
        priv = _as_dict(data.get("privacy"))
        ts = _as_dict(data.get("timeseries"))
        rules_raw = _as_dict(data.get("rules"))
        update_raw = _as_dict(data.get("update"))
        instrument_update_raw = _as_dict(data.get("instrument_update"))
        raw_instruments = data.get("instruments")
        instruments: list[InstrumentEndpoint] = []
        if isinstance(raw_instruments, list):
            for item in raw_instruments:
                if not isinstance(item, dict):
                    continue
                iid = str(item.get("instrument_id") or "").strip()
                url = str(item.get("bridge_url") or item.get("base_url") or "").strip()
                if not iid or not url:
                    continue
                instruments.append(
                    InstrumentEndpoint(
                        instrument_id=iid,
                        bridge_url=url,
                        agent_id=str(item.get("agent_id") or ""),
                        lab_id=str(item.get("lab_id") or ""),
                        org_id=str(item.get("org_id") or ""),
                    )
                )
        cfg = cls(
            identity=IdentityConfig(
                org_id=str(ident.get("org_id") or "acme"),
                lab_id=str(ident.get("lab_id") or "lab-local-01"),
                instrument_id=str(ident.get("instrument_id") or "CS-LOCAL-01"),
                agent_id=str(ident.get("agent_id") or ""),
            ),
            bridge=BridgeConfig(
                base_url=str(br.get("base_url") or "http://127.0.0.1:8081").rstrip("/"),
                timeout_s=float(br.get("timeout_s") or 60),
            ),
            cli=CliConfig(
                port=int(cli_raw.get("port") or 54321),
                username=str(cli_raw.get("username") or ""),
                password=str(cli_raw.get("password") or ""),
            ),
            orchestrator=OrchestratorConfig(
                listen_host=str(orch.get("listen_host") or "127.0.0.1"),
                listen_port=int(orch.get("listen_port") or 8090),
                registry_path=str(orch.get("registry_path") or "agent_registry.json"),
                snapshot_dir=str(orch.get("snapshot_dir") or "acquisition_snapshots"),
                heartbeat_interval_s=float(orch.get("heartbeat_interval_s") or 30),
                online_ttl_s=float(orch.get("online_ttl_s") or 90),
                embed_local_agent=bool(orch.get("embed_local_agent", True)),
            ),
            privacy=PrivacyConfig(
                redact_sample_names=bool(priv.get("redact_sample_names", True)),
                zhibao_require_key=bool(priv.get("zhibao_require_key", False)),
                zhibao_api_key=str(priv.get("zhibao_api_key") or ""),
            ),
            timeseries=_parse_timeseries(ts),
            rules=_parse_rules(rules_raw),
            update=_parse_update(update_raw),
            instrument_update=_parse_instrument_update(instrument_update_raw),
            instruments=instruments,
            config_path=config_path,
        )
        cfg.identity.ensure_agent_id()
        return cfg


def resolve_config_path(explicit: str | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    env = (os.environ.get("CORNERSTONE_AGENT_CONFIG") or "").strip()
    if env:
        return Path(env).expanduser().resolve()
    cwd = Path.cwd() / "cornerstone-agent.config.json"
    if cwd.is_file():
        return cwd.resolve()
    user = user_config_path()
    if user.is_file():
        return user.resolve()
    root = package_root()
    real = root / "cornerstone-agent.config.json"
    if real.is_file():
        return real.resolve()
    example = root / "cornerstone-agent.config.example.json"
    if example.is_file():
        return example.resolve()
    return user.resolve()


def load_config(path: str | None = None) -> AgentConfig:
    p = resolve_config_path(path)
    if not p.is_file():
        return AgentConfig.from_mapping({}, config_path=str(p))
    raw = json.loads(p.read_text(encoding="utf-8-sig"))
    if not isinstance(raw, dict):
        raise ValueError(f"config root must be object: {p}")
    return AgentConfig.from_mapping(raw, config_path=str(p))
