"""配置向导：防火墙规则判断与仪器地址校验。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cornerstone_agent import setup_wizard  # noqa: E402


class _Proc:
    def __init__(self, code: int, out: str):
        self.returncode = code
        self.stdout = out.encode("utf-8")
        self.stderr = b""


class SetupWizardTests(unittest.TestCase):
    def test_firewall_absent_then_opened(self) -> None:
        calls: list[list[str]] = []

        def run(**kwargs):
            args = kwargs["args"]
            calls.append(args)
            if "show" in args:
                if any(item.startswith("add") for item in calls[-1]):
                    pass
                if len([c for c in calls if "add" in c]) == 0:
                    return _Proc(1, "没有与指定标准匹配的规则。")
                return _Proc(0, "规则名称: CornerstoneAgent TCP 8090\n已启用: 是\n")
            return _Proc(0, "Ok.")

        missing = setup_wizard.describe_firewall(8090, run=run)
        self.assertFalse(missing["present"])
        self.assertIn("尚未放行", missing["message"])

        opened_calls: list[list[str]] = []
        state = {"added": False}

        def run_open(**kwargs):
            args = kwargs["args"]
            opened_calls.append(args)
            if "add" in args:
                state["added"] = True
                return _Proc(0, "Ok.")
            if state["added"]:
                return _Proc(0, "Rule Name: CornerstoneAgent TCP 8090\nEnabled: Yes\n")
            return _Proc(1, "No rules match the specified criteria.")

        original = setup_wizard._is_admin
        setup_wizard._is_admin = lambda: True
        try:
            opened = setup_wizard.open_listen_firewall(8090, run=run_open)
        finally:
            setup_wizard._is_admin = original
        self.assertTrue(opened["ok"])
        self.assertTrue(opened["enabled"])
        self.assertTrue(any("add" in args for args in opened_calls))

    def test_firewall_refuses_without_admin(self) -> None:
        def run(**kwargs):
            return _Proc(1, "No rules match the specified criteria.")

        original = setup_wizard._is_admin
        setup_wizard._is_admin = lambda: False
        try:
            result = setup_wizard.open_listen_firewall(8090, run=run)
        finally:
            setup_wizard._is_admin = original
        self.assertFalse(result["ok"])
        self.assertIn("管理员", result["message"])

    def test_probe_rejects_bad_url(self) -> None:
        with self.assertRaises(ValueError):
            setup_wizard.probe_bridge("10.0.0.8:8080")

    def test_network_snapshot_lists_addresses(self) -> None:
        snap = setup_wizard.network_snapshot(listen_host="127.0.0.1", listen_port=8090)
        self.assertTrue(snap["ok"])
        self.assertIsInstance(snap["addresses"], list)
        self.assertEqual(snap["listen_port"], 8090)
        self.assertIn("firewall", snap)


if __name__ == "__main__":
    unittest.main()
