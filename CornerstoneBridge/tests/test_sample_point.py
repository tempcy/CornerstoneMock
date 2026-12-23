"""单点包括 / 排除 / 重发：XML、解析，以及应答不写回上位机。"""
import asyncio

from cornerstone_bridge.hub import GatewayHub
from cornerstone_bridge.hub_types import _FutureWaiter
from cornerstone_bridge.parsers import (
    _element_stats_for_replicates,
    _parse_set_reps_replicates,
)
from cornerstone_cli.cli import (
    SESSION_PROMPT_EXCLUDE_SAMPLES,
    SESSION_PROMPT_TRANSMIT_SAMPLES,
    _build_sample_point_xml,
    _session_parse_line,
)


def _hub() -> GatewayHub:
    return GatewayHub(
        upstream_host="127.0.0.1",
        upstream_port=1,
        encoding="utf-16-le",
        add_samples_queue_size=4,
        synthetic_logon_after_first=True,
        instrument_short_connection=False,
        upstream_heartbeat_interval_s=0,
        upstream_auto_reconnect=False,
        web_user="user",
        web_password="secret",
        persist_add_samples_queue=False,
        compac_enabled=False,
    )


def test_sample_point_xml_has_no_cookie_until_injected():
    xml = _build_sample_point_xml("ExcludeSamples", 'A"1', "2")
    assert "Cookie" not in xml
    assert "SetKey" in xml
    assert "&quot;" in xml
    hub = _hub()
    sent = hub._inject_cookie_culture(xml, "abc123")
    assert 'Cookie="abc123"' in sent
    transmit = _build_sample_point_xml("TransmitSamples", "9", "3", "7")
    assert transmit.startswith('<TransmitSamples Key="7">')
    assert '<Replicate SetKey="9" Tag="3"/>' in transmit
    transmit_set = _build_sample_point_xml("TransmitSamples", "9", "", "7")
    assert transmit_set == '<TransmitSamples Key="7"><Set Key="9"/></TransmitSamples>'


def test_session_parse_sample_point_commands():
    xml, cookie = _session_parse_line("include-samples 0000000000001EC4 1")
    assert cookie == ""
    assert xml.startswith("<IncludeSamples>")
    assert 'SetKey="0000000000001EC4"' in xml
    assert 'Tag="1"' in xml
    bare_xml, bare_cookie = _session_parse_line("exclude-samples")
    assert bare_xml == ""
    assert bare_cookie == SESSION_PROMPT_EXCLUDE_SAMPLES
    tx_xml, tx_cookie = _session_parse_line("transmit-samples")
    assert tx_xml == ""
    assert tx_cookie == SESSION_PROMPT_TRANSMIT_SAMPLES
    assert _session_parse_line("include-samples only-key") is None
    built, _ = _session_parse_line("transmit-samples 9 3 7")
    assert built.startswith('<TransmitSamples Key="7">')


def test_replicate_excluded_flag_and_stats_skip_it():
    # 真机 SetReps 用 IsExcluded；亦兼容旧式 Excluded 属性/子元素
    xml = """
    <SetReps ErrorCode="0">
      <Replicates>
        <Replicate>
          <Tag>1</Tag>
          <IsExcluded>true</IsExcluded>
          <AnalysisState>Analyzed</AnalysisState>
          <HeaderFields>
            <Field Id="Carbon Concentration" RegistryId="Carbon Concentration">1.0</Field>
          </HeaderFields>
        </Replicate>
        <Replicate Excluded="false">
          <Tag>2</Tag>
          <AnalysisState>Analyzed</AnalysisState>
          <HeaderFields>
            <Field Id="Carbon Concentration" RegistryId="Carbon Concentration">3.0</Field>
          </HeaderFields>
        </Replicate>
        <Replicate>
          <Tag>3</Tag>
          <IsIncluded>false</IsIncluded>
          <AnalysisState>Analyzed</AnalysisState>
          <HeaderFields>
            <Field Id="Carbon Concentration" RegistryId="Carbon Concentration">9.0</Field>
          </HeaderFields>
        </Replicate>
      </Replicates>
    </SetReps>
    """
    reps = _parse_set_reps_replicates(xml)
    assert [r["tag"] for r in reps] == ["1", "2", "3"]
    assert reps[0]["excluded"] is True
    assert reps[1]["excluded"] is False
    assert reps[2]["excluded"] is True
    stats = _element_stats_for_replicates(
        reps, [{"registryId": "Carbon Concentration", "label": "C", "units": "%"}]
    )
    assert stats[0]["n"] == 1
    assert stats[0]["mean"] == 3.0


def test_include_reply_without_cookie_stays_with_web():
    hub = _hub()
    loop = asyncio.new_event_loop()
    try:
        fut = loop.create_future()
        waiter = _FutureWaiter(fut)
        sentinel = object()
        hub._cookie_to_target["tcp-cookie"] = sentinel
        hub._cookie_to_target["web-cookie"] = waiter
        hub._pending_web_sample_cmd["includesamples"] = ("web-cookie", waiter)
        xml = '<IncludeSamples ErrorCode="0" ErrorMessage="Success"/>'
        loop.run_until_complete(
            hub._deliver_include_exclude_reply(
                xml, cookie="", local_l="includesamples", tag="IncludeSamples"
            )
        )
        assert fut.result() == xml
        assert hub._cookie_to_target.get("tcp-cookie") is sentinel
        assert "web-cookie" not in hub._cookie_to_target
    finally:
        loop.close()


def test_include_reply_with_upper_cookie_is_not_forwarded():
    hub = _hub()
    loop = asyncio.new_event_loop()
    try:
        fut = loop.create_future()
        waiter = _FutureWaiter(fut)
        sentinel = object()
        hub._cookie_to_target["tcp-cookie"] = sentinel
        hub._cookie_to_target["web-cookie"] = waiter
        hub._pending_web_sample_cmd["excludesamples"] = ("web-cookie", waiter)
        xml = '<ExcludeSamples ErrorCode="0" ErrorMessage="Success" Cookie="tcp-cookie"/>'
        loop.run_until_complete(
            hub._deliver_include_exclude_reply(
                xml, cookie="tcp-cookie", local_l="excludesamples", tag="ExcludeSamples"
            )
        )
        assert fut.result() == xml
        assert hub._cookie_to_target["tcp-cookie"] is sentinel
        assert "web-cookie" not in hub._cookie_to_target
    finally:
        loop.close()


def test_transmit_without_cookie_is_not_given_to_web_or_upper():
    hub = _hub()
    loop = asyncio.new_event_loop()
    try:
        fut = loop.create_future()
        waiter = _FutureWaiter(fut)
        sentinel = object()
        hub._cookie_to_target["tcp-cookie"] = sentinel
        hub._pending_web_sample_cmd["includesamples"] = ("web-cookie", waiter)
        xml = '<TransmitSamples ErrorCode="0" ErrorMessage="Success"/>'
        loop.run_until_complete(hub._dispatch_upstream_xml_text(xml))
        assert fut.done() is False
        assert hub._cookie_to_target["tcp-cookie"] is sentinel
        assert "includesamples" in hub._pending_web_sample_cmd
    finally:
        loop.close()


def test_sample_point_refuses_when_not_in_remote_control():
    hub = _hub()
    hub._remote_control_active = False
    loop = asyncio.new_event_loop()
    try:
        result = loop.run_until_complete(hub.instrument_sample_point("exclude", "1", "2"))
    finally:
        loop.close()
    assert result["ok"] is False
    assert "Remote Control" in result["error"]
