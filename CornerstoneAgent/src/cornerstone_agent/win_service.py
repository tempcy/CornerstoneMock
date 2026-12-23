"""Windows 服务查询与启停。控制台与更新器共用，不依赖 Qt。"""

from __future__ import annotations

import subprocess
import sys
import time
from typing import Any

AGENT_SERVICE_NAME = "CornerstoneAgent"

# Interactive Users：查询 + 启停（控制台登录会话即可操作，不必每次 UAC）
_SERVICE_SDDL = (
    "D:(A;;CCLCSWRPWPDTLOCRRC;;;SY)"
    "(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;BA)"
    "(A;;CCLCSWRPWPDTLOCRRC;;;IU)"
    "(A;;CCLCSWLOCRRC;;;SU)"
    "S:(AU;FA;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;WD)"
)


def _hidden_subprocess_kwargs() -> dict[str, Any]:
    if sys.platform != "win32":
        return {}
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if flags:
        return {"creationflags": flags}
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 0
    return {"startupinfo": startup}


def _run_hidden(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        **_hidden_subprocess_kwargs(),
    )


def is_user_admin() -> bool:
    if sys.platform != "win32":
        return True
    import ctypes

    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def _detail_text(result: subprocess.CompletedProcess[str], fallback: str) -> str:
    return (result.stderr or result.stdout or fallback).strip()


def _looks_access_denied(detail: str, returncode: int) -> bool:
    if returncode in (2, 5):
        return True
    text = detail or ""
    low = text.lower()
    needles = (
        "access is denied",
        "access denied",
        "privilege",
        "拒绝访问",
        "没有权限",
        "权限不够",
        "拒绝",
    )
    return any(n in text or n in low for n in needles)


def _friendly_denied(detail: str) -> str:
    base = "没有权限启停 Agent 服务。"
    if is_user_admin():
        return f"{base}请确认服务「{AGENT_SERVICE_NAME}」仍存在。原始信息：{detail}".strip()
    return (
        f"{base}控制台通常以普通权限运行；安装时应给交互用户启停权限。"
        f"可右键「以管理员身份运行」控制台后再试，或重新运行安装修复服务权限。"
        f"原始信息：{detail}"
    ).strip()


def _run_elevated_cmd(command: str, *, timeout_s: float = 120.0) -> tuple[bool, str]:
    """UAC 提权执行一条 cmd。用于 ACL 尚未修好时的回退。"""
    if sys.platform != "win32":
        return False, "仅 Windows 支持提权启停服务"
    import ctypes
    from ctypes import wintypes

    SEE_MASK_NOCLOSEPROCESS = 0x00000040
    SW_HIDE = 0

    class SHELLEXECUTEINFOW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("fMask", wintypes.ULONG),
            ("hwnd", wintypes.HWND),
            ("lpVerb", wintypes.LPCWSTR),
            ("lpFile", wintypes.LPCWSTR),
            ("lpParameters", wintypes.LPCWSTR),
            ("lpDirectory", wintypes.LPCWSTR),
            ("nShow", ctypes.c_int),
            ("hInstApp", wintypes.HINSTANCE),
            ("lpIDList", ctypes.c_void_p),
            ("lpClass", wintypes.LPCWSTR),
            ("hKeyClass", wintypes.HKEY),
            ("dwHotKey", wintypes.DWORD),
            ("hIcon", wintypes.HANDLE),
            ("hProcess", wintypes.HANDLE),
        ]

    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(SHELLEXECUTEINFOW)
    info.fMask = SEE_MASK_NOCLOSEPROCESS
    info.hwnd = None
    info.lpVerb = "runas"
    info.lpFile = "cmd.exe"
    info.lpParameters = f"/c {command}"
    info.lpDirectory = None
    info.nShow = SW_HIDE
    ok = ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(info))
    if not ok:
        err = ctypes.GetLastError()
        if err in (1223, 0x4C7):  # ERROR_CANCELLED
            return False, "已取消管理员提权，未能启停服务。"
        return False, f"无法请求管理员提权（WinError {err}）。"
    handle = info.hProcess
    if not handle:
        return False, "提权进程未返回句柄。"
    try:
        deadline = time.time() + max(5.0, float(timeout_s))
        while time.time() < deadline:
            wait = ctypes.windll.kernel32.WaitForSingleObject(handle, 500)
            if wait == 0:  # WAIT_OBJECT_0
                code = wintypes.DWORD(0)
                ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
                if int(code.value) == 0:
                    return True, ""
                return False, f"提权启停失败（exit {int(code.value)}）。"
            if wait != 0x102:  # WAIT_TIMEOUT
                return False, f"等待提权进程失败（wait {wait}）。"
        return False, "提权启停超时。"
    finally:
        ctypes.windll.kernel32.CloseHandle(handle)


