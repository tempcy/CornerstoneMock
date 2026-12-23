from __future__ import annotations

from ..updater import local_build, read_installed_build_info


def package_version_label() -> str:
    info = read_installed_build_info()
    version = str(info.get("version") or "").strip()
    if version:
        return version
    return local_build().version


def package_build_label() -> str:
    info = read_installed_build_info()
    return str(info.get("build_id") or "").strip()
