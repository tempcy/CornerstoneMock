"""自动更新：UNC/本地、HTTP(S) 或 FTP；比较版本、校验、静默安装。

不覆盖 %APPDATA% 下的配置与 SQLite。HTTP/FTP 直连（忽略系统代理），用于群晖等禁 445 场景。
FTP 中文路径按配置 ``ftp_path_encoding``（默认 gbk）处理。
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from ftplib import FTP, error_perm
from pathlib import Path
from typing import Any, Callable

from .config import AgentConfig, UpdateConfig
from .win_service import AGENT_SERVICE_NAME, windows_service_start, windows_service_stop

PRODUCT = "CornerstoneAgent"
HTTP_TIMEOUT_S = 30.0
FTP_TIMEOUT_S = 30.0


@dataclass(frozen=True)
class LocalBuild:
    version: str
    build_id: str = ""


@dataclass(frozen=True)
class RemoteRelease:
    version: str
    build_id: str = ""
    setup: str = ""
    sha256: str = ""
    min_version: str = ""
    released_at: str = ""
    notes: str = ""
    product: str = PRODUCT


def app_data_dir() -> Path:
    custom = (os.environ.get("CORNERSTONE_AGENT_HOME") or "").strip()
    if custom:
        return Path(custom)
    if sys.platform == "win32":
        root = (os.environ.get("APPDATA") or "").strip() or str(Path.home() / "AppData" / "Roaming")
        return Path(root) / "CornerstoneAgent"
    return Path.home() / ".cornerstone-agent"


def update_log_path() -> Path:
    return app_data_dir() / "logs" / "update.log"


def update_state_path() -> Path:
    return app_data_dir() / "update-state.json"


def parse_semver(value: str) -> tuple[int, int, int]:
    text = (value or "").strip().lstrip("vV")
    parts = text.split(".")
    nums: list[int] = []
    for part in parts[:3]:
        digits = []
        for ch in part:
            if ch.isdigit():
                digits.append(ch)
            else:
                break
        nums.append(int("".join(digits) or "0"))
    while len(nums) < 3:
        nums.append(0)
    return nums[0], nums[1], nums[2]


def release_is_newer(local: LocalBuild, remote_version: str, remote_build: str) -> bool:
    local_ver = parse_semver(local.version)
    remote_ver = parse_semver(remote_version)
    if remote_ver != local_ver:
        return remote_ver > local_ver
    left = (local.build_id or "").strip()
    right = (remote_build or "").strip()
    if not left or not right or left == right:
        return False
    return right > left


def below_min_version(local_version: str, min_version: str) -> bool:
    floor = (min_version or "").strip()
    if not floor:
        return False
    return parse_semver(local_version) < parse_semver(floor)


def in_apply_window(now: datetime, apply_after: str, apply_before: str) -> bool:
    start_text = (apply_after or "").strip()
    end_text = (apply_before or "").strip()
    if not start_text and not end_text:
        return True

    def _minutes(text: str, default: int) -> int:
        if not text:
            return default
        hour, minute = text.split(":")
        return int(hour) * 60 + int(minute)

    start = _minutes(start_text, 0)
    end = _minutes(end_text, 24 * 60)
    if start == end:
        return True
    current = now.hour * 60 + now.minute
    if start < end:
        return start <= current < end
    return current >= start or current < end


def normalize_sha256(text: str) -> str:
    token = (text or "").strip().split()
    if not token:
        return ""
    digest = token[0].strip().lower()
    if len(digest) == 64 and all(ch in "0123456789abcdef" for ch in digest):
        return digest
    return ""


def safe_setup_name(name: str) -> str:
    base = (name or "").replace("\\", "/").split("/")[-1].strip()
    if not base.lower().endswith(".exe"):
        raise ValueError("setup 必须是 .exe 文件名")
    if base in {".", ".."} or ".." in base:
        raise ValueError("非法安装包文件名")
    return base


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_expected_sha(release_sha: str, sidecar_path: Path | None) -> tuple[str, str]:
    """返回 (期望摘要, 错误)。两边都有时必须一致，以 latest.json 为准。"""
    from_json = normalize_sha256(release_sha)
    from_file = ""
    if sidecar_path is not None and sidecar_path.is_file():
        try:
            from_file = normalize_sha256(sidecar_path.read_text(encoding="utf-8"))
        except OSError as exc:
            return "", f"无法读取 sha256 文件: {exc}"
    if from_json and from_file and from_json != from_file:
        return "", "latest.json 与旁路 .sha256 不一致"
    if from_json:
        return from_json, ""
    if from_file:
        return from_file, ""
    return "", "缺少 sha256"


def parse_release(data: dict[str, Any]) -> tuple[RemoteRelease | None, str]:
    if not isinstance(data, dict):
        return None, "latest.json 根节点必须是对象"
    product = str(data.get("product") or "").strip()
    if product != PRODUCT:
        return None, f"product 不是 {PRODUCT}"
    version = str(data.get("version") or "").strip()
    # Canonical key is ``setup``; accept ``setup_name`` as alias for hand-authored manifests.
    setup = str(data.get("setup") or data.get("setup_name") or "").strip()
    if not version or not setup:
        return None, "latest.json 缺少 version 或 setup"
    try:
        setup_name = safe_setup_name(setup)
    except ValueError as exc:
        return None, str(exc)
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


def decide_update(local: LocalBuild, remote: RemoteRelease | None, *, remote_error: str = "") -> dict[str, Any]:
    base = {
        "ok": remote is not None and not remote_error,
        "action": "unavailable",
        "message": remote_error or "没有可用的发布信息",
        "local_version": local.version,
        "local_build_id": local.build_id,
        "remote_version": "",
        "remote_build_id": "",
        "remote_notes": "",
        "setup_name": "",
        "min_version": "",
    }
    if remote is None:
        return base
    base.update(
        {
            "remote_version": remote.version,
            "remote_build_id": remote.build_id,
            "remote_notes": remote.notes,
            "setup_name": remote.setup,
            "min_version": remote.min_version,
        }
    )
    if remote_error:
        base["action"] = "invalid"
        base["ok"] = False
        return base
    if not release_is_newer(local, remote.version, remote.build_id):
        base["ok"] = True
        base["action"] = "up_to_date"
        base["message"] = f"已是当前发布 {local.version}"
        return base
    if below_min_version(local.version, remote.min_version):
        base["ok"] = True
        base["action"] = "blocked_min_version"
        base["message"] = (
            f"本机 {local.version} 低于允许的最低版本 {remote.min_version}，需要人工介入"
        )
        return base
    base["ok"] = True
    base["action"] = "upgrade"
    base["message"] = f"发现新版本 {remote.version}"
    if remote.notes:
        base["message"] += f"：{remote.notes}"
    return base


def load_update_state() -> dict[str, Any]:
    path = update_state_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def save_update_state(patch: dict[str, Any]) -> Path:
    path = update_state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    current = load_update_state()
    current.update(patch)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(current, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


def append_update_log(message: str) -> None:
    path = update_log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    with path.open("a", encoding="utf-8") as handle:
        handle.write(f"{stamp} {message}\n")


def candidate_build_info_paths() -> list[Path]:
    paths: list[Path] = []
    env = (os.environ.get("CORNERSTONE_AGENT_BUILD_INFO") or "").strip()
    if env:
        paths.append(Path(env))
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        paths.extend([exe_dir / "build-info.json", exe_dir.parent / "build-info.json"])
    return paths


def read_installed_build_info() -> dict[str, Any]:
    for path in candidate_build_info_paths():
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        product = str(data.get("product") or "").strip()
        if product and product != PRODUCT:
            continue
        return data
    return {}


def local_build() -> LocalBuild:
    info = read_installed_build_info()
    version = str(info.get("version") or "").strip()
    build_id = str(info.get("build_id") or "").strip()
    if version:
        return LocalBuild(version=version, build_id=build_id)
    from . import __version__

    return LocalBuild(version=__version__, build_id="")


def is_http_update_source(share_path: str) -> bool:
    text = (share_path or "").strip().lower()
    return text.startswith("http://") or text.startswith("https://")


def is_ftp_update_source(share_path: str) -> bool:
    return (share_path or "").strip().lower().startswith("ftp://")


def normalize_http_base(url: str) -> str:
    """规范化更新源根 URL（无查询串/账号；保证末尾无多余路径碎片）。"""
    text = (url or "").strip()
    if not text:
        return ""
    parsed = urllib.parse.urlparse(text)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"非法 HTTP 更新源: {url}")
    # 去掉 fragment 与 URL 内嵌账号，统一成以 / 结尾的目录根
    path = parsed.path or "/"
    if not path.endswith("/"):
        # 若最后一段像文件名则去掉；否则补 /
        leaf = path.rsplit("/", 1)[-1]
        if "." in leaf and not leaf.endswith(".json"):
            path = path.rsplit("/", 1)[0] + "/"
        else:
            path = path + "/"
    host = parsed.hostname
    if parsed.port:
        host = f"{host}:{parsed.port}"
    cleaned = urllib.parse.urlunparse((parsed.scheme, host, path, "", "", ""))
    return cleaned


def join_http_url(base: str, name: str) -> str:
    root = normalize_http_base(base)
    leaf = (name or "").replace("\\", "/").split("/")[-1].strip()
    if not leaf or leaf in {".", ".."} or ".." in leaf:
        raise ValueError(f"非法相对路径: {name}")
    return urllib.parse.urljoin(root, leaf)


def resolve_http_credentials(
    share_text: str,
    *,
    username: str = "",
    password: str = "",
) -> tuple[str, str]:
    """HTTP Basic 账号：优先 ``update.username/password``，否则取 URL 内嵌 ``user:pass@host``。"""
    user = (username or "").strip()
    pwd = password if password is not None else ""
    if user:
        return user, str(pwd)
    parsed = urllib.parse.urlparse((share_text or "").strip())
    embedded_user = urllib.parse.unquote(parsed.username or "").strip()
    embedded_pwd = urllib.parse.unquote(parsed.password or "") if parsed.password is not None else ""
    return embedded_user, embedded_pwd


def http_request_headers(*, username: str = "", password: str = "") -> dict[str, str]:
    headers = {
        "Accept": "*/*",
        "User-Agent": "CornerstoneAgent-Updater",
    }
    user = (username or "").strip()
    if user:
        token = base64.b64encode(f"{user}:{password or ''}".encode("utf-8")).decode("ascii")
        headers["Authorization"] = f"Basic {token}"
    return headers


def _http_opener() -> urllib.request.OpenerDirector:
    # 空 ProxyHandler：忽略 HTTP(S)_PROXY / 系统代理，直连群晖等内网源
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_fetch_bytes(
    url: str,
    *,
    timeout_s: float = HTTP_TIMEOUT_S,
    username: str = "",
    password: str = "",
) -> tuple[bytes, str]:
    """GET 全文；返回 (body, error)。成功时 error 为空。"""
    req = urllib.request.Request(
        url,
        method="GET",
        headers=http_request_headers(username=username, password=password),
    )
    try:
        with _http_opener().open(req, timeout=timeout_s) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            if status >= 400:
                return b"", f"HTTP {status} for {url}"
            return resp.read(), ""
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            return b"", f"HTTP 401 需要鉴权（请配置 update.username/password）for {url}"
        return b"", f"HTTP {exc.code} for {url}"
    except urllib.error.URLError as exc:
        return b"", f"更新源不可达: {exc.reason}"
    except (TimeoutError, OSError, http.client.HTTPException) as exc:
        return b"", f"更新源不可达: {exc}"


def http_download_file(
    url: str,
    dest: Path,
    *,
    timeout_s: float = HTTP_TIMEOUT_S,
    username: str = "",
    password: str = "",
) -> str:
    """流式下载到 dest；成功返回空串，失败返回错误信息。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".partial")
    req = urllib.request.Request(
        url,
        method="GET",
        headers=http_request_headers(username=username, password=password),
    )
    try:
        with _http_opener().open(req, timeout=timeout_s) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            if status >= 400:
                return f"HTTP {status} for {url}"
            with tmp.open("wb") as out:
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
        tmp.replace(dest)
        return ""
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            return f"HTTP 401 需要鉴权（请配置 update.username/password）for {url}"
        return f"HTTP {exc.code} for {url}"
    except urllib.error.URLError as exc:
        return f"下载失败: {exc.reason}"
    except (TimeoutError, OSError, http.client.HTTPException) as exc:
        return f"下载失败: {exc}"
    finally:
        try:
            if tmp.is_file() and (not dest.is_file() or tmp.resolve() != dest.resolve()):
                tmp.unlink()
        except OSError:
            pass


