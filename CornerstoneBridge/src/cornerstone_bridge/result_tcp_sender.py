"""结果 TCP 转发：长/短连接发送，每条均值或单点等待 ACK 或固定延迟。"""
from __future__ import annotations

import asyncio
import codecs
import re
import socket
import time
from dataclasses import dataclass, fields
from typing import Any, Dict, List, Mapping, Optional, Tuple

from .bridge_logging import get_logger

_log = get_logger("compac")

CONFIG_PREFIX = "result_tcp_"

_CONTROL_TOKENS: Dict[str, str] = {
    "NUL": "\x00",
    "SOH": "\x01",
    "STX": "\x02",
    "ETX": "\x03",
    "EOT": "\x04",
    "ENQ": "\x05",
    "ACK": "\x06",
    "BEL": "\x07",
    "BS": "\x08",
    "TAB": "\t",
    "HT": "\t",
    "LF": "\n",
    "VT": "\x0b",
    "FF": "\x0c",
    "CR": "\r",
    "DLE": "\x10",
    "NAK": "\x15",
    "SYN": "\x16",
    "ETB": "\x17",
    "CAN": "\x18",
    "EM": "\x19",
    "SUB": "\x1a",
    "ESC": "\x1b",
    "FS": "\x1c",
    "GS": "\x1d",
    "RS": "\x1e",
    "US": "\x1f",
}
_TOKEN_RE = re.compile(r"<([A-Za-z]{2,3})>")
_ESCAPE_RE = re.compile(r"\\(x[0-9A-Fa-f]{2}|[rnt0\\])")
_SIMPLE_ESCAPES = {"r": "\r", "n": "\n", "t": "\t", "0": "\x00", "\\": "\\"}


def decode_control_text(text: str) -> str:
    """把 ``<STX>``/``<ACK>``/``<CR><LF>`` 等记号与 ``\\r``/``\\x06`` 转义还原为控制字符。"""

    def token(m: re.Match[str]) -> str:
        return _CONTROL_TOKENS.get(m.group(1).upper(), m.group(0))

    def escape(m: re.Match[str]) -> str:
        code = m.group(1)
        if code[0] == "x":
            return chr(int(code[1:], 16))
        return _SIMPLE_ESCAPES[code]

    return _ESCAPE_RE.sub(escape, _TOKEN_RE.sub(token, text or ""))


@dataclass
class TcpResultConfig:
    host: str = "127.0.0.1"
    port: int = 9100
    connection_mode: str = "long"  # long | short
    record_mode: str = "average"  # average | replicates
    include_excluded: bool = False
    wait_mode: str = "ack"  # ack | delay
    ack: str = "<ACK>"
    nak: str = "<NAK>"
    ack_timeout_seconds: float = 5.0
    delay_ms: int = 500
    retry_count: int = 3
    retry_interval_seconds: float = 1.0
    connect_timeout_seconds: float = 5.0
    encoding: str = "ascii"
    prefix: str = ""
    suffix: str = ""
    keepalive: bool = True
    nodelay: bool = True
    idle_reconnect_seconds: float = 0.0

    @classmethod
    def config_keys(cls) -> Tuple[str, ...]:
        return tuple(CONFIG_PREFIX + f.name for f in fields(cls))

    @classmethod
    def coerce_option(cls, key: str, value: Any) -> Any:
        """配置文件键（``result_tcp_*``）的类型转换。"""
        name = key[len(CONFIG_PREFIX):] if key.startswith(CONFIG_PREFIX) else key
        default = getattr(cls(), name)
        if isinstance(default, bool):
            return bool(value)
        if isinstance(default, int):
            return int(value)
        if isinstance(default, float):
            return float(value)
        return "" if value is None else str(value)

    @classmethod
    def from_options(cls, opts: Mapping[str, Any]) -> "TcpResultConfig":
        cfg = cls()
        for f in fields(cls):
            key = CONFIG_PREFIX + f.name
            if key in opts and opts[key] is not None:
                setattr(cfg, f.name, cls.coerce_option(key, opts[key]))
        return cfg

    @staticmethod
    def _public_key(name: str) -> str:
        return "resultTcp" + "".join(p.capitalize() for p in name.split("_"))

    def to_public_dict(self) -> Dict[str, Any]:
        return {self._public_key(f.name): getattr(self, f.name) for f in fields(self)}

    def apply_public(self, body: Mapping[str, Any]) -> bool:
        """应用 REST 设置（``resultTcpHost`` 等）；返回是否有字段变化。"""
        changed = False
        for f in fields(self):
            key = self._public_key(f.name)
            if key not in body:
                continue
            value = self.coerce_option(f.name, body.get(key))
            if value != getattr(self, f.name):
                setattr(self, f.name, value)
                changed = True
        return changed

    def resolved_encoding(self) -> str:
        enc = (self.encoding or "ascii").strip() or "ascii"
        try:
            codecs.lookup(enc)
        except LookupError:
            return "ascii"
        return enc

    def is_short(self) -> bool:
        return (self.connection_mode or "long").strip().lower() == "short"

    def waits_ack(self) -> bool:
        return (self.wait_mode or "ack").strip().lower() == "ack"


