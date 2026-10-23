import hashlib
import json

import pytest

from leadops.adapters.osm import normalize_osm_element
from leadops.contracts import GOOGLE_ONLY_FIELDS, SourceDataClass, SourceParityError


LOCATOR = "file:///extracts/austin.osm.pbf#node/123"
RETRIEVED_AT = "2026-10-23T12:34:56Z"


def test_normalizes_named_osm_business_with_stable_provenance() -> None:
    element = {
        "type": "node",
        "id": 123,
        "lat": 30.1,
        "lon": -97.7,
        "tags": {
            "name": "Acme Plumbing",
            "craft": "plumber",
            "addr:housenumber": "10",
            "addr:street": "Main St",
            "addr:city": "Austin",
            "addr:state": "TX",
            "addr:postcode": "78701",
        },
    }

    candidate = normalize_osm_element(element, LOCATOR, RETRIEVED_AT)

    canonical_json = json.dumps(
        element, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    assert candidate.lead_key == "osm:node/123"
    assert candidate.source_record_id == "node/123"
    assert candidate.source_name == "openstreetmap-overpass"
    assert candidate.source_data_class is SourceDataClass.OPEN_LOCAL
    assert candidate.source_url == LOCATOR
    assert candidate.source_retrieved_at == RETRIEVED_AT
    assert candidate.raw_payload_hash == "sha256:" + hashlib.sha256(canonical_json).hexdigest()
    assert candidate.business_name == "Acme Plumbing"
    assert candidate.category == "plumber"
    assert candidate.address == "10 Main St, Austin, TX, 78701"
    assert candidate.source_capabilities == {
        field: "not_available_from_source" for field in GOOGLE_ONLY_FIELDS
    }


def test_uses_documented_name_category_and_address_fallbacks() -> None:
    candidate = normalize_osm_element(
        {
            "type": "way",
            "id": "456",
            "tags": {
                "brand": "Corner Market",
                "amenity": "marketplace",
                "addr:full": "Plaza Central 4, Monterrey",
            },
        },
        "overpass://extract/way/456",
        RETRIEVED_AT,
    )

    assert candidate.business_name == "Corner Market"
    assert candidate.category == "marketplace"
    assert candidate.address == "Plaza Central 4, Monterrey"
    assert candidate.source_record_id == "way/456"


@pytest.mark.parametrize(
    ("element", "message"),
    [
        ({"id": 1, "tags": {"name": "A", "shop": "yes", "addr:full": "X"}}, "type"),
        ({"type": "node", "tags": {"name": "A", "shop": "yes", "addr:full": "X"}}, "id"),
        ({"type": "node", "id": 1, "tags": {"shop": "yes", "addr:full": "X"}}, "business name"),
        ({"type": "node", "id": 1, "tags": {"name": "A", "addr:full": "X"}}, "category"),
        ({"type": "node", "id": 1, "tags": {"name": "A", "shop": "yes"}}, "address"),
    ],
)
def test_rejects_elements_that_cannot_form_business_candidate(element, message) -> None:
    with pytest.raises(SourceParityError, match=message):
        normalize_osm_element(element, LOCATOR, RETRIEVED_AT)
