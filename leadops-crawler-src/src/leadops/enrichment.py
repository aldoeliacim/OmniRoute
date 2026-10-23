"""Bounded website enrichment backed by the self-hosted crawler."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol

from leadops.extraction import ContactObservation, extract_contacts
from leadops.firecrawl import CrawledPage, FirecrawlProtocolError
from leadops.frontier import plan_contact_frontier


class PageCrawler(Protocol):
    def scrape(self, url: str) -> CrawledPage: ...


EnrichmentStatus = Literal["complete", "partial", "unavailable"]


@dataclass(frozen=True, slots=True)
class WebsiteEnrichment:
    status: EnrichmentStatus
    pages_scraped: int
    contacts: tuple[ContactObservation, ...]
    errors: tuple[str, ...]


def enrich_website(
    website_url: str, crawler: PageCrawler, *, max_contact_pages: int = 5
) -> WebsiteEnrichment:
    """Crawl a homepage plus bounded same-origin contact pages without dropping errors."""
    if max_contact_pages < 0:
        raise ValueError("max_contact_pages must not be negative")

    try:
        homepage = crawler.scrape(website_url)
    except (FirecrawlProtocolError, ValueError) as error:
        return WebsiteEnrichment(
            status="unavailable",
            pages_scraped=0,
            contacts=(),
            errors=(f"{website_url}: {error}",),
        )

    contacts = list(extract_contacts(homepage.html, homepage.final_url))
    errors: list[str] = []
    pages_scraped = 1
    for page_url in plan_contact_frontier(
        homepage.html, homepage.final_url, max_pages=max_contact_pages
    ):
        try:
            page = crawler.scrape(page_url)
        except (FirecrawlProtocolError, ValueError) as error:
            errors.append(f"{page_url}: {error}")
            continue
        pages_scraped += 1
        contacts.extend(extract_contacts(page.html, page.final_url))

    return WebsiteEnrichment(
        status="partial" if errors else "complete",
        pages_scraped=pages_scraped,
        contacts=tuple(contacts),
        errors=tuple(errors),
    )
