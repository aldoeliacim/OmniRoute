from __future__ import annotations

from dataclasses import dataclass

from leadops.enrichment import enrich_website
from leadops.firecrawl import CrawledPage, FirecrawlProtocolError


@dataclass
class FakeCrawler:
    pages: dict[str, CrawledPage]
    failures: set[str]
    calls: list[str]

    def scrape(self, url: str) -> CrawledPage:
        self.calls.append(url)
        if url in self.failures:
            raise FirecrawlProtocolError(f"failed {url}")
        return self.pages[url]


def page(url: str, html: str) -> CrawledPage:
    return CrawledPage(final_url=url, status_code=200, markdown="", html=html)


def test_enrichment_crawls_prioritized_contact_pages_and_preserves_evidence() -> None:
    crawler = FakeCrawler(
        pages={
            "https://acme.example": page(
                "https://acme.example/",
                '<a href="/about">About</a><a href="/contact">Contact</a>',
            ),
            "https://acme.example/contact": page(
                "https://acme.example/contact",
                '<a href="mailto:hello@acme.example">Email</a>',
            ),
            "https://acme.example/about": page(
                "https://acme.example/about",
                '<a href="tel:+1-555-0100">Call</a>',
            ),
        },
        failures=set(),
        calls=[],
    )

    result = enrich_website("https://acme.example", crawler, max_contact_pages=2)

    assert crawler.calls == [
        "https://acme.example",
        "https://acme.example/contact",
        "https://acme.example/about",
    ]
    assert result.status == "complete"
    assert result.pages_scraped == 3
    assert {(item.field, item.value, item.source_url) for item in result.contacts} == {
        ("email", "hello@acme.example", "https://acme.example/contact"),
        ("telephone", "+1-555-0100", "https://acme.example/about"),
    }


def test_enrichment_retains_homepage_results_when_contact_page_fails() -> None:
    crawler = FakeCrawler(
        pages={
            "https://acme.example": page(
                "https://acme.example/",
                '<a href="mailto:hello@acme.example">Email</a><a href="/contact">Contact</a>',
            ),
        },
        failures={"https://acme.example/contact"},
        calls=[],
    )

    result = enrich_website("https://acme.example", crawler, max_contact_pages=1)

    assert result.status == "partial"
    assert result.pages_scraped == 1
    assert result.errors == ("https://acme.example/contact: failed https://acme.example/contact",)
    assert [(item.field, item.value) for item in result.contacts] == [
        ("email", "hello@acme.example")
    ]


def test_enrichment_reports_a_malformed_website_url_as_unavailable() -> None:
    class InvalidUrlCrawler:
        def scrape(self, _url: str) -> CrawledPage:
            raise ValueError("url must be an http(s) URL")

    result = enrich_website("not-a-url", InvalidUrlCrawler())

    assert result.status == "unavailable"
    assert result.pages_scraped == 0
    assert result.contacts == ()
    assert result.errors == ("not-a-url: url must be an http(s) URL",)
