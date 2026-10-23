from __future__ import annotations

import json
import pytest

from leadops.firecrawl import FirecrawlClient, FirecrawlProtocolError


class Response:
    def __init__(self, payload: dict[str, object]) -> None:
        self.payload = payload

    def read(self, amount: int = -1) -> bytes:
        body = json.dumps(self.payload).encode("utf-8")
        return body if amount < 0 else body[:amount]

    def __enter__(self) -> "Response":
        return self

    def __exit__(self, *_: object) -> None:
        return None


def test_scrape_requests_markdown_and_html_from_local_firecrawl() -> None:
    requests = []

    def opener(request: object, timeout: float) -> Response:
        requests.append((request, timeout))
        return Response(
            {
                "success": True,
                "data": {
                    "markdown": "# Acme\nContact us at hello@acme.example",
                    "html": "<html><body>Acme</body></html>",
                    "metadata": {
                        "sourceURL": "https://acme.example/",
                        "statusCode": 200,
                    },
                },
            }
        )

    page = FirecrawlClient(
        "http://crawler.internal",
        opener=opener,
        resolver=lambda _host, _port: ["93.184.216.34"],
    ).scrape("https://acme.example")

    request, timeout = requests[0]
    assert request.full_url == "http://crawler.internal/v1/scrape"
    assert timeout == 30.0
    assert json.loads(request.data.decode("utf-8")) == {
        "url": "https://acme.example",
        "formats": ["markdown", "html"],
    }
    assert page.final_url == "https://acme.example/"
    assert page.status_code == 200
    assert page.markdown.startswith("# Acme")
    assert page.html == "<html><body>Acme</body></html>"


def test_scrape_rejects_a_success_response_without_page_data() -> None:
    client = FirecrawlClient(
        "http://crawler.internal",
        opener=lambda _request, _timeout: Response({"success": True}),
        resolver=lambda _host, _port: ["93.184.216.34"],
    )

    with pytest.raises(FirecrawlProtocolError, match="data object"):
        client.scrape("https://acme.example")


@pytest.mark.parametrize(
    ("status_code", "markdown", "html", "message"),
    [
        (403, "blocked", "<html>blocked</html>", "HTTP 403"),
        (200, "", "<html>empty markdown</html>", "content is empty"),
        (200, "empty html", "", "content is empty"),
    ],
)
def test_scrape_rejects_unsuitable_success_payloads(
    status_code: int, markdown: str, html: str, message: str
) -> None:
    client = FirecrawlClient(
        "http://crawler.internal",
        resolver=lambda _host, _port: ["93.184.216.34"],
        opener=lambda _request, _timeout: Response(
            {
                "success": True,
                "data": {
                    "markdown": markdown,
                    "html": html,
                    "metadata": {"sourceURL": "https://acme.example/", "statusCode": status_code},
                },
            }
        ),
    )

    with pytest.raises(FirecrawlProtocolError, match=message):
        client.scrape("https://acme.example")


def test_scrape_rejects_private_destinations_before_calling_crawler() -> None:
    calls = []

    def opener(request: object, timeout: float) -> Response:
        calls.append((request, timeout))
        return Response({"success": True, "data": {}})

    client = FirecrawlClient(
        "http://crawler.internal",
        opener=opener,
        resolver=lambda _host, _port: ["127.0.0.1"],
    )

    with pytest.raises(FirecrawlProtocolError, match="publicly routable"):
        client.scrape("http://internal.example")
    assert calls == []


def test_scrape_rejects_a_redirected_private_final_url() -> None:
    def resolver(host: str, _port: int) -> list[str]:
        return ["10.0.0.8"] if host == "private.example" else ["93.184.216.34"]

    client = FirecrawlClient(
        "http://crawler.internal",
        resolver=resolver,
        opener=lambda _request, _timeout: Response(
            {
                "success": True,
                "data": {
                    "markdown": "",
                    "html": "",
                    "metadata": {"sourceURL": "http://private.example/", "statusCode": 200},
                },
            }
        ),
    )

    with pytest.raises(FirecrawlProtocolError, match="publicly routable"):
        client.scrape("https://acme.example")


def test_scrape_rejects_oversized_crawler_response() -> None:
    client = FirecrawlClient(
        "http://crawler.internal",
        max_response_bytes=10,
        resolver=lambda _host, _port: ["93.184.216.34"],
        opener=lambda _request, _timeout: Response(
            {"success": True, "data": {"metadata": {}}}
        ),
    )

    with pytest.raises(FirecrawlProtocolError, match="maximum response size"):
        client.scrape("https://acme.example")
