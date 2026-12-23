from __future__ import annotations

import sys


def _make_tray_icon(app):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap

    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#1b6fb5"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawEllipse(4, 4, 56, 56)
    painter.setPen(QColor("#ffffff"))
    font = QFont("Segoe UI", 26)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(pix.rect(), int(Qt.AlignmentFlag.AlignCenter), "A")
    painter.end()
    icon = QIcon(pix)
    if icon.isNull():
        style = app.style()
        if style is not None:
            return style.standardIcon(style.StandardPixmap.SP_ComputerIcon)
    return icon


def main() -> int:
    try:
        from PySide6.QtCore import QTimer
        from PySide6.QtGui import QAction
        from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon
    except ImportError:
        print(
            "cornerstone-agent-ui 需要 PySide6。请执行:\n"
            "  pip install -e \".[ui]\"   # 在 CornerstoneAgent 目录\n"
            "或: pip install PySide6",
            file=sys.stderr,
        )
        return 1

    from .build_info import package_version_label
    from .main_window import MainWindow
    from .single_instance import SingleInstanceGuard

    # 让 Windows 托盘/任务栏把本进程识别为独立应用，避免图标被吞进溢出区后难找
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(  # type: ignore[attr-defined]
                "LECO.CornerstoneAgent.Console"
            )
        except Exception:
            pass

    app = QApplication(sys.argv)
    app.setApplicationName("Cornerstone Agent网关控制台")
    app.setQuitOnLastWindowClosed(False)

    guard = SingleInstanceGuard()
    if not guard.try_acquire():
        # 已向首实例发送唤起；不再弹「已在运行」，避免无托盘时被对话框挡住
        return 0

    window = MainWindow()
    guard.bind_activate(window.show_normal)

    tray = QSystemTrayIcon(app)
    tray.setIcon(_make_tray_icon(app))
    version = package_version_label()
    tray.setToolTip(f"Cornerstone Agent网关控制台 {version}".strip())
    tray.setVisible(True)

    menu = QMenu()
    act_show = QAction("打开控制台", menu)
    act_show.triggered.connect(window.show_normal)
    act_web = QAction("打开运维台", menu)
    act_web.triggered.connect(window.open_web)
    act_check = QAction("检查更新", menu)
    act_check.triggered.connect(lambda: window.check_update(apply=False, manual=True))
    act_quit = QAction("退出控制台", menu)
    act_quit.triggered.connect(window.quit_console)
    menu.addAction(act_show)
    menu.addAction(act_web)
    menu.addAction(act_check)
    menu.addSeparator()
    menu.addAction(act_quit)
    tray.setContextMenu(menu)

    def _on_activated(reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            window.show_normal()

    tray.activated.connect(_on_activated)
    tray.show()
    window.attach_tray(tray)
    window.show_normal()

    if QSystemTrayIcon.isSystemTrayAvailable():
        QTimer.singleShot(
            600,
            lambda: tray.showMessage(
                "Cornerstone Agent网关控制台",
                "已在右下角托盘运行。点击图标可重新打开界面。",
                QSystemTrayIcon.MessageIcon.Information,
                5000,
            ),
        )

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
