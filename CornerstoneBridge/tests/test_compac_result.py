"""COMPAC 结果转发：XML 解析、格式生成、回显与串口发送。"""
from __future__ import annotations

import asyncio

import pytest

from cornerstone_bridge.compac_protocol import ACK, ENQ, build_sample_telegram
from cornerstone_bridge.compac_result_format import (
    PRESET_PROTOCOL_ON,
    build_output_fields,
    render_format,
    resolve_format,
    validate_format,
)
from cornerstone_bridge.compac_result_service import CompacResultConfig, CompacResultService
from cornerstone_bridge.compac_result_xml import (
    extract_sample_set_xml,
    parse_sample_set_xml,
    select_result_records,
)
from cornerstone_bridge.compac_serial_port import MemorySerialPort, link_memory_ports
from cornerstone_bridge.compac_service import CompacSerialConfig, CompacSerialService

ATTR_XML = """<SampleSet Label="Sample Set">
  <OxygenAvg Label="Oxygen Avg." Value="0.00716 %" />
  <NitrogenAvg Label="Nitrogen Avg." Value="0.00381 %" />
  <Name Label="Name" Value="12546802" />
  <Description Label="Description" Value="TYPE-A" />
  <Method Label="Method" Value="ON836" />
  <AnalysisDate Label="Analysis Date" Value="12/20/2026 7:05 PM" />
</SampleSet>
"""

TEXT_XML = """<SampleSet>
  <Name>ABC123</Name>
  <Description>Steel</Description>
  <Method>CS844</Method>
  <AnalysisDate>2026-12-20 19:05:00</AnalysisDate>
  <CarbonAvg>0.0123</CarbonAvg>
  <SulfurAvg>0.0045</SulfurAvg>
</SampleSet>
"""

BOTH_XML = """<SampleSet>
  <Name>REP1</Name>
  <OxygenAvg>0.00100</OxygenAvg>
  <Sample>
    <Oxygen>0.00110</Oxygen>
  </Sample>
  <Sample>
    <Oxygen>0.00090</Oxygen>
  </Sample>
</SampleSet>
"""


def test_parse_attribute_and_text_xml():
    parsed, err = parse_sample_set_xml(ATTR_XML)
    assert err is None
    assert parsed is not None
    assert parsed.set_fields["Name"] == "12546802"
    assert parsed.averages["Oxygen"] == "0.00716"
    parsed2, err2 = parse_sample_set_xml(TEXT_XML)
    assert err2 is None
    assert parsed2 is not None
    assert parsed2.averages["Carbon"] == "0.0123"


def test_select_avg_or_reps_or_both_mode():
    avg_only, _ = parse_sample_set_xml(ATTR_XML)
    recs = select_result_records(avg_only, both_mode="replicates")
    assert len(recs) == 1
    assert recs[0].fields["Oxygen"] == "0.00716"

    both, _ = parse_sample_set_xml(BOTH_XML)
    avg_recs = select_result_records(both, both_mode="average")
    assert len(avg_recs) == 1
    assert avg_recs[0].fields["Oxygen"] == "0.00100"
    rep_recs = select_result_records(both, both_mode="replicates")
    assert len(rep_recs) == 2
    assert rep_recs[0].fields["Oxygen"] == "0.00110"


SPLIT_XML = """<SampleSet Label="Sample Set">
  <Name Label="Name" Value="S1" />
  <OxygenAvg Label="Oxygen Avg." Value="0.00200 %" />
  <Replicate Label="Replicate">
    <IncludeExcludeState Label="Include/Exclude State" Value="Included" />
    <Oxygen Label="Oxygen" Value="0.00190 %" />
  </Replicate>
  <Replicate Label="Replicate">
    <IncludeExcludeState Label="Include/Exclude State" Value="Excluded" />
    <Oxygen Label="Oxygen" Value="0.00900 %" />
  </Replicate>
  <Replicate Label="Replicate">
    <IncludeExcludeState Label="Include/Exclude State" Value="Included" />
    <Oxygen Label="Oxygen" Value="0.00210 %" />
  </Replicate>
</SampleSet>
"""

