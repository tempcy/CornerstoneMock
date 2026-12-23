"""HTTP 必须先于 Bridge 探测和时序清理开始接请求。"""

from __future__ import annotations

import json
import socket
import sys
import threading
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from cornerstone_agent.config import AgentConfig  # noqa: E402
from cornerstone_agent.server import LocalAgentHeartbeater, serve_forever  # noqa: E402


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


class StartupHealthTests(unittest.TestCase):
    def test_health_answers_while_bridge_probe_is_blocked(self) -> None:
        release = threading.Event()
        entered = threading.Event()

        def blocked_tick(self, *, force_register: bool) -> None:
            entered.set()
            release.wait(8)

        cfg = AgentConfig.from_mapping(
            {
                "orchestrator": {
                    "listen_host": "127.0.0.1",
                    "embed_local_agent": True,
                },
                "timeseries": {"enabled": False, "jobs": []},
                "rules": {"enabled": False},
                "instruments": [
                    {
                        "instrument_id": "GC8",
                        "bridge_url": "http://<GC8_IP>:8080",
                        "lab_id": "lab-2lg",
                        "org_id": "baowu",
                    }
                ],
            }
        )
        cfg.orchestrator.listen_port = _free_port()
        port = cfg.orchestrator.listen_port

        with mock.patch.object(LocalAgentHeartbeater, "_tick", blocked_tick):
            worker = threading.Thread(target=serve_forever, args=(cfg,), daemon=True)
            worker.start()
            try:
                self.assertTrue(entered.wait(3), "startup probe did not start")
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{port}/health", timeout=2
                ) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(resp.status, 200)
                self.assertTrue(body.get("ok"))
            finally:
                release.set()


if __name__ == "__main__":
    unittest.main()
