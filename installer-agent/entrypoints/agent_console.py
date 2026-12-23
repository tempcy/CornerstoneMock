"""Agent 控制台：对齐 0.3.10 的本机管理窗口。不启动第二个编排进程。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path

SERVICE_NAME = "CornerstoneAgent"
_NO_WINDOW = 0x08000000


def loopback_host(listen_host: str) -> str:
    host = (listen_host or "").strip()
    if host in ("", "0.0.0.0", "::", "[::]"):
        return "127.0.0.1"
    return host


def ops_base_url(listen_host: str, listen_port: int) -> str:
    return f"http://{loopback_host(listen_host)}:{int(listen_port)}"


def format_uptime(seconds: int) -> str:
    seconds = max(0, int(seconds))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    text = f"{hours}小时{minutes}分"
    if days:
        return f"{days}天{text}"
    return text


def format_size(nbytes: int) -> str:
    if nbytes >= 1024 * 1024:
        return f"约 {nbytes / (1024 * 1024):.2f} MB"
    if nbytes >= 1024:
        return f"约 {nbytes / 1024:.1f} KB"
    return f"{nbytes} B"


def parse_version(text: str) -> tuple[int, ...]:
    parts: list[int] = []
    for piece in (text or "").strip().split("."):
        digits = ""
        for ch in piece:
            if ch.isdigit():
                digits += ch
            else:
                break
        if digits == "":
            break
        parts.append(int(digits))
    return tuple(parts)


def parse_sc_query(text: str) -> dict[str, str]:
    state = ""
    pid = ""
    for line in text.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().upper()
        value = value.strip()
        if key == "STATE":
            state = value
        elif key == "PID":
            pid = value
    return {"state": state, "pid": pid}


def parse_sc_qc(text: str) -> str:
    for line in text.splitlines():
        if "START_TYPE" in line and ":" in line:
            return line.split(":", 1)[1].strip()
    return ""


def service_state_label(state: str) -> str:
    upper = state.upper()
    if "RUNNING" in upper:
        return "正在运行"
    if "STOP_PENDING" in upper:
        return "正在停止"
    if "START_PENDING" in upper:
        return "正在启动"
    if "STOPPED" in upper:
        return "已停止"
    if "PAUSED" in upper:
        return "已暂停"
    return "未安装" if not state else state


def start_type_label(start_type: str) -> str:
    upper = start_type.upper()
    if "AUTO_START" in upper:
        return "自动"
    if "DEMAND_START" in upper:
        return "手动"
    if "DISABLED" in upper:
        return "禁用"
    return "未知" if not start_type else start_type


def resolve_ops() -> tuple[str, str, str, object]:
    """返回 (运维台根地址, 配置路径, 错误, 配置对象或 None)。"""
    try:
        from cornerstone_agent.config import load_config

        cfg = load_config()
        base = ops_base_url(cfg.orchestrator.listen_host, cfg.orchestrator.listen_port)
        return base, cfg.config_path or "", "", cfg
    except Exception as exc:
        return "http://127.0.0.1:8090", "", str(exc), None


def read_update_settings(config_path: str) -> dict[str, str | int]:
    out: dict[str, str | int] = {"share_path": "", "check_interval_s": 0, "mode": "手动"}
    if not config_path:
        return out
    try:
        raw = json.loads(Path(config_path).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError):
        return out
    upd = raw.get("update") if isinstance(raw, dict) else None
    if not isinstance(upd, dict):
        return out
    out["share_path"] = str(upd.get("share_path") or upd.get("url") or "").rstrip("/")
    try:
        out["check_interval_s"] = int(upd.get("check_interval_s") or 0)
    except (TypeError, ValueError):
        out["check_interval_s"] = 0
    out["mode"] = str(upd.get("mode") or "手动")
    return out


def http_json(url: str, timeout: float = 2.5) -> dict | None:
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read(1024 * 1024).decode("utf-8", errors="replace")
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def query_service(name: str = SERVICE_NAME) -> dict[str, str]:
    def _run(args: list[str]) -> str:
        try:
            proc = subprocess.run(
                args,
                capture_output=True,
                text=True,
                encoding="oem",
                errors="replace",
                creationflags=_NO_WINDOW,
                timeout=8,
            )
        except (OSError, subprocess.TimeoutExpired):
            return ""
        return (proc.stdout or "") + (proc.stderr or "")

    queried = parse_sc_query(_run(["sc", "queryex", name]))
    start_type = parse_sc_qc(_run(["sc", "qc", name]))
    installed = bool(queried["state"]) and "1060" not in queried["state"]
    return {
        "installed": "1" if installed else "0",
        "state": queried["state"],
        "state_label": service_state_label(queried["state"]) if installed else "未安装",
        "pid": queried["pid"] if installed else "",
        "start_type": start_type_label(start_type) if installed else "",
    }


def describe_file(path: Path) -> str:
    if not path.is_file():
        return f"{path}\n不存在"
    try:
        stat = path.stat()
    except OSError as exc:
        return f"{path}\n无法读取：{exc}"
    writable = os.access(path, os.W_OK)
    stamp = time_text(stat.st_mtime)
    access = "可读写" if writable else "只读"
    return f"{path}\n{format_size(stat.st_size)}  修改时间 {stamp}  {access}"


def time_text(epoch: float) -> str:
    import time

    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(epoch))


def main() -> int:
    try:
        from PySide6.QtCore import QByteArray, QObject, Qt, QTimer, Signal
        from PySide6.QtGui import QAction
        from PySide6.QtNetwork import QLocalServer, QLocalSocket
        from PySide6.QtWidgets import (
            QApplication,
            QGroupBox,
            QHBoxLayout,
            QLabel,
            QMainWindow,
            QMenu,
            QMessageBox,
            QPushButton,
            QScrollArea,
            QSystemTrayIcon,
            QTableWidget,
            QTableWidgetItem,
            QVBoxLayout,
            QWidget,
        )
    except ImportError:
        print(
            "cornerstone-agent-ui 需要 PySide6。打包机请先执行: pip install PySide6-Essentials",
            file=sys.stderr,
        )
        return 1

    from cornerstone_agent import __version__

    class SingleInstanceGuard:
        SERVER_NAME = "cornerstone-agent-ui-v1"

        def __init__(self) -> None:
            self._server: QLocalServer | None = None

        def try_acquire(self) -> bool:
            sock = QLocalSocket()
            sock.connectToServer(self.SERVER_NAME)
            if sock.waitForConnected(300):
                sock.write(QByteArray(b"raise"))
                sock.flush()
                sock.waitForBytesWritten(500)
                sock.disconnectFromServer()
                return False
            self._server = QLocalServer()
            QLocalServer.removeServer(self.SERVER_NAME)
            if not self._server.listen(self.SERVER_NAME):
                return True
            return True

        def bind_activate(self, callback) -> None:
            if not self._server:
                return

            def _on_new() -> None:
                conn = self._server.nextPendingConnection()
                if conn is None:
                    return
                conn.waitForReadyRead(200)
                callback()
                conn.disconnectFromServer()

            self._server.newConnection.connect(_on_new)

    class StatusProbe(QObject):
        result = Signal(object)

        def __init__(self, base: str, cfg) -> None:
            super().__init__()
            self._base = base
            self._cfg = cfg
            self._busy = False

        def kick(self, *_args) -> None:
            if self._busy:
                return
            self._busy = True
            threading.Thread(target=self._run, name="agent-ui-status", daemon=True).start()

        def _run(self) -> None:
            payload = collect_snapshot(self._base, self._cfg)
            self._busy = False
            self.result.emit(payload)

    class ConsoleWindow(QMainWindow):
        update_note = Signal(str)
        instrument_note = Signal(str)

        def __init__(self, base: str, config_path: str, config_error: str, cfg, on_refresh) -> None:
            super().__init__()
            self._base = base.rstrip("/")
            self._ui_url = self._base + "/ui/"
            self._config_path = config_path
            self._cfg = cfg
            self._update = read_update_settings(config_path)
            self._latest: dict | None = None
            self.setWindowTitle(f"Cornerstone Agent 控制台 {__version__}")
            self.resize(760, 860)

            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            host = QWidget()
            layout = QVBoxLayout(host)

            self.badge = QLabel("检查中")
            self.version_line = QLabel(f"版本 {__version__}")
            self.runtime_line = QLabel("运行时间 —  PID —")
            self.config_line = QLabel(config_path or "尚未生成配置文件")
            self.config_line.setWordWrap(True)
            self.config_line.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            status_box = self._group("编排状态", self.badge, self.version_line, self.runtime_line, self.config_line)
            if config_error:
                err = QLabel(f"读取配置失败，已改用默认地址：{config_error}")
                err.setWordWrap(True)
                err.setStyleSheet("color: #a33;")
                status_box.layout().addWidget(err)
            layout.addWidget(status_box)

            self.service_line = QLabel("CornerstoneAgent  正在查询")
            self.service_line.setWordWrap(True)
            svc_buttons = self._buttons(
                [("启动", lambda: self._service("start")), ("停止", lambda: self._service("stop")), ("重启", lambda: self._service("restart"))]
            )
            layout.addWidget(self._group("服务", self.service_line, svc_buttons))

            self.health_line = QLabel("正在检查编排服务…")
            self.health_line.setWordWrap(True)
            layout.addWidget(self._group("能力与健康", self.health_line))

            self.data_line = QLabel("正在读取数据文件…")
            self.data_line.setWordWrap(True)
            self.data_line.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(self._group("数据文件", self.data_line))

            self.modules_line = QLabel("正在读取内部模块…")
            self.modules_line.setWordWrap(True)
            self.modules_line.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(self._group("内部模块", self.modules_line))

            self.jobs_line = QLabel("编排器进行中 jobs: —")
            layout.addWidget(self._group("任务摘要", self.jobs_line))

            opens = self._buttons(
                [
                    ("打开运维台", self.open_ops),
                    ("打开日志目录", self.open_logs),
                    ("打开配置目录", self.open_config_dir),
                ]
            )
            layout.addWidget(self._group("打开入口", opens))

            self.update_line = QLabel(self._update_idle_text())
            self.update_line.setWordWrap(True)
            self.update_line.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            update_buttons = self._buttons(
                [
                    ("检查更新", self.check_update),
                    ("确认更新并安装", self.install_update),
                    ("打开更新目录", self.open_updates_dir),
                ]
            )
            layout.addWidget(self._group("更新", self.update_line, update_buttons))

            self.instrument_line = QLabel("仪器列表来自本机配置和编排注册表。")
            self.instrument_line.setWordWrap(True)
            self.table = QTableWidget(0, 4)
            self.table.setHorizontalHeaderLabels(["仪器", "Bridge", "可达", "在线"])
            self.table.horizontalHeader().setStretchLastSection(True)
            self.table.verticalHeader().setVisible(False)
            self.table.setMinimumHeight(160)
            inst_buttons = self._buttons(
                [
                    ("全选仪器", lambda: self._check_instruments(True)),
                    ("全不选", lambda: self._check_instruments(False)),
                    ("重新检查可达", self._ping_checked),
                    ("重试失败项", self._ping_failed),
                ]
            )
            layout.addWidget(self._group("仪器侧程序", self.instrument_line, self.table, inst_buttons))
            layout.addStretch(1)
            scroll.setWidget(host)
            self.setCentralWidget(scroll)
            self._on_refresh = on_refresh
            self.update_note.connect(self.update_line.setText)
            self.instrument_note.connect(self.instrument_line.setText)
            self._apply_local_files()

        def _group(self, title: str, *widgets) -> QGroupBox:
            box = QGroupBox(title)
            lay = QVBoxLayout(box)
            for widget in widgets:
                lay.addWidget(widget)
            return box

        def _buttons(self, items: list[tuple[str, object]]) -> QWidget:
            row = QWidget()
            lay = QHBoxLayout(row)
            lay.setContentsMargins(0, 0, 0, 0)
            for text, slot in items:
                button = QPushButton(text)
                button.clicked.connect(lambda _checked=False, fn=slot: fn())
                lay.addWidget(button)
            lay.addStretch(1)
            return row

        def _set_badge(self, ok: bool, text: str) -> None:
            self.badge.setText(text)
            color = "#2e7d32" if ok else "#a33"
            self.badge.setStyleSheet(
                f"color: white; background: {color}; padding: 2px 8px; font-weight: 600;"
            )

        def _apply_local_files(self) -> None:
            if self._cfg is None:
                self.data_line.setText("没有配置，无法定位时序库")
                self.modules_line.setText("没有配置")
                return
            db = self._cfg.resolve_data_path(self._cfg.timeseries.db_path, "agent_timeseries.sqlite3")
            self.data_line.setText(describe_file(db))
            self.modules_line.setText(module_text(self._cfg, None, None))

        def apply_snapshot(self, snap: dict) -> None:
            health = snap.get("health") or {}
            ok = bool(health.get("ok"))
            version = str(health.get("version") or __version__)
            self._set_badge(ok, "正常" if ok else "未连接")
            build = str(health.get("build_id") or "")
            build_text = f"  构建 {build}" if build else ""
            self.version_line.setText(f"版本 {version}{build_text}")
            overview = snap.get("overview") or {}
            orch = overview.get("orchestrator") if isinstance(overview, dict) else None
            if isinstance(orch, dict):
                uptime = format_uptime(int(orch.get("uptime_s") or 0))
                listen = str(orch.get("listen") or "")
            else:
                uptime = "—"
                listen = self._base.replace("http://", "")
            svc = snap.get("service") or {}
            pid = str(svc.get("pid") or "—") or "—"
            self.runtime_line.setText(f"运行时间 {uptime}  PID {pid}")
            if ok:
                self.health_line.setText(f"监听 {listen}  健康检查通过")
                self.health_line.setStyleSheet("color: #146c43;")
            else:
                self.health_line.setText(f"监听 {listen}  {health.get('error') or '健康检查失败'}")
                self.health_line.setStyleSheet("color: #a33;")
            state_label = str(svc.get("state_label") or "未知")
            start_type = str(svc.get("start_type") or "")
            extra = f"  启动类型 {start_type}" if start_type else ""
            self.service_line.setText(f"CornerstoneAgent  {state_label}{extra}")
            self._apply_local_files()
            self.modules_line.setText(module_text(self._cfg, overview if isinstance(overview, dict) else None, snap.get("rules")))
            self.jobs_line.setText("编排器进行中 jobs: 0")
            self._fill_instruments(overview if isinstance(overview, dict) else None)

        def _fill_instruments(self, overview: dict | None) -> None:
            rows = []
            if isinstance(overview, dict):
                raw = overview.get("instruments")
                if isinstance(raw, list):
                    rows = [item for item in raw if isinstance(item, dict)]
            self.table.setRowCount(len(rows))
            for index, row in enumerate(rows):
                name = QTableWidgetItem(str(row.get("instrument_id") or ""))
                name.setFlags(name.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                name.setCheckState(Qt.CheckState.Unchecked)
                self.table.setItem(index, 0, name)
                self.table.setItem(index, 1, QTableWidgetItem(str(row.get("bridge_url") or "")))
                reachable = "可达" if row.get("bridge_reachable") else "不可达"
                online = "在线" if row.get("online") else "离线"
                self.table.setItem(index, 2, QTableWidgetItem(reachable))
                self.table.setItem(index, 3, QTableWidgetItem(online))
            if not rows:
                self.instrument_line.setText("还没有仪器。在运维台的配置页添加后，这里会列出 Bridge 是否可达。")
            else:
                self.instrument_line.setText(f"共 {len(rows)} 台。勾选后可重新检查可达性。")

        def _checked_ids(self, failed_only: bool = False) -> list[str]:
            picked = []
            for index in range(self.table.rowCount()):
                item = self.table.item(index, 0)
                reach = self.table.item(index, 2)
                if item is None or item.checkState() != Qt.CheckState.Checked:
                    if not failed_only:
                        continue
                if failed_only:
                    if reach is None or reach.text() != "不可达":
                        continue
                    if item is not None and item.checkState() != Qt.CheckState.Checked:
                        item.setCheckState(Qt.CheckState.Checked)
                if item is not None:
                    picked.append(item.text())
            return picked

        def _check_instruments(self, checked: bool, *_args) -> None:
            state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            for index in range(self.table.rowCount()):
                item = self.table.item(index, 0)
                if item is not None:
                    item.setCheckState(state)

        def _ping_checked(self, *_args) -> None:
            self._ping_ids(self._checked_ids(False))

        def _ping_failed(self, *_args) -> None:
            ids = []
            for index in range(self.table.rowCount()):
                reach = self.table.item(index, 2)
                item = self.table.item(index, 0)
                if item is None or reach is None or reach.text() != "不可达":
                    continue
                item.setCheckState(Qt.CheckState.Checked)
                ids.append(item.text())
            self._ping_ids(ids)

        def _ping_ids(self, ids: list[str]) -> None:
            if not ids:
                self.instrument_line.setText("没有要检查的仪器。")
                return
            self.instrument_line.setText("正在检查 " + "、".join(ids))

            def work() -> None:
                ok = 0
                for iid in ids:
                    data = post_json(self._base + "/api/ui/instruments/ping", {"instrument_id": iid})
                    if data and data.get("ok"):
                        ok += 1
                self.instrument_note.emit(f"已检查 {len(ids)} 台，可达 {ok} 台。")
                self._on_refresh()

            threading.Thread(target=work, name="agent-ui-ping", daemon=True).start()

        def _service(self, action: str) -> None:
            self.service_line.setText(f"CornerstoneAgent  正在{ {'start': '启动', 'stop': '停止', 'restart': '重启'}[action] }…")

            def work() -> None:
                if action == "restart":
                    service_command(["sc", "stop", SERVICE_NAME])
                    service_command(["sc", "start", SERVICE_NAME])
                else:
                    service_command(["sc", action, SERVICE_NAME])
                self._on_refresh()

            threading.Thread(target=work, name="agent-ui-service", daemon=True).start()

        def _update_idle_text(self) -> str:
            share = str(self._update.get("share_path") or "")
            interval = int(self._update.get("check_interval_s") or 0)
            every = f"每 {interval} 秒" if interval else "手动"
            source = share or "未配置（在配置文件的 update.share_path）"
            return (
                f"当前版本 {__version__}\n"
                f"更新源 {source}\n"
                f"更新方式 {self._update.get('mode') or '手动'}  检查间隔 {every}"
            )

        def check_update(self, *_args) -> None:
            share = str(self._update.get("share_path") or "")
            if not share:
                self.update_line.setText(self._update_idle_text() + "\n未配置更新源，无法检查。")
                return
            self.update_line.setText("正在检查更新…")

            def work() -> None:
                data = http_json(share.rstrip("/") + "/latest.json", timeout=8)
                self._latest = data
                if not data:
                    self.update_note.emit(self._update_idle_text() + "\n检查失败：没有读到 latest.json")
                    return
                remote = str(data.get("version") or "")
                notes = str(data.get("notes") or "")
                newer = parse_version(remote) > parse_version(__version__)
                state = "有新版本" if newer else "已是当前发布"
                self.update_note.emit(
                    self._update_idle_text()
                    + f"\n远端 {remote}  构建 {data.get('build_id') or ''}  {state}"
                    + (f"\n{notes}" if notes else "")
                )

            threading.Thread(target=work, name="agent-ui-update", daemon=True).start()

        def install_update(self, *_args) -> None:
            data = self._latest or {}
            setup = str(data.get("setup") or "")
            share = str(self._update.get("share_path") or "")
            if not setup or not share:
                QMessageBox.information(self, "更新", "请先检查更新。")
                return
            if parse_version(str(data.get("version") or "")) <= parse_version(__version__):
                QMessageBox.information(self, "更新", "没有更新的安装包。")
                return
            answer = QMessageBox.question(self, "确认更新并安装", f"下载并启动 {setup} ？")
            if answer != QMessageBox.StandardButton.Yes:
                return
            dest_dir = updates_dir(self._config_path)
            dest = dest_dir / setup
            self.update_line.setText(f"正在下载 {setup}")

            def work() -> None:
                try:
                    urllib.request.urlretrieve(share.rstrip("/") + "/" + setup, dest)
                except Exception as exc:
                    self.update_note.emit(f"下载失败：{exc}")
                    return
                self.update_note.emit(f"已下载 {dest}")
                os.startfile(dest)  # noqa: S606 — 用户确认后的安装包

            threading.Thread(target=work, name="agent-ui-install", daemon=True).start()

        def open_ops(self, *_args) -> None:
            webbrowser.open(self._ui_url)

        def open_config_dir(self, *_args) -> None:
            open_dir(config_dir(self._config_path))

        def open_logs(self, *_args) -> None:
            folder = config_dir(self._config_path)
            logs = folder / "logs"
            open_dir(logs if logs.is_dir() else folder)

        def open_updates_dir(self, *_args) -> None:
            open_dir(updates_dir(self._config_path))

        def show_normal(self) -> None:
            self.show()
            self.raise_()
            self.activateWindow()

        def closeEvent(self, event) -> None:  # noqa: N802
            event.ignore()
            self.hide()

    app = QApplication(sys.argv)
    app.setApplicationName("Cornerstone Agent 控制台")
    app.setQuitOnLastWindowClosed(False)

    guard = SingleInstanceGuard()
    if not guard.try_acquire():
        QMessageBox.information(None, "Cornerstone Agent 控制台", "控制台已在运行，已在托盘中激活。")
        return 0

    base, config_path, config_error, cfg = resolve_ops()
    probe = StatusProbe(base, cfg)
    window = ConsoleWindow(base, config_path, config_error, cfg, probe.kick)
    guard.bind_activate(window.show_normal)
    probe.result.connect(window.apply_snapshot)

    tray = QSystemTrayIcon(app)
    style = app.style()
    if style:
        tray.setIcon(style.standardIcon(style.StandardPixmap.SP_ComputerIcon))
    tray.setToolTip("Cornerstone Agent 控制台")
    menu = QMenu()
    act_show = QAction("打开控制台", menu)
    act_show.triggered.connect(window.show_normal)
    act_ops = QAction("打开运维台", menu)
    act_ops.triggered.connect(window.open_ops)
    act_quit = QAction("退出", menu)
    act_quit.triggered.connect(app.quit)
    menu.addAction(act_show)
    menu.addAction(act_ops)
    menu.addSeparator()
    menu.addAction(act_quit)
    tray.setContextMenu(menu)

    def _on_activated(reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            window.show_normal()

    tray.activated.connect(_on_activated)
    tray.show()
    window.show_normal()
    timer = QTimer(app)
    timer.setInterval(5000)
    timer.timeout.connect(probe.kick)
    timer.start()
    QTimer.singleShot(200, probe.kick)
    return app.exec()


def collect_snapshot(base: str, cfg) -> dict:
    from cornerstone_agent import __version__

    health = http_json(base.rstrip("/") + "/health", timeout=1.5) or {}
    ok = bool(health.get("ok"))
    if not ok:
        health = {"ok": False, "error": "编排服务未连接", "version": __version__}
    overview = http_json(base.rstrip("/") + "/api/ui/overview", timeout=2.5) if ok else None
    rules = http_json(base.rstrip("/") + "/api/ui/rules", timeout=2.5) if ok else None
    return {
        "health": health,
        "overview": overview,
        "rules": rules,
        "service": query_service(),
    }


def module_text(cfg, overview: dict | None, rules: dict | None) -> str:
    lines: list[str] = []
    rules_on = True
    if cfg is not None:
        rules_on = bool(cfg.rules.enabled)
    if isinstance(rules, dict) and "enabled" in rules:
        rules_on = bool(rules.get("enabled"))
    lines.append(f"规则引擎 {'开' if rules_on else '关'}")
    ticks = rules.get("last_ticks") if isinstance(rules, dict) else None
    if isinstance(ticks, dict):
        for rule_id, item in ticks.items():
            if not isinstance(item, dict):
                continue
            when = item.get("finished_at") or "—"
            hits = item.get("hits")
            lines.append(f"{rule_id}  最近 {when}  命中 {hits if hits is not None else '—'}")
    elif cfg is not None and rules_on:
        lines.append("规则尚未跑过一轮")
    ts_on = bool(cfg.timeseries.enabled) if cfg is not None else False
    jobs = list(cfg.timeseries.jobs) if cfg is not None else []
    enabled_jobs = [job for job in jobs if job.enabled]
    lines.append(f"时序采集 {'开' if ts_on else '关'}  任务 {len(enabled_jobs)}")
    job_ticks = {}
    if isinstance(overview, dict):
        orch = overview.get("orchestrator") or {}
        ts = orch.get("timeseries") if isinstance(orch, dict) else {}
        if isinstance(ts, dict) and isinstance(ts.get("last_ticks"), dict):
            job_ticks = ts["last_ticks"]
    for job in enabled_jobs:
        tick = job_ticks.get(job.id) if isinstance(job_ticks, dict) else None
        when = tick.get("finished_at") if isinstance(tick, dict) else "—"
        label = job.label or job.id
        lines.append(f"{label}（间隔 {job.interval_s:g}s）  最近 {when}")
    return "\n".join(lines)


def post_json(url: str, body: dict) -> dict | None:
    try:
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST")
        req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = resp.read(65536).decode("utf-8", errors="replace")
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def config_dir(config_path: str) -> Path:
    if config_path:
        return Path(config_path).expanduser().resolve().parent
    from cornerstone_agent.config import user_config_path

    return user_config_path().parent


def updates_dir(config_path: str) -> Path:
    folder = config_dir(config_path) / "updates"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def open_dir(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    os.startfile(folder)  # noqa: S606 — 打开本机配置或更新目录


def service_command(args: list[str]) -> None:
    try:
        subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="oem",
            errors="replace",
            creationflags=_NO_WINDOW,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired):
        return
