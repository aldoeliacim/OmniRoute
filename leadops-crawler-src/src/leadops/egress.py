"""Pinned public-destination policy for the crawler egress boundary."""

from __future__ import annotations

import ipaddress
import multiprocessing
import socket
from collections.abc import Callable
from dataclasses import dataclass
from queue import Empty, Queue
from threading import BoundedSemaphore, Thread

Resolve = Callable[[str, int], list[str]]


class DestinationRejected(ValueError):
    """Raised when a proxy request could reach a non-public destination."""


@dataclass(frozen=True, slots=True)
class ResolvedDestination:
    host: str
    port: int
    addresses: tuple[str, ...]


def default_resolver(host: str, port: int) -> list[str]:
    return sorted(
        {str(result[4][0]) for result in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
    )


def _default_resolver_process(result, host: str, port: int) -> None:
    try:
        result.put((default_resolver(host, port), None))
    except Exception as error:
        result.put((None, str(error)))


class DestinationPolicy:
    """Resolve each proxy request once and admit only globally routable targets."""

    def __init__(
        self,
        *,
        resolver: Resolve = default_resolver,
        resolution_timeout: float = 5.0,
        max_resolution_workers: int = 4,
    ) -> None:
        if resolution_timeout <= 0 or max_resolution_workers < 1:
            raise ValueError("resolution limits must be positive")
        self._resolver = resolver
        self._resolution_timeout = resolution_timeout
        self._resolution_slots = BoundedSemaphore(max_resolution_workers)

    def _resolve_default_process(self, host: str, port: int) -> list[str]:
        context = multiprocessing.get_context("spawn")
        result = context.Queue(maxsize=1)
        worker = context.Process(target=_default_resolver_process, args=(result, host, port), daemon=True)
        worker.start()
        try:
            worker.join(self._resolution_timeout)
            if worker.is_alive():
                worker.terminate()
                worker.join()
                raise DestinationRejected("destination DNS resolution timed out")
            try:
                answers, error = result.get(timeout=0.1)
            except Empty as empty:
                raise DestinationRejected("destination DNS resolver exited without a result") from empty
            if error is not None:
                raise DestinationRejected(f"could not resolve destination: {error}")
            assert answers is not None
            return answers
        finally:
            result.close()
            result.join_thread()
            worker.close()

    def _resolve_custom_thread(self, host: str, port: int) -> list[str]:
        result: Queue[tuple[list[str] | None, Exception | None]] = Queue(maxsize=1)

        def resolve_once() -> None:
            try:
                result.put((self._resolver(host, port), None))
            except Exception as error:  # resolver input is untrusted at this boundary
                result.put((None, error))
            finally:
                self._resolution_slots.release()

        Thread(target=resolve_once, name="leadops-dns", daemon=True).start()
        try:
            answers, error = result.get(timeout=self._resolution_timeout)
        except Empty as error:
            raise DestinationRejected("destination DNS resolution timed out") from error
        if error is not None:
            raise DestinationRejected(f"could not resolve destination: {error}") from error
        assert answers is not None
        return answers

    def _resolve_bounded(self, host: str, port: int) -> list[str]:
        if not self._resolution_slots.acquire(blocking=False):
            raise DestinationRejected("destination DNS capacity is exhausted")
        if self._resolver is not default_resolver:
            return self._resolve_custom_thread(host, port)
        try:
            return self._resolve_default_process(host, port)
        finally:
            self._resolution_slots.release()

    def resolve(self, host: str, port: int) -> ResolvedDestination:
        normalized_host = host.strip().rstrip(".").lower()
        if not normalized_host or any(character in normalized_host for character in "/@?%#"):
            raise DestinationRejected("destination host is invalid")
        if port not in {80, 443}:
            raise DestinationRejected("destination must use port 80 or 443")
        answers = tuple(sorted(set(self._resolve_bounded(normalized_host, port))))
        if not answers:
            raise DestinationRejected("destination resolved to no addresses")
        try:
            non_public = [address for address in answers if not ipaddress.ip_address(address).is_global]
        except ValueError as error:
            raise DestinationRejected("resolver returned an invalid IP address") from error
        if non_public:
            raise DestinationRejected("destination must resolve only to publicly routable addresses")
        return ResolvedDestination(normalized_host, port, answers)
