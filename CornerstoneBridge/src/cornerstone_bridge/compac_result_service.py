"""仪器结果 TCP 监听：解析 XML，按可配格式经 COMPAC 串口或 TCP 转发（二选一）。"""
from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .bridge_logging import get_logger
from .compac_result_format import (
    build_output_fields,
    parse_field_map,
    render_format,
    resolve_format,
    validate_format,
)
from .compac_result_xml import (
    ParsedSampleSet,
    ResultRecord,
    extract_sample_set_xml,
    parse_sample_set_xml,
    select_records_only,
    select_result_records,
)
from .compac_serial_port import SerialPortError
from .compac_service import CompacSerialConfig, CompacSerialService
from .result_tcp_sender import TcpResultConfig, TcpResultSender

_log = get_logger("compac")

RESULT_TARGETS = ("compac", "tcp")


def normalize_result_target(raw: str) -> str:
    target = (raw or "compac").strip().lower()
    return target if target in RESULT_TARGETS else "compac"


@dataclass
class CompacResultConfig:
    enabled: bool = False
    target: str = "compac"  # compac | tcp
    listen_host: str = "0.0.0.0"
    listen_port: int = 18080
    serial_mode: str = "shared"  # shared | dedicated
    port: str = "COM4"
    baud_rate: int = 9600
    data_bits: int = 8
    parity: str = "N"
    stop_bits: int = 1
    handshake: bool = True
    timeout_seconds: float = 5.0
    retry_count: int = 5
    include_frame: bool = True
    include_bct_cks: bool = True
    verify_length: bool = False
    expected_length: int = 0
    preset: str = "protocol_on"
    format_kind: str = "regex"
    format_spec: str = ""
    field_map: str = ""
    both_mode: str = "average"
    verify_format: bool = True

    def to_public_dict(self) -> Dict[str, Any]:
        kind, spec = resolve_format(self.preset, self.format_spec, self.format_kind)
        return {
            "resultEnabled": self.enabled,
            "resultTarget": normalize_result_target(self.target),
            "resultListenHost": self.listen_host,
            "resultListenPort": self.listen_port,
            "resultSerialMode": self.serial_mode,
            "resultPort": self.port,
            "resultBaudRate": self.baud_rate,
            "resultDataBits": self.data_bits,
            "resultParity": self.parity,
            "resultStopBits": self.stop_bits,
            "resultHandshake": self.handshake,
            "resultTimeoutSeconds": self.timeout_seconds,
            "resultRetryCount": self.retry_count,
            "resultIncludeFrame": self.include_frame,
            "resultIncludeBctCks": self.include_bct_cks,
            "resultVerifyLength": self.verify_length,
            "resultExpectedLength": self.expected_length,
            "resultPreset": self.preset,
            "resultFormatKind": kind,
            "resultFormat": self.format_spec or spec,
            "resultFieldMap": self.field_map,
            "resultBothMode": self.both_mode,
            "resultVerifyFormat": self.verify_format,
        }


@dataclass
class CompacResultState:
    listen_active: bool = False
    last_error: str = ""
    last_rx_at: float = 0.0
    last_tx_at: float = 0.0
    results_received: int = 0
    results_sent: int = 0
    last_xml: str = ""
    last_payload: str = ""
    last_fields: Dict[str, str] = field(default_factory=dict)


