from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from .bridge_logging import setup_bridge_logging
from .config import (
    load_bridge_config_defaults,
    resolve_bridge_config_path,
    resolve_explicit_config_path,
)
from .gateway import _handle_client
from .http_api import handle_bridge_http
from .asyncio_util import async_yield_shutdown
from .hub import GatewayHub
from .protocol import _normalize_encoding
from .result_tcp_sender import TcpResultConfig

_bridge_log = None


def _bridge_logger():
    from .bridge_logging import get_logger

    global _bridge_log
    if _bridge_log is None:
        _bridge_log = get_logger("server")
    return _bridge_log


def _apply_logging_from_args(
    args: argparse.Namespace,
    *,
    config_dir: Optional[Path] = None,
) -> None:
    max_mb = float(getattr(args, "log_file_max_mb", 2.0) or 2.0)
    setup_bridge_logging(
        log_level=str(getattr(args, "log_level", "info") or "info"),
        log_verbose_gateway=bool(getattr(args, "log_verbose_gateway", False)),
        log_file=str(getattr(args, "log_file", "") or ""),
        log_file_level=str(getattr(args, "log_file_level", "info") or "info"),
        log_file_max_bytes=int(max_mb * 1024 * 1024),
        log_file_backup_count=int(getattr(args, "log_file_backup_count", 3) or 3),
        log_throttle_interval_s=float(getattr(args, "log_throttle_interval_s", 300.0) or 300.0),
        config_dir=config_dir,
    )