@dataclass(frozen=True)
class FtpLocation:
    host: str
    port: int
    path: str  # absolute dir, POSIX, unicode
    user: str
    password: str
    path_encoding: str = "gbk"

    @property
    def display(self) -> str:
        return f"ftp://{self.host}:{self.port}{self.path if self.path.startswith('/') else '/' + self.path}"


def parse_ftp_location(
    share_path: str,
    *,
    username: str = "",
    password: str = "",
    path_encoding: str = "gbk",
) -> FtpLocation:
    text = (share_path or "").strip()
    parsed = urllib.parse.urlparse(text)
    if parsed.scheme.lower() != "ftp" or not parsed.hostname:
        raise ValueError(f"非法 FTP 更新源: {share_path}")
    user = (username or urllib.parse.unquote(parsed.username or "")).strip()
    pwd = password if password else urllib.parse.unquote(parsed.password or "")
    path = urllib.parse.unquote(parsed.path or "/")
    if not path.startswith("/"):
        path = "/" + path
    path = path.rstrip("/") or "/"
    return FtpLocation(
        host=parsed.hostname,
        port=int(parsed.port or 21),
        path=path,
        user=user,
        password=pwd,
        path_encoding=(path_encoding or "gbk").strip() or "gbk",
    )


def _ftp_wire_name(name: str, encoding: str) -> str:
    """控制通道用 latin-1 透传；中文名按 NAS 编码成字节。"""
    text = name or ""
    try:
        text.encode("ascii")
        return text
    except UnicodeEncodeError:
        return text.encode(encoding, errors="replace").decode("latin-1")


