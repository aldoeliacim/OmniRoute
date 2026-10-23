from __future__ import annotations

import pytest

from leadops.contracts import (
    GOOGLE_ONLY_FIELDS,
    SourceDataClass,
    SourceParityError,
    validate_candidate,
)


def open_source_candidate() -> dict[str, object]:
    return {
        "lead_key": "acme-plumbing|austin-tx",
        "source_name": "local-overpass",
        "source_data_class": "open_local",
        "source_record_id": "node/123",
        "source_url": "file:///data/osm/texas.osm.pbf#node/123",
        "source_retrieved_at": "2026-10-23T00:00:00Z",
        "raw_payload_hash": "sha256:fixture",
        "business_name": "Acme Plumbing",
        "category": "plumber",
        "address": "Austin, TX",
    }


def test_open_source_candidate_requires_explicit_google_field_limits() -> None:
    with pytest.raises(SourceParityError, match="not_available_from_source"):
        validate_candidate(open_source_candidate())


def test_open_source_candidate_accepts_all_explicit_google_field_limits() -> None:
    candidate = open_source_candidate()
    candidate["source_capabilities"] = {
        field: "not_available_from_source" for field in GOOGLE_ONLY_FIELDS
    }

    normalized = validate_candidate(candidate)

    assert normalized.source_data_class is SourceDataClass.OPEN_LOCAL
    assert normalized.business_name == "Acme Plumbing"


def test_google_parity_claim_rejects_open_source_data() -> None:
    candidate = open_source_candidate()
    candidate["source_capabilities"] = {
        field: "not_available_from_source" for field in GOOGLE_ONLY_FIELDS
    }

    with pytest.raises(SourceParityError, match="licensed_remote"):
        validate_candidate(candidate, require_google_parity=True)