SINGLE_XML = """<SampleSet>
  <Name>S2</Name>
  <OxygenAvg>0.00300</OxygenAvg>
  <Replicates>
    <Replicate><IsExcluded>false</IsExcluded><Oxygen>0.00300</Oxygen></Replicate>
    <Replicate><IsExcluded>true</IsExcluded><Oxygen>0.00800</Oxygen></Replicate>
  </Replicates>
</SampleSet>
"""


def test_smart_split_sends_included_replicates_only():
    parsed, _ = parse_sample_set_xml(SPLIT_XML)
    recs = select_result_records(parsed, both_mode="smart_split")
    assert [r.fields["Oxygen"] for r in recs] == ["0.00190", "0.00210"]
    assert all(r.kind == "replicate" for r in recs)


def test_smart_split_more_than_two_takes_last_two():
    xml = """<SampleSet>
      <Name>S3</Name>
      <OxygenAvg>0.00200</OxygenAvg>
      <Replicate><IncludeExcludeState>Included</IncludeExcludeState><Oxygen>0.00100</Oxygen></Replicate>
      <Replicate><IncludeExcludeState>Included</IncludeExcludeState><Oxygen>0.00200</Oxygen></Replicate>
      <Replicate><IncludeExcludeState>Excluded</IncludeExcludeState><Oxygen>0.00900</Oxygen></Replicate>
      <Replicate><IncludeExcludeState>Included</IncludeExcludeState><Oxygen>0.00300</Oxygen></Replicate>
    </SampleSet>"""
    parsed, _ = parse_sample_set_xml(xml)
    recs = select_result_records(parsed, both_mode="smart_split")
    assert [r.fields["Oxygen"] for r in recs] == ["0.00200", "0.00300"]
    assert all(r.kind == "replicate" for r in recs)


def test_smart_split_duplicates_single_included_replicate():
    parsed, _ = parse_sample_set_xml(SINGLE_XML)
    recs = select_result_records(parsed, both_mode="smart_split")
    assert [r.fields["Oxygen"] for r in recs] == ["0.00300", "0.00300"]
    assert all(r.kind == "split" for r in recs)


def test_smart_split_duplicates_average_only():
    parsed, _ = parse_sample_set_xml(ATTR_XML)
    recs = select_result_records(parsed, both_mode="smart_split")
    assert [r.fields["Oxygen"] for r in recs] == ["0.00716", "0.00716"]


REAL_XML = """<SampleSet Label="Sample Set">
  <Name Label="Name" Value="01111025136802" />
  <Description Label="Description" Value="21053616208061DT0145D1" />
  <Method Label="Method" Value="2#-1" />
  <n Label="n=" Value="2" />
  <ofreps Label="# of reps" Value="2" />
  <OxygenAvg Label="Oxygen Avg." Value="0.00169" />
  <NitrogenAvg Label="Nitrogen Avg." Value="0.00293" />
  <AnalysisDate Label="Analysis Date" Value="2026-12-21 21:16:46" />
  <INSTRUMENT Label="INSTRUMENT" Value="GO6" />
  <SampleRep Label="Sample Rep">
    <Name Label="Name" Value="01111025136802" />
    <Description Label="Description" Value="21053616208061DT0145D1" />
    <Mass Label="Mass" Value="0.4999" />
    <Repetition Label="Repetition" Value="1" />
    <IncludeExcludeState Label="Include/Exclude State" Value="包括" />
    <OxygenConcentration Label="Oxygen Concentration" Value="0.00155" />
    <NitrogenConcentration Label="Nitrogen Concentration" Value="0.00295" />
    <AnalysisDate Label="Analysis Date" Value="2026-12-21 21:11:20" />
    <INSTRUMENT Label="INSTRUMENT" Value="GO6" />
  </SampleRep>
  <SampleRep Label="Sample Rep">
    <Name Label="Name" Value="01111025136802" />
    <Description Label="Description" Value="21053616208061DT0145D1" />
    <Mass Label="Mass" Value="0.5686" />
    <Repetition Label="Repetition" Value="2" />
    <IncludeExcludeState Label="Include/Exclude State" Value="{state2}" />
    <OxygenConcentration Label="Oxygen Concentration" Value="0.00183" />
    <NitrogenConcentration Label="Nitrogen Concentration" Value="0.00290" />
    <AnalysisDate Label="Analysis Date" Value="2026-12-21 21:16:46" />
    <INSTRUMENT Label="INSTRUMENT" Value="GO6" />
  </SampleRep>
</SampleSet>
"""


