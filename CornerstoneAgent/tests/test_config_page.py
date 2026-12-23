"""配置页：生成正式配置文件，并在页面上改身份 / 仪器。"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cornerstone_agent.config import (  # noqa: E402
    AgentConfig,
    PrivacyConfig,
    config_file_status,
    merge_config_from_ui,
    save_config_file,
    save_timeseries_config,
    zhibao_access_error,
)
from cornerstone_agent.ui_api import build_config_view  # noqa: E402


class ConfigPageTests(unittest.TestCase):
    def _example_cfg(self, root: Path) -> AgentConfig:
        example = root / "cornerstone-agent.config.example.json"
        example.write_text(
            json.dumps({"identity": {"org_id": "keep-me"}, "note": "example"}, ensure_ascii=False),
            encoding="utf-8",
        )
        return AgentConfig.from_mapping(
            {
                "identity": {
                    "org_id": "acme",
                    "lab_id": "lab-local-01",
                    "instrument_id": "CS-LOCAL-01",
                }
            },
            config_path=str(example),
        )

    def test_generate_writes_sibling_and_keeps_example(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = self._example_cfg(root)
            status = config_file_status(cfg)
            self.assertTrue(status["needs_generate"])
            self.assertTrue(status["loaded_example"])
            new, reasons = merge_config_from_ui(
                cfg,
                {
                    "identity": {
                        "org_id": "baowu",
                        "lab_id": "lab-ef",
                        "instrument_id": "ON1",
                        "agent_id": "agent-ef-on1",
                    },
                    "bridge": {"base_url": "http://10.0.0.8:8080", "timeout_s": 45},
                    "instruments": [
                        {
                            "instrument_id": "ON1",
                            "bridge_url": "http://10.0.0.8:8080",
                            "lab_id": "lab-ef",
                        },
                        {
                            "instrument_id": "GC2",
                            "bridge_url": "http://10.0.0.9:8080/",
                        },
                    ],
                },
            )
            self.assertEqual(reasons, [])
            path = save_config_file(cfg, new, create_only=True)
            self.assertEqual(path.name, "cornerstone-agent.config.json")
            example = root / "cornerstone-agent.config.example.json"
            self.assertEqual(json.loads(example.read_text(encoding="utf-8"))["identity"]["org_id"], "keep-me")
            written = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(written["identity"]["lab_id"], "lab-ef")
            self.assertEqual(written["instruments"][0]["instrument_id"], "ON1")
            self.assertEqual(written["instruments"][1]["bridge_url"], "http://10.0.0.9:8080")
            self.assertEqual(written["bridge"]["timeout_s"], 45)
            with self.assertRaises(FileExistsError):
                save_config_file(cfg, new, create_only=True)

            written["site"] = "BH0"
            path.write_text(json.dumps(written, ensure_ascii=False), encoding="utf-8")
            newer, restart = merge_config_from_ui(
                new,
                {"orchestrator": {"listen_port": 8092}},
            )
            self.assertTrue(any("监听" in item for item in restart))
            newer.config_path = str(example)
            save_config_file(newer, newer, create_only=False)
            again = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(again["site"], "BH0")
            self.assertEqual(again["orchestrator"]["listen_port"], 8092)
            self.assertEqual(again["identity"]["lab_id"], "lab-ef")

            live = AgentConfig.from_mapping(again, config_path=str(path))
            status = config_file_status(live)
            self.assertFalse(status["needs_generate"])
            self.assertTrue(status["config_exists"])

    def test_rejects_bad_instrument_rows(self) -> None:
        cfg = AgentConfig.from_mapping({}, config_path="cornerstone-agent.config.json")
        with self.assertRaises(ValueError):
            merge_config_from_ui(
                cfg,
                {"instruments": [{"instrument_id": "ON1", "bridge_url": "10.0.0.8:8080"}]},
            )
        with self.assertRaises(ValueError):
            merge_config_from_ui(
                cfg,
                {
                    "instruments": [
                        {"instrument_id": "ON1", "bridge_url": "http://10.0.0.8:8080"},
                        {"instrument_id": "ON1", "bridge_url": "http://10.0.0.9:8080"},
                    ]
                },
            )

    def test_timeseries_save_creates_real_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = self._example_cfg(root)
            path = save_timeseries_config(cfg, cfg.timeseries)
            self.assertEqual(path.name, "cornerstone-agent.config.json")
            example = json.loads((root / "cornerstone-agent.config.example.json").read_text(encoding="utf-8"))
            self.assertEqual(example["note"], "example")
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertIn("widgets", [job["id"] for job in raw["timeseries"]["jobs"]])

    def test_relative_registry_stays_beside_config(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            cfg = AgentConfig.from_mapping(
                {"orchestrator": {"registry_path": "agent_registry.json"}},
                config_path=str(root / "cornerstone-agent.config.json"),
            )
            self.assertEqual(cfg.registry_file(), (root / "agent_registry.json").resolve())
            from cornerstone_agent.registry import AgentRegistry

            reg = AgentRegistry(cfg.registry_file(), online_ttl_s=90)
            reg.register(
                org_id="acme",
                lab_id="lab-1",
                instrument_id="CS-1",
                bridge_url="http://127.0.0.1:8081",
            )
            self.assertTrue((root / "agent_registry.json").is_file())
            self.assertFalse((root / "agent_registry.json.tmp").exists())

    def test_privacy_key_and_update_address_round_trip(self) -> None:
        cfg = AgentConfig.from_mapping(
            {
                "privacy": {"zhibao_api_key": "secret-1"},
                "update": {
                    "share_path": "http://10.0.0.5/AgentReleases",
                    "username": "updater",
                    "password": "keep-me",
                },
                "instrument_update": {"update_tokens": {"GC8": "tok-gc8"}, "password": "iu-pass"},
            },
            config_path="cornerstone-agent.config.json",
        )
        view = build_config_view(cfg)
        self.assertNotIn("zhibao_api_key", view["privacy"])
        self.assertTrue(view["privacy"]["zhibao_key_set"])
        self.assertNotIn("password", view["update"])
        self.assertTrue(view["update"]["password_set"])
        merged, _reasons = merge_config_from_ui(
            cfg,
            {
                "privacy": {"redact_sample_names": True, "zhibao_require_key": True, "zhibao_api_key": ""},
                "update": {"share_path": "http://10.0.0.8/AgentReleases", "password": "", "auto_apply": True},
                "instrument_update": {"share_path": "http://10.0.0.8/MockReleases", "password": ""},
            },
        )
        self.assertTrue(merged.privacy.zhibao_require_key)
        self.assertEqual(merged.privacy.zhibao_api_key, "secret-1")
        self.assertEqual(merged.update.share_path, "http://10.0.0.8/AgentReleases")
        self.assertEqual(merged.update.password, "keep-me")
        self.assertTrue(merged.update.auto_apply)
        self.assertEqual(merged.instrument_update.share_path, "http://10.0.0.8/MockReleases")
        self.assertEqual(merged.instrument_update.password, "iu-pass")
        self.assertEqual(merged.instrument_update.update_tokens["GC8"], "tok-gc8")
        with self.assertRaises(ValueError):
            merge_config_from_ui(
                AgentConfig.from_mapping({}, config_path="cornerstone-agent.config.json"),
                {"privacy": {"zhibao_require_key": True, "zhibao_api_key": ""}},
            )
        priv = PrivacyConfig(zhibao_require_key=True, zhibao_api_key="abc")
        self.assertIsNone(zhibao_access_error(priv, {"Authorization": "Bearer abc"}))
        self.assertIsNone(zhibao_access_error(priv, {"X-Api-Key": "abc"}))
        self.assertEqual(zhibao_access_error(priv, {}), "智宝访问密钥不正确")
        self.assertIsNone(zhibao_access_error(PrivacyConfig(), {}))


if __name__ == "__main__":
    unittest.main()
