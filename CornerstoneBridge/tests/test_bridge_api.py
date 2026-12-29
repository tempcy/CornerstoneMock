"""Bridge 控制台 REST 客户端（直连、绕过代理）。"""

from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from cornerstone_bridge.ui.bridge_api import BridgeApiClient, BridgeApiError


class _StatusHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path.rstrip("/") == "/api/status":
            payload = b'{"ok": true, "bridge": "test"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        self.send_response(404)
        self.end_headers()

    def log_message(self, format: str, *args: object) -> None:
        return


@pytest.fixture()
def local_bridge_http() -> tuple[str, HTTPServer]:
    srv = HTTPServer(("127.0.0.1", 0), _StatusHandler)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    yield base, srv
    srv.shutdown()


def test_get_status_ok(local_bridge_http: tuple[str, HTTPServer]) -> None:
    base, _ = local_bridge_http
    client = BridgeApiClient(base, timeout_s=5.0)
    st = client.get_status()
    assert st.get("ok") is True


def test_ignores_http_proxy_env(
    local_bridge_http: tuple[str, HTTPServer],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """即使设置 HTTP_PROXY，也不应请求代理端口（否则会连到不可达地址）。"""
    base, _ = local_bridge_http
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("https_proxy", "http://127.0.0.1:1")

    client = BridgeApiClient(base, timeout_s=5.0)
    st = client.get_status()
    assert st.get("ok") is True


def test_ping_reports_failure_when_unreachable() -> None:
    client = BridgeApiClient("http://127.0.0.1:1", timeout_s=0.3)
    ok, msg = client.ping()
    assert ok is False
    assert msg


def test_http_error_raises_bridge_api_error() -> None:
    class NotFoundHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"not found")

        def log_message(self, format: str, *args: object) -> None:
            return

    srv = HTTPServer(("127.0.0.1", 0), NotFoundHandler)
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        client = BridgeApiClient(f"http://127.0.0.1:{port}", timeout_s=5.0)
        with pytest.raises(BridgeApiError) as exc:
            client.get_status()
        assert exc.value.status == 404
    finally:
        srv.shutdown()