def test_real_sample_smart_split_renders_each_replicate():
    parsed, err = parse_sample_set_xml(REAL_XML.replace("{state2}", "包括"))
    assert err is None
    assert parsed.averages == {"Oxygen": "0.00169", "Nitrogen": "0.00293"}
    recs = select_result_records(parsed, both_mode="smart_split")
    assert [(r.fields["Oxygen"], r.fields["Nitrogen"]) for r in recs] == [
        ("0.00155", "0.00295"),
        ("0.00183", "0.00290"),
    ]
    kind, spec = resolve_format("protocol_on", "", "regex")
    out = [render_format(kind, spec, build_output_fields(r.fields, {})) for r in recs]
    assert "Oxygen=0.00155  %" in out[0] and "Nitrog=0.00295  %" in out[0]
    assert "21:11 21-Dec-26" in out[0]
    assert "Oxygen=0.00183  %" in out[1] and "21:16 21-Dec-26" in out[1]
    assert out[0].startswith("01111025136802 ")
    assert "Chan=2#-1    " in out[0]
    for data in out:
        ok, verr = validate_format(kind, spec, data)
        assert ok, verr
    assert build_output_fields(recs[0].fields, {})["SampleMass"] == "0.4999"


def test_real_sample_one_excluded_duplicates_included():
    parsed, _ = parse_sample_set_xml(REAL_XML.replace("{state2}", "排除"))
    recs = select_result_records(parsed, both_mode="smart_split")
    assert [r.fields["Oxygen"] for r in recs] == ["0.00155", "0.00155"]
    assert all(r.kind == "split" for r in recs)


def test_real_sample_chinese_yi_paichu_label():
    # 中文界面显示「已排除」/「已包括」时同样识别（样例里第一点写「包括」）。
    parsed, _ = parse_sample_set_xml(REAL_XML.replace("{state2}", "已排除"))
    recs = select_result_records(parsed, both_mode="smart_split")
    assert [r.fields["Oxygen"] for r in recs] == ["0.00155", "0.00155"]
    assert all(r.kind == "split" for r in recs)

    xml = REAL_XML.replace('Value="包括"', 'Value="已包括"').replace("{state2}", "已包括")
    parsed, _ = parse_sample_set_xml(xml)
    recs = select_result_records(parsed, both_mode="smart_split")
    assert [r.fields["Oxygen"] for r in recs] == ["0.00155", "0.00183"]
    assert all(r.kind == "replicate" for r in recs)


def test_extract_sample_set_from_stream():
    docs, rest = extract_sample_set_xml("noise" + ATTR_XML + "<SampleSet>")
    assert len(docs) == 1
    assert "12546802" in docs[0]
    assert rest.startswith("<SampleSet>")


def test_regex_preset_render_and_validate():
    kind, spec = resolve_format("protocol_on", "", "regex")
    assert kind == "regex"
    fields = build_output_fields(
        {
            "Name": "12546802",
            "Description": "TYPE-A",
            "Method": "ON836",
            "Oxygen": "0.00716",
            "Nitrogen": "0.00381",
            "AnalysisDate": "12/20/2026 7:05 PM",
        },
        {},
        echo_sample_id="ECHO-ID-0000001",
        echo_sample_type="HHMMSSORDERSTEEL12",
    )
    data = render_format(kind, spec, fields)
    assert data.startswith("ECHO-ID-0000001")
    assert "HHMMSSORDERSTEEL12" in data
    assert "Chan=ON836" in data
    assert "Oxygen=" in data
    assert "Nitrog=" in data
    ok, err = validate_format(kind, spec, data)
    assert ok, err
    assert spec == PRESET_PROTOCOL_ON


def test_missing_field_padded_empty():
    kind, spec = resolve_format("protocol_on", "", "regex")
    fields = build_output_fields({"Name": "X"}, {})
    data = render_format(kind, spec, fields)
    assert data[:15] == "X" + " " * 14
    ok, err = validate_format(kind, spec, data)
    assert ok, err


