from __future__ import annotations

import re
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtGui import QAction, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .bridge_api import BridgeApiClient, BridgeApiError
from .build_info import package_version_label, packaging_time_label


class _MenuToolButtonSync(QObject):
    """MenuButtonPopup：窄箭头区；主区文字居中；下拉菜单与整钮同宽。"""

    _MENU_ARROW_WIDTH = 28
    _STYLE_TEMPLATE = (
        "QToolButton {{ text-align: center; }}"
        "QToolButton::menu-button {{"
        " width: {aw}px;"
        " subcontrol-origin: border;"
        " subcontrol-position: right center;"
        " border-left: 1px solid palette(mid);"
        " }}"
    )

    def __init__(self, btn: QToolButton, menu: QMenu) -> None:
        super().__init__(btn)
        self._btn = btn
        self._menu = menu
        self._style_text = self._STYLE_TEMPLATE.format(aw=self._MENU_ARROW_WIDTH)
        menu.aboutToShow.connect(self._sync_menu_width)
        self._apply_style_once()

    def _sync_menu_width(self) -> None:
        w = self._btn.width()
        if w > 0:
            self._menu.setFixedWidth(w)

    def _apply_style_once(self) -> None:
        if self._btn.styleSheet() != self._style_text:
            self._btn.setStyleSheet(self._style_text)
from .config_form_panel import ConfigFormPanel
from .config_io import (
    api_base_url,
    append_ui_log,
    config_diff_summary,
    load_config_dict,
    log_file_path,
    merge_config_update,
    resolve_config_path,
    save_config_dict,
)
from .win_admin import (
    windows_service_start,
    windows_service_state,
    windows_service_stop,
)