def _ftp_connect(loc: FtpLocation, *, timeout_s: float = FTP_TIMEOUT_S) -> FTP:
    if not loc.user:
        raise OSError("FTP 需要 username（配置 update.username）")
    ftp = FTP(encoding="latin-1", timeout=timeout_s)
    ftp.connect(loc.host, loc.port, timeout=timeout_s)
    ftp.login(loc.user, loc.password)
    ftp.set_pasv(True)
    return ftp


def _ftp_cwd_abs(ftp: FTP, abs_path: str, encoding: str) -> None:
    ftp.cwd("/")
    parts = [p for p in (abs_path or "/").split("/") if p]
    for part in parts:
        ftp.cwd(_ftp_wire_name(part, encoding))


def ftp_fetch_bytes(
    loc: FtpLocation,
    filename: str,
    *,
    timeout_s: float = FTP_TIMEOUT_S,
) -> tuple[bytes, str]:
    leaf = (filename or "").replace("\\", "/").split("/")[-1].strip()
    if not leaf or leaf in {".", ".."}:
        return b"", f"非法 FTP 文件名: {filename}"
    try:
        ftp = _ftp_connect(loc, timeout_s=timeout_s)
    except Exception as exc:  # noqa: BLE001 — 网络/鉴权
        return b"", f"更新源不可达: {exc}"
    chunks: list[bytes] = []
    try:
        _ftp_cwd_abs(ftp, loc.path, loc.path_encoding)
        ftp.voidcmd("TYPE I")
        wire = _ftp_wire_name(leaf, loc.path_encoding)

        def _write(block: bytes) -> None:
            chunks.append(block)

        ftp.retrbinary(f"RETR {wire}", _write)
        return b"".join(chunks), ""
    except error_perm as exc:
        return b"", f"FTP 拒绝: {exc}"
    except Exception as exc:  # noqa: BLE001
        return b"", f"下载失败: {exc}"
    finally:
        try:
            ftp.quit()
        except Exception:
            try:
                ftp.close()
            except Exception:
                pass


