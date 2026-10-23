"""Deterministic extraction of public contact details from supplied HTML."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import unquote, urlparse

_EMAIL_RE = re.compile(
    r"(?<![\w.+-])([A-Z0-9._%+-]+@[A-Z0-9]+(?:[.-][A-Z0-9]+)*\.[A-Z]{2,})(?!\w)",
    re.I,
)
_SOCIAL_HOSTS = (
    ("facebook", ("facebook.com",)),
    ("linkedin", ("linkedin.com",)),
    ("instagram", ("instagram.com",)),
    ("youtube", ("youtube.com", "youtu.be")),
    ("tiktok", ("tiktok.com",)),
    ("x", ("x.com", "twitter.com")),
)
_BUSINESS_TYPES = frozenset({"Organization", "LocalBusiness"})


@dataclass(frozen=True, slots=True)
class ContactObservation:
    field: str
    value: str
    source_url: str
    extraction_methods: tuple[str, ...]


class _ContactParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[str] = []
        self.visible_parts: list[str] = []
        self.json_ld: list[str] = []
        self._hidden_tags: list[str] = []
        self._json_parts: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        is_hidden = (
            tag in {"script", "style", "template", "noscript"}
            or "hidden" in attributes
            or (attributes.get("aria-hidden") or "").strip().lower() == "true"
            or "display:none" in (attributes.get("style") or "").replace(" ", "").lower()
            or "visibility:hidden" in (attributes.get("style") or "").replace(" ", "").lower()
        )
        if tag == "a" and attributes.get("href") is not None and not self._hidden_tags and not is_hidden:
            self.links.append(attributes["href"] or "")
        if tag == "script" and (attributes.get("type") or "").lower() == "application/ld+json":
            self._json_parts = []
        if is_hidden:
            self._hidden_tags.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._json_parts is not None:
            self.json_ld.append("".join(self._json_parts))
            self._json_parts = None
        if self._hidden_tags and self._hidden_tags[-1] == tag:
            self._hidden_tags.pop()

    def handle_data(self, data: str) -> None:
        if self._json_parts is not None:
            self._json_parts.append(data)
        elif not self._hidden_tags:
            self.visible_parts.append(data)


def _valid_email(value: str) -> bool:
    return _EMAIL_RE.fullmatch(value) is not None


def _http_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme.lower() in {"http", "https"} and bool(parsed.hostname)


def _social_field(value: str) -> str | None:
    if not _http_url(value):
        return None
    host = (urlparse(value).hostname or "").lower().rstrip(".")
    for field, domains in _SOCIAL_HOSTS:
        if any(host == domain or host.endswith("." + domain) for domain in domains):
            return field
    return None


def _json_objects(value: object):
    if isinstance(value, list):
        for item in value:
            yield from _json_objects(item)
    elif isinstance(value, dict):
        yield value
        for child in value.values():
            if isinstance(child, (dict, list)):
                yield from _json_objects(child)


def _strings(value: object):
    values = value if isinstance(value, list) else [value]
    for item in values:
        if isinstance(item, str) and item.strip():
            yield item.strip()


def extract_contacts(html: str, source_url: str) -> list[ContactObservation]:
    """Extract supported contacts, retaining all methods for each exact value."""
    parser = _ContactParser()
    parser.feed(html)
    evidence: dict[tuple[str, str], list[str]] = {}
    groups: dict[str, list[tuple[str, str]]] = {name: [] for name in (
        "email", "telephone", "url", "facebook", "linkedin", "instagram",
        "youtube", "tiktok", "x",
    )}

    def add(field: str, value: str, method: str) -> None:
        key = (field, value)
        if key not in evidence:
            evidence[key] = []
            groups[field].append(key)
        if method not in evidence[key]:
            evidence[key].append(method)

    for href in parser.links:
        scheme = urlparse(href).scheme.lower()
        if scheme == "mailto":
            value = unquote(href[7:].split("?", 1)[0]).strip()
            if _valid_email(value):
                add("email", value, "mailto")
        elif scheme == "tel":
            value = unquote(href[4:]).strip()
            if value:
                add("telephone", value, "tel")
        field = _social_field(href)
        if field:
            add(field, href, "social_link")

    for match in _EMAIL_RE.finditer(" ".join(parser.visible_parts)):
        add("email", match.group(1), "visible_text")

    for raw in parser.json_ld:
        try:
            document = json.loads(raw)
        except (json.JSONDecodeError, TypeError):
            continue
        for item in _json_objects(document):
            types = item.get("@type", [])
            type_values = (
                {types}
                if isinstance(types, str)
                else {value for value in types if isinstance(value, str)}
                if isinstance(types, list)
                else set()
            )
            if not type_values.intersection(_BUSINESS_TYPES):
                continue
            for value in _strings(item.get("email")):
                if _valid_email(value):
                    add("email", value, "json_ld")
            for value in _strings(item.get("telephone")):
                add("telephone", value, "json_ld")
            for value in _strings(item.get("url")):
                if _http_url(value):
                    add("url", value, "json_ld")

    return [
        ContactObservation(field, value, source_url, tuple(evidence[(field, value)]))
        for field in groups
        for field, value in groups[field]
    ]
