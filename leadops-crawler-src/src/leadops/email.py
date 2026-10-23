"""Conservative, network-free email address assessment."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal


class EmailStatus(StrEnum):
    """The supported outcomes of an email assessment."""

    DELIVERABLE = "deliverable"
    RISKY = "risky"
    UNDELIVERABLE = "undeliverable"
    UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class EmailAssessment:
    """Immutable assessment result and the evidence used to reach it."""

    status: EmailStatus
    signals: tuple[str, ...]


SmtpOutcome = Literal["accepted", "rejected", "unknown"]

_LOCAL_PART = re.compile(
    r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
    r"(?:\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
)
_DOMAIN_LABEL = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?")


def _has_valid_syntax(address: str) -> bool:
    if not isinstance(address, str) or len(address) > 254 or address != address.strip():
        return False
    if address.count("@") != 1:
        return False

    local, domain = address.rsplit("@", 1)
    if len(local) > 64 or _LOCAL_PART.fullmatch(local) is None:
        return False

    labels = domain.split(".")
    return (
        len(labels) >= 2
        and len(domain) <= 253
        and all(_DOMAIN_LABEL.fullmatch(label) is not None for label in labels)
    )


def assess_email(
    address: str,
    *,
    disposable_domain: bool = False,
    role_account: bool = False,
    smtp_outcome: SmtpOutcome | None = None,
    catch_all: bool = False,
    provider_blocked: bool = False,
    temporary: bool = False,
) -> EmailAssessment:
    """Classify supplied evidence without performing DNS or SMTP operations."""

    if smtp_outcome not in (None, "accepted", "rejected", "unknown"):
        raise ValueError("smtp_outcome must be accepted, rejected, unknown, or None")

    if not _has_valid_syntax(address):
        return EmailAssessment(EmailStatus.UNDELIVERABLE, ("invalid_syntax",))

    signals = ["valid_syntax"]
    if disposable_domain:
        signals.append("disposable_domain")
    if role_account:
        signals.append("role_account")
    if smtp_outcome is not None:
        signals.append(f"smtp_{smtp_outcome}")
    if catch_all:
        signals.append("catch_all")
    if provider_blocked:
        signals.append("provider_blocked")
    if temporary:
        signals.append("temporary")

    if smtp_outcome == "rejected":
        status = EmailStatus.UNDELIVERABLE
    elif catch_all or provider_blocked or temporary:
        status = EmailStatus.UNKNOWN
    elif smtp_outcome != "accepted":
        status = EmailStatus.UNKNOWN
    elif disposable_domain or role_account:
        status = EmailStatus.RISKY
    else:
        status = EmailStatus.DELIVERABLE

    return EmailAssessment(status, tuple(signals))