async def run_bridge(
    *,
    listen_host: str,
    listen_port: int,
    api_host: str,
    api_port: int,
    web_host: str,
    web_port: int,
    upstream_host: str,
    upstream_port: int,
    encoding: str,
    add_samples_queue_size: int,
    synthetic_logon_after_first: bool,
    instrument_short_connection: bool,
    upstream_heartbeat_interval: float,
    upstream_auto_reconnect: bool,
    upstream_inner_reassembly_timeout: float,
    upstream_recv_idle_clear: float,
    upstream_heartbeat_fail_max: int,
    upstream_command_fail_max: int,
    upstream_client_forward_timeout: float,
    upstream_heartbeat_wait_timeout: float,
    upstream_activity_stale_seconds: float,
    upstream_read_cancel_timeout: float,
    upstream_stale_check_interval: float,
    async_message_interval: float,
    web_user: str,
    web_password: str,
    privileged_add_samples_host: str,
    blocked_connect_hosts: Optional[list] = None,
    allowed_logon_hosts: Optional[list] = None,
    allowed_query_hosts: Optional[list] = None,
    config_file_path: Optional[Path] = None,
    persist_add_samples_queue: bool = True,
    add_samples_queue_persist_file: str = "",
    compac_enabled: bool = False,
    compac_port: str = "/dev/ttyUSB0",
    compac_baud_rate: int = 9600,
    compac_data_bits: int = 8,
    compac_parity: str = "N",
    compac_stop_bits: int = 1,
    compac_listen_enabled: bool = False,
    compac_timeout_seconds: float = 5.0,
    compac_retry_count: int = 5,
    compac_queue_max: int = 32,
    compac_recv_idle_clear_seconds: float = 30.0,
    compac_verify_bct_cks: bool = True,
    compac_reply_a_request: bool = False,
    compac_reply_status_chars: str = "1000000000",
    compac_reply_status_error: int = 0,
    compac_result_enabled: bool = False,
    compac_result_listen_host: str = "0.0.0.0",
    compac_result_listen_port: int = 18080,
    compac_result_serial_mode: str = "shared",
    compac_result_port: str = "COM4",
    compac_result_baud_rate: int = 9600,
    compac_result_data_bits: int = 8,
    compac_result_parity: str = "N",
    compac_result_stop_bits: int = 1,
    compac_result_handshake: bool = True,
    compac_result_timeout_seconds: float = 5.0,
    compac_result_retry_count: int = 5,
    compac_result_include_frame: bool = True,
    compac_result_include_bct_cks: bool = True,
    compac_result_verify_length: bool = False,
    compac_result_expected_length: int = 0,
    compac_result_preset: str = "protocol_on",
    compac_result_format_kind: str = "regex",
    compac_result_format: str = "",
    compac_result_field_map: str = "",
    compac_result_both_mode: str = "average",
    compac_result_verify_format: bool = True,
    compac_result_target: str = "compac",
    result_tcp_options: Optional[Dict[str, Any]] = None,
) -> None:
    hub = GatewayHub(
        upstream_host=upstream_host,
        upstream_port=upstream_port,
        encoding=encoding,
        add_samples_queue_size=add_samples_queue_size,
        synthetic_logon_after_first=synthetic_logon_after_first,
        instrument_short_connection=instrument_short_connection,
        upstream_heartbeat_interval_s=upstream_heartbeat_interval,
        upstream_auto_reconnect=upstream_auto_reconnect,
        upstream_inner_reassembly_timeout_s=upstream_inner_reassembly_timeout,
        upstream_recv_idle_clear_s=upstream_recv_idle_clear,
        upstream_heartbeat_fail_max=upstream_heartbeat_fail_max,
        upstream_command_fail_max=upstream_command_fail_max,
        upstream_client_forward_timeout_s=upstream_client_forward_timeout,
        upstream_heartbeat_wait_timeout_s=upstream_heartbeat_wait_timeout,
        upstream_activity_stale_seconds=upstream_activity_stale_seconds,
        upstream_read_cancel_timeout_s=upstream_read_cancel_timeout,
        upstream_stale_check_interval_s=upstream_stale_check_interval,
        web_user=web_user,
        web_password=web_password,
        privileged_add_samples_host=privileged_add_samples_host,
        blocked_connect_hosts=blocked_connect_hosts,
        allowed_logon_hosts=allowed_logon_hosts,
        allowed_query_hosts=allowed_query_hosts,
        tcp_listen_host=listen_host,
        tcp_listen_port=listen_port,
        api_listen_host=api_host,
        api_listen_port=api_port,
        web_listen_host=web_host,
        web_listen_port=web_port,
        config_file_path=config_file_path,
        persist_add_samples_queue=persist_add_samples_queue,
        add_samples_queue_persist_file=add_samples_queue_persist_file,
        compac_enabled=compac_enabled,
        compac_port=compac_port,
        compac_baud_rate=compac_baud_rate,
        compac_data_bits=compac_data_bits,
        compac_parity=compac_parity,
        compac_stop_bits=compac_stop_bits,
        compac_listen_enabled=compac_listen_enabled,
        compac_timeout_seconds=compac_timeout_seconds,
        compac_retry_count=compac_retry_count,
        compac_queue_max=compac_queue_max,
        compac_recv_idle_clear_seconds=compac_recv_idle_clear_seconds,
        compac_verify_bct_cks=compac_verify_bct_cks,
        compac_reply_a_request=compac_reply_a_request,
        compac_reply_status_chars=compac_reply_status_chars,
        compac_reply_status_error=compac_reply_status_error,
        compac_result_enabled=compac_result_enabled,
        compac_result_listen_host=compac_result_listen_host,
        compac_result_listen_port=compac_result_listen_port,
        compac_result_serial_mode=compac_result_serial_mode,
        compac_result_port=compac_result_port,
        compac_result_baud_rate=compac_result_baud_rate,
        compac_result_data_bits=compac_result_data_bits,
        compac_result_parity=compac_result_parity,
        compac_result_stop_bits=compac_result_stop_bits,
        compac_result_handshake=compac_result_handshake,
        compac_result_timeout_seconds=compac_result_timeout_seconds,
        compac_result_retry_count=compac_result_retry_count,
        compac_result_include_frame=compac_result_include_frame,
        compac_result_include_bct_cks=compac_result_include_bct_cks,
        compac_result_verify_length=compac_result_verify_length,
        compac_result_expected_length=compac_result_expected_length,
        compac_result_preset=compac_result_preset,
        compac_result_format_kind=compac_result_format_kind,
        compac_result_format=compac_result_format,
        compac_result_field_map=compac_result_field_map,
        compac_result_both_mode=compac_result_both_mode,
        compac_result_verify_format=compac_result_verify_format,
        compac_result_target=compac_result_target,
        result_tcp_options=result_tcp_options,
    )

    async def client_cb(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        await _handle_client(r, w, hub=hub, async_message_interval=async_message_interval)

    async def http_cb(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
        try:
            await handle_bridge_http(r, w, hub=hub)
        except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
            pass
        except OSError as e:
            if getattr(e, "winerror", None) not in (64, 10054, 995):
                _bridge_logger().error("http handler: %s", e)
        except Exception as e:
            _bridge_logger().error("http handler: %s", e)

    srv_client = await asyncio.start_server(client_cb, listen_host, listen_port)
    srv_api = await asyncio.start_server(http_cb, api_host, api_port)

    c_addrs = ", ".join(str(s.getsockname()) for s in srv_client.sockets or [])
    a_addrs = ", ".join(str(s.getsockname()) for s in srv_api.sockets or [])
    log = _bridge_logger()
    log.info("TCP 网关监听 (客户端连这里): %s (encoding=%s)", c_addrs, encoding)
    log.info("REST API: http://%s:%s/ (%s)", api_host, api_port, a_addrs)
    log.info(
        "上游仪器 (Bridge 主动连): %s:%s ; synthetic 2nd+ Logon=%s ; "
        "instrument API=%s ; upstream heartbeat=%ss ; upstream auto-reconnect=%s",
        upstream_host,
        upstream_port,
        "on" if synthetic_logon_after_first else "off",
        "short TCP" if instrument_short_connection else "long (reuse upstream)",
        upstream_heartbeat_interval,
        "on" if upstream_auto_reconnect else "off",
    )
    if upstream_inner_reassembly_timeout > 0:
        log.info(
            "上游 inner 帧跨 TCP 拼接: timeout=%.1fs（inner_len == tcp_payload-4 为完整）",
            upstream_inner_reassembly_timeout,
        )
    if hub.web_user:
        log.info(
            "Web→upstream Logon user: %r (password %s)",
            hub.web_user,
            "set" if hub.web_password else "empty",
        )
    else:
        log.warning(
            "Web→upstream Logon: --web-user not set "
            "(web send will fail until configured or a TCP client logs upstream in)"
        )
    if hub._privileged_add_samples_host:
        log.info(
            "AddSamples 直通上位机 IP: %r (其余 TCP 客户端仍截留)",
            hub._privileged_add_samples_host,
        )
    if hub._blocked_connect_hosts:
        log.info("连接阻止 IP: %s", ", ".join(hub.blocked_connect_hosts_snapshot()))
    if hub._allowed_logon_hosts:
        log.info("登录允许 IP: %s", ", ".join(hub.allowed_logon_hosts_snapshot()))
    if hub._allowed_query_hosts:
        log.info("查询允许 IP: %s", ", ".join(hub.allowed_query_hosts_snapshot()))
    if hub._queue_persist_path is not None:
        log.info("AddSamples 队列持久化: %s", hub._queue_persist_path)

    async def _preconnect_upstream_long_instrument() -> None:
        if hub._instrument_short_connection:
            return
        try:
            await hub._ensure_upstream()
            log.info("upstream TCP connected at startup (instrument long mode)")
        except Exception as e:
            log.warning("startup upstream TCP connect failed: %s", e)
            return
        if hub.web_user and hub.web_password:
            ok, err = await hub._ensure_upstream_instrument_logon_for_web()
            if ok:
                log.info("upstream web Logon completed at startup")
            else:
                log.warning("startup upstream web Logon failed: %s", err)

    async with srv_client, srv_api:
        hub.start_background_maintenance()
        await _preconnect_upstream_long_instrument()
        try:
            await asyncio.gather(srv_client.serve_forever(), srv_api.serve_forever())
        except asyncio.CancelledError:
            pass
        finally:
            _bridge_logger().info("shutting down: Logoff upstream and closing connections...")
            srv_client.close()
            srv_api.close()
            await hub.shutdown_gracefully()
            with contextlib.suppress(Exception):
                await srv_client.wait_closed()
                await srv_api.wait_closed()
            await async_yield_shutdown()


def _bridge_defaults_for_parser(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """JSON 键名 → argparse ``set_defaults``（含 ``persist_add_samples_queue``）。"""
    out = dict(cfg)
    if out.pop("persist_add_samples_queue", True) is False:
        out["no_persist_add_samples_queue"] = True
    return out


def _resolve_api_endpoint(args: argparse.Namespace) -> tuple[str, int]:
    api_host = (getattr(args, "bridge_api_host", None) or args.web_host or "127.0.0.1").strip()
    api_port = getattr(args, "bridge_api_port", None)
    if api_port is None:
        api_port = int(args.web_port) + 1
    return api_host, int(api_port)


def main() -> int:
    from cornerstone_cli.console_io import configure_stdio_utf8
    from cornerstone_cli.single_instance import ensure_single_instance

    configure_stdio_utf8()
    ensure_single_instance("cornerstone-bridge", log_prefix="bridge")

    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("-c", "--config", type=str, default=None, metavar="PATH", help=argparse.SUPPRESS)
    pre_args, argv_rest = pre.parse_known_args()

    parser = argparse.ArgumentParser(
        prog="cornerstone-bridge",
        description="Cornerstone TCP 网关与对内 REST API（AddSamples 队列、instrument_rq 等）。",
    )
    parser.add_argument(
        "-c",
        "--config",
        type=str,
        default=None,
        metavar="PATH",
        help="配置文件路径（TOML 或 JSON；命令行参数优先覆盖文件）",
    )
    parser.add_argument("--host", default="0.0.0.0", help="TCP 网关监听地址（远程客户端/CLI 连此端口）")
    parser.add_argument("--port", type=int, default=54321, help="TCP 网关监听端口")
    parser.add_argument(
        "--bridge-api-host",
        default=None,
        help="对内 REST 监听地址（默认与 --web-host 相同）",
    )
    parser.add_argument(
        "--bridge-api-port",
        type=int,
        default=None,
        help="对内 REST 监听端口（默认 web_port+1）",
    )
    parser.add_argument("--web-host", default="127.0.0.1", help="配置/UI 中展示的 Web 地址")
    parser.add_argument("--web-port", type=int, default=8080, help="配置/UI 中展示的 Web 端口")
    parser.add_argument("--upstream-host", default="127.0.0.1", help="真实 Cornerstone 仪器地址")
    parser.add_argument("--upstream-port", type=int, default=12345, help="真实 Cornerstone 仪器端口")
    parser.add_argument("--encoding", type=_normalize_encoding, default="utf-16-le")
    parser.add_argument("--add-samples-queue-size", type=int, default=8)
    parser.add_argument("--no-synthetic-logon", action="store_true")
    parser.add_argument("--async-message-interval", type=float, default=0.0)
    parser.add_argument("--web-user", default="")
    parser.add_argument("--web-password", default="")
    parser.add_argument("--privileged-add-samples-host", default="", metavar="HOST")
    parser.add_argument("--instrument-short-connection", action="store_true")
    parser.add_argument(
        "--upstream-heartbeat-interval",
        type=float,
        default=60.0,
        metavar="SEC",
        help="上游无入站活动超过该秒数时 Bridge 才主动发 Heartbeat（0=禁用）；有客户端转发应答则不发",
    )
    parser.add_argument(
        "--upstream-inner-reassembly-timeout",
        type=float,
        default=5.0,
        metavar="SEC",
        help="上游 inner_len 帧跨多条 TCP 包时等待拼接的超时（秒）；0=不等待",
    )
    parser.add_argument(
        "--upstream-recv-idle-clear",
        type=float,
        default=5.0,
        metavar="SEC",
        help="上游 recv 缓冲空闲超过该秒数则下次 append 前清空",
    )
    parser.add_argument(
        "--upstream-heartbeat-fail-max",
        type=int,
        default=2,
        help="连续心跳无应答达到此次数则回收上游 TCP",
    )
    parser.add_argument(
        "--upstream-command-fail-max",
        type=int,
        default=3,
        help="连续仪器指令无应答/异常达到此次数则回收上游 TCP",
    )
    parser.add_argument(
        "--upstream-client-forward-timeout",
        type=float,
        default=10.0,
        metavar="SEC",
        help="TCP 客户端经网关转发后等待上游应答的超时",
    )
    parser.add_argument(
        "--upstream-heartbeat-wait-timeout",
        type=float,
        default=0.0,
        metavar="SEC",
        help="Bridge 主动 Heartbeat 等待应答超时（0= max(TCP转发超时, 15)）",
    )
    parser.add_argument(
        "--upstream-activity-stale-seconds",
        type=float,
        default=0.0,
        metavar="SEC",
        help="无上行活动超过该秒数则回收上游 TCP（0= max(3×心跳间隔, 90)）",
    )
    parser.add_argument(
        "--upstream-read-cancel-timeout",
        type=float,
        default=5.0,
        metavar="SEC",
        help="回收上游 TCP 时等待读循环 cancel 的最长时间",
    )
    parser.add_argument(
        "--upstream-stale-check-interval",
        type=float,
        default=30.0,
        metavar="SEC",
        help="定时检查 activity_stale 的间隔（0= 关闭）",
    )
    parser.add_argument("--no-upstream-auto-reconnect", action="store_true")
    parser.add_argument(
        "--no-persist-add-samples-queue",
        action="store_true",
        help="不将截留的 AddSamples 队列写入磁盘（默认开启持久化）",
    )
    parser.add_argument(
        "--add-samples-queue-persist-file",
        default="",
        metavar="PATH",
        help=(
            "队列缓存 JSON 路径（默认 %%APPDATA%%\\CornerstoneMock\\"
            "cornerstone-bridge.add-samples-queue.json）"
        ),
    )
    parser.add_argument(
        "--log-level",
        default=None,
        choices=["debug", "info", "warning", "error"],
        help="控制台日志级别（默认 info；配置文件可覆盖）",
    )
    parser.add_argument(
        "--log-verbose-gateway",
        action="store_true",
        help="控制台输出 RQ 类 INFO（Status/Prerequisites 等；默认不写文件）",
    )

    cfg_resolved: Optional[Path] = None
    if pre_args.config:
        cfg_path = resolve_explicit_config_path(pre_args.config)
        if cfg_path is None:
            tried = Path(pre_args.config).expanduser()
            hint = Path(__file__).resolve().parents[2] / "cornerstone-bridge.config.toml"
            print(
                f"[cornerstone-bridge] 配置文件不存在: {tried}\n"
                f"  当前目录: {Path.cwd()}\n"
                f"  可尝试: {hint}\n"
                f"  或在 CornerstoneWeb 下: ..\\CornerstoneBridge\\cornerstone-bridge.config.toml\n"
                f"  也可省略 -c（将自动查找 Bridge 包内配置）",
                file=sys.stderr,
            )
            return 2
        cfg_resolved = cfg_path
        try:
            parser.set_defaults(**_bridge_defaults_for_parser(load_bridge_config_defaults(cfg_path)))
        except (OSError, ValueError, json.JSONDecodeError, argparse.ArgumentTypeError) as e:
            print(f"[cornerstone-bridge] 读取配置失败: {e}", file=sys.stderr)
            return 2
    elif (auto_cfg := resolve_bridge_config_path()) is not None:
        cfg_resolved = auto_cfg.resolve()
        try:
            parser.set_defaults(**_bridge_defaults_for_parser(load_bridge_config_defaults(auto_cfg)))
        except (OSError, ValueError, json.JSONDecodeError, argparse.ArgumentTypeError) as e:
            print(f"[cornerstone-bridge] 读取配置失败: {e}", file=sys.stderr)
            return 2

    args = parser.parse_args(argv_rest)
    if getattr(args, "log_level", None) is None:
        args.log_level = "info"
    if args.config:
        cfg_resolved = Path(args.config).expanduser().resolve()
    config_dir = cfg_resolved.parent if cfg_resolved is not None else None
    _apply_logging_from_args(args, config_dir=config_dir)
    log = _bridge_logger()
    if cfg_resolved is not None:
        log.info("配置文件: %s", cfg_resolved)
    else:
        log.warning("未加载配置文件（使用命令行默认 port=54321 / upstream_port=12345）")

    api_host, api_port = _resolve_api_endpoint(args)

    try:
        asyncio.run(
            run_bridge(
                listen_host=args.host,
                listen_port=args.port,
                api_host=api_host,
                api_port=api_port,
                web_host=args.web_host,
                web_port=args.web_port,
                upstream_host=args.upstream_host,
                upstream_port=args.upstream_port,
                encoding=args.encoding,
                add_samples_queue_size=args.add_samples_queue_size,
                synthetic_logon_after_first=not args.no_synthetic_logon,
                instrument_short_connection=args.instrument_short_connection,
                upstream_heartbeat_interval=args.upstream_heartbeat_interval,
                upstream_auto_reconnect=not args.no_upstream_auto_reconnect,
                upstream_inner_reassembly_timeout=args.upstream_inner_reassembly_timeout,
                upstream_recv_idle_clear=args.upstream_recv_idle_clear,
                upstream_heartbeat_fail_max=args.upstream_heartbeat_fail_max,
                upstream_command_fail_max=args.upstream_command_fail_max,
                upstream_client_forward_timeout=args.upstream_client_forward_timeout,
                upstream_heartbeat_wait_timeout=args.upstream_heartbeat_wait_timeout,
                upstream_activity_stale_seconds=args.upstream_activity_stale_seconds,
                upstream_read_cancel_timeout=args.upstream_read_cancel_timeout,
                upstream_stale_check_interval=args.upstream_stale_check_interval,
                async_message_interval=args.async_message_interval,
                web_user=args.web_user,
                web_password=args.web_password,
                privileged_add_samples_host=args.privileged_add_samples_host,
                blocked_connect_hosts=getattr(args, "blocked_connect_hosts", None),
                allowed_logon_hosts=getattr(args, "allowed_logon_hosts", None),
                allowed_query_hosts=getattr(args, "allowed_query_hosts", None),
                config_file_path=cfg_resolved,
                persist_add_samples_queue=(
                    False
                    if getattr(args, "no_persist_add_samples_queue", False)
                    else bool(getattr(args, "persist_add_samples_queue", True))
                ),
                add_samples_queue_persist_file=str(
                    getattr(args, "add_samples_queue_persist_file", "") or ""
                ),
                compac_enabled=bool(getattr(args, "compac_enabled", False)),
                compac_port=str(getattr(args, "compac_port", "/dev/ttyUSB0") or "/dev/ttyUSB0"),
                compac_baud_rate=int(getattr(args, "compac_baud_rate", 9600)),
                compac_data_bits=int(getattr(args, "compac_data_bits", 8)),
                compac_parity=str(getattr(args, "compac_parity", "N") or "N"),
                compac_stop_bits=int(getattr(args, "compac_stop_bits", 1)),
                compac_listen_enabled=bool(getattr(args, "compac_listen_enabled", False)),
                compac_timeout_seconds=float(getattr(args, "compac_timeout_seconds", 5.0)),
                compac_retry_count=int(getattr(args, "compac_retry_count", 5)),
                compac_queue_max=int(getattr(args, "compac_queue_max", 32)),
                compac_recv_idle_clear_seconds=float(
                    getattr(args, "compac_recv_idle_clear_seconds", 30.0)
                ),
                compac_verify_bct_cks=bool(getattr(args, "compac_verify_bct_cks", True)),
                compac_reply_a_request=bool(getattr(args, "compac_reply_a_request", False)),
                compac_reply_status_chars=str(
                    getattr(args, "compac_reply_status_chars", "1000000000") or "1000000000"
                ),
                compac_reply_status_error=int(getattr(args, "compac_reply_status_error", 0)),
                compac_result_enabled=bool(getattr(args, "compac_result_enabled", False)),
                compac_result_listen_host=str(
                    getattr(args, "compac_result_listen_host", "0.0.0.0") or "0.0.0.0"
                ),
                compac_result_listen_port=int(getattr(args, "compac_result_listen_port", 18080)),
                compac_result_serial_mode=str(
                    getattr(args, "compac_result_serial_mode", "shared") or "shared"
                ),
                compac_result_port=str(getattr(args, "compac_result_port", "COM4") or "COM4"),
                compac_result_baud_rate=int(getattr(args, "compac_result_baud_rate", 9600)),
                compac_result_data_bits=int(getattr(args, "compac_result_data_bits", 8)),
                compac_result_parity=str(getattr(args, "compac_result_parity", "N") or "N"),
                compac_result_stop_bits=int(getattr(args, "compac_result_stop_bits", 1)),
                compac_result_handshake=bool(getattr(args, "compac_result_handshake", True)),
                compac_result_timeout_seconds=float(
                    getattr(args, "compac_result_timeout_seconds", 5.0)
                ),
                compac_result_retry_count=int(getattr(args, "compac_result_retry_count", 5)),
                compac_result_include_frame=bool(getattr(args, "compac_result_include_frame", True)),
                compac_result_include_bct_cks=bool(
                    getattr(args, "compac_result_include_bct_cks", True)
                ),
                compac_result_verify_length=bool(
                    getattr(args, "compac_result_verify_length", False)
                ),
                compac_result_expected_length=int(
                    getattr(args, "compac_result_expected_length", 0)
                ),
                compac_result_preset=str(
                    getattr(args, "compac_result_preset", "protocol_on") or "protocol_on"
                ),
                compac_result_format_kind=str(
                    getattr(args, "compac_result_format_kind", "regex") or "regex"
                ),
                compac_result_format=str(getattr(args, "compac_result_format", "") or ""),
                compac_result_field_map=str(getattr(args, "compac_result_field_map", "") or ""),
                compac_result_both_mode=str(
                    getattr(args, "compac_result_both_mode", "average") or "average"
                ),
                compac_result_verify_format=bool(
                    getattr(args, "compac_result_verify_format", True)
                ),
                compac_result_target=str(
                    getattr(args, "compac_result_target", "compac") or "compac"
                ),
                result_tcp_options={
                    k: getattr(args, k)
                    for k in TcpResultConfig.config_keys()
                    if hasattr(args, k)
                },
            )
        )
    except KeyboardInterrupt:
        _bridge_logger().info("interrupted")
        return 130
    return 0
