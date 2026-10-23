"""A pinned-resolution HTTP CONNECT proxy for the isolated LeadOps crawler stack."""

from __future__ import annotations

import argparse
import select
import socket
import socketserver
import time
from dataclasses import dataclass
from threading import BoundedSemaphore
from typing import cast
from urllib.parse import urlsplit, urlunsplit

from leadops.egress import DestinationPolicy, DestinationRejected, ResolvedDestination


class ProxyRequestError(ValueError):
    """Raised when a proxy request is not a permitted web request."""


def _parse_authority(authority: str) -> tuple[str, int]:
    if not authority or "@" in authority:
        raise ProxyRequestError("proxy authority is invalid")
    if authority.startswith("["):
        closing = authority.find("]")
        if closing < 1 or authority[closing + 1 : closing + 2] != ":":
            raise ProxyRequestError("IPv6 proxy authority must include a port")
        host = authority[1:closing]
        raw_port = authority[closing + 2 :]
    else:
        host, separator, raw_port = authority.rpartition(":")
        if not separator or not host or ":" in host:
            raise ProxyRequestError("proxy authority must be host:port")
    try:
        port = int(raw_port)
    except ValueError as error:
        raise ProxyRequestError("proxy authority port is invalid") from error
    if port not in {80, 443}:
        raise ProxyRequestError("proxy authority must use port 80 or 443")
    return host, port


def parse_connect_target(authority: str) -> tuple[str, int]:
    """Parse a CONNECT authority without accepting credentials or arbitrary ports."""
    return _parse_authority(authority)


def parse_http_target(target: str) -> tuple[str, int, str]:
    """Parse an absolute HTTP proxy target and return the pinned origin form."""
    parts = urlsplit(target)
    if parts.scheme != "http" or not parts.hostname:
        raise ProxyRequestError("proxy request must use an absolute HTTP URL")
    if parts.username is not None or parts.password is not None:
        raise ProxyRequestError("proxy request must not include credentials")
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError as error:
        raise ProxyRequestError("proxy request URL has an invalid port") from error
    if port != 80:
        raise ProxyRequestError("proxy HTTP request must use port 80")
    origin_form = urlunsplit(("", "", parts.path or "/", parts.query, ""))
    return parts.hostname, port, origin_form


def _parse_host_header(value: str, default_port: int) -> tuple[str, int]:
    if not value or value != value.strip() or "@" in value:
        raise ProxyRequestError("proxy Host header is invalid")
    if value.startswith("["):
        closing = value.find("]")
        if closing < 1:
            raise ProxyRequestError("proxy Host header is invalid")
        host = value[1:closing]
        suffix = value[closing + 1 :]
        if not suffix:
            return host, default_port
        if not suffix.startswith(":"):
            raise ProxyRequestError("proxy Host header is invalid")
        raw_port = suffix[1:]
    else:
        if value.count(":") > 1:
            raise ProxyRequestError("proxy Host header is invalid")
        host, separator, raw_port = value.rpartition(":")
        if not separator:
            return value, default_port
        if not host:
            raise ProxyRequestError("proxy Host header is invalid")
    try:
        port = int(raw_port)
    except ValueError as error:
        raise ProxyRequestError("proxy Host header port is invalid") from error
    if not 1 <= port <= 65535:
        raise ProxyRequestError("proxy Host header port is invalid")
    return host, port


def validate_host_header(headers: list[tuple[str, str]], expected_host: str, expected_port: int) -> None:
    values = [value for name, value in headers if name.casefold() == "host"]
    if len(values) != 1:
        raise ProxyRequestError("proxy request must contain exactly one Host header")
    supplied_host, supplied_port = _parse_host_header(values[0], expected_port)
    if supplied_host.rstrip(".").casefold() != expected_host.rstrip(".").casefold() or supplied_port != expected_port:
        raise ProxyRequestError("proxy Host header does not match request target")


def _connect_pinned(destination: ResolvedDestination, timeout: float) -> socket.socket:
    deadline = time.monotonic() + timeout
    last_error: OSError | None = None
    for address in destination.addresses:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        try:
            return socket.create_connection((address, destination.port), timeout=remaining)
        except OSError as error:
            last_error = error
    raise OSError("could not connect to any pinned destination address") from last_error


