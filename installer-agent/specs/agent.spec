# -*- mode: python ; coding: utf-8 -*-
# 两个 EXE 须各自 Analysis + MERGE，否则共用一个 a.scripts 时控制台会误跑 run_agent.py
import os

from PyInstaller.utils.hooks import collect_all

block_cipher = None
repo = os.path.abspath(os.path.join(SPECPATH, "..", ".."))
agent_root = os.path.join(repo, "CornerstoneAgent")
src = os.path.join(agent_root, "src")
entrypoints = os.path.join(SPECPATH, "..", "entrypoints")

datas, binaries, hidden = collect_all("cornerstone_agent")
datas += [
    (os.path.join(agent_root, "rules"), "rules"),
    (os.path.join(agent_root, "schemas"), "schemas"),
]
datas_pyside, binaries_pyside, hidden_pyside = collect_all("PySide6")


def _without_unused_qt(items):
    """控制台不用 WebEngine / PDF，避免把这两套 Qt 打进安装包。"""
    skip = ("qtwebengine", "qtpdf", "webengine")
    kept = []
    for item in items:
        blob = item if isinstance(item, str) else " ".join(str(part) for part in item)
        if any(token in blob.lower() for token in skip):
            continue
        kept.append(item)
    return kept


datas_pyside = _without_unused_qt(datas_pyside)
binaries_pyside = _without_unused_qt(binaries_pyside)
hidden_pyside = _without_unused_qt(hidden_pyside)

a = Analysis(
    [os.path.join(entrypoints, "run_agent.py")],
    pathex=[src],
    binaries=binaries,
    datas=datas,
    hiddenimports=hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["PySide6"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

a_ui = Analysis(
    [os.path.join(entrypoints, "run_agent_ui.py")],
    pathex=[src, entrypoints],
    binaries=binaries + binaries_pyside,
    datas=datas + datas_pyside,
    hiddenimports=hidden + hidden_pyside + ["cornerstone_agent.ui.main"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets",
        "PySide6.QtWebEngineQuick",
        "PySide6.QtPdf",
        "PySide6.QtPdfWidgets",
    ],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

MERGE((a, "agent", "agent"), (a_ui, "ui", "agent"))

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)
pyz_ui = PYZ(a_ui.pure, a_ui.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="cornerstone-agent",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    uac_admin=False,
)

exe_ui = EXE(
    pyz_ui,
    a_ui.scripts,
    [],
    exclude_binaries=True,
    name="cornerstone-agent-ui",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    uac_admin=False,
)

coll = COLLECT(
    exe,
    exe_ui,
    a.binaries,
    a.zipfiles,
    a.datas,
    a_ui.binaries,
    a_ui.zipfiles,
    a_ui.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="cornerstone-agent",
)