def ftp_download_file(
    loc: FtpLocation,
    filename: str,
    dest: Path,
    *,
    timeout_s: float = FTP_TIMEOUT_S,
) -> str:
    body, err = ftp_fetch_bytes(loc, filename, timeout_s=timeout_s)
    if err:
        return err
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".partial")
    try:
        tmp.write_bytes(body)
        tmp.replace(dest)
        return ""
    except OSError as exc:
        return f"写入失败: {exc}"
    finally:
        try:
            if tmp.is_file() and (not dest.is_file() or tmp.resolve() != dest.resolve()):
                tmp.unlink()
        except OSError:
            pass


def _read_latest(share: Path) -> tuple[RemoteRelease | None, str]:
    latest = share / "latest.json"
    if not share.exists():
        return None, f"更新源不可达: {share}"
    if not latest.is_file():
        return None, f"未找到 {latest}"
    try:
        data = json.loads(latest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"latest.json 无法读取: {exc}"
    return parse_release(data)


def _read_latest_http(
    base_url: str,
    *,
    timeout_s: float = HTTP_TIMEOUT_S,
    username: str = "",
    password: str = "",
) -> tuple[RemoteRelease | None, str]:
    try:
        latest_url = join_http_url(base_url, "latest.json")
    except ValueError as exc:
        return None, str(exc)
    body, err = http_fetch_bytes(
        latest_url,
        timeout_s=timeout_s,
        username=username,
        password=password,
    )
    if err:
        return None, err
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"latest.json 无法解析: {exc}"
    return parse_release(data)


def _read_latest_ftp(loc: FtpLocation) -> tuple[RemoteRelease | None, str]:
    body, err = ftp_fetch_bytes(loc, "latest.json")
    if err:
        return None, err
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, f"latest.json 无法解析: {exc}"
    return parse_release(data)


def _ftp_loc_from_update(update: UpdateConfig, share_text: str) -> FtpLocation:
    return parse_ftp_location(
        share_text,
        username=update.username,
        password=update.password,
        path_encoding=update.ftp_path_encoding,
    )


def check_for_update(cfg: AgentConfig, *, now: datetime | None = None) -> dict[str, Any]:
    """读取更新源 latest.json 并比较版本。远程源此时不下载安装包。"""
    local = local_build()
    update = cfg.update
    moment = now or datetime.now()
    report: dict[str, Any] = {
        "ok": False,
        "action": "unavailable",
        "message": "",
        "local_version": local.version,
        "local_build_id": local.build_id,
        "remote_version": "",
        "remote_build_id": "",
        "remote_notes": "",
        "setup_name": "",
        "setup_path": "",
        "share_path": update.share_path,
        "share_reachable": False,
        "source_kind": "",
        "in_window": in_apply_window(moment, update.apply_after, update.apply_before),
        "auto_apply": bool(update.auto_apply),
        "enabled": bool(update.enabled),
        "min_version": "",
        "sha256": "",
    }
    share_text = (update.share_path or "").strip()
    if not share_text:
        report["message"] = "未配置更新源 share_path（可为 UNC / http(s):// / ftp://…）"
        return report

    if is_http_update_source(share_text):
        report["source_kind"] = "http"
        try:
            base = normalize_http_base(share_text)
        except ValueError as exc:
            report["message"] = str(exc)
            report["action"] = "invalid"
            return report
        http_user, http_pwd = resolve_http_credentials(
            share_text,
            username=update.username,
            password=update.password,
        )
        remote, error = _read_latest_http(
            base,
            username=http_user,
            password=http_pwd,
        )
        net_fail = (error or "").startswith("更新源不可达") or (error or "").startswith("下载失败")
        report["share_reachable"] = not net_fail
        if remote is None:
            report["message"] = error
            report["action"] = "invalid" if report["share_reachable"] else "unavailable"
            report["ok"] = False
            return report
        decision = decide_update(local, remote)
        report.update(decision)
        report["share_path"] = base
        report["share_reachable"] = True
        report["in_window"] = in_apply_window(moment, update.apply_after, update.apply_before)
        report["auto_apply"] = bool(update.auto_apply)
        report["enabled"] = bool(update.enabled)
        report["setup_path"] = join_http_url(base, remote.setup)
        report["sha256"] = remote.sha256
        return report

    if is_ftp_update_source(share_text):
        report["source_kind"] = "ftp"
        try:
            loc = _ftp_loc_from_update(update, share_text)
        except ValueError as exc:
            report["message"] = str(exc)
            report["action"] = "invalid"
            return report
        remote, error = _read_latest_ftp(loc)
        net_fail = (error or "").startswith("更新源不可达") or (error or "").startswith("下载失败")
        report["share_reachable"] = not net_fail
        if remote is None:
            report["message"] = error
            report["action"] = "invalid" if report["share_reachable"] else "unavailable"
            report["ok"] = False
            return report
        decision = decide_update(local, remote)
        report.update(decision)
        report["share_path"] = loc.display
        report["share_reachable"] = True
        report["in_window"] = in_apply_window(moment, update.apply_after, update.apply_before)
        report["auto_apply"] = bool(update.auto_apply)
        report["enabled"] = bool(update.enabled)
        # setup_path 用 ftp URL（文件名 ASCII）；下载时再拼目录
        report["setup_path"] = f"{loc.display.rstrip('/')}/{remote.setup}"
        report["ftp_host"] = loc.host
        report["ftp_port"] = loc.port
        report["ftp_dir"] = loc.path
        report["sha256"] = remote.sha256
        return report

    report["source_kind"] = "path"
    share = Path(share_text)
    remote, error = _read_latest(share)
    report["share_reachable"] = share.exists() and not error.startswith("更新源不可达")
    if remote is None:
        report["message"] = error
        report["action"] = "invalid" if report["share_reachable"] else "unavailable"
        report["ok"] = False
        return report
    decision = decide_update(local, remote)
    report.update(decision)
    report["share_path"] = share_text
    report["share_reachable"] = True
    report["in_window"] = in_apply_window(moment, update.apply_after, update.apply_before)
    report["auto_apply"] = bool(update.auto_apply)
    report["enabled"] = bool(update.enabled)
    try:
        report["setup_path"] = str((share / remote.setup).resolve())
    except OSError:
        report["setup_path"] = str(share / remote.setup)
    report["sha256"] = remote.sha256
    return report


def remember_check(report: dict[str, Any]) -> None:
    save_update_state(
        {
            "last_check_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "last_result": str(report.get("message") or ""),
            "remote_version": str(report.get("remote_version") or ""),
            "remote_build_id": str(report.get("remote_build_id") or ""),
            "remote_notes": str(report.get("remote_notes") or ""),
            "last_action": str(report.get("action") or ""),
            "share_reachable": bool(report.get("share_reachable")),
        }
    )


def materialize_setup_from_report(
    report: dict[str, Any],
    update: UpdateConfig | None = None,
) -> tuple[Path | None, Path | None, str]:
    """将 report 中的安装包落到本地临时目录。返回 (setup, sidecar|None, error)。"""
    setup_path = str(report.get("setup_path") or "").strip()
    if not setup_path:
        return None, None, "发布信息缺少安装包路径"
    setup_name = str(report.get("setup_name") or "").strip()
    try:
        if not setup_name:
            setup_name = safe_setup_name(urllib.parse.unquote(setup_path.split("?")[0]))
        else:
            setup_name = safe_setup_name(setup_name)
    except ValueError as exc:
        return None, None, str(exc)

    folder = Path(tempfile.gettempdir()) / "CornerstoneAgentUpdate"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / setup_name
    sidecar_dest = Path(str(dest) + ".sha256")
    kind = str(report.get("source_kind") or "")

    if is_http_update_source(setup_path) or kind == "http":
        upd = update or UpdateConfig()
        http_user, http_pwd = resolve_http_credentials(
            str(report.get("share_path") or upd.share_path or setup_path),
            username=upd.username,
            password=upd.password,
        )
        err = http_download_file(setup_path, dest, username=http_user, password=http_pwd)
        if err:
            return None, None, err
        sidecar: Path | None = None
        body, sha_err = http_fetch_bytes(
            setup_path + ".sha256",
            username=http_user,
            password=http_pwd,
        )
        if not sha_err and body:
            try:
                sidecar_dest.write_bytes(body)
                sidecar = sidecar_dest
            except OSError:
                sidecar = None
        return dest, sidecar, ""

    if is_ftp_update_source(setup_path) or kind == "ftp":
        upd = update or UpdateConfig()
        try:
            # 目录用 check 时记录的 ftp_dir；否则从 share_path 解析
            base = str(report.get("share_path") or upd.share_path or "").strip()
            loc = parse_ftp_location(
                base if is_ftp_update_source(base) else setup_path.rsplit("/", 1)[0] + "/",
                username=upd.username,
                password=upd.password,
                path_encoding=upd.ftp_path_encoding,
            )
            if report.get("ftp_dir"):
                loc = FtpLocation(
                    host=str(report.get("ftp_host") or loc.host),
                    port=int(report.get("ftp_port") or loc.port),
                    path=str(report.get("ftp_dir") or loc.path),
                    user=loc.user,
                    password=loc.password,
                    path_encoding=loc.path_encoding,
                )
        except ValueError as exc:
            return None, None, str(exc)
        err = ftp_download_file(loc, setup_name, dest)
        if err:
            return None, None, err
        side: Path | None = None
        body, sha_err = ftp_fetch_bytes(loc, setup_name + ".sha256")
        if not sha_err and body:
            try:
                sidecar_dest.write_bytes(body)
                side = sidecar_dest
            except OSError:
                side = None
        return dest, side, ""

    src = Path(setup_path)
    if not src.is_file():
        return None, None, f"安装包不存在: {src}"
    try:
        staged = stage_setup(src, dest_dir=folder)
    except OSError as exc:
        return None, None, f"复制安装包失败: {exc}"
    side = Path(str(src) + ".sha256")
    local_side: Path | None = side if side.is_file() else None
    if local_side is not None:
        try:
            shutil.copy2(local_side, Path(str(staged) + ".sha256"))
            local_side = Path(str(staged) + ".sha256")
        except OSError:
            local_side = side
    return staged, local_side, ""


def begin_apply(cfg: AgentConfig, report: dict[str, Any], *, detached: bool) -> dict[str, Any]:
    """校验通过后安装。安装版控制台走独立脚本并退出自身。"""
    if report.get("action") != "upgrade":
        return {"ok": False, "error": str(report.get("message") or "没有可安装的新版本")}
    src, sidecar, mat_err = materialize_setup_from_report(report, cfg.update)
    if mat_err or src is None:
        message = mat_err or "无法获取安装包"
        append_update_log(f"中止: {message}")
        return {"ok": False, "error": message}
    if detached and locate_update_apply_script() is not None:
        expected, sha_error = resolve_expected_sha(str(report.get("sha256") or ""), sidecar)
        if sha_error:
            append_update_log(f"中止: {sha_error}")
            return {"ok": False, "error": sha_error}
        # 已在 TEMP 目录，无需再 copy；若路径不在 Update 目录则 stage 一次
        try:
            staged = src if src.parent.name == "CornerstoneAgentUpdate" else stage_setup(src)
        except OSError as exc:
            message = f"复制安装包失败: {exc}"
            append_update_log(message)
            return {"ok": False, "error": message}
        ok, detail = verify_staged(staged, expected)
        if not ok:
            append_update_log(f"中止: {detail}")
            return {"ok": False, "error": detail}
        return start_detached_apply(staged)
    return apply_blocking(
        cfg,
        src,
        expected_sha=str(report.get("sha256") or ""),
        sidecar=sidecar,
    )


def stage_setup(src: Path, dest_dir: Path | None = None) -> Path:
    folder = dest_dir or (Path(tempfile.gettempdir()) / "CornerstoneAgentUpdate")
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / safe_setup_name(src.name)
    try:
        if src.resolve() == dest.resolve():
            return dest
    except OSError:
        pass
    shutil.copy2(src, dest)
    return dest


def verify_staged(path: Path, expected: str) -> tuple[bool, str]:
    if not expected:
        return False, "缺少 sha256"
    if not path.is_file():
        return False, f"安装包不存在: {path}"
    actual = file_sha256(path)
    if actual != expected:
        return False, "sha256 校验失败"
    return True, actual


def install_root_from_exe() -> Path | None:
    """安装根目录。当前安装包 exe 与 scripts 同级；0.3.10 则 exe 在 Agent 子目录。"""
    if not getattr(sys, "frozen", False):
        return None
    exe_dir = Path(sys.executable).resolve().parent
    if (exe_dir / "scripts" / "update-apply.ps1").is_file():
        return exe_dir
    if (exe_dir.parent / "scripts" / "update-apply.ps1").is_file():
        return exe_dir.parent
    if exe_dir.name.lower() == "agent":
        return exe_dir.parent
    return exe_dir


def locate_update_apply_script() -> Path | None:
    root = install_root_from_exe()
    if root is None:
        return None
    script = root / "scripts" / "update-apply.ps1"
    if script.is_file():
        return script
    return None


def _health_url(cfg: AgentConfig) -> str:
    host = (cfg.orchestrator.listen_host or "127.0.0.1").strip()
    if host in {"0.0.0.0", "::", "::0"}:
        host = "127.0.0.1"
    return f"http://{host}:{int(cfg.orchestrator.listen_port)}/health"


def _probe_health(url: str, timeout_s: float = 2.0) -> bool:
    import urllib.request

    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as resp:
            return int(getattr(resp, "status", 200) or 200) < 400
    except Exception:
        return False


InstallerRunner = Callable[[Path], int]


def apply_blocking(
    cfg: AgentConfig,
    setup_src: Path,
    *,
    expected_sha: str,
    sidecar: Path | None = None,
    installer_runner: InstallerRunner | None = None,
    service_name: str = AGENT_SERVICE_NAME,
    manage_service: bool = True,
    health_probe: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """复制、校验并安装。安装失败时尝试拉起原服务。"""
    expected, sha_error = resolve_expected_sha(expected_sha, sidecar)
    if sha_error:
        append_update_log(f"中止: {sha_error}")
        return {"ok": False, "error": sha_error}
    if not setup_src.is_file():
        message = f"安装包不存在: {setup_src}"
        append_update_log(message)
        return {"ok": False, "error": message}
    try:
        staged = stage_setup(setup_src)
    except OSError as exc:
        message = f"复制安装包失败: {exc}"
        append_update_log(message)
        return {"ok": False, "error": message}
    ok, detail = verify_staged(staged, expected)
    if not ok:
        append_update_log(f"中止: {detail}")
        return {"ok": False, "error": detail}

    append_update_log(f"开始安装 {staged.name}")
    if manage_service:
        stopped, stop_err = windows_service_stop(service_name)
        if not stopped and "未找到" not in stop_err:
            append_update_log(f"停止服务失败: {stop_err}")
            return {"ok": False, "error": stop_err}

    if installer_runner is not None:
        code = int(installer_runner(staged))
    else:
        cmd = [
            str(staged),
            "/SILENT",
            "/NORESTART",
            "/SUPPRESSMSGBOXES",
            "/SP-",
        ]
        try:
            completed = subprocess.run(cmd, check=False)
            code = int(completed.returncode)
        except OSError as exc:
            if manage_service:
                windows_service_start(service_name)
            message = f"无法启动安装包: {exc}"
            append_update_log(message)
            return {"ok": False, "error": message}

    if code != 0:
        if manage_service:
            windows_service_start(service_name)
        message = f"安装程序退出码 {code}"
        append_update_log(message)
        save_update_state({"last_result": message, "last_action": "error"})
        return {"ok": False, "error": message, "exit_code": code}

    start_err = ""
    if manage_service:
        _started, start_err = windows_service_start(service_name)
    if health_probe is None:
        health_ok = _probe_health(_health_url(cfg))
    else:
        health_ok = bool(health_probe())
    if manage_service and start_err and "未找到" not in start_err:
        append_update_log(f"安装完成但服务未启动: {start_err}")
    if not health_ok:
        message = "安装完成，健康检查尚未通过"
        append_update_log(message)
        save_update_state({"last_result": message, "last_action": "installed_unhealthy"})
        return {"ok": False, "error": message, "exit_code": code}

    version = local_build().version
    message = f"已更新到 {version}"
    append_update_log(message)
    save_update_state({"last_result": message, "last_action": "updated", "remote_version": version})
    return {"ok": True, "message": message, "exit_code": code}


def _detached_apply_creationflags() -> int:
    """启动更新脚本的 CreateProcess 标志。

    禁止 ``DETACHED_PROCESS``（powershell -File 会空退）。
    禁止 ``CREATE_BREAKAWAY_FROM_JOB``（在部分会话会直接 ``WinError 5`` 拒绝访问）。
    脱离控制台依赖 ``cmd /c start``（见 ``start_detached_apply``），此处不加特殊标志。
    """
    return 0


def _stage_update_apply_script(script: Path) -> Path:
    """复制 update-apply.ps1 到 TEMP，避免安装过程覆盖 Program Files 内脚本。"""
    folder = Path(tempfile.gettempdir()) / "CornerstoneAgentUpdate"
    folder.mkdir(parents=True, exist_ok=True)
    dest = folder / "update-apply.ps1"
    shutil.copy2(script, dest)
    return dest


def _write_update_launcher(
    *,
    staged_script: Path,
    setup_src: Path,
    handshake: Path,
) -> Path:
    """写短路径 .cmd，避免长参数行；由 ``cmd /c start`` 拉起。"""
    folder = Path(tempfile.gettempdir()) / "CornerstoneAgentUpdate"
    folder.mkdir(parents=True, exist_ok=True)
    launcher = folder / "run-update.cmd"
    # 相对 TEMP 目录运行，路径更短
    lines = [
        "@echo off",
        "cd /d \"%~dp0\"",
        (
            "powershell.exe -NoProfile -ExecutionPolicy Bypass -File \"%~dp0update-apply.ps1\" "
            f"-SetupExe \"{setup_src}\" -HandshakeFile \"{handshake}\""
        ),
    ]
    launcher.write_text("\r\n".join(lines) + "\r\n", encoding="utf-8")
    return launcher


def start_detached_apply(setup_src: Path) -> dict[str, Any]:
    """独立拉起带进度窗的 update-apply，并允许控制台退出释放文件锁。"""
    script = locate_update_apply_script()
    if script is None:
        return {"ok": False, "error": "未找到 scripts\\update-apply.ps1", "detached": False}
    try:
        staged_script = _stage_update_apply_script(script)
    except OSError as exc:
        message = f"无法暂存更新脚本: {exc}"
        append_update_log(message)
        return {"ok": False, "error": message, "detached": False}

    handshake = Path(tempfile.gettempdir()) / "CornerstoneAgentUpdate" / "apply-started.flag"
    try:
        if handshake.is_file():
            handshake.unlink()
    except OSError:
        pass

    try:
        launcher = _write_update_launcher(
            staged_script=staged_script,
            setup_src=setup_src,
            handshake=handshake,
        )
    except OSError as exc:
        message = f"无法写入更新启动器: {exc}"
        append_update_log(message)
        return {"ok": False, "error": message, "detached": False}

    # cmd start：新进程独立于控制台；勿加 BREAKAWAY（会 WinError 5）
    # 空标题 "" 防止 start 把路径当成窗口标题
    cmd = ["cmd.exe", "/c", "start", "", str(launcher)]
    try:
        subprocess.Popen(cmd, close_fds=False)
    except OSError as exc:
        message = f"无法启动更新脚本: {exc}"
        append_update_log(message)
        return {"ok": False, "error": message, "detached": False}

    # 等握手文件：确认脚本已真正跑起来再让控制台退出
    deadline = time.time() + 8.0
    while time.time() < deadline:
        if handshake.is_file():
            append_update_log(f"已启动独立更新进程 {setup_src.name}（进度窗口）")
            return {
                "ok": True,
                "detached": True,
                "message": "更新进度窗口已打开，控制台将退出",
            }
        time.sleep(0.15)

    message = "更新脚本未能启动（未收到握手信号）。请重试或手动运行安装包。"
    append_update_log(message)
    return {"ok": False, "error": message, "detached": False}