@dataclass
class TcpResultState:
    connected: bool = False
    peer: str = ""
    connects: int = 0
    last_error: str = ""
    last_reply: str = ""
    last_ack_at: float = 0.0
    messages_sent: int = 0
    messages_failed: int = 0


class TcpResultSender:
    """单目标 TCP 客户端；同一时刻只发送一条，按配置等待 ACK 或延迟。"""

    def __init__(self, config: Optional[TcpResultConfig] = None) -> None:
        self.config = config or TcpResultConfig()
        self._state = TcpResultState()
        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._last_io = 0.0
        self._lock = asyncio.Lock()

    def state_snapshot(self) -> Dict[str, Any]:
        st = self._state
        return {
            "resultTcpConnected": st.connected,
            "resultTcpPeer": st.peer,
            "resultTcpConnects": st.connects,
            "resultTcpLastError": st.last_error,
            "resultTcpLastReply": st.last_reply,
            "resultTcpLastAckAt": st.last_ack_at,
            "resultTcpMessagesSent": st.messages_sent,
            "resultTcpMessagesFailed": st.messages_failed,
        }

    def apply_config(self, cfg: TcpResultConfig) -> None:
        self.config = cfg

    def encode_payload(self, payload: str) -> bytes:
        cfg = self.config
        text = decode_control_text(cfg.prefix) + payload + decode_control_text(cfg.suffix)
        return text.encode(cfg.resolved_encoding(), errors="replace")

    def _marker(self, raw: str) -> bytes:
        return decode_control_text(raw).encode(self.config.resolved_encoding(), errors="replace")

    async def close(self) -> None:
        async with self._lock:
            await self._close()

    async def send_payloads(self, payloads: List[str]) -> List[Dict[str, Any]]:
        """按顺序逐条发送；某条重试耗尽后，其余条目标记为 skipped 不再发送。"""
        out: List[Dict[str, Any]] = []
        async with self._lock:
            failed = False
            for payload in payloads:
                if failed:
                    out.append({"ok": False, "error": "skipped"})
                    continue
                res = await self._send_with_retry(self.encode_payload(payload))
                out.append(res)
                failed = not res.get("ok")
            if self.config.is_short():
                await self._close()
        return out

    async def _send_with_retry(self, data: bytes) -> Dict[str, Any]:
        cfg = self.config
        attempts = 1 + max(0, int(cfg.retry_count))
        last_err = ""
        reply = b""
        for attempt in range(1, attempts + 1):
            keep_conn = False
            try:
                await self._ensure_connected()
                assert self._writer is not None
                self._writer.write(data)
                await self._writer.drain()
                self._last_io = time.monotonic()
                if cfg.waits_ack():
                    ok, reply, err = await self._wait_ack()
                    if ok and cfg.delay_ms > 0:
                        await asyncio.sleep(cfg.delay_ms / 1000.0)
                else:
                    await asyncio.sleep(max(0, cfg.delay_ms) / 1000.0)
                    ok, err = True, ""
                if ok:
                    self._state.messages_sent += 1
                    self._state.last_error = ""
                    if cfg.is_short():
                        await self._close()
                    return {"ok": True, "attempts": attempt, "reply": _reply_text(reply)}
                last_err = err
                keep_conn = err == "nak" and not cfg.is_short()
            except (OSError, asyncio.TimeoutError, ConnectionError) as e:
                last_err = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
            self._state.last_error = last_err
            _log.warning(
                "TCP result tx %s:%s attempt %d/%d failed: %s",
                cfg.host,
                cfg.port,
                attempt,
                attempts,
                last_err,
            )
            if not keep_conn:
                await self._close()
            if attempt < attempts and cfg.retry_interval_seconds > 0:
                await asyncio.sleep(float(cfg.retry_interval_seconds))
        self._state.messages_failed += 1
        return {"ok": False, "error": last_err, "attempts": attempts, "reply": _reply_text(reply)}

    async def _wait_ack(self) -> Tuple[bool, bytes, str]:
        assert self._reader is not None
        cfg = self.config
        ack = self._marker(cfg.ack)
        nak = self._marker(cfg.nak)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(0.1, float(cfg.ack_timeout_seconds))
        buf = b""
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                return False, buf, "ack_timeout"
            try:
                chunk = await asyncio.wait_for(self._reader.read(1024), remaining)
            except asyncio.TimeoutError:
                return False, buf, "ack_timeout"
            if not chunk:
                return False, buf, "peer_closed"
            buf += chunk
            self._last_io = time.monotonic()
            self._state.last_reply = _reply_text(buf)
            if nak and nak in buf:
                return False, buf, "nak"
            if (ack and ack in buf) or not ack:
                self._state.last_ack_at = time.time()
                return True, buf, ""

    async def _ensure_connected(self) -> None:
        cfg = self.config
        if self._writer is not None:
            idle = float(cfg.idle_reconnect_seconds)
            expired = idle > 0 and time.monotonic() - self._last_io > idle
            if expired or self._writer.is_closing():
                await self._close()
            else:
                try:
                    await self._discard_stale()
                    return
                except (OSError, ConnectionError):
                    await self._close()
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(cfg.host, int(cfg.port)),
            timeout=max(0.1, float(cfg.connect_timeout_seconds)),
        )
        sock = writer.get_extra_info("socket")
        if sock is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1 if cfg.nodelay else 0)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1 if cfg.keepalive else 0)
            except OSError as e:
                _log.debug("TCP result setsockopt: %s", e)
        self._reader, self._writer = reader, writer
        self._last_io = time.monotonic()
        peer = writer.get_extra_info("peername")
        self._state.connected = True
        self._state.connects += 1
        self._state.peer = f"{peer[0]}:{peer[1]}" if peer else f"{cfg.host}:{cfg.port}"
        _log.info(
            "TCP result connected %s (%s)",
            self._state.peer,
            "short" if cfg.is_short() else "long",
        )

    async def _discard_stale(self) -> None:
        """长连接复用前丢弃残留回包，避免把上一条迟到的 ACK 当成本条应答。"""
        assert self._reader is not None
        while True:
            try:
                chunk = await asyncio.wait_for(self._reader.read(4096), 0.01)
            except asyncio.TimeoutError:
                return
            if not chunk:
                raise ConnectionError("peer closed")
            _log.debug("TCP result discard stale reply %r", chunk)

    async def _close(self) -> None:
        writer = self._writer
        self._reader = None
        self._writer = None
        if self._state.connected:
            _log.info("TCP result disconnected %s", self._state.peer)
        self._state.connected = False
        if writer is None:
            return
        try:
            writer.close()
            await asyncio.wait_for(writer.wait_closed(), 2.0)
        except (OSError, asyncio.TimeoutError, ConnectionError):
            pass


def _reply_text(data: bytes) -> str:
    return data.decode("latin-1").encode("unicode_escape").decode("ascii") if data else ""
