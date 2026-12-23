"""TCP 结果转发：长/短连接、ACK/NAK/延迟、只取均值或单点、与 COMPAC 二选一。"""
from __future__ import annotations

import asyncio
from pathlib import Path
from typing import List, Optional

import pytest

from cornerstone_bridge.compac_result_service import CompacResultConfig, CompacResultService
from cornerstone_bridge.compac_result_xml import parse_sample_set_xml, select_records_only
from cornerstone_bridge.config import load_bridge_config_defaults
from cornerstone_bridge.result_tcp_sender import TcpResultConfig, decode_control_text

XML = """<SampleSet>
  <Name>S1</Name>
  <OxygenAvg>0.00200</OxygenAvg>
  <Replicates>
    <Replicate><IsExcluded>false</IsExcluded><Oxygen>0.00210</Oxygen></Replicate>
    <Replicate><IsExcluded>true</IsExcluded><Oxygen>0.00900</Oxygen></Replicate>
    <Replicate><IsExcluded>false</IsExcluded><Oxygen>0.00190</Oxygen></Replicate>
  </Replicates>
</SampleSet>
"""

AVG_ONLY_XML = """<SampleSet><Name>S2</Name><OxygenAvg>0.00300</OxygenAvg></SampleSet>"""


class FakeLims:
    """按行接收电文的 TCP 服务端；``replies`` 依次决定每条的应答（None 表示不应答）。"""

    def __init__(self, replies: Optional[List[Optional[bytes]]] = None) -> None:
        self.replies = list(replies or [])
        self.messages: List[bytes] = []
        self.connections = 0
        self.server: Optional[asyncio.AbstractServer] = None
        self.port = 0

    async def __aenter__(self) -> "FakeLims":
        self.server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def __aexit__(self, *exc: object) -> None:
        assert self.server is not None
        self.server.close()
        await self.server.wait_closed()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        try:
            while True:
                line = await reader.readline()
                if not line:
                    break
                self.messages.append(line)
                reply = self.replies.pop(0) if self.replies else b"\x06"
                if reply is not None:
                    writer.write(reply)
                    await writer.drain()
        except ConnectionError:
            pass
        finally:
            writer.close()


def _service(port: int, **tcp: object) -> CompacResultService:
    opts = {
        "host": "127.0.0.1",
        "port": port,
        "suffix": "<CR><LF>",
        "delay_ms": 0,
        "ack_timeout_seconds": 1.0,
        "retry_interval_seconds": 0.0,
        **tcp,
    }
    return CompacResultService(
        CompacResultConfig(
            enabled=True,
            target="tcp",
            format_kind="template",
            format_spec="%Name%,%Oxygen%",
        ),
        tcp_config=TcpResultConfig(**opts),  # type: ignore[arg-type]
    )


def test_decode_control_text():
    assert decode_control_text("<STX>a<ETX>") == "\x02a\x03"
    assert decode_control_text("<cr><lf>") == "\r\n"
    assert decode_control_text("\\x06\\r\\n") == "\x06\r\n"
    assert decode_control_text("<XYZ>") == "<XYZ>"


def test_select_records_only():
    parsed, _ = parse_sample_set_xml(XML)
    avg = select_records_only(parsed, record_mode="average")
    assert [r.fields["Oxygen"] for r in avg] == ["0.00200"]
    reps = select_records_only(parsed, record_mode="replicates")
    assert [r.fields["Oxygen"] for r in reps] == ["0.00210", "0.00190"]
    all_reps = select_records_only(parsed, record_mode="replicates", include_excluded=True)
    assert len(all_reps) == 3
    only_avg, _ = parse_sample_set_xml(AVG_ONLY_XML)
    assert select_records_only(only_avg, record_mode="replicates") == []


@pytest.mark.asyncio
async def test_long_connection_replicates_wait_ack():
    async with FakeLims() as lims:
        svc = _service(lims.port, record_mode="replicates", connection_mode="long")
        try:
            out = await svc.handle_xml(XML)
            assert out["ok"] is True
            assert lims.messages == [b"S1,0.00210\r\n", b"S1,0.00190\r\n"]
            assert lims.connections == 1
            out = await svc.handle_xml(AVG_ONLY_XML)
            assert out["error"] == "no_result"
        finally:
            await svc.stop()


