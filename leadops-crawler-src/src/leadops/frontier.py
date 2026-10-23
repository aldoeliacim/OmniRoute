"""Plan a bounded, same-origin frontier for business contact discovery."""

from __future__ import annotations

from html.parser import HTMLParser
import re
from urllib.parse import SplitResult, unquote, urljoin, urlsplit, urlunsplit


class _LinkParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self._href: str | None = None
        self._text: list[str] = []

    def handle_starttag(
        self, tag: str, attrs: list[tuple[str, str | None]]
    ) -> None:
        if tag.lower() != "a" or self._href is not None:
            return
        attributes = {name.lower(): value for name, value in attrs}
        href = attributes.get("href")
        if href is not None:
            self._href = href
            self._text = []

    def handle_data(self, data: str) -> None:
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "a" and self._href is not None:
            self.links.append((self._href, " ".join(self._text)))
            self._href = None
            self._text = []

    def close(self) -> None:
        super().close()
        if self._href is not None:
            self.links.append((self._href, " ".join(self._text)))
            self._href = None


def _canonical_http_url(url: str) -> str | None:
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in {"http", "https"} or not parts.hostname:
        return None

    host = parts.hostname.lower()
    try:
        port = parts.port
    except ValueError:
        return None
    if ":" in host:
        host = f"[{host}]"
    if port is not None and not (
        (scheme == "http" and port == 80) or (scheme == "https" and port == 443)
    ):
        host = f"{host}:{port}"

    return urlunsplit(SplitResult(scheme, host, parts.path or "/", parts.query, ""))


def _priority(url: str, text: str) -> int | None:
    groups = (
        ("contact", "contact-us", "contacto", "reach-us", "get-in-touch"),
        ("about", "about-us", "our-story", "company"),
        ("team", "staff", "leadership", "people", "management"),
        ("legal", "impressum", "imprint"),
    )
    segments = {
        unquote(segment).casefold()
        for segment in urlsplit(url).path.split("/")
        if segment
    }
    if segments.intersection({"product", "products", "blog", "news", "press", "article", "articles", "category", "tag"}):
        return None
    for priority, keywords in enumerate(groups):
        if segments.intersection(keywords):
            return priority

    anchor = re.sub(r"\s+", " ", text).strip().casefold()
    anchor_groups = (
        {"contact", "contact us", "contacto", "reach us", "get in touch"},
        {"about", "about us", "our story", "company"},
        {"team", "our team", "meet the team", "staff", "leadership", "people", "management", "about our team"},
        {"legal", "impressum", "imprint"},
    )
    for priority, phrases in enumerate(anchor_groups):
        if anchor in phrases:
            return priority
    return None


def plan_contact_frontier(
    homepage_html: str, final_homepage_url: str, *, max_pages: int
) -> list[str]:
    """Return ranked unique same-origin HTTP(S) links found on a homepage."""

    if max_pages <= 0:
        return []

    homepage = _canonical_http_url(final_homepage_url)
    if homepage is None:
        return []
    origin = urlsplit(homepage).netloc

    parser = _LinkParser()
    parser.feed(homepage_html)
    parser.close()

    ranked: list[tuple[int, int, str]] = []
    seen: set[str] = set()
    for position, (href, text) in enumerate(parser.links):
        candidate = _canonical_http_url(urljoin(final_homepage_url, href.strip()))
        if (
            candidate is None
            or urlsplit(candidate).netloc != origin
            or candidate == homepage
            or candidate in seen
        ):
            continue
        priority = _priority(candidate, text)
        if priority is None:
            continue
        seen.add(candidate)
        ranked.append((priority, position, candidate))

    ranked.sort()
    return [url for _, _, url in ranked[:max_pages]]