def _relay(left: socket.socket, right: socket.socket, limits: "ProxyLimits") -> None:
    transferred = 0
    sockets = [left, right]
    deadline = time.monotonic() + limits.tunnel_phase_timeout
    for current in sockets:
        current.settimeout(limits.write_timeout)
    while sockets:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("proxy tunnel exceeded maximum duration")
        readable, _, _ = select.select(sockets, [], [], min(limits.relay_idle_timeout, remaining))
        if not readable:
            raise TimeoutError("proxy tunnel timed out")
        for source in readable:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("proxy tunnel exceeded maximum duration")
            source.settimeout(min(limits.write_timeout, remaining))
            payload = source.recv(65536)
            if not payload:
                return
            transferred += len(payload)
            if transferred > limits.max_tunnel_bytes:
                raise ProxyRequestError("proxy tunnel exceeded maximum transfer size")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("proxy tunnel exceeded maximum duration")
            destination = right if source is left else left
            destination.settimeout(min(limits.write_timeout, remaining))
            destination.sendall(payload)


@dataclass(frozen=True, slots=True)
class ProxyLimits:
    connect_timeout: float = 15.0
    client_header_timeout: float = 10.0
    header_phase_timeout: float = 15.0
    relay_idle_timeout: float = 15.0
    tunnel_phase_timeout: float = 60.0
    write_timeout: float = 10.0
    max_header_bytes: int = 32768
    max_header_lines: int = 100
    max_tunnel_bytes: int = 16_000_000


class _LeadOpsProxy(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        policy: DestinationPolicy,
        limits: ProxyLimits,
        *,
        max_clients: int = 32,
    ) -> None:
        if max_clients < 1:
            raise ValueError("max_clients must be positive")
        super().__init__(address, _ProxyRequestHandler)
        self.policy = policy
        self.limits = limits
        self._client_slots = BoundedSemaphore(max_clients)

    def process_request(self, request, client_address) -> None:
        if not self._client_slots.acquire(blocking=False):
            client_socket = cast(socket.socket, request)
            try:
                client_socket.sendall(b"HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\n\r\n")
            finally:
                client_socket.close()
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._client_slots.release()
            raise

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._client_slots.release()


class _ProxyRequestHandler(socketserver.StreamRequestHandler):
    def _leadops_server(self) -> _LeadOpsProxy:
        return cast(_LeadOpsProxy, self.server)

    def _reply_error(self, status: int, reason: str) -> None:
        self.wfile.write(f"HTTP/1.1 {status} {reason}\r\nConnection: close\r\n\r\n".encode("ascii"))

    def setup(self) -> None:
        super().setup()
        self.connection.settimeout(self._leadops_server().limits.client_header_timeout)

    def _readline(self, deadline: float, limit: int) -> bytes:
        line = bytearray()
        limits = self._leadops_server().limits
        while len(line) <= limit:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("proxy header phase exceeded maximum duration")
            self.connection.settimeout(min(limits.client_header_timeout, remaining))
            chunk = self.connection.recv(1)
            if not chunk:
                return bytes(line)
            line.extend(chunk)
            if chunk == b"\n":
                return bytes(line)
        raise ProxyRequestError("proxy line exceeds configured limit")

    def _read_headers(self, deadline: float) -> list[tuple[str, str]]:
        server = self._leadops_server()
        headers: list[tuple[str, str]] = []
        total = 0
        for _ in range(server.limits.max_header_lines):
            raw = self._readline(deadline, server.limits.max_header_bytes)
            total += len(raw)
            if total > server.limits.max_header_bytes:
                raise ProxyRequestError("proxy headers exceed configured limit")
            if raw in {b"\r\n", b"\n", b""}:
                return headers
            try:
                name, value = raw.decode("iso-8859-1").rstrip("\r\n").split(":", 1)
            except ValueError as error:
                raise ProxyRequestError("proxy header is malformed") from error
            if not name or any(character in name for character in " \t\r\n") or any(
                ord(character) < 32 and character != "\t" for character in value
            ):
                raise ProxyRequestError("proxy header contains invalid characters")
            headers.append((name, value.strip()))
        raise ProxyRequestError("proxy has too many headers")

    def _content_length(self, headers: list[tuple[str, str]]) -> int:
        limits = self._leadops_server().limits
        if any(name.casefold() == "transfer-encoding" for name, _ in headers):
            raise ProxyRequestError("proxy transfer encoding is not supported")
        values = [value for name, value in headers if name.casefold() == "content-length"]
        if not values:
            return 0
        if len(values) != 1:
            raise ProxyRequestError("proxy request has multiple Content-Length headers")
        try:
            length = int(values[0])
        except ValueError as error:
            raise ProxyRequestError("proxy Content-Length is invalid") from error
        if length < 0:
            raise ProxyRequestError("proxy Content-Length is invalid")
        if length != 0:
            raise ProxyRequestError("proxy request bodies are not supported")
        return length

    def handle(self) -> None:
        try:
            server = self._leadops_server()
            header_deadline = time.monotonic() + server.limits.header_phase_timeout
            request_line = self._readline(header_deadline, server.limits.max_header_bytes)
            if not request_line or len(request_line) > server.limits.max_header_bytes:
                raise ProxyRequestError("proxy request line is invalid")
            method, target, version = request_line.decode("iso-8859-1").rstrip("\r\n").split(" ", 2)
            if version not in {"HTTP/1.0", "HTTP/1.1"}:
                raise ProxyRequestError("proxy HTTP version is unsupported")
            if method not in {"CONNECT", "GET", "HEAD", "OPTIONS"}:
                raise ProxyRequestError("proxy HTTP method is unsupported")
            headers = self._read_headers(header_deadline)
            self.connection.settimeout(None)
            if method == "CONNECT":
                host, port = parse_connect_target(target)
                destination = server.policy.resolve(host, port)
                with _connect_pinned(destination, server.limits.connect_timeout) as upstream:
                    self.wfile.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                    self.wfile.flush()
                    _relay(self.connection, upstream, server.limits)
                return

            host, port, origin_form = parse_http_target(target)
            destination = server.policy.resolve(host, port)
            self._content_length(headers)
            validate_host_header(headers, host, port)
            with _connect_pinned(destination, server.limits.connect_timeout) as upstream:
                hop_by_hop = {
                    "connection",
                    "keep-alive",
                    "proxy-connection",
                    "te",
                    "trailer",
                    "transfer-encoding",
                    "upgrade",
                }
                for name, value in headers:
                    if name.casefold() == "connection":
                        hop_by_hop.update(token.strip().casefold() for token in value.split(",") if token.strip())
                upstream.sendall(f"{method} {origin_form} {version}\r\n".encode("iso-8859-1"))
                for name, value in headers:
                    if name.casefold() in hop_by_hop or name.casefold() == "host":
                        continue
                    upstream.sendall(f"{name}: {value}\r\n".encode("iso-8859-1"))
                upstream_host = f"[{host}]" if ":" in host else host
                upstream.sendall(f"Host: {upstream_host}\r\n".encode("iso-8859-1"))
                upstream.sendall(b"Connection: close\r\n\r\n")
                _relay(upstream, self.connection, server.limits)
        except (DestinationRejected, ProxyRequestError, TimeoutError, OSError, UnicodeDecodeError, ValueError):
            self._reply_error(403, "Forbidden")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=3128)
    parser.add_argument("--max-tunnel-bytes", type=int, default=16_000_000)
    parser.add_argument("--max-clients", type=int, default=32)
    args = parser.parse_args()
    if not 1 <= args.port <= 65535 or args.max_tunnel_bytes < 1 or args.max_clients < 1:
        raise SystemExit("invalid proxy listen port, tunnel byte limit, or client limit")
    with _LeadOpsProxy(
        (args.host, args.port),
        DestinationPolicy(),
        ProxyLimits(max_tunnel_bytes=args.max_tunnel_bytes),
        max_clients=args.max_clients,
    ) as proxy:
        proxy.serve_forever()


if __name__ == "__main__":
    main()
