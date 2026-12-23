from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from ..config import load_config
from ..console_probe import probe_runtime
from ..updater import (
    app_data_dir,
    begin_apply,
    check_for_update,
    in_apply_window,
    load_update_state,
    remember_check,
)
from ..win_service import (
    AGENT_SERVICE_NAME,
    windows_service_restart,
    windows_service_start,
    windows_service_stop,
)
from .build_info import package_build_label, package_version_label

_LEVEL_COLOR = {
    "ok": "#1b8a4a",
    "warn": "#c47d00",
    "error": "#c0392b",
    "off": "#8b95a1",
}
_LEVEL_TEXT = {
    "ok": "正常",
    "warn": "注意",
    "error": "异常",
    "off": "未运行",
}
_SERVICE_TEXT = {
    "running": "正在运行",
    "stopped": "已停止",
    "pending": "正在变更",
}
_START_TEXT = {
    "auto": "自动",
    "manual": "手动",
    "disabled": "已禁用",
}


def _format_uptime(seconds: int | None) -> str:
    if seconds is None:
        return "—"
    remain = max(0, int(seconds))
    days, remain = divmod(remain, 86400)
    hours, remain = divmod(remain, 3600)
    minutes, secs = divmod(remain, 60)
    if days:
        return f"{days}天 {hours}小时 {minutes}分"
    if hours:
        return f"{hours}小时 {minutes}分"
    return f"{minutes}分 {secs}秒"


def _format_bytes(size: int) -> str:
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{int(size)} B"


class _ProbeThread(QThread):
    result_ready = Signal(object)

    def run(self) -> None:
        try:
            snap = probe_runtime()
        except Exception as exc:  # noqa: BLE001 — 探测失败只反映到面板
            snap = {"ok": False, "error": str(exc), "level": "error"}
        self.result_ready.emit(snap)


class _ServiceThread(QThread):
    result_ready = Signal(object)

    def __init__(self, action: str) -> None:
        super().__init__()
        self.action = action

    def run(self) -> None:
        fn = {
            "start": windows_service_start,
            "stop": windows_service_stop,
            "restart": windows_service_restart,
        }[self.action]
        ok, err = fn(AGENT_SERVICE_NAME)
        self.result_ready.emit({"ok": ok, "error": err, "action": self.action})