class MainWindow(QMainWindow):
    _APP_TITLE = "Cornerstone Bridge 网桥控制台"
    _LOG_LEVEL_RE = re.compile(
        r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} (DEBUG|INFO|WARNING|ERROR|CRITICAL)\s"
    )

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(self._build_window_title())
        self.resize(920, 640)

        self._config_path = resolve_config_path()
        self._cfg: Dict[str, Any] = load_config_dict(self._config_path)
        self._api = BridgeApiClient(api_base_url(self._cfg))
        self._log_offset = 0
        self._connections_syncing = False
        self._api_connected = False
        self._pending_update_notified = False

        self._tabs = QTabWidget()
        self.setCentralWidget(self._tabs)

        bar = self.statusBar()
        self._status_bridge = QLabel("Bridge: —")
        self._status_config = QLabel(f"配置: {self._config_path}")
        bar.addWidget(self._status_bridge, 1)
        bar.addPermanentWidget(self._status_config)

        self._build_monitor_tab()
        self._build_queue_tab()
        self._build_notices_tab()
        self._build_update_tab()
        self._build_config_tab()
        self._build_logs_tab()

        self._seen_popup_ids: set[str] = set()
        self._popup_open = False

        self._poll = QTimer(self)
        self._poll.setInterval(2000)
        self._poll.timeout.connect(self._on_poll)
        self._poll.start()

        self._log_poll = QTimer(self)
        self._log_poll.setInterval(1500)
        self._log_poll.timeout.connect(self._refresh_logs)

        QTimer.singleShot(0, self._refresh_all)

    def show_normal(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    @classmethod
    def _build_window_title(cls) -> str:
        ver = package_version_label()
        parts = [cls._APP_TITLE]
        if ver:
            parts.append(f"v{ver}")
        built = packaging_time_label()
        if built:
            parts.append(f"打包 {built}")
        return "  ".join(parts)

    @staticmethod
    def _format_duration(seconds: float) -> str:
        s = max(0, int(seconds))
        if s < 60:
            return f"{s} 秒"
        m, rem = divmod(s, 60)
        if m < 60:
            return f"{m} 分 {rem} 秒"
        h, rem_m = divmod(m, 60)
        return f"{h} 时 {rem_m} 分 {rem} 秒"

    @staticmethod
    def _menu_tool_button(
        text: str,
        default_cb,
        menu_items: List[tuple[str, object]],
    ) -> QToolButton:
        btn = QToolButton()
        btn.setText(text)
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        btn.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        menu = QMenu(btn)
        for label, cb in menu_items:
            menu.addAction(label, cb)
        btn.setMenu(menu)
        btn.clicked.connect(default_cb)
        MainWindow._style_action_button(btn)
        btn._menu_sync = _MenuToolButtonSync(btn, menu)  # type: ignore[attr-defined]
        return btn

    @staticmethod
    def _style_action_button(btn: QWidget) -> None:
        btn.setMinimumHeight(34)
        btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    # --- 连接监控 ---
    def _build_monitor_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)

        top = QHBoxLayout()
        self._btn_refresh_mon = QPushButton("立即刷新")
        self._btn_refresh_mon.clicked.connect(lambda: self._refresh_monitor(notify=True))
        self._chk_auto = QCheckBox("自动刷新 (2s)")
        self._chk_auto.setChecked(True)
        top.addWidget(self._btn_refresh_mon)
        top.addWidget(self._chk_auto)
        top.addStretch()
        layout.addLayout(top)

        sw = QGroupBox("连接开关")
        sw_lay = QVBoxLayout(sw)
        up_row = QHBoxLayout()
        up_row.addWidget(QLabel("上游仪器"))
        self._chk_upstream_conn = QCheckBox("保持连接")
        self._chk_upstream_conn.setChecked(True)
        self._chk_upstream_conn.toggled.connect(self._on_upstream_conn_toggled)
        up_row.addWidget(self._chk_upstream_conn)
        self._lbl_upstream = QLabel("—")
        up_row.addWidget(self._lbl_upstream, 1)
        sw_lay.addLayout(up_row)

        gw_row = QHBoxLayout()
        gw_row.addWidget(QLabel("TCP 网桥"))
        self._chk_tcp_gateway = QCheckBox("接受客户端")
        self._chk_tcp_gateway.setChecked(True)
        self._chk_tcp_gateway.toggled.connect(self._on_tcp_gateway_toggled)
        gw_row.addWidget(self._chk_tcp_gateway)
        self._lbl_tcp_listen = QLabel("—")
        gw_row.addWidget(self._lbl_tcp_listen, 1)
        sw_lay.addLayout(gw_row)
        layout.addWidget(sw)

        grid = QGridLayout()
        self._lbl_api_listen = QLabel("—")
        self._lbl_rcs = QLabel("—")
        self._lbl_encoding = QLabel("—")
        grid.addWidget(QLabel("REST API"), 0, 0)
        grid.addWidget(self._lbl_api_listen, 0, 1)
        grid.addWidget(QLabel("远程控制状态"), 1, 0)
        grid.addWidget(self._lbl_rcs, 1, 1, 1, 3)
        grid.addWidget(QLabel("编码"), 2, 0)
        grid.addWidget(self._lbl_encoding, 2, 1)
        layout.addLayout(grid)

        layout.addWidget(QLabel("TCP 远程客户端"))
        self._tbl_clients = QTableWidget(0, 7)
        self._tbl_clients.setHorizontalHeaderLabels(
            ["客户端地址", "连接时长", "特权 IP", "登录用户", "收到", "发出", "操作"]
        )
        hdr = self._tbl_clients.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self._tbl_clients)

        self._tabs.addTab(w, "连接监控")

    # --- 队列 ---
    def _build_queue_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)
        row = QHBoxLayout()
        self._btn_refresh_q = QPushButton("刷新队列")
        self._btn_refresh_q.clicked.connect(lambda: self._refresh_queue(notify=True))
        self._lbl_queue = QLabel("队列: —")
        row.addWidget(self._btn_refresh_q)
        row.addWidget(self._lbl_queue)
        row.addStretch()
        layout.addLayout(row)

        self._tbl_queue = QTableWidget(0, 5)
        self._tbl_queue.setHorizontalHeaderLabels(
            ["ID", "收到时间", "来源", "样品名", "描述"]
        )
        hdr = self._tbl_queue.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self._tbl_queue)
        self._tabs.addTab(w, "通讯队列")

    # --- 配置 ---
    def _build_update_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)

        tok_box = QGroupBox("本机更新 Token")
        tok_lay = QVBoxLayout(tok_box)
        self._lbl_update_token = QLabel("Token: —")
        self._lbl_update_token.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._lbl_update_token.setWordWrap(True)
        tok_lay.addWidget(self._lbl_update_token)
        tok_row = QHBoxLayout()
        self._btn_token_show = QPushButton("显示/复制")
        self._btn_token_show.clicked.connect(self._show_update_token)
        self._btn_token_edit = QPushButton("修改 Token")
        self._btn_token_edit.clicked.connect(self._edit_update_token)
        self._btn_token_gen = QPushButton("随机生成")
        self._btn_token_gen.clicked.connect(self._generate_update_token)
        tok_row.addWidget(self._btn_token_show)
        tok_row.addWidget(self._btn_token_edit)
        tok_row.addWidget(self._btn_token_gen)
        tok_row.addStretch(1)
        tok_lay.addLayout(tok_row)
        tok_hint = QLabel(
            "每台仪器使用独立 Token。修改后请把新值填到 Agent「仪器整包推送 → 设置勾选仪器 Token」。"
        )
        tok_hint.setWordWrap(True)
        tok_hint.setStyleSheet("color:#5c6773;")
        tok_lay.addWidget(tok_hint)
        layout.addWidget(tok_box)

        box = QGroupBox("Agent 推送的整包更新")
        box_lay = QVBoxLayout(box)
        self._lbl_update_local = QLabel("本机版本: —")
        self._lbl_update_phase = QLabel("状态: —")
        self._lbl_update_pkg = QLabel("待装包: —")
        self._lbl_update_pkg.setWordWrap(True)
        self._lbl_update_msg = QLabel("")
        self._lbl_update_msg.setWordWrap(True)
        box_lay.addWidget(self._lbl_update_local)
        box_lay.addWidget(self._lbl_update_phase)
        box_lay.addWidget(self._lbl_update_pkg)
        box_lay.addWidget(self._lbl_update_msg)

        self._bar_update = QProgressBar()
        self._bar_update.setRange(0, 100)
        self._bar_update.setValue(0)
        self._bar_update.setTextVisible(True)
        box_lay.addWidget(self._bar_update)

        row = QHBoxLayout()
        self._btn_update_refresh = QPushButton("刷新")
        self._btn_update_refresh.clicked.connect(lambda: self._refresh_software_update(notify=True))
        self._btn_update_apply = QPushButton("确认安装")
        self._btn_update_apply.clicked.connect(self._apply_software_update)
        self._btn_update_dismiss = QPushButton("取消待装包")
        self._btn_update_dismiss.clicked.connect(self._dismiss_software_update)
        row.addWidget(self._btn_update_refresh)
        row.addWidget(self._btn_update_apply)
        row.addWidget(self._btn_update_dismiss)
        row.addStretch(1)
        box_lay.addLayout(row)

        hint = QLabel(
            "说明：Agent 推送后不会自动安装。确认后以当前用户打开安装向导；"
            "由安装程序卸载旧版（关 UI/停服务）再装新版，配置保留在当前用户目录。"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#5c6773;")
        box_lay.addWidget(hint)
        layout.addWidget(box)
        layout.addStretch(1)

        # 0 连接 / 1 队列 / 2 运维建议 → 插入为「软件更新」
        self._tabs.insertTab(3, w, "软件更新")
        self._token_revealed = ""

    def _on_poll(self) -> None:
        self._update_bridge_connection_status()
        self._poll_operator_notices()
        self._refresh_software_update(notify=False)
        if not self._chk_auto.isChecked():
            return
        idx = self._tabs.currentIndex()
        if idx == 0:
            self._refresh_monitor()
        elif idx == 1:
            self._refresh_queue()
        elif idx == 2:
            self._refresh_notices()
        # 3=软件更新（上方已刷）；4=配置；5=日志
        if idx == 5:
            self._refresh_logs()

    def _refresh_all(self) -> None:
        self._reload_api_client()
        self._refresh_monitor()
        self._refresh_queue()
        self._refresh_notices()
        self._refresh_software_update(notify=False)
        self._refresh_logs()

    def _refresh_current_tab(self) -> None:
        idx = self._tabs.currentIndex()
        if idx == 0:
            self._refresh_monitor()
        elif idx == 1:
            self._refresh_queue()
        elif idx == 2:
            self._refresh_notices(notify=True)
        elif idx == 3:
            self._refresh_software_update(notify=True)
        elif idx == 5:
            self._refresh_logs(force_full=True)

    def _refresh_software_update(self, *, notify: bool = False) -> None:
        if not hasattr(self, "_lbl_update_phase"):
            return
        if not self._api_connected:
            self._lbl_update_phase.setText("状态: Bridge 未连接")
            self._btn_update_apply.setEnabled(False)
            self._btn_update_dismiss.setEnabled(False)
            if notify:
                QMessageBox.warning(self, "软件更新", f"无法连接 Bridge API ({api_base_url(self._cfg)})")
            return
        try:
            data = self._api.get_software_update()
        except BridgeApiError as e:
            self._lbl_update_phase.setText("状态: 读取失败")
            self._btn_update_apply.setEnabled(False)
            self._btn_update_dismiss.setEnabled(False)
            if notify:
                QMessageBox.warning(self, "软件更新", str(e))
            return

        local = data.get("local") or {}
        phase = str(data.get("phase") or "idle")
        pending = phase == "pending" or bool(data.get("pending"))
        setup = str(data.get("setup_name") or "—")
        ver = str(data.get("version") or "")
        bid = str(data.get("build_id") or "")
        msg = str(data.get("message") or data.get("error") or "")
        progress = data.get("progress")
        try:
            prog_i = int(progress) if progress is not None else (5 if phase == "installing" else (100 if phase in ("done", "error") else 0))
        except (TypeError, ValueError):
            prog_i = 0

        masked = str(data.get("token_masked") or "")
        tlen = data.get("token_length")
        if data.get("tokenConfigured"):
            self._lbl_update_token.setText(
                f"Token: {masked or '已配置'}    长度 {tlen if tlen is not None else '—'}"
            )
        else:
            self._lbl_update_token.setText("Token: 未配置")

        self._lbl_update_local.setText(
            f"本机版本: {local.get('version') or '—'}    构建 {local.get('build_id') or '—'}"
        )
        self._lbl_update_phase.setText(f"状态: {phase}")
        pkg_line = f"待装包: {setup}"
        if ver or bid:
            pkg_line += f"    {ver} {bid}".rstrip()
        self._lbl_update_pkg.setText(pkg_line)
        self._lbl_update_msg.setText(msg)
        self._bar_update.setValue(max(0, min(100, prog_i)))
        self._btn_update_apply.setEnabled(pending)
        self._btn_update_dismiss.setEnabled(pending)

        if pending and not self._pending_update_notified:
            self._pending_update_notified = True
            # 切到软件更新页，避免漏看
            for i in range(self._tabs.count()):
                if self._tabs.tabText(i) == "软件更新":
                    self._tabs.setCurrentIndex(i)
                    break
        if phase in ("idle", "done", "error") and not pending:
            self._pending_update_notified = False

        if notify:
            QMessageBox.information(self, "软件更新", f"状态 {phase}\n{msg or setup}")

    def _show_update_token(self) -> None:
        try:
            data = self._api.get_update_token(reveal=True)
        except BridgeApiError as e:
            QMessageBox.warning(self, "更新 Token", str(e))
            return
        tok = str(data.get("token") or "")
        if not tok:
            QMessageBox.information(self, "更新 Token", "当前未配置 Token。")
            return
        self._token_revealed = tok
        self._lbl_update_token.setText(f"Token: {tok}")
        QApplication.clipboard().setText(tok)
        QMessageBox.information(self, "更新 Token", "已显示并复制到剪贴板。\n请同步到 Agent 该仪器的专属 Token。")

    def _edit_update_token(self) -> None:
        text, ok = QInputDialog.getText(
            self,
            "修改更新 Token",
            "输入新的 CORNERSTONE_UPDATE_TOKEN（将写入本机并即时生效）：",
            QLineEdit.EchoMode.Normal,
            self._token_revealed or "",
        )
        if not ok:
            return
        self._apply_token_change(token=text.strip(), generate=False)

    def _generate_update_token(self) -> None:
        answer = QMessageBox.question(
            self,
            "随机生成 Token",
            "将生成新 Token 并覆盖本机配置。旧 Token 立即失效，需同步到 Agent。是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self._apply_token_change(token="", generate=True)

    def _apply_token_change(self, *, token: str, generate: bool) -> None:
        try:
            result = self._api.post_update_token(token=token, generate=generate, restart=False)
        except BridgeApiError as e:
            QMessageBox.warning(self, "更新 Token", str(e))
            return
        if not result.get("ok"):
            QMessageBox.warning(self, "更新 Token", str(result.get("message") or result.get("error") or "失败"))
            return
        new_tok = str(result.get("token") or token or "")
        if new_tok:
            self._token_revealed = new_tok
            self._lbl_update_token.setText(f"Token: {new_tok}")
            QApplication.clipboard().setText(new_tok)
        self._refresh_software_update()
        extra = str(result.get("message") or "")
        if not result.get("nssm_ok"):
            extra += "\n提示: NSSM 未更新成功时，服务重启后可能回退；可用 scripts\\set-update-token.ps1。"
        QMessageBox.information(
            self,
            "更新 Token",
            (extra or "已更新") + ("\n新 Token 已复制到剪贴板。" if new_tok else ""),
        )

    def _kill_leftover_setups(self) -> None:
        try:
            subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-CimInstance Win32_Process -ErrorAction SilentlyContinue |"
                    " Where-Object { $_.Name -like 'CornerstoneMock-Setup*' } |"
                    " ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }",
                ],
                check=False,
                capture_output=True,
                timeout=30,
            )
        except Exception:  # noqa: BLE001
            pass

    def _launch_setup_wizard_local(self, setup_path: str) -> None:
        """以当前登录用户打开 Inno 向导（同桌面）。

        不在此停服务/杀进程：由安装程序检测旧版 → 卸载（关 UI/停服务）→ 再装新版，
        这样 post-install 的 ``{userappdata}`` 一定是当前用户，避免配置落到 systemprofile。
        """
        setup = Path(setup_path)
        if not setup.is_file():
            raise BridgeApiError(f"安装包不存在: {setup}")

        self._kill_leftover_setups()

        creationflags = 0
        if hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
            creationflags |= int(subprocess.CREATE_NEW_PROCESS_GROUP)
        proc = subprocess.Popen(
            [str(setup)],
            cwd=str(setup.parent),
            close_fds=True,
            creationflags=creationflags,
        )
        if proc.poll() is not None and (proc.returncode or 0) != 0:
            raise BridgeApiError(f"安装向导立即退出（码 {proc.returncode}）")

    def _apply_software_update(self) -> None:
        answer = QMessageBox.question(
            self,
            "确认安装",
            "将以当前用户打开安装向导（非静默）。\n"
            "请在向导中确认卸载旧版后再安装；卸载会关闭本控制台并停止服务。\n"
            "用户配置（%APPDATA%\\CornerstoneMock）会保留。\n\n是否继续？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            result = self._api.post_software_update_apply(client_spawn=True)
        except BridgeApiError as e:
            QMessageBox.warning(self, "软件更新", str(e))
            return
        if not result.get("ok"):
            QMessageBox.warning(self, "软件更新", str(result.get("message") or result.get("error") or "失败"))
            self._refresh_software_update()
            return
        setup = str(result.get("setup_path") or "").strip()
        if not setup:
            QMessageBox.warning(self, "软件更新", "服务未返回安装包路径")
            self._refresh_software_update()
            return
        try:
            self._launch_setup_wizard_local(setup)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "软件更新", f"打开安装向导失败: {exc}")
            self._refresh_software_update()
            return
        QMessageBox.information(
            self,
            "软件更新",
            "安装向导已打开。请按提示先卸载再安装；本控制台可保持打开，"
            "卸载步骤会自动关闭相关界面。",
        )

    def _dismiss_software_update(self) -> None:
        answer = QMessageBox.question(
            self,
            "取消待装包",
            "确定取消 Agent 已推送、尚未安装的整包？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            result = self._api.post_software_update_dismiss()
        except BridgeApiError as e:
            QMessageBox.warning(self, "软件更新", str(e))
            return
        if not result.get("ok"):
            QMessageBox.warning(self, "软件更新", str(result.get("message") or result.get("error") or "失败"))
        self._pending_update_notified = False
        self._refresh_software_update()

    def _build_config_tab(self) -> None:
        w = QWidget()
        outer = QVBoxLayout(w)

        self._config_panel = ConfigFormPanel()
        outer.addWidget(self._config_panel, 1)

        act_box = QGroupBox("配置与服务")
        btn_grid = QGridLayout(act_box)
        btn_grid.setColumnStretch(0, 1)
        btn_grid.setColumnStretch(1, 1)
        btn_grid.setHorizontalSpacing(12)
        btn_grid.setVerticalSpacing(10)

        self._btn_reload_cfg = QPushButton("重新加载")
        self._style_action_button(self._btn_reload_cfg)
        self._btn_save_cfg = self._menu_tool_button(
            "保存配置",
            self._save_config_file,
            [("应用到运行中的 Bridge…", self._apply_runtime_settings)],
        )
        self._btn_open_cfg_dir = QPushButton("打开配置目录")
        self._style_action_button(self._btn_open_cfg_dir)
        self._btn_restart_svc = self._menu_tool_button(
            "重启服务",
            self._restart_bridge_service,
            [("停止 Bridge 服务", self._stop_bridge_service)],
        )

        btn_grid.addWidget(self._btn_reload_cfg, 0, 0)
        btn_grid.addWidget(self._btn_save_cfg, 0, 1)
        btn_grid.addWidget(self._btn_open_cfg_dir, 1, 0)
        btn_grid.addWidget(self._btn_restart_svc, 1, 1)
        outer.addWidget(act_box)

        self._btn_reload_cfg.clicked.connect(self._load_config_form)
        self._btn_open_cfg_dir.clicked.connect(self._open_config_dir)

        self._tabs.addTab(w, "配置")
        self._load_config_form(reload_api=False)

    # --- 日志 ---
    def _build_logs_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)
        row = QHBoxLayout()
        self._btn_clear_log_view = QPushButton("清空视图")
        self._btn_clear_log_view.clicked.connect(lambda: self._log_view.clear())
        self._btn_log_scroll_bottom = QPushButton("滚到底部")
        self._btn_log_scroll_bottom.clicked.connect(self._scroll_log_to_bottom)
        row.addWidget(self._btn_clear_log_view)
        row.addWidget(self._btn_log_scroll_bottom)
        row.addWidget(QLabel("级别:"))
        self._chk_log_debug = QCheckBox("DEBUG")
        self._chk_log_info = QCheckBox("INFO")
        self._chk_log_warning = QCheckBox("WARNING")
        self._chk_log_error = QCheckBox("ERROR")
        for chk in (
            self._chk_log_debug,
            self._chk_log_info,
            self._chk_log_warning,
            self._chk_log_error,
        ):
            chk.setChecked(True)
            chk.toggled.connect(self._on_log_filter_changed)
            row.addWidget(chk)
        row.addStretch()
        layout.addLayout(row)
        self._log_view = QTextEdit()
        self._log_view.setReadOnly(True)
        self._log_view.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        layout.addWidget(self._log_view)
        layout.addWidget(
            QLabel(
                "说明：RQ 类 XML（Status / Sets / Heartbeat 等）默认不写入日志文件；"
                "勾选「详细日志」并点「应用到运行中的 Bridge」后才会出现在此。"
                "向上滚动查看历史时，新日志不会自动跳到底部。"
            )
        )
        self._tabs.addTab(w, "日志")

    def _build_notices_tab(self) -> None:
        w = QWidget()
        layout = QVBoxLayout(w)
        top = QHBoxLayout()
        self._btn_refresh_notices = QPushButton("立即刷新")
        self._btn_refresh_notices.clicked.connect(lambda: self._refresh_notices(notify=True))
        self._lbl_notices_pending = QLabel("未确认: —")
        top.addWidget(self._btn_refresh_notices)
        top.addWidget(self._lbl_notices_pending)
        top.addStretch()
        layout.addLayout(top)

        self._tbl_notices = QTableWidget(0, 6)
        self._tbl_notices.setHorizontalHeaderLabels(
            ["时间", "级别", "来源", "标题", "状态", "操作"]
        )
        hdr = self._tbl_notices.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        hdr.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        self._tbl_notices.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._tbl_notices.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._tbl_notices.cellDoubleClicked.connect(self._on_notice_row_double_clicked)
        layout.addWidget(self._tbl_notices)

        self._txt_notice_detail = QTextEdit()
        self._txt_notice_detail.setReadOnly(True)
        self._txt_notice_detail.setMaximumHeight(160)
        layout.addWidget(QLabel("详情"))
        layout.addWidget(self._txt_notice_detail)

        btns = QHBoxLayout()
        self._btn_ack_notice = QPushButton("已读 / 已处理")
        self._btn_ack_notice.clicked.connect(lambda: self._ack_selected_notice("acked"))
        self._btn_dismiss_notice = QPushButton("忽略")
        self._btn_dismiss_notice.clicked.connect(lambda: self._ack_selected_notice("dismissed"))
        self._btn_copy_notice = QPushButton("复制正文")
        self._btn_copy_notice.clicked.connect(self._copy_selected_notice)
        btns.addWidget(self._btn_ack_notice)
        btns.addWidget(self._btn_dismiss_notice)
        btns.addWidget(self._btn_copy_notice)
        btns.addStretch()
        layout.addLayout(btns)
        layout.addWidget(
            QLabel(
                "说明：智宝 / Agent 下发的运维建议仅供展示与确认，不会自动改仪器。"
                "级别为 reject / maintain 时会置顶弹窗。"
            )
        )
        self._tabs.insertTab(2, w, "运维建议")
        self._notice_rows: List[Dict[str, Any]] = []

    def _apply_offline_placeholders(self) -> None:
        """Bridge 未连接时在页面上显示占位，后台轮询不弹窗。"""
        self._lbl_upstream.setText("Bridge 未连接 — 等待重连…")
        self._lbl_tcp_listen.setText("—")
        self._lbl_api_listen.setText("—")
        self._lbl_rcs.setText("—")
        self._lbl_encoding.setText("—")
        self._tbl_clients.setRowCount(0)
        self._lbl_queue.setText("队列: Bridge 未连接")
        self._tbl_queue.setRowCount(0)

    def _update_bridge_connection_status(self) -> None:
        """左下状态栏：探测 REST API 是否可达（与当前页签无关，随轮询刷新）。"""
        was_connected = self._api_connected
        ok, err = self._api.ping()
        self._api_connected = ok
        base = api_base_url(self._cfg)
        if ok:
            self._status_bridge.setText(f"Bridge: 已连接 {base}")
            self._status_bridge.setStyleSheet("")
            if not was_connected:
                self._refresh_current_tab()
        else:
            self._status_bridge.setText(f"Bridge: 未连接 — {err}")
            self._status_bridge.setStyleSheet("color: #c0392b;")
            if was_connected:
                self._apply_offline_placeholders()

    def _reload_api_client(self) -> None:
        self._cfg = load_config_dict(self._config_path)
        self._api = BridgeApiClient(api_base_url(self._cfg))
        self._update_bridge_connection_status()

    def _refresh_monitor(self, *, notify: bool = False) -> None:
        if notify:
            self._update_bridge_connection_status()
        if not self._api_connected:
            self._apply_offline_placeholders()
            if notify:
                QMessageBox.warning(
                    self,
                    "连接监控",
                    f"无法连接 Bridge API ({api_base_url(self._cfg)})",
                )
            return
        try:
            mon = self._api.get_monitor()
        except BridgeApiError as e:
            self._lbl_upstream.setText(f"错误: {e}")
            if notify:
                QMessageBox.warning(self, "连接监控", str(e))
            return
        up = mon.get("upstream") or {}
        host = up.get("host", "")
        port = up.get("port", "")
        up_enabled = bool(up.get("enabled", True))
        connected = up.get("connected")
        hb = float(up.get("lastHeartbeatReplyAt") or 0)
        hb_txt = (
            datetime.fromtimestamp(hb).strftime("%Y-%m-%d %H:%M:%S")
            if hb > 0
            else "—"
        )
        biz_online = up.get("businessOnline")
        hb_fail = int(up.get("heartbeatFailStreak") or 0)
        cmd_fail = int(up.get("commandFailStreak") or 0)
        buf_n = int(up.get("recvBufferBytes") or 0)
        if not up_enabled:
            state = "已手动断开"
        elif biz_online is not None:
            state = "业务在线" if biz_online else "业务离线"
        else:
            state = "已连接" if connected else "未连接"
        extra = ""
        if hb_fail or cmd_fail:
            extra = f" · HB失败{hb_fail} CMD失败{cmd_fail}"
        if buf_n:
            extra += f" · recv缓冲{buf_n}B"
        self._lbl_upstream.setText(f"{host}:{port} — {state}（心跳 {hb_txt}{extra}）")

        gw = mon.get("tcpGateway") or {}
        gw_enabled = bool(gw.get("enabled", True))
        listen = str(gw.get("listen") or mon.get("tcpListen") or "—")
        self._lbl_tcp_listen.setText(
            f"{listen} — {'接受连接' if gw_enabled else '已暂停（拒绝新连接）'}"
        )

        self._connections_syncing = True
        self._chk_upstream_conn.setChecked(up_enabled)
        self._chk_tcp_gateway.setChecked(gw_enabled)
        self._connections_syncing = False

        self._lbl_api_listen.setText(str(mon.get("apiListen") or "—"))
        rc = mon.get("remoteControl") or {}
        rcs = rc.get("state", "—")
        rerr = rc.get("error") or ""
        self._lbl_rcs.setText(f"{rcs}" + (f" ({rerr})" if rerr else ""))
        self._lbl_encoding.setText(str(mon.get("encoding") or "—"))

        clients: List[Dict[str, Any]] = list(mon.get("tcpClients") or [])
        self._tbl_clients.setRowCount(len(clients))
        for i, c in enumerate(clients):
            peer_txt = str(c.get("peer") or "—")
            if c.get("policyOnly"):
                peer_txt = f"{peer_txt}（策略列表）"
            self._tbl_clients.setItem(i, 0, QTableWidgetItem(peer_txt))
            dur = c.get("connectedSeconds")
            if c.get("policyOnly") or dur is None:
                dur_txt = "—"
            else:
                dur_txt = self._format_duration(float(dur))
            self._tbl_clients.setItem(i, 1, QTableWidgetItem(dur_txt))
            self._tbl_clients.setItem(
                i, 2, QTableWidgetItem("是" if c.get("privileged") else "否")
            )
            self._tbl_clients.setItem(
                i, 3, QTableWidgetItem(str(c.get("logonUser") or "未登录"))
            )
            self._tbl_clients.setItem(
                i, 4, QTableWidgetItem(str(c.get("rxFrames", 0)))
            )
            self._tbl_clients.setItem(
                i, 5, QTableWidgetItem(str(c.get("txFrames", 0)))
            )
            self._tbl_clients.setCellWidget(i, 6, self._client_action_widget(c))

    def _client_action_widget(self, client: Dict[str, Any]) -> QWidget:
        peer_host = str(client.get("peerHost") or "").strip()
        w = QWidget()
        lay = QHBoxLayout(w)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(4)

        btn_block_conn = QPushButton("阻止连接")
        btn_allow_logon = QPushButton("允许登录")
        btn_unblock_conn = QPushButton("解除阻止连接")
        btn_disallow_logon = QPushButton("移除允许登录")
        btn_allow_query = QPushButton("允许查询")
        btn_disallow_query = QPushButton("移除允许查询")
        btn_priv = QPushButton("设特权")

        connect_blocked = bool(client.get("connectBlocked"))
        logon_allowed = bool(client.get("logonAllowed"))
        query_allowed = bool(client.get("queryAllowed"))

        if connect_blocked:
            btn_block_conn.setVisible(False)
            btn_unblock_conn.setToolTip("从连接阻止列表移除此 IP")
        else:
            btn_unblock_conn.setVisible(False)

        if logon_allowed:
            btn_allow_logon.setVisible(False)
            btn_disallow_logon.setToolTip("从登录允许列表移除此 IP")
        else:
            btn_disallow_logon.setVisible(False)

        if query_allowed:
            btn_allow_query.setVisible(False)
            btn_disallow_query.setToolTip("从查询允许列表移除此 IP")
        else:
            btn_disallow_query.setVisible(False)

        if client.get("privileged"):
            btn_priv.setEnabled(False)
            btn_priv.setToolTip("当前已是 AddSamples 直通特权 IP")

        if peer_host:
            btn_block_conn.clicked.connect(
                lambda _checked=False, h=peer_host: self._client_ip_policy("blockConnect", h)
            )
            btn_allow_logon.clicked.connect(
                lambda _checked=False, h=peer_host: self._client_ip_policy("allowLogon", h)
            )
            btn_unblock_conn.clicked.connect(
                lambda _checked=False, h=peer_host: self._client_ip_policy("unblockConnect", h)
            )
            btn_disallow_logon.clicked.connect(
                lambda _checked=False, h=peer_host: self._client_ip_policy("disallowLogon", h)
            )
            btn_allow_query.clicked.connect(
                lambda _checked=False, h=peer_host: self._client_ip_policy("allowQuery", h)
            )
            btn_disallow_query.clicked.connect(
                lambda _checked=False, h=peer_host: self._client_ip_policy("disallowQuery", h)
            )
            btn_priv.clicked.connect(
                lambda _checked=False, h=peer_host: self._client_ip_policy("setPrivileged", h)
            )
        else:
            for btn in (
                btn_block_conn,
                btn_allow_logon,
                btn_allow_query,
                btn_unblock_conn,
                btn_disallow_logon,
                btn_disallow_query,
                btn_priv,
            ):
                btn.setEnabled(False)

        lay.addWidget(btn_block_conn)
        lay.addWidget(btn_unblock_conn)
        lay.addWidget(btn_allow_logon)
        lay.addWidget(btn_disallow_logon)
        lay.addWidget(btn_allow_query)
        lay.addWidget(btn_disallow_query)
        lay.addWidget(btn_priv)
        return w

    def _client_ip_policy(self, action: str, peer_host: str) -> None:
        labels = {
            "blockConnect": "阻止连接",
            "allowLogon": "允许登录",
            "unblockConnect": "解除阻止连接",
            "disallowLogon": "移除允许登录",
            "allowQuery": "允许查询",
            "disallowQuery": "移除允许查询",
            "setPrivileged": "设特权 IP",
        }
        title = labels.get(action, "IP 策略")
        if action == "blockConnect":
            msg = f"将 {peer_host} 加入连接阻止列表并断开其现有连接？"
        elif action == "allowLogon":
            msg = (
                f"将 {peer_host} 加入登录允许列表？\n"
                "仅列表内 IP 的 Logon / Logoff 可转发仪器或合成应答。"
            )
        elif action == "unblockConnect":
            msg = f"将 {peer_host} 从连接阻止列表移除？移除后该 IP 可重新连接 TCP 网桥。"
        elif action == "disallowLogon":
            msg = f"将 {peer_host} 从登录允许列表移除？移除后该 IP 的 Logon / Logoff 将被丢弃。"
        elif action == "allowQuery":
            msg = (
                f"将 {peer_host} 加入查询允许列表？\n"
                "仅列表内 IP 的 RQ 类指令（Status / Sets / Heartbeat 等）可转发仪器。"
            )
        elif action == "disallowQuery":
            msg = f"将 {peer_host} 从查询允许列表移除？移除后该 IP 的 RQ 类指令将被丢弃。"
        else:
            msg = f"将 {peer_host} 设为唯一的 AddSamples 直通特权 IP？"
        if QMessageBox.question(self, title, msg) != QMessageBox.StandardButton.Yes:
            return
        try:
            out = self._api.post_client_ip_policy(action, peer_host)
        except BridgeApiError as e:
            QMessageBox.warning(self, title, str(e))
            return
        notes = out.get("notes") or []
        persist_err = str(out.get("persistError") or "").strip()
        if persist_err:
            notes.append(f"写回配置失败: {persist_err}")
        if notes:
            QMessageBox.information(self, title, "\n".join(str(n) for n in notes))
        self._refresh_monitor()

    def _apply_connections(self, *, upstream: Optional[bool] = None, tcp_gateway: Optional[bool] = None) -> None:
        body: Dict[str, Any] = {}
        if upstream is not None:
            body["upstreamEnabled"] = upstream
        if tcp_gateway is not None:
            body["tcpGatewayEnabled"] = tcp_gateway
        try:
            out = self._api.put_connections(body)
        except BridgeApiError as e:
            QMessageBox.warning(self, "连接开关", str(e))
            self._refresh_monitor()
            return
        notes = out.get("notes") or []
        if notes:
            QMessageBox.information(self, "连接开关", "\n".join(str(n) for n in notes))
        self._refresh_monitor()

    def _on_upstream_conn_toggled(self, checked: bool) -> None:
        if self._connections_syncing:
            return
        self._apply_connections(upstream=checked)

    def _on_tcp_gateway_toggled(self, checked: bool) -> None:
        if self._connections_syncing:
            return
        if not checked:
            if (
                QMessageBox.question(
                    self,
                    "TCP 网桥",
                    "关闭后将断开所有已连接的 TCP 客户端，并拒绝新连接。继续？",
                )
                != QMessageBox.StandardButton.Yes
            ):
                self._connections_syncing = True
                self._chk_tcp_gateway.setChecked(True)
                self._connections_syncing = False
                return
        self._apply_connections(tcp_gateway=checked)

    def _refresh_queue(self, *, notify: bool = False) -> None:
        if notify:
            self._update_bridge_connection_status()
        if not self._api_connected:
            self._lbl_queue.setText("队列: Bridge 未连接")
            self._tbl_queue.setRowCount(0)
            if notify:
                QMessageBox.warning(
                    self,
                    "队列",
                    f"无法连接 Bridge API ({api_base_url(self._cfg)})",
                )
            return
        try:
            data = self._api.get_queue()
        except BridgeApiError as e:
            self._lbl_queue.setText("队列: 获取失败")
            self._tbl_queue.setRowCount(0)
            if notify:
                QMessageBox.warning(self, "队列", str(e))
            return
        items: List[Dict[str, Any]] = list(data.get("items") or [])
        current = len(items)
        try:
            mon = self._api.get_monitor()
            q = mon.get("queue") or {}
            q_max = q.get("max")
            if q_max is not None:
                self._lbl_queue.setText(f"队列: {q.get('current', current)} / {q_max}")
            else:
                self._lbl_queue.setText(f"队列: {current}")
        except BridgeApiError:
            self._lbl_queue.setText(f"队列: {current}")
        self._tbl_queue.setRowCount(len(items))
        for i, it in enumerate(items):
            self._tbl_queue.setItem(i, 0, QTableWidgetItem(str(it.get("id") or "")))
            self._tbl_queue.setItem(
                i, 1, QTableWidgetItem(str(it.get("receivedAtText") or ""))
            )
            self._tbl_queue.setItem(i, 2, QTableWidgetItem(str(it.get("peer") or "")))
            self._tbl_queue.setItem(
                i, 3, QTableWidgetItem(str(it.get("sampleName") or ""))
            )
            self._tbl_queue.setItem(
                i, 4, QTableWidgetItem(str(it.get("sampleDescription") or ""))
            )

    def _load_config_form(self, *, reload_api: bool = True) -> None:
        self._config_path = resolve_config_path()
        self._cfg = load_config_dict(self._config_path)
        self._status_config.setText(f"配置: {self._config_path}")
        self._config_panel.load_from_dict(self._cfg)
        if reload_api:
            self._reload_api_client()

    def _form_to_updates(self) -> Dict[str, Any]:
        return self._config_panel.to_updates()

    def _save_config_file(self) -> None:
        updates = self._form_to_updates()
        before = load_config_dict(self._config_path)
        merged = merge_config_update(before, updates)
        try:
            path = save_config_dict(merged, self._config_path)
        except OSError as e:
            append_ui_log(self._cfg, f"UI save config {self._config_path} failed: {e}", "WARNING")
            QMessageBox.critical(self, "保存配置", str(e))
            return
        self._config_path = path
        self._cfg = merged
        append_ui_log(
            merged,
            f"UI save config {path}: {config_diff_summary(before, merged) or 'no change'}",
        )
        QMessageBox.information(
            self,
            "保存配置",
            f"已写入:\n{path}\n\n多数项需重启 Bridge 后生效。",
        )
        self._reload_api_client()

    def _apply_runtime_settings(self) -> None:
        updates = self._form_to_updates()
        before = load_config_dict(self._config_path)
        merged = merge_config_update(before, updates)
        try:
            save_config_dict(merged, self._config_path)
        except OSError as e:
            append_ui_log(self._cfg, f"UI apply settings: save {self._config_path} failed: {e}", "WARNING")
            QMessageBox.critical(self, "应用设置", f"保存配置失败: {e}")
            return
        self._cfg = merged
        append_ui_log(
            merged,
            f"UI apply settings, saved {self._config_path}: "
            f"{config_diff_summary(before, merged) or 'no change'}",
        )
        self._reload_api_client()

        body = {
            "tcpListenHost": str(self._config_panel.get("host", "")).strip(),
            "tcpListenPort": int(self._config_panel.get("port", 54321)),
            "upstreamHost": str(self._config_panel.get("upstream_host", "")).strip(),
            "upstreamPort": int(self._config_panel.get("upstream_port", 12345)),
            "privilegedAddSamplesHost": str(
                self._config_panel.get("privileged_add_samples_host", "")
            ).strip(),
            "queueMax": int(self._config_panel.get("add_samples_queue_size", 8)),
            "logVerboseGateway": bool(self._config_panel.get("log_verbose_gateway", False)),
            "logLevel": str(self._config_panel.get("log_level", "info")),
            "persistToConfigFile": True,
        }
        try:
            out = self._api.put_settings(body)
        except BridgeApiError as e:
            QMessageBox.warning(
                self,
                "应用设置",
                f"配置已保存，但 Bridge API 未响应:\n{e}\n\n请确认 Bridge 已启动。",
            )
            return
        notes = out.get("notes") or []
        msg = (
            "已保存配置并提交到运行中的 Bridge。\n\n"
            "无需重启即可生效：上游地址（自动重连）、队列上限、特权 IP、"
            "log_verbose_gateway、控制台 log_level。\n"
            "须重启 Bridge 服务：TCP/REST 监听端口、instrument_long_connection、"
            "log_file 路径等。"
        )
        if out.get("restartRequired"):
            msg += "\n\n本次修改包含监听地址变更：请重启 Bridge 后才会真正绑定新端口。"
        if notes:
            msg += "\n\n" + "\n".join(str(n) for n in notes)
        if out.get("persistOk") is False and out.get("persistError"):
            msg += f"\n\nHub 写回配置文件: {out.get('persistError')}"
        QMessageBox.information(self, "应用设置", msg)
        self._log_offset = 0
        self._log_view.clear()
        self._refresh_monitor()

    def _open_config_dir(self) -> None:
        path = self._config_path.parent
        subprocess.Popen(["explorer", str(path)])

    def _stop_bridge_service(self) -> None:
        svc = "CornerstoneBridge"
        if windows_service_state(svc) == "stopped":
            QMessageBox.information(self, "停止服务", f"{svc} 服务当前未运行。")
            self._reload_api_client()
            return
        if (
            QMessageBox.question(
                self,
                "停止服务",
                f"将停止 Windows 服务 {svc}（需要管理员权限）。继续？",
            )
            != QMessageBox.StandardButton.Yes
        ):
            return
        append_ui_log(self._cfg, f"UI stop service {svc} requested")
        ok, err = windows_service_stop(svc)
        if not ok:
            append_ui_log(self._cfg, f"UI stop service {svc} failed: {err}", "WARNING")
            QMessageBox.warning(self, "停止服务", f"停止失败:\n{err}")
            return
        append_ui_log(self._cfg, f"UI stop service {svc} done")
        QMessageBox.information(self, "停止服务", f"{svc} 服务已停止。")
        self._reload_api_client()

    def _restart_bridge_service(self) -> None:
        svc = "CornerstoneBridge"
        was_stopped = windows_service_state(svc) == "stopped"
        if was_stopped:
            title, prompt = (
                "启动服务",
                f"将启动 Windows 服务 {svc}（需要管理员权限）。继续？",
            )
        else:
            title, prompt = (
                "重启服务",
                f"将重启 Windows 服务 {svc}（需要管理员权限）。继续？",
            )
        if (
            QMessageBox.question(self, title, prompt)
            != QMessageBox.StandardButton.Yes
        ):
            return
        op = "start" if was_stopped else "restart"
        append_ui_log(self._cfg, f"UI {op} service {svc} requested")
        if not was_stopped:
            ok, err = windows_service_stop(svc)
            if not ok:
                append_ui_log(self._cfg, f"UI restart service {svc}: stop failed: {err}", "WARNING")
                QMessageBox.warning(self, "重启服务", f"停止失败:\n{err}")
                return
        ok, err = windows_service_start(svc)
        if not ok:
            append_ui_log(self._cfg, f"UI {op} service {svc}: start failed: {err}", "WARNING")
            QMessageBox.warning(
                self,
                title,
                f"{'启动' if was_stopped else '启动（重启）'}失败:\n{err}",
            )
            return
        append_ui_log(self._cfg, f"UI {op} service {svc} done")
        done = f"{svc} 服务已启动。" if was_stopped else f"{svc} 服务已重启。"
        QMessageBox.information(self, title, done)
        time.sleep(1.0)
        self._refresh_all()

    def _enabled_log_levels(self) -> set[str]:
        levels: set[str] = set()
        if self._chk_log_debug.isChecked():
            levels.add("DEBUG")
        if self._chk_log_info.isChecked():
            levels.add("INFO")
        if self._chk_log_warning.isChecked():
            levels.add("WARNING")
        if self._chk_log_error.isChecked():
            levels.update({"ERROR", "CRITICAL"})
        return levels

    def _filter_log_text(self, text: str) -> str:
        if not text:
            return ""
        enabled = self._enabled_log_levels()
        if not enabled:
            return ""
        out: List[str] = []
        show_continuation = False
        for line in text.splitlines(keepends=True):
            m = self._LOG_LEVEL_RE.match(line)
            if m:
                show_continuation = m.group(1) in enabled
                if show_continuation:
                    out.append(line)
            elif show_continuation:
                out.append(line)
        return "".join(out)

    def _log_scroll_at_bottom(self) -> bool:
        sb = self._log_view.verticalScrollBar()
        return sb.maximum() <= 0 or sb.value() >= sb.maximum() - 2

    def _scroll_log_to_bottom(self) -> None:
        sb = self._log_view.verticalScrollBar()
        sb.setValue(sb.maximum())
        cursor = self._log_view.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self._log_view.setTextCursor(cursor)

    def _append_log_text(self, text: str) -> None:
        if not text:
            return
        at_bottom = self._log_scroll_at_bottom()
        cursor = self._log_view.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text)
        if at_bottom:
            sb = self._log_view.verticalScrollBar()
            sb.setValue(sb.maximum())

    def _on_log_filter_changed(self) -> None:
        self._log_offset = 0
        self._log_view.clear()
        self._refresh_logs(force_full=True)

    def _refresh_logs(self, *, force_full: bool = False) -> None:
        path = log_file_path(self._cfg)
        if not path.is_file():
            self._log_view.setPlainText(f"日志文件不存在: {path}")
            self._log_offset = 0
            return
        replace_all = force_full
        try:
            size = path.stat().st_size
            if size < self._log_offset:
                self._log_offset = 0
                self._log_view.clear()
                replace_all = True
            elif force_full:
                self._log_offset = 0
                self._log_view.clear()
            with path.open("r", encoding="utf-8", errors="replace") as f:
                f.seek(self._log_offset)
                chunk = f.read()
                self._log_offset = f.tell()
        except OSError as e:
            self._log_view.setPlainText(str(e))
            return
        filtered = self._filter_log_text(chunk)
        if not filtered:
            return
        if replace_all:
            self._log_view.setPlainText(filtered)
            sb = self._log_view.verticalScrollBar()
            sb.setValue(sb.maximum())
        else:
            self._append_log_text(filtered)

    # --- 运维建议下行 ---

    def _poll_operator_notices(self) -> None:
        if not self._api_connected or self._popup_open:
            return
        try:
            data = self._api.get_operator_notices(pending_only=True)
        except BridgeApiError:
            return
        popup_ids = list(data.get("popupIds") or [])
        items = {str(it.get("noticeId") or ""): it for it in (data.get("items") or [])}
        for nid in popup_ids:
            if not nid or nid in self._seen_popup_ids:
                continue
            notice = items.get(nid)
            if not notice:
                continue
            self._seen_popup_ids.add(nid)
            self._show_notice_popup(notice)
            break  # 一次只弹一条，避免刷屏

    def _refresh_notices(self, *, notify: bool = False) -> None:
        if notify:
            self._update_bridge_connection_status()
        if not self._api_connected:
            self._lbl_notices_pending.setText("未确认: Bridge 未连接")
            self._tbl_notices.setRowCount(0)
            self._notice_rows = []
            if notify:
                QMessageBox.warning(self, "运维建议", "无法连接 Bridge API")
            return
        try:
            data = self._api.get_operator_notices()
        except BridgeApiError as e:
            if notify:
                QMessageBox.warning(self, "运维建议", str(e))
            return
        items = list(data.get("items") or [])
        self._notice_rows = items
        pending = int(data.get("pendingCount") or 0)
        self._lbl_notices_pending.setText(f"未确认: {pending}")
        self._tbl_notices.setRowCount(len(items))
        for i, it in enumerate(items):
            self._tbl_notices.setItem(i, 0, QTableWidgetItem(str(it.get("createdAtText") or "")))
            self._tbl_notices.setItem(i, 1, QTableWidgetItem(str(it.get("severity") or "")))
            self._tbl_notices.setItem(i, 2, QTableWidgetItem(str(it.get("source") or "")))
            self._tbl_notices.setItem(i, 3, QTableWidgetItem(str(it.get("title") or "")))
            self._tbl_notices.setItem(i, 4, QTableWidgetItem(str(it.get("status") or "")))
            op = "查看"
            if it.get("status") == "pending":
                op = "待确认"
            self._tbl_notices.setItem(i, 5, QTableWidgetItem(op))
            self._tbl_notices.item(i, 0).setData(Qt.ItemDataRole.UserRole, str(it.get("noticeId") or ""))

    def _selected_notice(self) -> Optional[Dict[str, Any]]:
        row = self._tbl_notices.currentRow()
        if row < 0 or row >= len(self._notice_rows):
            return None
        return self._notice_rows[row]

    def _on_notice_row_double_clicked(self, row: int, _col: int) -> None:
        if row < 0 or row >= len(self._notice_rows):
            return
        self._show_notice_detail(self._notice_rows[row])

    def _show_notice_detail(self, notice: Dict[str, Any]) -> None:
        lines = [
            f"标题: {notice.get('title') or ''}",
            f"级别: {notice.get('severity') or ''}    来源: {notice.get('source') or ''}",
            f"状态: {notice.get('status') or ''}    ID: {notice.get('noticeId') or ''}",
            "",
            str(notice.get("message") or ""),
        ]
        actions = notice.get("actions") or []
        if actions:
            lines.append("")
            lines.append("建议步骤:")
            for a in actions:
                if isinstance(a, dict):
                    lines.append(f"- {a.get('label') or a.get('text') or a}")
                else:
                    lines.append(f"- {a}")
        evidence = notice.get("evidence") or []
        if evidence:
            lines.append("")
            lines.append("依据:")
            for e in evidence[:12]:
                lines.append(f"- {e}")
        self._txt_notice_detail.setPlainText("\n".join(lines))

    def _ack_selected_notice(self, action: str) -> None:
        notice = self._selected_notice()
        if not notice:
            QMessageBox.information(self, "运维建议", "请先选择一条建议")
            return
        nid = str(notice.get("noticeId") or "")
        if not nid:
            return
        try:
            self._api.ack_operator_notice(nid, action=action, acked_by="bridge-ui")
        except BridgeApiError as e:
            QMessageBox.warning(self, "运维建议", str(e))
            return
        self._refresh_notices()

    def _copy_selected_notice(self) -> None:
        notice = self._selected_notice()
        if not notice:
            return
        text = f"{notice.get('title') or ''}\n{notice.get('message') or ''}".strip()
        from PySide6.QtWidgets import QApplication

        QApplication.clipboard().setText(text)

    def _show_notice_popup(self, notice: Dict[str, Any]) -> None:
        self._popup_open = True
        try:
            self.show_normal()
            self._tabs.setCurrentIndex(2)
            self._show_notice_detail(notice)
            sev = str(notice.get("severity") or "")
            title = f"运维建议 [{sev}] {notice.get('title') or ''}"
            msg = str(notice.get("message") or "")
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle(title[:80] or "运维建议")
            box.setText(msg[:2000] or "(无正文)")
            box.setInformativeText("请现场确认后在「运维建议」页签点已读/已处理。")
            ack_btn = box.addButton("已读 / 已处理", QMessageBox.ButtonRole.AcceptRole)
            box.addButton("稍后处理", QMessageBox.ButtonRole.RejectRole)
            box.setWindowModality(Qt.WindowModality.ApplicationModal)
            box.exec()
            if box.clickedButton() is ack_btn:
                nid = str(notice.get("noticeId") or "")
                if nid:
                    try:
                        self._api.ack_operator_notice(nid, action="acked", acked_by="bridge-ui-popup")
                    except BridgeApiError:
                        pass
                    self._refresh_notices()
        finally:
            self._popup_open = False
