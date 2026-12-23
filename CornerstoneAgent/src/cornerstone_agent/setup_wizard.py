"""首次配置向导：本机监听端口的防火墙，以及仪器 Bridge 连通测试。"""

from __future__ import annotations

import os
import socket
import subprocess
from typing import Any, Callable

from .bridge_client import BridgeClient, extract_bridge_version
from .config import _require_http_url

_NO_WINDOW = 0x08000000


def rule_name(port: int) -> str:
    return f"CornerstoneAgent TCP {int(port)}"


def _valid_port(raw: Any) -> int:
    try:
        port = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("端口必须是整数") from exc
    if port < 1 or port > 65535:
        raise ValueError("端口须在 1–65535")
    return port


def local_ipv4() -> list[str]:
    """本机可用于被其他电脑访问的 IPv4，不含回环。"""
    found: list[str] = []

    def add(ip: str) -> None:
        text = (ip or "").strip()
        if not text or text.startswith("127.") or text in found:
            return
        found.append(text)

    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("10.255.255.255", 1))
            add(sock.getsockname()[0])
        finally:
            sock.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET, socket.SOCK_STREAM):
            add(info[4][0])
    except OSError:
        pass
    return found


def _decode(data: bytes | str | None) -> str:
    if data is None:
        return ""
    if isinstance(data, str):
        return data
    for enc in ("utf-8", "gbk", "mbcs"):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", "replace")


def _run_netsh(args: list[str], run: Callable | None = None) -> tuple[int, str]:
    runner = run or subprocess.run
    kwargs: dict[str, Any] = {
        "args": args,
        "capture_output": True,
        "timeout": 20,
    }
    if os.name == "nt":
        kwargs["creationflags"] = _NO_WINDOW
    try:
        proc = runner(**kwargs)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 1, str(exc)
    code = int(getattr(proc, "returncode", 1) or 0)
    text = _decode(getattr(proc, "stdout", b"")) + _decode(getattr(proc, "stderr", b""))
    return code, text


def _is_admin() -> bool:
    if os.name != "nt":
        return False
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def _rule_enabled(text: str) -> bool:
    for line in text.splitlines():
        lowered = line.lower()
        if "enabled" in lowered or "已启用" in line:
            return "yes" in lowered or "是" in line
    return False


def describe_firewall(port: int, *, run: Callable | None = None) -> dict[str, Any]:
    port = _valid_port(port)
    name = rule_name(port)
    if os.name != "nt":
        return {
            "ok": True,
            "supported": False,
            "present": False,
            "enabled": False,
            "name": name,
            "port": port,
            "message": "当前系统不使用 Windows 防火墙",
        }
    code, text = _run_netsh(
        ["netsh", "advfirewall", "firewall", "show", "rule", f"name={name}"],
        run=run,
    )
    present = code == 0 and name in text
    enabled = present and _rule_enabled(text)
    if enabled:
        message = f"防火墙已放行 TCP {port}"
    elif present:
        message = f"防火墙规则已存在但未启用：{name}"
    else:
        message = f"防火墙尚未放行 TCP {port}"
    return {
        "ok": True,
        "supported": True,
        "present": present,
        "enabled": enabled,
        "name": name,
        "port": port,
        "message": message,
    }


def open_listen_firewall(port: int, *, run: Callable | None = None) -> dict[str, Any]:
    """为本机入站 TCP 端口添加允许规则。已放行时不再重复添加。"""
    current = describe_firewall(port, run=run)
    if not current.get("supported"):
        return {**current, "ok": False}
    if current.get("enabled"):
        return current
    if not _is_admin():
        return {
            **current,
            "ok": False,
            "message": "需要以管理员身份运行 Agent，才能开通防火墙",
        }
    name = current["name"]
    code, text = _run_netsh(
        [
            "netsh",
            "advfirewall",
            "firewall",
            "add",
            "rule",
            f"name={name}",
            "dir=in",
            "action=allow",
            "protocol=TCP",
            f"localport={port}",
            "profile=any",
        ],
        run=run,
    )
    if code != 0:
        detail = " ".join(text.split())[:240] or "netsh 失败"
        return {**current, "ok": False, "message": f"开通防火墙失败：{detail}"}
    opened = describe_firewall(port, run=run)
    opened["message"] = f"已放行入站 TCP {port}"
    return opened


def network_snapshot(*, listen_host: str, listen_port: int) -> dict[str, Any]:
    port = _valid_port(listen_port)
    return {
        "ok": True,
        "addresses": local_ipv4(),
        "listen_host": (listen_host or "127.0.0.1").strip() or "127.0.0.1",
        "listen_port": port,
        "firewall": describe_firewall(port),
    }


def probe_bridge(url: str, *, timeout_s: float = 5.0) -> dict[str, Any]:
    cleaned = _require_http_url(url, "bridge_url")
    timeout = min(15.0, max(1.0, float(timeout_s)))
    client = BridgeClient(cleaned, timeout_s=timeout)
    reachable, status = client.probe_status()
    version = extract_bridge_version(status)
    if reachable:
        message = "已连通" + (f" · Bridge {version}" if version else "")
    else:
        message = "无法连接该 Bridge"
    return {
        "ok": True,
        "bridge_url": cleaned,
        "bridge_reachable": reachable,
        "bridge_version": version,
        "message": message,
    }
