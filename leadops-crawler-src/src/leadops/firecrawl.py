"""Minimal client for the existing self-hosted Firecrawl scrape API."""

from __future__ import annotations

import ipaddress
import json
import socket
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen


class FirecrawlProtocolError(RuntimeError):
    """Raised when Firecrawl does not produce the expected local API contract."""


@dataclass(frozen=True, slots=True)
class CrawledPage:
    final_url: str
    status_code: int
    markdown: str
    html: str


class _Response(Protocol):
    def read(self, amount: int = -1) -> bytes: ...

    def __enter__(self) -> "_Response": ...

    def __exit__(self, *_: object) -> object: ...


Open = Callable[[Request, float], _Response]
Resolve = Callable[[str, int], list[str]]


def _default_open(request: Request, timeout: float) -> _Response:
    return urlopen(request, timeout=timeout)


def _default_resolve(host: str, port: int) -> list[str]:
    return sorted(
        {str(result[4][0]) for result in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
    )


def _http_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _require_public_destination(value: str, resolver: Resolve) -> None:
    if not _http_url(value):
        raise ValueError("url must be an http(s) URL")
    parsed = urlparse(value)
    if parsed.username is not None or parsed.password is not None:
        raise FirecrawlProtocolError("crawl URL must not contain credentials")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as error:
        raise FirecrawlProtocolError("crawl URL has an invalid port") from error
    if port not in {80, 443}:
        raise FirecrawlProtocolError("crawl URL must use port 80 or 443")
    try:
        addresses = resolver(parsed.hostname or "", port)
    except OSError as error:
        raise FirecrawlProtocolError(f"could not resolve crawl host: {error}") from error
    if not addresses:
        raise FirecrawlProtocolError("crawl host resolved to no addresses")
    try:
        non_public = [address for address in addresses if not ipaddress.ip_address(address).is_global]
    except ValueError as error:
        raise FirecrawlProtocolError("crawl host resolver returned an invalid address") from error
    if non_public:
        raise FirecrawlProtocolError("crawl URL must resolve only to publicly routable addresses")


class FirecrawlClient:
    """Call a local Firecrawl `/v1/scrape` endpoint without cloud credentials."""

    def __init__(
        self,
        base_url: str,
        *,
        opener: Open = _default_open,
        resolver: Resolve = _default_resolve,
        timeout: float = 30.0,
        max_response_bytes: int = 5_000_000,
    ) -> None:
        if not _http_url(base_url):
            raise ValueError("base_url must be an http(s) URL")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        if max_response_bytes < 1:
            raise ValueError("max_response_bytes must be positive")
        self._endpoint = f"{base_url.rstrip('/')}/v1/scrape"
        self._open = opener
        self._resolver = resolver
        self._timeout = timeout
        self._max_response_bytes = max_response_bytes

    def scrape(self, url: str) -> CrawledPage:
        """Fetch one public page as HTML and Markdown through self-hosted Firecrawl."""
        _require_public_destination(url, self._resolver)
        request = Request(
            self._endpoint,
            data=json.dumps({"url": url, "formats": ["markdown", "html"]}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with self._open(request, self._timeout) as response:
                response_body = response.read(self._max_response_bytes + 1)
                if len(response_body) > self._max_response_bytes:
                    raise FirecrawlProtocolError("crawler response exceeded maximum response size")
                payload = json.loads(response_body.decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise FirecrawlProtocolError(f"self-hosted Firecrawl scrape failed: {error}") from error

        if not isinstance(payload, dict) or payload.get("success") is not True:
            raise FirecrawlProtocolError("Firecrawl response did not report success")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise FirecrawlProtocolError("Firecrawl response must contain a data object")
        metadata = data.get("metadata")
        if not isinstance(metadata, dict):
            raise FirecrawlProtocolError("Firecrawl response data must contain metadata")
        final_url = metadata.get("sourceURL") or metadata.get("url")
        if not isinstance(final_url, str) or not _http_url(final_url):
            raise FirecrawlProtocolError("Firecrawl metadata must contain an http(s) sourceURL")
        _require_public_destination(final_url, self._resolver)
        status_code = metadata.get("statusCode")
        if isinstance(status_code, bool) or not isinstance(status_code, int):
            raise FirecrawlProtocolError("Firecrawl metadata must contain an integer statusCode")
        if not 200 <= status_code < 300:
            raise FirecrawlProtocolError(f"Firecrawl source returned HTTP {status_code}")
        markdown = data.get("markdown", "")
        html = data.get("html", "")
        if not isinstance(markdown, str) or not isinstance(html, str):
            raise FirecrawlProtocolError("Firecrawl markdown and html must be strings")
        if not markdown or not html:
            raise FirecrawlProtocolError("Firecrawl source content is empty")
        return CrawledPage(final_url=final_url, status_code=status_code, markdown=markdown, html=html)
