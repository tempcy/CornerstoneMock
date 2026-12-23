"""仪器侧整包软件更新：收包挂起、人工确认安装、进度窗口。"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

_SETUP_RE = re.compile(r"^CornerstoneMock-Setup-\d+\.\d+\.\d+-.+\.exe$", re.IGNORECASE)
_STATE_LOCK = threading.RLock()
_STATE: dict[str, Any] = {
    "phase": "idle",
    "ok": True,
    "message": "",
    "setup_name": "",
    "version": "",
    "build_id": "",
    "sha256": "",
    "setup_path": "",
    "started_at": "",
    "finished_at": "",
    "exit_code": None,
    "error": "",
    "progress": 0,
}


def _token_file_candidates() -> list[Path]:
    roots = [
        Path(os.environ.get("ProgramData") or r"C:\ProgramData") / "CornerstoneMock",
        Path(os.environ.get("APPDATA") or "") / "CornerstoneMock",
    ]
    return [r / "update-token.txt" for r in roots if str(r).strip()]


def _data_dir() -> Path:
    return Path(os.environ.get("ProgramData") or r"C:\ProgramData") / "CornerstoneMock"


def _pending_path() -> Path:
    return _data_dir() / "pending-update.json"


def _apply_status_path() -> Path:
    return _data_dir() / "update-apply-status.json"


def update_token_expected() -> str:
    """Prefer process env; fall back to ProgramData/APPDATA ``update-token.txt``."""
    env = (os.environ.get("CORNERSTONE_UPDATE_TOKEN") or "").strip()
    if env:
        return env
    for path in _token_file_candidates():
        try:
            if path.is_file():
                text = path.read_text(encoding="utf-8").strip()
                if text:
                    return text
        except OSError:
            continue
    return ""


def authorize_token(provided: str | None) -> bool:
    expected = update_token_expected()
    if not expected:
        return False
    return (provided or "").strip() == expected


def mask_update_token(token: str | None) -> str:
    text = (token or "").strip()
    if not text:
        return ""
    if len(text) <= 8:
        return "*" * len(text)
    return f"{text[:4]}…{text[-4:]}"


def _write_token_file(token: str) -> Path:
    path = _data_dir() / "update-token.txt"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(token + "\n", encoding="utf-8")
    return path


def _find_nssm() -> Path | None:
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "CornerstoneMock" / "tools" / "nssm.exe",
        Path(r"C:\Program Files\CornerstoneMock\tools\nssm.exe"),
    ]
    for path in candidates:
        if path.is_file():
            return path
    return None


def _persist_token_to_nssm(token: str) -> tuple[bool, str]:
    """Update NSSM AppEnvironmentExtra without restarting the service."""
    nssm = _find_nssm()
    if nssm is None:
        return False, "未找到 nssm.exe"
    try:
        completed = subprocess.run(
            [str(nssm), "get", "CornerstoneBridge", "AppEnvironmentExtra"],
            check=False,
            capture_output=True,
            timeout=30,
        )
    except Exception as exc:  # noqa: BLE001
        return False, f"nssm get 失败: {exc}"
    raw = (completed.stdout or b"") + (completed.stderr or b"")
    # NSSM on Windows may emit UTF-16LE
    text = ""
    for enc in ("utf-16-le", "utf-8", "mbcs"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if not text:
        text = raw.decode("latin-1", errors="replace")
    if "Can't open service" in text or "Error" in text[:80]:
        text = ""
    vars_map: dict[str, str] = {}
    for line in text.replace("\x00", "").splitlines():
        t = line.strip()
        if not t or "=" not in t:
            continue
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", t):
            continue
        key, val = t.split("=", 1)
        if key == "CORNERSTONE_UPDATE_TOKEN":
            continue
        vars_map[key] = val
    vars_map["PYTHONUTF8"] = "1"
    vars_map["PYTHONIOENCODING"] = "utf-8"
    vars_map["CORNERSTONE_SERVICE_MODE"] = "1"
    vars_map["CORNERSTONE_UPDATE_TOKEN"] = token
    pairs = [f"{k}={v}" for k, v in vars_map.items()]
    try:
        set_completed = subprocess.run(
            [str(nssm), "set", "CornerstoneBridge", "AppEnvironmentExtra", *pairs],
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
    except Exception as exc:  # noqa: BLE001
        return False, f"nssm set 失败: {exc}"
    if set_completed.returncode != 0:
        err = (set_completed.stderr or set_completed.stdout or "").strip()
        return False, err or f"nssm set exit={set_completed.returncode}"
    return True, "NSSM 环境已更新（下次服务启动生效；当前进程已即时生效）"


def get_update_token(*, reveal: bool = False) -> dict[str, Any]:
    token = update_token_expected()
    out: dict[str, Any] = {
        "ok": True,
        "tokenConfigured": bool(token),
        "token_length": len(token),
        "token_masked": mask_update_token(token),
    }
    if reveal:
        out["token"] = token
    return out


def set_update_token(token: str, *, restart_service: bool = False) -> dict[str, Any]:
    """写入本机 Token（文件 + 当前进程环境 + 尽量同步 NSSM）。默认不重启服务。"""
    text = (token or "").strip()
    if not text:
        return {"ok": False, "error": "empty", "message": "Token 不能为空"}
    if len(text) < 8:
        return {"ok": False, "error": "too_short", "message": "Token 太短（至少 8 字符）"}
    try:
        _write_token_file(text)
    except OSError as exc:
        return {"ok": False, "error": "io", "message": f"写 update-token.txt 失败: {exc}"}
    os.environ["CORNERSTONE_UPDATE_TOKEN"] = text
    nssm_ok, nssm_msg = _persist_token_to_nssm(text)
    restarted = False
    if restart_service:
        try:
            subprocess.run(
                ["powershell", "-NoProfile", "-Command", "Restart-Service CornerstoneBridge -Force"],
                check=False,
                capture_output=True,
                text=True,
                timeout=120,
            )
            restarted = True
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": True,
                "tokenConfigured": True,
                "token_masked": mask_update_token(text),
                "nssm_ok": nssm_ok,
                "message": f"Token 已写入，但重启服务失败: {exc}",
                "nssm_message": nssm_msg,
                "restarted": False,
            }
    return {
        "ok": True,
        "tokenConfigured": True,
        "token_masked": mask_update_token(text),
        "token_length": len(text),
        "nssm_ok": nssm_ok,
        "nssm_message": nssm_msg,
        "restarted": restarted,
        "message": "Token 已更新"
        + ("；服务已重启" if restarted else "（当前进程即时生效，未重启服务）"),
    }


def generate_update_token() -> str:
    import secrets

    return secrets.token_urlsafe(18)


def safe_setup_name(name: str) -> str:
    text = (name or "").strip().replace("\\", "/").split("/")[-1]
    if not _SETUP_RE.match(text):
        raise ValueError(f"非法安装包名: {name}")
    return text


def local_mock_version() -> dict[str, str]:
    """尽量从安装目录 build-info / 包版本读取。"""
    out = {"version": "", "build_id": "", "product": "CornerstoneMock"}
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "CornerstoneMock" / "build-info.json",
        Path(r"C:\Program Files\CornerstoneMock\build-info.json"),
    ]
    for path in candidates:
        try:
            if not path.is_file():
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            out["version"] = str(data.get("version") or "").strip()
            out["build_id"] = str(data.get("build_id") or "").strip()
            if out["version"]:
                return out
        except (OSError, json.JSONDecodeError):
            continue
    try:
        from cornerstone_bridge import __version__ as ver

        out["version"] = str(ver or "").strip()
    except Exception:  # noqa: BLE001
        pass
    return out


def _set_state(**kwargs: Any) -> None:
    with _STATE_LOCK:
        _STATE.update(kwargs)


def _stage_dir() -> Path:
    base = Path(os.environ.get("TEMP") or os.environ.get("TMP") or ".") / "CornerstoneMockUpdate"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _write_pending(meta: dict[str, Any]) -> None:
    path = _pending_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _clear_pending() -> None:
    try:
        _pending_path().unlink(missing_ok=True)
    except OSError:
        pass


def _load_pending() -> dict[str, Any] | None:
    path = _pending_path()
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(data, dict):
        return None
    setup = Path(str(data.get("setup_path") or ""))
    if not setup.is_file():
        return None
    return data


def _merge_apply_status() -> None:
    """安装脚本在服务停掉后写状态文件；Bridge 重启后合并。"""
    path = _apply_status_path()
    if not path.is_file():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    if not isinstance(data, dict):
        return
    phase = str(data.get("phase") or "").strip()
    if phase not in ("done", "error", "installing"):
        return
    with _STATE_LOCK:
        cur = str(_STATE.get("phase") or "")
        if cur in ("receiving", "pending") and phase == "installing":
            # 安装已开始且本进程可能即将退出
            pass
        _STATE.update(
            {
                "phase": phase,
                "ok": bool(data.get("ok", phase == "done")),
                "message": str(data.get("message") or ""),
                "exit_code": data.get("exit_code"),
                "error": "" if phase == "done" else str(data.get("message") or ""),
                "finished_at": str(data.get("updated_at") or "") if phase in ("done", "error") else "",
                "setup_name": str(data.get("setup_name") or _STATE.get("setup_name") or ""),
            }
        )
    if phase in ("done", "error"):
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
        if phase == "done":
            _clear_pending()


def _restore_pending_into_state() -> None:
    with _STATE_LOCK:
        phase = str(_STATE.get("phase") or "")
        if phase not in ("", "idle", "done", "error"):
            return
    pending = _load_pending()
    if not pending:
        return
    _set_state(
        phase="pending",
        ok=True,
        message="已有待安装整包，请在 Bridge 控制台确认安装",
        setup_name=str(pending.get("setup_name") or ""),
        version=str(pending.get("version") or ""),
        build_id=str(pending.get("build_id") or ""),
        sha256=str(pending.get("sha256") or ""),
        setup_path=str(pending.get("setup_path") or ""),
        started_at="",
        finished_at="",
        exit_code=None,
        error="",
        progress=0,
    )


def snapshot() -> dict[str, Any]:
    _merge_apply_status()
    _restore_pending_into_state()
    with _STATE_LOCK:
        st = dict(_STATE)
    st["local"] = local_mock_version()
    tok = update_token_expected()
    st["tokenConfigured"] = bool(tok)
    st["token_masked"] = mask_update_token(tok)
    st["token_length"] = len(tok)
    st["pending"] = st.get("phase") == "pending"
    return st


def _find_update_apply_script() -> Path | None:
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "CornerstoneMock"
        / "scripts"
        / "update-apply.ps1",
        Path(r"C:\Program Files\CornerstoneMock\scripts\update-apply.ps1"),
    ]
    # Dev / repo checkout
    here = Path(__file__).resolve()
    repo_script = here.parents[3] / "installer" / "scripts" / "update-apply.ps1"
    candidates.append(repo_script)
    for path in candidates:
        if path.is_file():
            return path
    return None


def _stage_update_apply_script(script: Path) -> Path:
    """复制到 TEMP，避免安装覆盖 Program Files 内正在执行的脚本。"""
    import shutil
    import tempfile

    folder = Path(tempfile.gettempdir()) / "CornerstoneMockUpdate"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / "update-apply.ps1"
    shutil.copy2(script, dest)
    return dest


def _spawn_update_apply(*, script: Path, setup_path: Path, status_file: Path) -> None:
    """用 cmd start 脱离当前进程；调用方应在交互会话中执行（勿在 Session 0 服务里弹窗）。"""
    subprocess.Popen(
        [
            "cmd.exe",
            "/c",
            "start",
            "",
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(script),
            "-SetupExe",
            str(setup_path),
            "-StatusFile",
            str(status_file),
        ],
        close_fds=True,
    )


def _close_ui_processes() -> None:
    names = (
        "cornerstone-bridge-ui.exe",
        "CornerstoneQueue.exe",
        "cornerstone-queue.exe",
        "cornerstone-cli.exe",
    )
    for name in names:
        try:
            subprocess.run(
                ["taskkill", "/IM", name, "/F"],
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
        except Exception:  # noqa: BLE001
            pass


def _stop_services() -> None:
    for name in ("CornerstoneBridge", "CornerstoneWeb"):
        try:
            subprocess.run(
                ["sc.exe", "stop", name],
                check=False,
                capture_output=True,
                text=True,
                timeout=60,
            )
        except Exception:  # noqa: BLE001
            pass
    time.sleep(2)


def _start_services() -> None:
    for name in ("CornerstoneBridge", "CornerstoneWeb"):
        try:
            subprocess.run(
                ["sc.exe", "start", name],
                check=False,
                capture_output=True,
                text=True,
                timeout=60,
            )
        except Exception:  # noqa: BLE001
            pass


def _run_installer_interactive(setup: Path) -> int:
    """Fallback when update-apply.ps1 is missing: 完整安装向导（人工点按钮）。"""
    _close_ui_processes()
    _stop_services()
    completed = subprocess.run([str(setup)], check=False)
    return int(completed.returncode)


def _install_fallback_worker(setup: Path, *, version: str, build_id: str, digest: str) -> None:
    _set_state(
        phase="installing",
        message="正在打开安装向导（内置回退）",
        started_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        finished_at="",
        exit_code=None,
        error="",
        ok=True,
        progress=10,
    )
    try:
        code = _run_installer_interactive(setup)
        if code != 0:
            _start_services()
            _set_state(
                phase="error",
                ok=False,
                exit_code=code,
                error=f"安装程序退出码 {code}",
                message=f"安装失败（退出码 {code}）",
                finished_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                progress=100,
            )
            return
        _start_services()
        _clear_pending()
        _set_state(
            phase="done",
            ok=True,
            exit_code=0,
            message=f"安装完成 {version} {build_id}".strip(),
            finished_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            version=version,
            build_id=build_id,
            sha256=digest,
            progress=100,
        )
    except Exception as exc:  # noqa: BLE001
        _start_services()
        _set_state(
            phase="error",
            ok=False,
            error=str(exc),
            message=f"安装异常: {exc}",
            finished_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            progress=100,
        )


def accept_upload(
    body: bytes,
    *,
    setup_name: str,
    sha256_hex: str,
    version: str = "",
    build_id: str = "",
) -> dict[str, Any]:
    """校验并落盘，进入 pending（不自动安装）。忙则拒绝。"""
    with _STATE_LOCK:
        if _STATE.get("phase") in ("receiving", "installing"):
            return {"ok": False, "error": "busy", "message": "已有更新任务进行中", "status": snapshot()}

    try:
        name = safe_setup_name(setup_name)
    except ValueError as exc:
        return {"ok": False, "error": "bad_name", "message": str(exc)}

    expect = (sha256_hex or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", expect or ""):
        return {"ok": False, "error": "bad_sha", "message": "需要 64 位小写 sha256"}

    if not body:
        return {"ok": False, "error": "empty", "message": "安装包正文为空"}

    digest = hashlib.sha256(body).hexdigest()
    if digest != expect:
        return {
            "ok": False,
            "error": "sha_mismatch",
            "message": f"sha256 不匹配: got {digest[:12]}… want {expect[:12]}…",
        }

    dest = _stage_dir() / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    ver = (version or "").strip()
    bid = (build_id or "").strip()
    _set_state(
        phase="receiving",
        ok=True,
        message="正在落盘",
        setup_name=name,
        version=ver,
        build_id=bid,
        sha256=digest,
        setup_path=str(dest),
        error="",
        exit_code=None,
        finished_at="",
        progress=0,
    )
    try:
        dest.write_bytes(body)
        if _sha256_file(dest) != digest:
            dest.unlink(missing_ok=True)
            _set_state(phase="error", ok=False, error="staged_sha_mismatch", message="落盘后校验失败")
            return {"ok": False, "error": "staged_sha_mismatch", "message": "落盘后校验失败"}
    except OSError as exc:
        _set_state(phase="error", ok=False, error=str(exc), message=f"写盘失败: {exc}")
        return {"ok": False, "error": "io", "message": str(exc)}

    meta = {
        "setup_name": name,
        "setup_path": str(dest),
        "sha256": digest,
        "version": ver,
        "build_id": bid,
        "received_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    try:
        _write_pending(meta)
    except OSError as exc:
        _set_state(phase="error", ok=False, error=str(exc), message=f"写 pending 失败: {exc}")
        return {"ok": False, "error": "io", "message": str(exc)}

    _set_state(
        phase="pending",
        ok=True,
        message="已收包，等待 Bridge 控制台确认安装",
        setup_name=name,
        version=ver,
        build_id=bid,
        sha256=digest,
        setup_path=str(dest),
        progress=0,
    )
    return {
        "ok": True,
        "accepted": True,
        "pending": True,
        "message": "已接受安装包，等待仪器侧人工确认安装",
        "status": snapshot(),
    }


def dismiss_pending() -> dict[str, Any]:
    """清除待安装包（不删安装包文件也可；清除标记即可）。"""
    with _STATE_LOCK:
        if _STATE.get("phase") == "installing":
            return {"ok": False, "error": "busy", "message": "正在安装，无法取消", "status": snapshot()}
    pending = _load_pending()
    setup_path = ""
    if pending:
        setup_path = str(pending.get("setup_path") or "")
    _clear_pending()
    if setup_path:
        try:
            Path(setup_path).unlink(missing_ok=True)
        except OSError:
            pass
    _set_state(
        phase="idle",
        ok=True,
        message="已取消待安装包",
        setup_name="",
        version="",
        build_id="",
        sha256="",
        setup_path="",
        error="",
        exit_code=None,
        progress=0,
    )
    return {"ok": True, "message": "已取消", "status": snapshot()}


def confirm_install(*, client_spawn: bool = False) -> dict[str, Any]:
    """人工确认安装。

    ``client_spawn=True``：只认领 pending 并返回脚本路径，由 Bridge 控制台在
    **交互桌面会话**里拉起进度窗（避免服务 LocalSystem/Session0 弹窗不可见、MsgBox 挂死）。
    """
    _merge_apply_status()
    _restore_pending_into_state()

    script = _find_update_apply_script()
    status_file = _apply_status_path()

    with _STATE_LOCK:
        if _STATE.get("phase") == "installing":
            return {"ok": False, "error": "busy", "message": "已有安装进行中", "status": snapshot()}
        if _STATE.get("phase") != "pending":
            return {
                "ok": False,
                "error": "no_pending",
                "message": "没有待安装的整包（请先由 Agent 推送）",
                "status": snapshot(),
            }
        setup_path = Path(str(_STATE.get("setup_path") or ""))
        version = str(_STATE.get("version") or "")
        build_id = str(_STATE.get("build_id") or "")
        digest = str(_STATE.get("sha256") or "")
        setup_name = str(_STATE.get("setup_name") or "")
        if not setup_path.is_file():
            # 仍在锁内标记，避免并发再认领
            pass
        else:
            # 原子认领，防止双击/双请求拉起两个 Setup
            _STATE.update(
                {
                    "phase": "installing",
                    "ok": True,
                    "message": "已确认安装，正在准备进度窗口",
                    "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    "finished_at": "",
                    "exit_code": None,
                    "error": "",
                    "progress": 5,
                    "setup_name": setup_name,
                }
            )

    if not setup_path.is_file():
        _clear_pending()
        _set_state(phase="error", ok=False, message="待安装文件已丢失", error="missing_setup")
        return {"ok": False, "error": "missing_setup", "message": "待安装文件已丢失", "status": snapshot()}

    try:
        status_file.parent.mkdir(parents=True, exist_ok=True)
        if status_file.is_file():
            status_file.unlink()
    except OSError:
        pass

    # 控制台交互会话：只返回 setup 路径，由 UI 直接 Start-Process（同桌面可见）
    if client_spawn:
        _clear_pending()
        _set_state(
            phase="installing",
            ok=True,
            message="已确认：请在安装向导中完成升级",
            progress=10,
            setup_name=setup_name,
            setup_path=str(setup_path),
        )
        return {
            "ok": True,
            "accepted": True,
            "client_spawn": True,
            "setup_path": str(setup_path),
            "setup_name": setup_name,
            "version": version,
            "build_id": build_id,
            "status_file": str(status_file),
            "message": "请在本机安装向导中按提示：先卸载旧版再安装（当前用户配置保留）",
            "status": snapshot(),
        }

    if script is None:
        thread = threading.Thread(
            target=_install_fallback_worker,
            args=(setup_path,),
            kwargs={"version": version, "build_id": build_id, "digest": digest},
            name="cornerstone-mock-software-update-fallback",
            daemon=True,
        )
        thread.start()
        return {
            "ok": True,
            "accepted": True,
            "client_spawn": False,
            "message": "未找到 update-apply.ps1，已用内置回退打开安装向导",
            "status": snapshot(),
        }

    try:
        staged = _stage_update_apply_script(script)
    except OSError as exc:
        _set_state(phase="pending", ok=False, error=str(exc), message=f"暂存安装脚本失败: {exc}")
        return {"ok": False, "error": "stage_failed", "message": str(exc), "status": snapshot()}

    try:
        _spawn_update_apply(script=staged, setup_path=setup_path, status_file=status_file)
    except Exception as exc:  # noqa: BLE001
        _set_state(phase="pending", ok=False, error=str(exc), message=f"启动安装脚本失败: {exc}")
        return {"ok": False, "error": "spawn_failed", "message": str(exc), "status": snapshot()}

    return {
        "ok": True,
        "accepted": True,
        "client_spawn": False,
        "setup_path": str(setup_path),
        "script_path": str(staged),
        "status_file": str(status_file),
        "setup_name": setup_name,
        "version": version,
        "build_id": build_id,
        "message": "已启动安装（服务端拉起；推荐用控制台确认以便显示向导）",
        "status": snapshot(),
    }