def test_template_placeholders():
    data = render_format("template", "%SampleId%,%Oxygen%", {"SampleId": "A1", "Oxygen": "0.1"})
    assert data == "A1,0.1"


@pytest.mark.asyncio
async def test_serial_rx_enqueues_and_echoes():
    port = MemorySerialPort("memory://rxq")
    peer = MemorySerialPort("memory://rxq-peer")
    link_memory_ports(port, peer)
    peer.open()
    svc = CompacSerialService(
        CompacSerialConfig(
            enabled=True,
            port="memory://rxq",
            force_memory_port=True,
            listen_enabled=True,
        )
    )
    await svc.bind_memory_peer(port)
    await svc.set_listen_enabled(True)
    peer.write(bytes([ENQ]))
    await asyncio.sleep(0.1)
    frame = build_sample_telegram("12546802", "TYPE-A")
    peer.write(frame)
    await asyncio.sleep(0.15)
    pending = svc.pending_snapshot()
    assert len(pending) == 1
    assert pending[0].sample_id == "12546802"
    echo = svc.lookup_echo("12546802")
    assert echo is not None
    assert echo.sample_type == "TYPE-A"
    await svc.shutdown()


@pytest.mark.asyncio
async def test_result_forward_shared_serial():
    port = MemorySerialPort("memory://res")
    peer = MemorySerialPort("memory://res-peer")
    link_memory_ports(port, peer)
    peer.open()
    cmd = CompacSerialService(
        CompacSerialConfig(
            enabled=True,
            port="memory://res",
            force_memory_port=True,
            timeout_seconds=2.0,
            retry_count=2,
        )
    )
    await cmd.bind_memory_peer(port)
    cmd.enqueue_sample("12546802", "TYPE-A", source="serial")

    async def auto_ack():
        while True:
            data = peer.read(4096)
            if data == bytes([ENQ]) or (data and data[0] == 0x02):
                peer.write(bytes([ACK]))
            await asyncio.sleep(0.01)

    task = asyncio.create_task(auto_ack())
    result = CompacResultService(
        CompacResultConfig(
            enabled=True,
            handshake=True,
            include_frame=True,
            include_bct_cks=True,
            preset="protocol_on",
        ),
        command_serial=cmd,
    )
    try:
        out = await result.handle_xml(ATTR_XML)
        assert out["ok"] is True
        payload = out["results"][0]["payload"]
        assert payload.startswith("12546802")
        assert "TYPE-A" in payload
        assert b"Oxygen=" in bytes(port.tx_buffer)
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await result.stop()
        await cmd.shutdown()


@pytest.mark.asyncio
async def test_result_tcp_listen_receives_xml():
    port = MemorySerialPort("memory://tcp")
    peer = MemorySerialPort("memory://tcp-peer")
    link_memory_ports(port, peer)
    peer.open()
    cmd = CompacSerialService(
        CompacSerialConfig(
            enabled=True,
            port="memory://tcp",
            force_memory_port=True,
            timeout_seconds=2.0,
        )
    )
    await cmd.bind_memory_peer(port)

    async def auto_ack():
        while True:
            data = peer.read(4096)
            if data == bytes([ENQ]) or (data and data[0] == 0x02):
                peer.write(bytes([ACK]))
            await asyncio.sleep(0.01)

    task = asyncio.create_task(auto_ack())
    result = CompacResultService(
        CompacResultConfig(
            enabled=True,
            listen_host="127.0.0.1",
            listen_port=0,
            handshake=True,
            preset="compac_csv",
            format_kind="regex",
        ),
        command_serial=cmd,
    )
    ok, err = await result.start()
    assert ok, err
    sockets = result._server.sockets
    bound_port = sockets[0].getsockname()[1]
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", bound_port)
        writer.write(ATTR_XML.encode("ascii"))
        await writer.drain()
        writer.close()
        await writer.wait_closed()
        await asyncio.sleep(0.3)
        assert result._state.results_received >= 1
        assert result._state.results_sent >= 1
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        await result.stop()
        await cmd.shutdown()