class CompacResultService:
    def __init__(
        self,
        config: Optional[CompacResultConfig] = None,
        *,
        command_serial: Optional[CompacSerialService] = None,
        tcp_config: Optional[TcpResultConfig] = None,
    ) -> None:
        self.config = config or CompacResultConfig()
        self._command = command_serial
        self._dedicated: Optional[CompacSerialService] = None
        self._tcp = TcpResultSender(tcp_config)
        self._state = CompacResultState()
        self._server: Optional[asyncio.AbstractServer] = None
        self._lock = asyncio.Lock()

    @property
    def tcp_config(self) -> TcpResultConfig:
        return self._tcp.config

    def state_snapshot(self) -> Dict[str, Any]:
        st = self._state
        return {
            "resultListenActive": st.listen_active,
            "resultLastError": st.last_error,
            "resultLastRxAt": st.last_rx_at,
            "resultLastTxAt": st.last_tx_at,
            "resultsReceived": st.results_received,
            "resultsSent": st.results_sent,
            "resultLastPayload": st.last_payload,
            "resultLastFields": dict(st.last_fields),
            **self._tcp.state_snapshot(),
        }

    def to_public_dict(self) -> Dict[str, Any]:
        return {**self.config.to_public_dict(), **self._tcp.config.to_public_dict()}

    def apply_config(self, cfg: CompacResultConfig) -> None:
        self.config = cfg

    async def reset_tcp_connection(self) -> None:
        await self._tcp.close()

    def bind_command_serial(self, serial: CompacSerialService) -> None:
        self._command = serial

    async def start(self) -> tuple[bool, str]:
        if not self.config.enabled:
            return True, ""
        async with self._lock:
            if self._server is not None:
                self._state.listen_active = True
                return True, ""
            try:
                self._server = await asyncio.start_server(
                    self._handle_client,
                    host=self.config.listen_host or "0.0.0.0",
                    port=int(self.config.listen_port),
                )
            except OSError as e:
                self._state.listen_active = False
                self._state.last_error = str(e)
                _log.warning(
                    "COMPAC result listen %s:%s failed: %s",
                    self.config.listen_host,
                    self.config.listen_port,
                    e,
                )
                return False, str(e)
            self._state.listen_active = True
            self._state.last_error = ""
            socks = self._server.sockets or []
            bound = socks[0].getsockname() if socks else ("", self.config.listen_port)
            _log.info("COMPAC result listen %s:%s", bound[0], bound[1])
            return True, ""

    async def stop(self) -> None:
        async with self._lock:
            srv = self._server
            self._server = None
            self._state.listen_active = False
        if srv is not None:
            srv.close()
            await srv.wait_closed()
            _log.info("COMPAC result listen stopped")
        if self._dedicated is not None:
            await self._dedicated.shutdown()
            self._dedicated = None
        await self._tcp.close()

    async def restart(self) -> tuple[bool, str]:
        await self.stop()
        return await self.start()

    def _serial_for_send(self) -> CompacSerialService:
        mode = (self.config.serial_mode or "shared").strip().lower()
        if mode == "dedicated":
            if self._dedicated is None:
                self._dedicated = CompacSerialService(
                    CompacSerialConfig(
                        enabled=True,
                        port=self.config.port or "COM4",
                        baud_rate=int(self.config.baud_rate),
                        data_bits=int(self.config.data_bits),
                        parity=str(self.config.parity or "N"),
                        stop_bits=int(self.config.stop_bits),
                        listen_enabled=False,
                        timeout_seconds=float(self.config.timeout_seconds),
                        retry_count=int(self.config.retry_count),
                        force_memory_port=str(self.config.port or "").startswith("memory://"),
                    )
                )
            return self._dedicated
        if self._command is None:
            raise SerialPortError("COMPAC 指令串口未就绪")
        return self._command

    def _echo_for(self, xml_name: str) -> tuple[str, str]:
        serial = self._command
        if serial is None:
            return "", ""
        hit = serial.lookup_echo(xml_name)
        if hit is None:
            return "", ""
        return hit.sample_id, hit.sample_type

    async def handle_xml(self, xml_text: str) -> Dict[str, Any]:
        parsed, err = parse_sample_set_xml(xml_text)
        if parsed is None:
            self._state.last_error = err or "xml"
            _log.warning("COMPAC result rx: invalid SampleSet XML (%s)", err or "xml")
            return {"ok": False, "error": err or "xml", "results": []}
        self._state.results_received += 1
        self._state.last_rx_at = time.time()
        self._state.last_xml = xml_text
        target = normalize_result_target(self.config.target)
        if target == "tcp":
            tcfg = self._tcp.config
            records = select_records_only(
                parsed,
                record_mode=tcfg.record_mode,
                include_excluded=bool(tcfg.include_excluded),
            )
            mode_desc = f"tcp/{tcfg.record_mode}"
        else:
            records = select_result_records(parsed, both_mode=self.config.both_mode)
            mode_desc = self.config.both_mode
        _log.info(
            "COMPAC result rx name=%r method=%r averages=%s replicates=%d -> %d record(s) mode=%s",
            parsed.set_fields.get("Name", ""),
            parsed.set_fields.get("Method", ""),
            ",".join(f"{k}={v}" for k, v in parsed.averages.items()) or "-",
            len(parsed.replicates),
            len(records),
            mode_desc,
        )
        if not records:
            self._state.last_error = "no_result"
            _log.warning("COMPAC result rx: no result to forward")
            return {"ok": False, "error": "no_result", "results": []}
        if target == "compac" and (self.config.serial_mode or "shared").strip().lower() != "dedicated":
            if self._command is None or not self._command.config.enabled:
                self._state.last_error = "COMPAC 未启用"
                _log.warning("COMPAC result not forwarded: shared serial (COMPAC) disabled")
                return {"ok": False, "error": "COMPAC 未启用", "results": []}
        prepared = self._prepare_payloads(parsed, records)
        if target == "tcp":
            sent = await self._send_tcp(prepared)
        else:
            sent = await self._send_serial(prepared)
        all_ok = bool(sent) and all(x.get("ok") for x in sent)
        return {"ok": all_ok, "error": "" if all_ok else self._state.last_error, "results": sent}

    def _prepare_payloads(
        self, parsed: ParsedSampleSet, records: List[ResultRecord]
    ) -> List[Dict[str, Any]]:
        """按格式生成每条结果的 payload；格式或长度校验失败的条目带 ``error``。"""
        field_map = parse_field_map(self.config.field_map)
        kind, spec = resolve_format(
            self.config.preset, self.config.format_spec, self.config.format_kind
        )
        out: List[Dict[str, Any]] = []
        for rec in records:
            xml_name = rec.fields.get("Name") or parsed.set_fields.get("Name") or ""
            echo_id, echo_type = self._echo_for(xml_name)
            fields = build_output_fields(
                rec.fields,
                field_map,
                echo_sample_id=echo_id,
                echo_sample_type=echo_type,
            )
            payload = render_format(kind, spec, fields)
            item: Dict[str, Any] = {"kind": rec.kind, "fields": fields, "payload": payload}
            if self.config.verify_format:
                ok, verr = validate_format(kind, spec, payload)
                if not ok:
                    self._state.last_error = verr
                    _log.warning("COMPAC result format check failed (%s): %r", verr, payload)
                    item["error"] = verr
                    out.append(item)
                    continue
            if self.config.verify_length and int(self.config.expected_length) > 0:
                size = len(payload.encode("ascii", errors="replace"))
                if size != int(self.config.expected_length):
                    msg = f"length:{size}!={self.config.expected_length}"
                    self._state.last_error = msg
                    _log.warning("COMPAC result length check failed (%s): %r", msg, payload)
                    item["error"] = msg
            out.append(item)
        return out

    def _record_tx(self, item: Dict[str, Any], tx: Dict[str, Any], channel: str) -> Dict[str, Any]:
        payload = item["payload"]
        self._state.last_fields = dict(item["fields"])
        self._state.last_payload = payload
        if tx.get("ok"):
            self._state.results_sent += 1
            self._state.last_tx_at = time.time()
            self._state.last_error = ""
            _log.info("%s result tx kind=%s payload=%r", channel, item["kind"], payload)
        else:
            self._state.last_error = str(tx.get("error") or "send")
            _log.warning(
                "%s result tx kind=%s failed: %s payload=%r",
                channel,
                item["kind"],
                self._state.last_error,
                payload,
            )
        return {**tx, "payload": payload, "kind": item["kind"], "fields": item["fields"]}

    @staticmethod
    def _rejected(item: Dict[str, Any]) -> Dict[str, Any]:
        return {"ok": False, "error": item["error"], "payload": item["payload"]}

    async def _send_serial(self, prepared: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        serial = self._serial_for_send()
        sent: List[Dict[str, Any]] = []
        for item in prepared:
            if item.get("error"):
                sent.append(self._rejected(item))
                continue
            tx = await serial.send_result_payload(
                item["payload"].encode("ascii", errors="replace"),
                handshake=bool(self.config.handshake),
                include_frame=bool(self.config.include_frame),
                include_bct_cks=bool(self.config.include_bct_cks),
            )
            sent.append(self._record_tx(item, tx, "COMPAC"))
        return sent

    async def _send_tcp(self, prepared: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        ready = [p for p in prepared if not p.get("error")]
        outcomes = iter(await self._tcp.send_payloads([p["payload"] for p in ready]))
        sent: List[Dict[str, Any]] = []
        for item in prepared:
            if item.get("error"):
                sent.append(self._rejected(item))
            else:
                sent.append(self._record_tx(item, next(outcomes), "TCP"))
        return sent

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        buf = ""
        peer = writer.get_extra_info("peername")
        peer_s = f"{peer[0]}:{peer[1]}" if peer else "?"
        _log.info("COMPAC result client connected: %s", peer_s)
        try:
            while True:
                chunk = await reader.read(4096)
                if not chunk:
                    break
                try:
                    text = chunk.decode("utf-8")
                except UnicodeDecodeError:
                    text = chunk.decode("latin-1", errors="replace")
                buf += text
                docs, buf = extract_sample_set_xml(buf)
                for doc in docs:
                    try:
                        await self.handle_xml(doc)
                    except Exception as e:
                        self._state.last_error = str(e)
                        _log.warning("COMPAC result handle: %s", e)
        except Exception as e:
            self._state.last_error = str(e)
            _log.debug("COMPAC result client: %s", e)
        finally:
            _log.info("COMPAC result client disconnected: %s", peer_s)
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass
