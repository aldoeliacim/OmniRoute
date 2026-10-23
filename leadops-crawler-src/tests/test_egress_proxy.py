from __future__ import annotations

import socket
import threading
import time

import pytest

from leadops.egress import DestinationPolicy, ResolvedDestination
from leadops.egress_proxy import (
    _LeadOpsProxy,
    ProxyLimits,
    ProxyRequestError,
    _connect_pinned,
    parse_connect_target,
    parse_http_target,
    validate_host_header,
)


def test_parse_connect_target_supports_host_and_bracketed_ipv6() -> None:
    assert parse_connect_target("example.com:443") == ("example.com", 443)
    assert parse_connect_target("[2001:db8::1]:443") == ("2001:db8::1", 443)


@pytest.mark.parametrize("value", ["example.com", "example.com:not-a-port", "user@example.com:443", "example.com:22"])
def test_parse_connect_target_rejects_ambiguous_or_non_web_authority(value: str) -> None:
    with pytest.raises(ProxyRequestError):
        parse_connect_target(value)


def test_parse_http_target_rewrites_absolute_form_to_origin_form() -> None:
    host, port, target = parse_http_target("http://example.com/contact?x=1")

    assert (host, port, target) == ("example.com", 80, "/contact?x=1")


@pytest.mark.parametrize(
    "value",
    [
        "/relative",
        "ftp://example.com/file",
        "https://user:pass@example.com/",
        "http://example.com:443/",
        "https://example.com:443/",
        "http://example.com:3002/",
    ],
)
def test_parse_http_target_rejects_unsafe_absolute_urls(value: str) -> None:
    with pytest.raises(ProxyRequestError):
        parse_http_target(value)


def test_proxy_requires_one_matching_host_header() -> None:
    validate_host_header([("Host", "Example.COM.")], "example.com", 80)
    validate_host_header([("Host", "example.com:80")], "example.com", 80)


@pytest.mark.parametrize(
    "headers",
    [
        [],
        [("Host", "example.com"), ("Host", "example.com")],
        [("Host", "other.example")],
        [("Host", "example.com:443")],
    ],
)
def test_proxy_rejects_missing_duplicate_or_mismatched_host(headers: list[tuple[str, str]]) -> None:
    with pytest.raises(ProxyRequestError):
        validate_host_header(headers, "example.com", 80)


def test_proxy_rejects_new_connections_when_client_slots_are_full() -> None:
    server = _LeadOpsProxy(
        ("127.0.0.1", 0),
        DestinationPolicy(resolver=lambda _host, _port: ["93.184.216.34"]),
        ProxyLimits(client_header_timeout=1.0),
        max_clients=1,
    )
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    first = socket.create_connection(server.server_address, timeout=2)
    try:
        with socket.create_connection(server.server_address, timeout=2) as second:
            assert second.recv(128).startswith(b"HTTP/1.1 503")
    finally:
        first.close()
        server.shutdown()
        server.server_close()


def test_proxy_enforces_an_absolute_header_deadline_on_trickled_bytes() -> None:
    server = _LeadOpsProxy(
        ("127.0.0.1", 0),
        DestinationPolicy(resolver=lambda _host, _port: ["93.184.216.34"]),
        ProxyLimits(client_header_timeout=1.0, header_phase_timeout=0.15),
        max_clients=1,
    )
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        with socket.create_connection(server.server_address, timeout=2) as client:
            for byte in b"GET":
                client.sendall(bytes([byte]))
                time.sleep(0.07)
            assert client.recv(128).startswith(b"HTTP/1.1 403")
    finally:
        server.shutdown()
        server.server_close()


def test_proxy_rejects_request_bodies_instead_of_waiting_for_a_stalled_upload() -> None:
    server = _LeadOpsProxy(
        ("127.0.0.1", 0),
        DestinationPolicy(resolver=lambda _host, _port: ["93.184.216.34"]),
        ProxyLimits(client_header_timeout=1.0),
    )
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        with socket.create_connection(server.server_address, timeout=2) as client:
            client.sendall(
                b"POST http://example.com/ HTTP/1.1\r\n"
                b"Content-Length: 1\r\n\r\n"
            )
            assert client.recv(128).startswith(b"HTTP/1.1 403")
    finally:
        server.shutdown()
        server.server_close()


def test_pinned_connect_uses_one_timeout_budget_across_addresses(monkeypatch: pytest.MonkeyPatch) -> None:
    timeline = iter([100.0, 100.0, 100.2])
    monkeypatch.setattr("leadops.egress_proxy.time.monotonic", lambda: next(timeline))
    timeouts: list[float] = []
    accepted, peer = socket.socketpair()

    def connect(_address: tuple[str, int], *, timeout: float) -> socket.socket:
        timeouts.append(timeout)
        if len(timeouts) == 1:
            raise OSError("first address unavailable")
        return accepted

    monkeypatch.setattr("leadops.egress_proxy.socket.create_connection", connect)
    try:
        with _connect_pinned(
            ResolvedDestination("target.example", 443, ("93.184.216.1", "93.184.216.2")),
            0.5,
        ):
            pass
    finally:
        peer.close()

    assert timeouts == pytest.approx([0.5, 0.3])
