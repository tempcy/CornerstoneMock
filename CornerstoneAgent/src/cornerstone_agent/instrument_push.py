"""从群晖取 CornerstoneMock 整包，经 Bridge REST 推送到仪器。"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

from .bridge_client import BridgeClient, BridgeError, extract_bridge_version
from .config import AgentConfig, InstrumentUpdateConfig, UpdateConfig, load_config
from .updater import (
    RemoteRelease,
    app_data_dir,
    file_sha256,
    ftp_fetch_bytes,
    http_download_file,
    http_fetch_bytes,
    in_apply_window,
    is_ftp_update_source,
    is_http_update_source,
    join_http_url,
    materialize_setup_from_report,
    normalize_http_base,
    parse_ftp_location,
    resolve_http_credentials,
    safe_setup_name,
)

MOCK_PRODUCT = "CornerstoneMock"
_SETUP_RE = re.compile(r"^CornerstoneMock-Setup-\d+\.\d+\.\d+-.+\.exe$", re.IGNORECASE)

_LOCK = threading.RLock()
_JOB: dict[str, Any] = {
    "phase": "idle",
    "message": "",
    "remote": {},
    "items": [],
    "started_at": "",
    "finished_at": "",
}


def parse_mock_release(data: dict[str, Any]) -> tuple[RemoteRelease | None, str]:
    if not isinstance(data, dict):
        return None, "latest.json 根节点必须是对象"
    product = str(data.get("product") or "").strip()
    if product != MOCK_PRODUCT:
        return None, f"product 不是 {MOCK_PRODUCT}"
    version = str(data.get("version") or "").strip()
    # Canonical key is ``setup``; accept ``setup_name`` as alias (Bridge/hand-authored manifests).
    setup = str(data.get("setup") or data.get("setup_name") or "").strip()
    if not version or not setup:
        return None, "latest.json 缺少 version 或 setup"
    try:
        setup_name = safe_setup_name(setup)
    except ValueError as exc:
        return None, str(exc)
    if not _SETUP_RE.match(setup_name):
        return None, f"非法 setup 名: {setup_name}"
    return (
        RemoteRelease(
            version=version,
            build_id=str(data.get("build_id") or "").strip(),
            setup=setup_name,
            sha256=str(data.get("sha256") or "").strip(),
            min_version=str(data.get("min_version") or "").strip(),
            released_at=str(data.get("released_at") or "").strip(),
            notes=str(data.get("notes") or "").strip(),
            product=product,
        ),
        "",
    )


def instrument_push_state_path() -> Path:
    return app_data_dir() / "instrument-push-state.json"


def load_push_state() -> dict[str, Any]:
    path = instrument_push_state_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_push_state(patch: dict[str, Any]) -> None:
    path = instrument_push_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    cur = load_push_state()
    cur.update(patch)
    path.write_text(json.dumps(cur, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def job_snapshot() -> dict[str, Any]:
    with _LOCK:
        return json.loads(json.dumps(_JOB))


def _set_job(**kwargs: Any) -> None:
    with _LOCK:
        _JOB.update(kwargs)


def _as_update_cfg(iu: InstrumentUpdateConfig) -> UpdateConfig:
    return UpdateConfig(
        enabled=iu.enabled,
        share_path=iu.share_path,
        username=iu.username,
        password=iu.password,
        ftp_path_encoding=iu.ftp_path_encoding,
        auto_apply=False,
    )


def check_mock_release(cfg: AgentConfig | None = None) -> dict[str, Any]:
    """读取群晖 MockReleases/latest.json。"""
    loaded = cfg or load_config(None)
    iu = loaded.instrument_update
    report: dict[str, Any] = {
        "ok": False,
        "product": MOCK_PRODUCT,
        "share_path": iu.share_path,
        "share_reachable": False,
        "action": "unavailable",
        "message": "",
        "remote_version": "",
        "remote_build_id": "",
        "remote_notes": "",
        "setup_name": "",
        "sha256": "",
        "setup_path": "",
        "source_kind": "",
    }
    share = (iu.share_path or "").strip()
    if not iu.enabled:
        report["message"] = "instrument_update.enabled=false"
        report["action"] = "disabled"
        return report
    if not share:
        report["message"] = "未配置 instrument_update.share_path"
        report["action"] = "invalid"
        return report

    try:
        if is_http_update_source(share):
            report["source_kind"] = "http"
            base = normalize_http_base(share)
            report["share_path"] = base
            user, pwd = resolve_http_credentials(share, username=iu.username, password=iu.password)
            body, err = http_fetch_bytes(
                join_http_url(base, "latest.json"),
                username=user,
                password=pwd,
            )
            if err:
                report["message"] = err
                report["share_reachable"] = not err.startswith("更新源不可达")
                return report
            data = json.loads(body.decode("utf-8"))
            remote, perr = parse_mock_release(data)
            if remote is None:
                report["message"] = perr or "latest.json 无效"
                report["share_reachable"] = True
                report["action"] = "invalid"
                return report
            report.update(
                {
                    "ok": True,
                    "share_reachable": True,
                    "action": "available",
                    "message": f"在线 Mock {remote.version}（{remote.build_id}）",
                    "remote_version": remote.version,
                    "remote_build_id": remote.build_id,
                    "remote_notes": remote.notes,
                    "setup_name": remote.setup,
                    "sha256": remote.sha256,
                    "setup_path": join_http_url(base, remote.setup),
                    "min_version": remote.min_version,
                }
            )
        elif is_ftp_update_source(share):
            report["source_kind"] = "ftp"
            loc = parse_ftp_location(
                share,
                username=iu.username,
                password=iu.password,
                path_encoding=iu.ftp_path_encoding,
            )
            report["share_path"] = loc.display
            body, err = ftp_fetch_bytes(loc, "latest.json")
            if err:
                report["message"] = err
                return report
            data = json.loads(body.decode("utf-8"))
            remote, perr = parse_mock_release(data)
            if remote is None:
                report["message"] = perr or "latest.json 无效"
                report["share_reachable"] = True
                report["action"] = "invalid"
                return report
            report.update(
                {
                    "ok": True,
                    "share_reachable": True,
                    "action": "available",
                    "message": f"在线 Mock {remote.version}（{remote.build_id}）",
                    "remote_version": remote.version,
                    "remote_build_id": remote.build_id,
                    "remote_notes": remote.notes,
                    "setup_name": remote.setup,
                    "sha256": remote.sha256,
                    "setup_path": f"{loc.display.rstrip('/')}/{remote.setup}",
                    "min_version": remote.min_version,
                }
            )
        else:
            report["source_kind"] = "path"
            root = Path(share)
            latest = root / "latest.json"
            if not latest.is_file():
                report["message"] = f"未找到 {latest}"
                return report
            data = json.loads(latest.read_text(encoding="utf-8"))
            remote, perr = parse_mock_release(data)
            if remote is None:
                report["message"] = perr or "latest.json 无效"
                report["share_reachable"] = True
                report["action"] = "invalid"
                return report
            setup = root / remote.setup
            report.update(
                {
                    "ok": True,
                    "share_reachable": True,
                    "action": "available",
                    "message": f"本地 Mock {remote.version}（{remote.build_id}）",
                    "remote_version": remote.version,
                    "remote_build_id": remote.build_id,
                    "remote_notes": remote.notes,
                    "setup_name": remote.setup,
                    "sha256": remote.sha256,
                    "setup_path": str(setup),
                    "min_version": remote.min_version,
                }
            )
    except Exception as exc:  # noqa: BLE001
        report["message"] = str(exc)
        return report

    save_push_state(
        {
            "last_check_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "last_result": report.get("message") or "",
            "remote_version": report.get("remote_version") or "",
            "remote_build_id": report.get("remote_build_id") or "",
            "setup_name": report.get("setup_name") or "",
            "sha256": report.get("sha256") or "",
        }
    )
    return report


def probe_instruments(cfg: AgentConfig | None = None) -> list[dict[str, Any]]:
    loaded = cfg or load_config(None)
    iu = loaded.instrument_update
    rows: list[dict[str, Any]] = []
    for ep in loaded.local_instruments():
        tok = iu.resolve_update_token(ep.instrument_id)
        row: dict[str, Any] = {
            "instrument_id": ep.instrument_id,
            "bridge_url": ep.bridge_url,
            "reachable": False,
            "bridge_version": "",
            "update_api": False,
            "update_phase": "",
            "token_set": bool(tok),
            "token_source": "per_instrument" if tok else "none",
            "error": "",
        }
        client = BridgeClient(ep.bridge_url, timeout_s=min(30.0, loaded.bridge.timeout_s))
        ok, status = client.probe_status()
        row["reachable"] = ok
        row["bridge_version"] = extract_bridge_version(status)
        if ok:
            try:
                upd = client.get_json("/api/admin/software-update")
                if isinstance(upd, dict):
                    row["update_api"] = True
                    row["update_phase"] = str(upd.get("phase") or "")
                    local = upd.get("local") if isinstance(upd.get("local"), dict) else {}
                    if local.get("version") and not row["bridge_version"]:
                        row["bridge_version"] = str(local.get("version") or "")
            except BridgeError as exc:
                if exc.status == 404:
                    row["update_api"] = False
                else:
                    row["error"] = str(exc)
        rows.append(row)
    return rows


def materialize_mock_setup(report: dict[str, Any], iu: InstrumentUpdateConfig) -> tuple[Path | None, str]:
    """下载/复制 Setup 到本地临时目录。"""
    setup_path = str(report.get("setup_path") or "")
    setup_name = str(report.get("setup_name") or "")
    expect = str(report.get("sha256") or "").strip().lower()
    if not setup_path or not setup_name:
        return None, "缺少 setup 路径"
    if not _SETUP_RE.match(setup_name):
        return None, f"非法 setup 名: {setup_name}"

    folder = Path(__import__("tempfile").gettempdir()) / "CornerstoneMockPush"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / setup_name

    if is_http_update_source(setup_path):
        user, pwd = resolve_http_credentials(
            iu.share_path or setup_path,
            username=iu.username,
            password=iu.password,
        )
        err = http_download_file(setup_path, dest, username=user, password=pwd)
        if err:
            return None, err
    elif is_ftp_update_source(setup_path) or is_ftp_update_source(iu.share_path):
        # 复用 updater materialize：构造伪 report
        fake = {
            "setup_path": setup_path,
            "setup_name": setup_name,
            "sha256": expect,
            "source_kind": "ftp",
            "share_path": iu.share_path,
        }
        staged, _side, err = materialize_setup_from_report(fake, _as_update_cfg(iu))
        if err or staged is None:
            return None, err or "FTP 物化失败"
        if staged.resolve() != dest.resolve():
            dest.write_bytes(staged.read_bytes())
    else:
        src = Path(setup_path)
        if not src.is_file():
            return None, f"安装包不存在: {src}"
        dest.write_bytes(src.read_bytes())

    got = file_sha256(dest)
    if expect and got != expect:
        return None, f"sha256 不匹配: {got[:12]}… != {expect[:12]}…"
    return dest, ""


def _upload_and_wait(
    *,
    bridge_url: str,
    token: str,
    setup: Path,
    report: dict[str, Any],
    timeout_s: float,
    poll_s: float,
) -> dict[str, Any]:
    digest = str(report.get("sha256") or file_sha256(setup)).lower()
    url = bridge_url.rstrip("/") + "/api/admin/software-update"
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/octet-stream",
        "X-Cornerstone-Update-Token": token,
        "X-Cornerstone-Setup-Name": setup.name,
        "X-Cornerstone-Sha256": digest,
        "X-Cornerstone-Version": str(report.get("remote_version") or ""),
        "X-Cornerstone-Build-Id": str(report.get("remote_build_id") or ""),
        "User-Agent": "CornerstoneAgent-InstrumentPush",
    }
    data = setup.read_bytes()
    req = urllib.request.Request(url, data=data, method="POST", headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=max(120.0, timeout_s)) as resp:
            raw = resp.read().decode("utf-8", "replace")
            accepted = json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        try:
            parsed = json.loads(body) if body else {}
        except json.JSONDecodeError:
            parsed = {"message": body}
        return {
            "ok": False,
            "error": f"HTTP {exc.code}",
            "message": str(parsed.get("message") or parsed.get("error") or body[:200]),
            "detail": parsed,
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "upload_failed", "message": str(exc)}

    if not accepted.get("ok"):
        return {
            "ok": False,
            "error": str(accepted.get("error") or "rejected"),
            "message": str(accepted.get("message") or "Bridge 拒绝安装包"),
            "detail": accepted,
        }

    # Bridge ≥1.1.3：收包后进入 pending，由仪器侧人工确认安装；不再等待安装完成。
    status = accepted.get("status") if isinstance(accepted.get("status"), dict) else {}
    phase = str(status.get("phase") or "")
    if accepted.get("pending") or phase == "pending":
        return {
            "ok": True,
            "message": str(accepted.get("message") or "已送达，等待仪器侧确认安装"),
            "detail": accepted,
        }

    # 兼容旧 Bridge：仍可能自动安装，短轮询至 done/error/pending
    client = BridgeClient(bridge_url, timeout_s=30.0)
    deadline = time.time() + max(60.0, timeout_s)
    last: dict[str, Any] = dict(status) if status else {}
    while time.time() < deadline:
        try:
            last = client.get_json("/api/admin/software-update")
        except BridgeError as exc:
            return {"ok": False, "error": "poll_failed", "message": str(exc), "detail": last}
        phase = str(last.get("phase") or "")
        if phase == "pending":
            return {
                "ok": True,
                "message": str(last.get("message") or "已送达，等待仪器侧确认安装"),
                "detail": last,
            }
        if phase == "done":
            return {"ok": True, "message": str(last.get("message") or "安装完成"), "detail": last}
        if phase == "error":
            return {
                "ok": False,
                "error": "install_failed",
                "message": str(last.get("error") or last.get("message") or "安装失败"),
                "detail": last,
            }
        time.sleep(max(1.0, poll_s))
    return {"ok": False, "error": "timeout", "message": "等待 Bridge 安装超时", "detail": last}


def _push_worker(
    cfg: AgentConfig,
    instrument_ids: list[str],
    *,
    report: dict[str, Any],
) -> None:
    iu = cfg.instrument_update
    items = [
        {
            "instrument_id": iid,
            "status": "pending",
            "message": "",
            "attempts": 0,
            "bridge_url": "",
        }
        for iid in instrument_ids
    ]
    url_by_id = {ep.instrument_id: ep.bridge_url for ep in cfg.local_instruments()}
    for it in items:
        it["bridge_url"] = url_by_id.get(it["instrument_id"], "")
    _set_job(
        phase="downloading",
        message="正在从在线源取包",
        remote={
            "version": report.get("remote_version"),
            "build_id": report.get("remote_build_id"),
            "setup": report.get("setup_name"),
            "notes": report.get("remote_notes"),
        },
        items=items,
        started_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        finished_at="",
    )

    setup, err = materialize_mock_setup(report, iu)
    if err or setup is None:
        for it in items:
            it["status"] = "error"
            it["message"] = err or "取包失败"
        _set_job(phase="error", message=err or "取包失败", items=items, finished_at=datetime.now().astimezone().isoformat(timespec="seconds"))
        save_push_state({"last_job": job_snapshot()})
        return

    _set_job(phase="pushing", message="正在推送到仪器", items=items)
    max_retries = int(iu.max_retries)
    for it in items:
        iid = it["instrument_id"]
        url = it["bridge_url"]
        if not url:
            it["status"] = "error"
            it["message"] = "无 bridge_url"
            continue
        attempt = 0
        while attempt <= max_retries:
            attempt += 1
            it["attempts"] = attempt
            it["status"] = "uploading"
            it["message"] = f"上传中（第 {attempt} 次）"
            _set_job(items=items, message=f"推送 {iid}（{attempt}/{max_retries + 1}）")
            token = iu.resolve_update_token(iid)
            if not token:
                it["status"] = "error"
                it["message"] = "未配置该仪器专属 update_tokens"
                break
            result = _upload_and_wait(
                bridge_url=url,
                token=token,
                setup=setup,
                report=report,
                timeout_s=float(iu.push_timeout_s),
                poll_s=float(iu.poll_interval_s),
            )
            if result.get("ok"):
                it["status"] = "ok"
                it["message"] = str(result.get("message") or "完成")
                break
            it["status"] = "error"
            it["message"] = str(result.get("message") or result.get("error") or "失败")
            if attempt <= max_retries:
                time.sleep(float(iu.retry_delay_s))
        _set_job(items=list(items))

    failed = [x for x in items if x.get("status") != "ok"]
    _set_job(
        phase="done" if not failed else "partial",
        message=("全部成功" if not failed else f"{len(failed)} 台失败"),
        items=items,
        finished_at=datetime.now().astimezone().isoformat(timespec="seconds"),
    )
    save_push_state({"last_job": job_snapshot()})


def start_push(
    cfg: AgentConfig | None = None,
    *,
    instrument_ids: list[str] | None = None,
    confirm: bool = False,
) -> dict[str, Any]:
    loaded = cfg or load_config(None)
    iu = loaded.instrument_update
    if not confirm:
        return {"ok": False, "error": "confirm_required", "message": "需要 confirm=true"}
    if not iu.enabled:
        return {"ok": False, "error": "disabled", "message": "instrument_update 未启用"}
    if not in_apply_window(datetime.now(), iu.apply_after, iu.apply_before):
        return {
            "ok": False,
            "error": "outside_window",
            "message": f"当前不在维护窗口 {iu.apply_after or '00:00'}–{iu.apply_before or '24:00'}",
        }
    with _LOCK:
        if _JOB.get("phase") in ("downloading", "pushing"):
            return {"ok": False, "error": "busy", "message": "已有推送任务进行中", "job": job_snapshot()}

    report = check_mock_release(loaded)
    if not report.get("ok"):
        return {"ok": False, "error": "no_release", "message": report.get("message") or "无可用发布", "report": report}

    targets = [str(x).strip() for x in (instrument_ids or []) if str(x).strip()]
    if not targets:
        targets = [ep.instrument_id for ep in loaded.local_instruments()]
    known = {ep.instrument_id for ep in loaded.local_instruments()}
    unknown = [t for t in targets if t not in known]
    if unknown:
        return {"ok": False, "error": "unknown_instruments", "message": f"未知仪器: {', '.join(unknown)}"}
    missing_tok = [t for t in targets if not iu.resolve_update_token(t)]
    if missing_tok:
        return {
            "ok": False,
            "error": "no_token",
            "message": "未配置专属更新 Token 的仪器: "
            + ", ".join(missing_tok)
            + "（请在 instrument_update.update_tokens 中为每台填写）",
        }

    thread = threading.Thread(
        target=_push_worker,
        args=(loaded, targets),
        kwargs={"report": report},
        name="instrument-mock-push",
        daemon=True,
    )
    thread.start()
    return {"ok": True, "accepted": True, "message": "已开始推送", "targets": targets, "report": report}


def retry_failed(cfg: AgentConfig | None = None, *, confirm: bool = False) -> dict[str, Any]:
    snap = job_snapshot()
    failed = [
        str(it.get("instrument_id") or "")
        for it in (snap.get("items") or [])
        if it.get("status") == "error" and it.get("instrument_id")
    ]
    if not failed:
        return {"ok": False, "error": "nothing_to_retry", "message": "没有失败项"}
    return start_push(cfg, instrument_ids=failed, confirm=confirm)


def overview(cfg: AgentConfig | None = None) -> dict[str, Any]:
    loaded = cfg or load_config(None)
    iu = loaded.instrument_update
    persisted = load_push_state()
    instruments = probe_instruments(loaded)
    any_token = bool(iu.update_tokens) or any(row.get("token_set") for row in instruments)
    return {
        "ok": True,
        "enabled": iu.enabled,
        "share_path": iu.share_path,
        "username": iu.username,
        "password_set": bool(iu.password),
        "ftp_path_encoding": iu.ftp_path_encoding,
        "auto_push": iu.auto_push,
        "token_set": any_token,
        "global_token_set": False,
        "per_instrument_tokens": sorted(iu.update_tokens.keys()),
        "apply_after": iu.apply_after,
        "apply_before": iu.apply_before,
        "in_window": in_apply_window(datetime.now(), iu.apply_after, iu.apply_before),
        "job": job_snapshot(),
        "persisted": {
            "last_check_at": persisted.get("last_check_at") or "",
            "last_result": persisted.get("last_result") or "",
            "remote_version": persisted.get("remote_version") or "",
            "remote_build_id": persisted.get("remote_build_id") or "",
        },
        "instruments": instruments,
    }


def set_instrument_tokens(
    tokens: dict[str, str],
    *,
    cfg: AgentConfig | None = None,
    replace: bool = False,
) -> dict[str, Any]:
    """写入配置文件中的 per-instrument update_tokens。"""
    loaded = cfg or load_config(None)
    if not loaded.config_path:
        return {"ok": False, "error": "no_config", "message": "无配置文件路径"}
    from .config import save_instrument_update_tokens

    try:
        path = save_instrument_update_tokens(loaded, tokens, replace=replace)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": "save_failed", "message": str(exc)}
    # 重新加载以刷新内存对象
    refreshed = load_config(loaded.config_path)
    return {
        "ok": True,
        "message": "已保存仪器更新 Token",
        "path": str(path),
        "per_instrument_tokens": sorted(refreshed.instrument_update.update_tokens.keys()),
        "overview": overview(refreshed),
    }
