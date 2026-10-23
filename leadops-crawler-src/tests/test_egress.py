from __future__ import annotations

import time

import pytest

from leadops.egress import DestinationPolicy, DestinationRejected


def test_policy_pins_a_public_resolution() -> None:
    policy = DestinationPolicy(resolver=lambda _host, _port: ["93.184.216.34"])

    target = policy.resolve("example.com", 443)

    assert target.host == "example.com"
    assert target.port == 443
    assert target.addresses == ("93.184.216.34",)


@pytest.mark.parametrize(
    "addresses",
    [
        ["127.0.0.1"],
        ["::1"],
        ["169.254.169.254"],
        ["10.0.0.8"],
        ["172.16.0.8"],
        ["192.168.1.8"],
        ["fc00::1"],
        ["93.184.216.34", "10.0.0.8"],
    ],
)
def test_policy_rejects_private_or_mixed_destination_answers(addresses: list[str]) -> None:
    policy = DestinationPolicy(resolver=lambda _host, _port: addresses)

    with pytest.raises(DestinationRejected, match="publicly routable"):
        policy.resolve("target.example", 443)


@pytest.mark.parametrize("port", [0, 22, 3002, 65536])
def test_policy_rejects_non_web_ports(port: int) -> None:
    policy = DestinationPolicy(resolver=lambda _host, _port: ["93.184.216.34"])

    with pytest.raises(DestinationRejected, match="port 80 or 443"):
        policy.resolve("target.example", port)


def test_policy_rejects_empty_and_unresolvable_hosts() -> None:
    empty = DestinationPolicy(resolver=lambda _host, _port: [])
    failing = DestinationPolicy(resolver=lambda _host, _port: (_ for _ in ()).throw(OSError("dns fail")))

    with pytest.raises(DestinationRejected, match="no addresses"):
        empty.resolve("target.example", 443)
    with pytest.raises(DestinationRejected, match="could not resolve"):
        failing.resolve("target.example", 443)


def test_policy_times_out_slow_dns_without_waiting_for_the_resolver() -> None:
    def slow_resolver(_host: str, _port: int) -> list[str]:
        time.sleep(0.2)
        return ["93.184.216.34"]

    policy = DestinationPolicy(resolver=slow_resolver, resolution_timeout=0.02)

    started = time.monotonic()
    with pytest.raises(DestinationRejected, match="timed out"):
        policy.resolve("target.example", 443)
    assert time.monotonic() - started < 0.1


def test_default_resolver_timeout_terminates_its_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    def slow_resolver(_host: str, _port: int) -> list[str]:
        time.sleep(0.5)
        return ["93.184.216.34"]

    monkeypatch.setattr("leadops.egress.default_resolver", slow_resolver)
    policy = DestinationPolicy(resolver=slow_resolver, resolution_timeout=0.02)

    started = time.monotonic()
    with pytest.raises(DestinationRejected, match="timed out"):
        policy.resolve("target.example", 443)
    assert time.monotonic() - started < 0.15
