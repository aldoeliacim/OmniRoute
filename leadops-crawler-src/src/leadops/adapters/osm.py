"""Normalize individual OpenStreetMap/Overpass elements."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from leadops.contracts import GOOGLE_ONLY_FIELDS, CanonicalCandidate, SourceParityError, validate_candidate

_CATEGORY_KEYS = ("amenity", "shop", "craft", "office", "tourism", "leisure")
_ADDRESS_KEYS = (
    "addr:housenumber",
    "addr:street",
    "addr:city",
    "addr:state",
    "addr:postcode",
    "addr:country",
)


def _text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def normalize_osm_element(
    element: Mapping[str, Any], source_locator: str, retrieved_at: str
) -> CanonicalCandidate:
    """Convert one already-retrieved OSM element into a canonical candidate."""

    if not isinstance(element, Mapping):
        raise SourceParityError("OSM element must be a mapping")
    element_type = _text(element.get("type"))
    if element_type not in {"node", "way", "relation"}:
        raise SourceParityError("OSM element type must be node, way, or relation")
    element_id = element.get("id")
    if isinstance(element_id, bool) or not isinstance(element_id, (int, str)) or not str(element_id).strip():
        raise SourceParityError("OSM element id must be a non-empty integer or string")

    tags = element.get("tags")
    if not isinstance(tags, Mapping):
        raise SourceParityError("OSM element tags must be a mapping")

    name = _text(tags.get("name")) or _text(tags.get("brand")) or _text(tags.get("operator"))
    if name is None:
        raise SourceParityError("OSM element lacks a business name (name, brand, or operator)")

    category = next((_text(tags.get(key)) for key in _CATEGORY_KEYS if _text(tags.get(key))), None)
    if category is None:
        raise SourceParityError("OSM element lacks a business category")

    address = _text(tags.get("addr:full"))
    if address is None:
        house = _text(tags.get("addr:housenumber"))
        street = _text(tags.get("addr:street"))
        locality = [
            part
            for key in _ADDRESS_KEYS[2:]
            if (part := _text(tags.get(key))) is not None
        ]
        if house and street:
            address = ", ".join((f"{house} {street}", *locality))
    if address is None:
        raise SourceParityError("OSM element lacks an address")

    record_id = f"{element_type}/{str(element_id).strip()}"
    canonical_json = json.dumps(
        element, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return validate_candidate(
        {
            "lead_key": f"osm:{record_id}",
            "source_name": "openstreetmap-overpass",
            "source_data_class": "open_local",
            "source_record_id": record_id,
            "source_url": source_locator,
            "source_retrieved_at": retrieved_at,
            "raw_payload_hash": "sha256:" + hashlib.sha256(canonical_json).hexdigest(),
            "business_name": name,
            "category": category,
            "address": address,
            "source_capabilities": {
                field: "not_available_from_source" for field in GOOGLE_ONLY_FIELDS
            },
        }
    )