@pytest.mark.asyncio
async def test_short_connection_reconnects_per_message():
    async with FakeLims() as lims:
        svc = _service(lims.port, record_mode="replicates", connection_mode="short")
        try:
            out = await svc.handle_xml(XML)
            assert out["ok"] is True
            assert len(lims.messages) == 2
            assert lims.connections == 2
            assert svc.state_snapshot()["resultTcpConnected"] is False
        finally:
            await svc.stop()


@pytest.mark.asyncio
async def test_nak_then_ack_resends():
    async with FakeLims(replies=[b"\x15", b"\x06"]) as lims:
        svc = _service(lims.port, record_mode="average", retry_count=2)
        try:
            out = await svc.handle_xml(XML)
            assert out["ok"] is True
            assert out["results"][0]["attempts"] == 2
            assert lims.messages == [b"S1,0.00200\r\n", b"S1,0.00200\r\n"]
        finally:
            await svc.stop()


@pytest.mark.asyncio
async def test_ack_timeout_skips_remaining():
    async with FakeLims(replies=[None, None]) as lims:
        svc = _service(
            lims.port,
            record_mode="replicates",
            retry_count=1,
            ack_timeout_seconds=0.2,
        )
        try:
            out = await svc.handle_xml(XML)
            assert out["ok"] is False
            assert out["results"][0]["error"] == "ack_timeout"
            assert out["results"][1]["error"] == "skipped"
            assert len(lims.messages) == 2
            assert all(m == b"S1,0.00210\r\n" for m in lims.messages)
        finally:
            await svc.stop()


@pytest.mark.asyncio
async def test_delay_mode_does_not_need_reply():
    async with FakeLims(replies=[None, None]) as lims:
        svc = _service(lims.port, record_mode="replicates", wait_mode="delay", delay_ms=50)
        try:
            loop = asyncio.get_running_loop()
            t0 = loop.time()
            out = await svc.handle_xml(XML)
            assert out["ok"] is True
            assert loop.time() - t0 >= 0.09
            await asyncio.sleep(0.05)
            assert len(lims.messages) == 2
        finally:
            await svc.stop()


@pytest.mark.asyncio
async def test_custom_ack_text_and_prefix():
    async with FakeLims(replies=[b"OK\r\n"]) as lims:
        svc = _service(lims.port, ack="OK", nak="ERR", prefix="#")
        try:
            out = await svc.handle_xml(XML)
            assert out["ok"] is True
            assert lims.messages == [b"#S1,0.00200\r\n"]
        finally:
            await svc.stop()


@pytest.mark.asyncio
async def test_listen_xml_forward_to_tcp():
    async with FakeLims() as lims:
        svc = _service(lims.port)
        svc.config.listen_host = "127.0.0.1"
        svc.config.listen_port = 0
        ok, err = await svc.start()
        assert ok, err
        bound = svc._server.sockets[0].getsockname()[1]
        try:
            _r, w = await asyncio.open_connection("127.0.0.1", bound)
            w.write(XML.encode("ascii"))
            await w.drain()
            w.close()
            await w.wait_closed()
            for _ in range(50):
                if lims.messages:
                    break
                await asyncio.sleep(0.02)
            assert lims.messages == [b"S1,0.00200\r\n"]
        finally:
            await svc.stop()


def test_compac_target_does_not_use_tcp():
    cfg = CompacResultConfig(enabled=True, target="compac")
    assert cfg.to_public_dict()["resultTarget"] == "compac"


def test_example_toml_loads_tcp_options():
    p = Path(__file__).resolve().parents[1] / "cornerstone-bridge.config.example.toml"
    d = load_bridge_config_defaults(p)
    assert d["compac_result_target"] == "compac"
    tcp = TcpResultConfig.from_options(d)
    assert tcp.port == 9100
    assert tcp.connection_mode == "long"
    assert tcp.wait_mode == "ack"
    assert tcp.ack == "<ACK>"
    assert isinstance(tcp.idle_reconnect_seconds, float)


def test_public_dict_roundtrip():
    cfg = TcpResultConfig()
    pub = cfg.to_public_dict()
    assert pub["resultTcpConnectionMode"] == "long"
    assert cfg.apply_public({"resultTcpPort": "9200", "resultTcpWaitMode": "delay"}) is True
    assert cfg.port == 9200 and cfg.wait_mode == "delay"
    assert cfg.apply_public({"resultTcpPort": 9200}) is False