class _UpdateThread(QThread):
    result_ready = Signal(object)

    def __init__(self, *, apply: bool, manual: bool) -> None:
        super().__init__()
        self.apply = apply
        self.manual = manual

    def run(self) -> None:
        try:
            cfg = load_config(None)
            report = check_for_update(cfg)
            remember_check(report)
            state = load_update_state()
            paused = bool(state.get("paused"))
            should_apply = self.apply and report.get("action") == "upgrade"
            if should_apply and not self.manual:
                if paused or not cfg.update.enabled or not cfg.update.auto_apply:
                    should_apply = False
                elif not report.get("in_window"):
                    should_apply = False
            if should_apply and not in_apply_window(
                datetime.now(),
                cfg.update.apply_after,
                cfg.update.apply_before,
            ):
                should_apply = False
            outcome = {"report": report, "apply": None}
            if should_apply:
                outcome["apply"] = begin_apply(cfg, report, detached=True)
            self.result_ready.emit(outcome)
        except Exception as exc:  # noqa: BLE001
            self.result_ready.emit({"error": str(exc), "report": None, "apply": None})


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        version = package_version_label()
        build = package_build_label()
        title = f"Cornerstone Agent网关控制台 {version}"
        if build:
            title += f"  {build}"
        self.setWindowTitle(title)
        self.resize(760, 720)
        self._tray = None
        self._snap: dict = {}
        self._probe: _ProbeThread | None = None
        self._service_thread: _ServiceThread | None = None
        self._update_thread: _UpdateThread | None = None
        self._applying = False
        self._last_report: dict = {}
        self._force_quit = False
        self._tray_hint_shown = False

        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(12, 12, 12, 12)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        layout = QVBoxLayout(body)
        layout.setSpacing(10)

        self._lamp = QLabel()
        self._lamp.setFixedSize(14, 14)
        self._summary = QLabel("正在读取运行态…")
        self._summary.setWordWrap(True)
        head = QHBoxLayout()
        head.addWidget(self._lamp)
        head.addWidget(self._summary, 1)
        layout.addLayout(head)

        self._process = self._add_group(layout, "进程总览")
        self._service = self._add_group(layout, "服务")
        service_buttons = QHBoxLayout()
        self._btn_start = QPushButton("启动")
        self._btn_stop = QPushButton("停止")
        self._btn_restart = QPushButton("重启")
        self._btn_start.clicked.connect(lambda: self._service_action("start"))
        self._btn_stop.clicked.connect(lambda: self._service_action("stop"))
        self._btn_restart.clicked.connect(lambda: self._service_action("restart"))
        service_buttons.addWidget(self._btn_start)
        service_buttons.addWidget(self._btn_stop)
        service_buttons.addWidget(self._btn_restart)
        service_buttons.addStretch(1)
        self._service_box.layout().addLayout(service_buttons)

        self._port = self._add_group(layout, "端口与健康")
        self._store = self._add_group(layout, "数据存储")
        self._sched = self._add_group(layout, "内部调度")
        self._jobs = self._add_group(layout, "任务摘要")

        links = QGroupBox("快捷入口")
        link_row = QHBoxLayout(links)
        for text, slot in (
            ("打开运维台", self.open_web),
            ("打开日志目录", self.open_logs),
            ("打开配置目录", self.open_config_dir),
        ):
            button = QPushButton(text)
            button.clicked.connect(slot)
            link_row.addWidget(button)
        link_row.addStretch(1)
        layout.addWidget(links)

        self._update = self._add_group(layout, "更新")
        update_row = QHBoxLayout()
        self._btn_check = QPushButton("检查更新")
        self._btn_apply = QPushButton("确认更新并安装")
        self._btn_check.clicked.connect(lambda: self.check_update(apply=False, manual=True))
        self._btn_apply.clicked.connect(self._confirm_and_apply)
        self._btn_apply.setEnabled(False)
        update_row.addWidget(self._btn_check)
        update_row.addWidget(self._btn_apply)
        update_row.addStretch(1)
        self._update_box.layout().addLayout(update_row)

        hint = QLabel("退出控制台不会停止 Agent 服务。更新地址在运维网页配置，仪器安装包也在运维网页推送。")
        hint.setStyleSheet("color:#5c6773;")
        layout.addWidget(hint)
        layout.addStretch(1)

        self.setStyleSheet(
            "QMainWindow, QWidget { background:#f4f6f8; color:#1c2430; font-size:13px; }"
            "QGroupBox { font-weight:600; border:1px solid #d5dbe3; border-radius:8px;"
            " margin-top:12px; padding:12px 10px 8px 10px; background:white; }"
            "QGroupBox::title { subcontrol-origin:margin; left:10px; padding:0 4px; }"
            "QPushButton { padding:6px 12px; }"
        )
        self._set_level("off")

        self._poll = QTimer(self)
        self._poll.setInterval(3000)
        self._poll.timeout.connect(self.refresh)
        self._poll.start()
        self._update_timer = QTimer(self)
        self._update_timer.timeout.connect(self._on_update_timer)
        QTimer.singleShot(400, self.refresh)
        QTimer.singleShot(2500, lambda: self.check_update(apply=False, manual=False))
        QTimer.singleShot(8000, self._arm_update_timer)

    def _add_group(self, layout: QVBoxLayout, title: str) -> QLabel:
        box = QGroupBox(title)
        inner = QVBoxLayout(box)
        label = QLabel("—")
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        inner.addWidget(label)
        layout.addWidget(box)
        setattr(self, f"_{title}", box)
        if title == "服务":
            self._service_box = box
        if title == "更新":
            self._update_box = box
        return label

    def attach_tray(self, tray) -> None:
        self._tray = tray

    def show_normal(self) -> None:
        self.show()
        self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.raise_()
        self.activateWindow()

    def quit_console(self) -> None:
        self._force_quit = True
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance()
        if app is not None:
            app.quit()

    def closeEvent(self, event) -> None:  # noqa: N802 — Qt API
        if self._force_quit or self._applying:
            event.accept()
            return
        event.ignore()
        self.hide()
        if self._tray is not None and not self._tray_hint_shown:
            self._tray_hint_shown = True
            self._tray.showMessage(
                "Cornerstone Agent网关控制台",
                "已最小化到托盘。点击右下角蓝色 A 图标可重新打开。",
                QSystemTrayIcon.MessageIcon.Information,
                4000,
            )

    def _set_level(self, level: str) -> None:
        color = _LEVEL_COLOR.get(level, _LEVEL_COLOR["off"])
        self._lamp.setStyleSheet(f"background:{color}; border-radius:7px;")

    def refresh(self) -> None:
        if self._probe is not None and self._probe.isRunning():
            return
        self._probe = _ProbeThread(self)
        self._probe.result_ready.connect(self._apply_snap)
        self._probe.start()

    def _apply_snap(self, snap: object) -> None:
        if not isinstance(snap, dict):
            return
        self._snap = snap
        if snap.get("error") and not snap.get("service"):
            self._summary.setText(str(snap.get("error")))
            self._set_level("error")
            return
        level = str(snap.get("level") or "off")
        self._set_level(level)
        version = str(snap.get("version") or package_version_label() or "—")
        self._summary.setText(f"{_LEVEL_TEXT.get(level, level)}    版本 {version}")
        if self._tray is not None:
            self._tray.setToolTip(f"Cornerstone Agent网关控制台 — {_LEVEL_TEXT.get(level, level)}")
        self._process.setText(self._process_text(snap))
        self._service.setText(self._service_text(snap))
        self._port.setText(self._port_text(snap))
        self._store.setText(self._store_text(snap))
        self._sched.setText(self._sched_text(snap))
        self._jobs.setText(self._jobs_text(snap))
        self._update.setText(self._update_text(snap))
        self._sync_service_buttons(snap)
        self._sync_apply_button()

    def _process_text(self, snap: dict) -> str:
        build = package_build_label() or "—"
        pid = snap.get("pid")
        return "\n".join(
            [
                f"版本 {snap.get('version') or '—'}    构建 {build}",
                f"运行时间 {_format_uptime(snap.get('uptime_s'))}    PID {pid if pid else '—'}",
                f"配置 {snap.get('config_path') or '—'}",
            ]
        )

    def _service_text(self, snap: dict) -> str:
        service = snap.get("service") or {}
        if not service.get("supported", True):
            return "当前系统没有 Windows 服务。"
        if not service.get("installed"):
            return f"未注册服务 {AGENT_SERVICE_NAME}。开发时可直接运行 cornerstone-agent run。"
        state = _SERVICE_TEXT.get(str(service.get("state") or ""), "未知")
        start = _START_TEXT.get(str(service.get("start_type") or ""), "未知")
        return f"{AGENT_SERVICE_NAME}    {state}    启动类型 {start}"

    def _port_text(self, snap: dict) -> str:
        if snap.get("health_ok"):
            health = "健康检查通过"
        else:
            health = f"健康检查失败：{snap.get('health_error') or '无响应'}"
        return f"监听 {snap.get('listen') or '—'}    {health}"

    def _store_text(self, snap: dict) -> str:
        db = (snap.get("timeseries") or {}).get("db") or {}
        path = db.get("path") or "—"
        if not db.get("exists"):
            return f"{path}\n文件尚未创建"
        size = _format_bytes(int(db.get("size_bytes") or 0))
        readable = "可以打开" if db.get("readable") else f"无法打开 {db.get('error') or ''}".strip()
        return f"{path}\n大小 {size}    修改时间 {db.get('mtime') or '—'}    {readable}"

    def _sched_text(self, snap: dict) -> str:
        rules = snap.get("rules") or {}
        ts = snap.get("timeseries") or {}
        heart = snap.get("heartbeat") or {}
        lines = [
            f"规则引擎 {'开' if rules.get('enabled') else '关'}    工作线程 {rules.get('workers', 0)}",
        ]
        for rule in rules.get("rules") or []:
            finished = rule.get("finished_at") or "尚未执行"
            hits = rule.get("hits")
            hit_text = "—" if hits is None else str(hits)
            lines.append(f"  {rule.get('id')}    最近 {finished}    命中 {hit_text}")
        if rules.get("available") is False and not rules.get("rules"):
            lines.append("  服务未响应时不显示各规则节拍")
        lines.append(
            f"时序调度 {'开' if ts.get('enabled') else '关'}"
            f"    工作线程 {ts.get('workers', 0)}    进行中 {ts.get('inflight', 0)}"
        )
        for job in ts.get("jobs") or []:
            if not job.get("enabled"):
                continue
            finished = job.get("finished_at") or "尚未执行"
            lines.append(f"  {job.get('label') or job.get('id')}    间隔 {job.get('interval_s')}s    最近 {finished}")
        heart_text = "在跑" if heart.get("running") else "未跑"
        last = heart.get("last_tick_at") or "—"
        err = heart.get("last_error") or ""
        lines.append(f"心跳 {heart_text}    间隔 {heart.get('interval_s')}s    最近 {last}")
        if err:
            lines.append(f"  心跳错误 {err}")
        return "\n".join(lines)

    def _jobs_text(self, snap: dict) -> str:
        jobs = snap.get("jobs") or {}
        if not jobs.get("available"):
            return "编排侧进行中 job：服务未连接时无法计数"
        return f"编排侧进行中 job：{int(jobs.get('inflight') or 0)}"

    def _update_text(self, snap: dict) -> str:
        cfg = snap.get("update_config") or {}
        state = snap.get("update_state") or load_update_state()
        report = self._last_report or {}
        if state.get("paused"):
            mode = "已暂停检查"
        elif cfg.get("enabled", True) and cfg.get("auto_apply"):
            mode = "自动安装（不推荐）"
        else:
            mode = "仅手动确认安装"
        share = cfg.get("share_path") or "未配置"
        low = str(share).lower()
        if share != "未配置" and low.startswith(("http://", "https://")):
            user = (cfg.get("username") or "").strip()
            if user:
                pwd = "已配置" if cfg.get("password_set") else "未配置"
                share_hint = f"HTTP 源（Basic 用户 {user}；密码 {pwd}；直连勿走代理）"
            else:
                share_hint = "HTTP 源（无鉴权；直连勿走代理）"
        elif share != "未配置" and low.startswith("ftp://"):
            user = (cfg.get("username") or "").strip()
            pwd = "已配置" if cfg.get("password_set") else "未配置"
            enc = (cfg.get("ftp_path_encoding") or "gbk").strip() or "gbk"
            share_hint = f"在线 FTP（用户 {user or '未配置'}；密码 {pwd}；路径编码 {enc}）"
        elif share != "未配置":
            share_hint = "UNC/本地目录"
        else:
            share_hint = "未配置。请到运维网页填写更新地址"
        remote_ver = str(report.get("remote_version") or state.get("remote_version") or "").strip()
        remote_build = str(report.get("remote_build_id") or state.get("remote_build_id") or "").strip()
        remote_notes = str(report.get("remote_notes") or state.get("remote_notes") or "").strip()
        action = str(report.get("action") or state.get("last_action") or "").strip()
        if remote_ver:
            dsm_line = f"在线最新 {remote_ver}"
            if remote_build:
                dsm_line += f"    构建 {remote_build}"
        else:
            dsm_line = "在线最新 —（请点击「检查更新」）"
        if action == "upgrade":
            status = "发现新版本，请点击「确认更新并安装」"
        elif action == "current":
            status = "已是最新"
        elif action:
            status = str(report.get("message") or state.get("last_result") or action)
        else:
            status = str(state.get("last_result") or "尚未检查")
        lines = [
            f"当前版本 {snap.get('version') or package_version_label()}    构建 {package_build_label() or '—'}",
            dsm_line,
            f"状态 {status}",
            f"更新源 {share}",
            f"源类型 {share_hint}",
            f"更新方式 {mode}    检查间隔 {cfg.get('check_interval_s', 3600)} 秒",
            f"上次检查 {state.get('last_check_at') or '—'}",
        ]
        if remote_notes:
            lines.append(f"说明 {remote_notes}")
        if cfg.get("apply_after") or cfg.get("apply_before"):
            lines.append(
                f"维护窗口 {cfg.get('apply_after') or '00:00'}–{cfg.get('apply_before') or '24:00'}"
            )
        return "\n".join(lines)

    def _sync_service_buttons(self, snap: dict) -> None:
        service = snap.get("service") or {}
        installed = bool(service.get("installed"))
        state = service.get("state")
        busy = self._service_thread is not None and self._service_thread.isRunning()
        self._btn_start.setEnabled(installed and state != "running" and not busy)
        self._btn_stop.setEnabled(installed and state == "running" and not busy)
        self._btn_restart.setEnabled(installed and not busy)

    def _sync_apply_button(self) -> None:
        state = load_update_state()
        action = str((self._last_report or {}).get("action") or state.get("last_action") or "")
        busy = self._update_thread is not None and self._update_thread.isRunning()
        self._btn_apply.setEnabled(action == "upgrade" and not busy and not self._applying)

    def _service_action(self, action: str) -> None:
        if self._service_thread is not None and self._service_thread.isRunning():
            return
        self._service_thread = _ServiceThread(action)
        self._service_thread.result_ready.connect(self._on_service_done)
        self._service_thread.start()
        self._sync_service_buttons(self._snap)

    def _on_service_done(self, result: object) -> None:
        if isinstance(result, dict) and not result.get("ok"):
            QMessageBox.warning(self, "服务操作", str(result.get("error") or "操作失败"))
        self.refresh()

    def open_web(self) -> None:
        url = str(self._snap.get("web_url") or "http://127.0.0.1:8090/ui/")
        QDesktopServices.openUrl(QUrl(url))

    def open_logs(self) -> None:
        path = app_data_dir() / "logs"
        path.mkdir(parents=True, exist_ok=True)
        self._open_dir(path)

    def open_config_dir(self) -> None:
        config_path = str(self._snap.get("config_path") or "")
        folder = Path(config_path).parent if config_path else app_data_dir()
        if not folder.exists():
            QMessageBox.information(self, "配置目录", f"目录不存在：{folder}")
            return
        self._open_dir(folder)

    def _open_dir(self, path: Path) -> None:
        if os.name == "nt":
            os.startfile(str(path))  # noqa: S606 — 打开用户自己的配置/日志目录
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _arm_update_timer(self) -> None:
        try:
            cfg = load_config(None)
            interval_ms = int(max(60.0, float(cfg.update.check_interval_s)) * 1000)
        except Exception:
            interval_ms = 3600 * 1000
        self._update_timer.setInterval(interval_ms)
        if not self._update_timer.isActive():
            self._update_timer.start()

    def _on_update_timer(self) -> None:
        """定时只做检查；仅当配置显式开启 auto_apply 才自动安装。"""
        try:
            cfg = load_config(None)
            auto = bool(cfg.update.auto_apply) and bool(cfg.update.enabled)
        except Exception:
            auto = False
        if load_update_state().get("paused"):
            return
        self.check_update(apply=auto, manual=False)

    def check_update(self, apply: bool = False, manual: bool = False) -> None:
        if self._applying:
            return
        if self._update_thread is not None and self._update_thread.isRunning():
            return
        self._btn_check.setEnabled(False)
        self._btn_apply.setEnabled(False)
        self._update_thread = _UpdateThread(apply=apply, manual=manual)
        self._update_thread.result_ready.connect(self._on_update_done)
        self._update_thread.start()

    def _confirm_and_apply(self) -> None:
        state = load_update_state()
        report = self._last_report or {}
        action = str(report.get("action") or state.get("last_action") or "")
        if action != "upgrade":
            QMessageBox.information(self, "更新", "当前没有可安装的新版本，请先「检查更新」。")
            return
        remote = str(report.get("remote_version") or state.get("remote_version") or "").strip()
        build = str(report.get("remote_build_id") or state.get("remote_build_id") or "").strip()
        notes = str(report.get("remote_notes") or state.get("remote_notes") or "").strip()
        detail = f"将安装在线发布的 {remote or '新版本'}"
        if build:
            detail += f"（构建 {build}）"
        detail += "。\n配置与数据库会保留。是否继续？"
        if notes:
            detail += f"\n\n说明：{notes}"
        answer = QMessageBox.question(
            self,
            "确认更新",
            detail,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.check_update(apply=True, manual=True)

    def _on_update_done(self, outcome: object) -> None:
        self._btn_check.setEnabled(True)
        if not isinstance(outcome, dict):
            self._sync_apply_button()
            return
        if outcome.get("error"):
            QMessageBox.warning(self, "更新", str(outcome["error"]))
            self._sync_apply_button()
            return
        report = outcome.get("report") or {}
        if isinstance(report, dict):
            self._last_report = report
        applied = outcome.get("apply") or {}
        manual = self._update_thread is not None and getattr(self._update_thread, "manual", False)
        self._sync_apply_button()
        self.refresh()
        if applied.get("detached"):
            self._applying = True
            self._force_quit = True
            QMessageBox.information(
                self,
                "更新",
                "将打开更新进度窗口（停止旧版本 → 安装 → 启动服务）。\n"
                "控制台即将退出以释放文件；配置和数据库会保留。",
            )
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance()
            if app is not None:
                app.quit()
            return
        if applied and not applied.get("ok"):
            QMessageBox.warning(self, "更新", str(applied.get("error") or "安装失败"))
            return
        if applied.get("ok"):
            QMessageBox.information(self, "更新", str(applied.get("message") or "已更新"))
            return
        if manual and report.get("message"):
            # 有可升级版本时不弹框打扰，界面已显示「在线最新」与确认按钮
            if report.get("action") != "upgrade":
                QMessageBox.information(self, "更新", str(report.get("message")))
            elif self._tray is not None:
                self._tray.showMessage(
                    "发现新版本",
                    str(report.get("message")),
                    QSystemTrayIcon.MessageIcon.Information,
                    6000,
                )
