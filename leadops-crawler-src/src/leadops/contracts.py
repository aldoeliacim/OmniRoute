"""Lead-source identity and parity-claim contracts."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Mapping

GOOGLE_ONLY_FIELDS = frozenset(
    {
        "listing_url",
        "source_listing_id",
        "rating",
        "review_count",
        "price_level",
    }
)

_REQUIRED_TEXT_FIELDS = frozenset(
    {
        "lead_key",
        "source_name",
        "source_record_id",
        "source_url",
        "source_retrieved_at",
        "raw_payload_hash",
        "business_name",
        "category",
        "address",
    }
)


class SourceDataClass(StrEnum):
    """Where discovery facts came from, independent of where code runs."""

    OPEN_LOCAL = "open_local"
    LICENSED_REMOTE = "licensed_remote"


class SourceParityError(ValueError):
    """Raised when a record makes a source-quality claim it cannot support."""


@dataclass(frozen=True, slots=True)
class CanonicalCandidate:
    """Minimal immutable identity/provenance record for a discovered business."""

    lead_key: str
    source_name: str
    source_data_class: SourceDataClass
    source_record_id: str
    source_url: str
    source_retrieved_at: str
    raw_payload_hash: str
    business_name: str
    category: str
    address: str
    source_capabilities: Mapping[str, str]


def _require_text(payload: Mapping[str, Any], field: str) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise SourceParityError(f"{field} must be a non-empty string")
    return value.strip()


def _source_data_class(payload: Mapping[str, Any]) -> SourceDataClass:
    value = payload.get("source_data_class")
    try:
        return SourceDataClass(value)
    except ValueError as exc:
        allowed = ", ".join(member.value for member in SourceDataClass)
        raise SourceParityError(f"source_data_class must be one of: {allowed}") from exc


def _capabilities(payload: Mapping[str, Any]) -> Mapping[str, str]:
    value = payload.get("source_capabilities", {})
    if not isinstance(value, Mapping) or not all(
        isinstance(key, str) and isinstance(capability, str)
        for key, capability in value.items()
    ):
        raise SourceParityError("source_capabilities must be a string-to-string mapping")
    return value


def validate_candidate(
    payload: Mapping[str, Any], *, require_google_parity: bool = False
) -> CanonicalCandidate:
    """Validate provenance and prevent open data from masquerading as Google parity."""

    if not isinstance(payload, Mapping):
        raise SourceParityError("candidate must be a mapping")

    source_data_class = _source_data_class(payload)
    source_capabilities = _capabilities(payload)

    if source_data_class is SourceDataClass.OPEN_LOCAL:
        undeclared = sorted(
            field
            for field in GOOGLE_ONLY_FIELDS
            if source_capabilities.get(field) != "not_available_from_source"
        )
        if undeclared:
            raise SourceParityError(
                "open_local records must declare Google-only fields as "
                f"not_available_from_source: {', '.join(undeclared)}"
            )

    if require_google_parity and source_data_class is not SourceDataClass.LICENSED_REMOTE:
        raise SourceParityError(
            "Google/Apify parity claims require source_data_class=licensed_remote"
        )

    values = {field: _require_text(payload, field) for field in _REQUIRED_TEXT_FIELDS}
    return CanonicalCandidate(
        lead_key=values["lead_key"],
        source_name=values["source_name"],
        source_data_class=source_data_class,
        source_record_id=values["source_record_id"],
        source_url=values["source_url"],
        source_retrieved_at=values["source_retrieved_at"],
        raw_payload_hash=values["raw_payload_hash"],
        business_name=values["business_name"],
        category=values["category"],
        address=values["address"],
        source_capabilities=source_capabilities,
    )