def ensure_interactive_service_rights(service_name: str = AGENT_SERVICE_NAME) -> tuple[bool, str]:
    """给交互用户启停权限。需管理员；安装脚本与控制台提权回退可调用。"""
    if sys.platform != "win32":
        return False, "仅 Windows 支持"
    result = _run_hidden(["sc", "sdset", service_name, _SERVICE_SDDL])
    if result.returncode == 0:
        return True, ""
    return False, _detail_text(result, "设置服务权限失败")


def windows_service_snapshot(service_name: str = AGENT_SERVICE_NAME) -> dict[str, Any]:
    """``state`` 为 running / stopped / pending；未安装时 ``installed`` 为 false。"""
    snap: dict[str, Any] = {
        "name": service_name,
        "supported": sys.platform == "win32",
        "installed": False,
        "state": None,
        "start_type": "",
    }
    if sys.platform != "win32":
        return snap
    queried = _run_hidden(["sc", "query", service_name])
    if queried.returncode != 0:
        return snap
    snap["installed"] = True
    for line in queried.stdout.splitlines():
        if "STATE" not in line:
            continue
        upper = line.upper()
        if "RUNNING" in upper:
            snap["state"] = "running"
        elif "STOPPED" in upper:
            snap["state"] = "stopped"
        else:
            snap["state"] = "pending"
        break
    config = _run_hidden(["sc", "qc", service_name])
    if config.returncode == 0:
        for line in config.stdout.splitlines():
            if "START_TYPE" not in line:
                continue
            upper = line.upper()
            if "AUTO_START" in upper:
                snap["start_type"] = "auto"
            elif "DEMAND_START" in upper:
                snap["start_type"] = "manual"
            elif "DISABLED" in upper:
                snap["start_type"] = "disabled"
            break
    return snap


def windows_service_state(service_name: str = AGENT_SERVICE_NAME) -> str | None:
    return windows_service_snapshot(service_name).get("state")


def _wait_state(service_name: str, want: str, *, timeout_s: float = 45.0) -> bool:
    deadline = time.time() + max(1.0, float(timeout_s))
    while time.time() < deadline:
        if windows_service_state(service_name) == want:
            return True
        time.sleep(0.4)
    return windows_service_state(service_name) == want


def _control(service_name: str, action: str) -> tuple[bool, str]:
    """action: start | stop。先普通权限，拒绝访问时再 UAC 提权一次。"""
    assert action in ("start", "stop")
    want = "running" if action == "start" else "stopped"
    result = _run_hidden(["net", action, service_name])
    if result.returncode == 0 or _wait_state(service_name, want, timeout_s=8.0):
        return True, ""
    detail = _detail_text(result, f"{action} 失败")
    if _looks_access_denied(detail, result.returncode) and not is_user_admin():
        ok, elev_err = _run_elevated_cmd(f"net {action} {service_name}")
        if ok or _wait_state(service_name, want, timeout_s=20.0):
            # 提权成功后顺带修好 ACL，下次控制台不必再弹 UAC
            ensure_interactive_service_rights(service_name)
            return True, ""
        if elev_err:
            return False, elev_err
        return False, _friendly_denied(detail)
    if _looks_access_denied(detail, result.returncode):
        return False, _friendly_denied(detail)
    return False, detail


def windows_service_stop(service_name: str = AGENT_SERVICE_NAME) -> tuple[bool, str]:
    state = windows_service_state(service_name)
    if state is None:
        return False, f"未找到 Windows 服务「{service_name}」。"
    if state == "stopped":
        return True, ""
    return _control(service_name, "stop")


def windows_service_start(service_name: str = AGENT_SERVICE_NAME) -> tuple[bool, str]:
    state = windows_service_state(service_name)
    if state is None:
        return False, f"未找到 Windows 服务「{service_name}」。"
    if state == "running":
        return True, ""
    return _control(service_name, "start")


def windows_service_restart(service_name: str = AGENT_SERVICE_NAME) -> tuple[bool, str]:
    state = windows_service_state(service_name)
    if state is None:
        return False, f"未找到 Windows 服务「{service_name}」。"
    if state == "running":
        # 一次提权完成停+启，避免弹两次 UAC
        result = _run_hidden(["net", "stop", service_name])
        if result.returncode != 0 and not _wait_state(service_name, "stopped", timeout_s=8.0):
            detail = _detail_text(result, "停止失败")
            if _looks_access_denied(detail, result.returncode) and not is_user_admin():
                ok, elev_err = _run_elevated_cmd(
                    f"net stop {service_name} && net start {service_name}"
                )
                if ok or _wait_state(service_name, "running", timeout_s=30.0):
                    ensure_interactive_service_rights(service_name)
                    return True, ""
                return False, elev_err or _friendly_denied(detail)
            if _looks_access_denied(detail, result.returncode):
                return False, _friendly_denied(detail)
            return False, detail
        if not _wait_state(service_name, "stopped", timeout_s=30.0):
            return False, "停止服务超时。"
    return windows_service_start(service_name)
