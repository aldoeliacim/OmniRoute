from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from leadops.email import EmailAssessment, EmailStatus, assess_email


def test_invalid_syntax_is_undeliverable() -> None:
    assessment = assess_email("not-an-email")

    assert assessment.status is EmailStatus.UNDELIVERABLE
    assert assessment.signals == ("invalid_syntax",)


def test_valid_syntax_without_delivery_evidence_stays_unknown() -> None:
    assessment = assess_email("person@example.com")

    assert assessment.status is EmailStatus.UNKNOWN
    assert assessment.signals == ("valid_syntax",)


def test_explicit_smtp_acceptance_is_deliverable() -> None:
    assessment = assess_email("person@example.com", smtp_outcome="accepted")

    assert assessment.status is EmailStatus.DELIVERABLE
    assert assessment.signals == ("valid_syntax", "smtp_accepted")


@pytest.mark.parametrize(
    ("kwargs", "signal"),
    [
        ({"catch_all": True}, "catch_all"),
        ({"provider_blocked": True}, "provider_blocked"),
        ({"temporary": True}, "temporary"),
    ],
)
def test_uncertain_smtp_conditions_are_never_deliverable(
    kwargs: dict[str, bool], signal: str
) -> None:
    assessment = assess_email(
        "person@example.com", smtp_outcome="accepted", **kwargs
    )

    assert assessment.status is EmailStatus.UNKNOWN
    assert signal in assessment.signals


def test_smtp_rejection_is_undeliverable() -> None:
    assessment = assess_email("person@example.com", smtp_outcome="rejected")

    assert assessment.status is EmailStatus.UNDELIVERABLE
    assert "smtp_rejected" in assessment.signals


@pytest.mark.parametrize(
    ("kwargs", "signal"),
    [
        ({"disposable_domain": True}, "disposable_domain"),
        ({"role_account": True}, "role_account"),
    ],
)
def test_quality_signals_make_an_accepted_address_risky(
    kwargs: dict[str, bool], signal: str
) -> None:
    assessment = assess_email(
        "person@example.com", smtp_outcome="accepted", **kwargs
    )

    assert assessment.status is EmailStatus.RISKY
    assert signal in assessment.signals


def test_risk_signal_without_delivery_evidence_remains_unknown() -> None:
    assessment = assess_email("info@example.com", role_account=True)

    assert assessment.status is EmailStatus.UNKNOWN
    assert "role_account" in assessment.signals


def test_assessment_is_immutable() -> None:
    assessment = assess_email("person@example.com")

    with pytest.raises(FrozenInstanceError):
        assessment.status = EmailStatus.DELIVERABLE  # type: ignore[misc]

    assert isinstance(assessment, EmailAssessment)


@pytest.mark.parametrize(
    "address",
    [
        "person@@example.com",
        "person @example.com",
        ".person@example.com",
        "person.@example.com",
        "person@example",
        "person@-example.com",
        "person@example-.com",
    ],
)
def test_common_malformed_addresses_are_undeliverable(address: str) -> None:
    assert assess_email(address).status is EmailStatus.UNDELIVERABLE


def test_unknown_smtp_outcome_is_rejected() -> None:
    with pytest.raises(ValueError, match="smtp_outcome"):
        assess_email("person@example.com", smtp_outcome="maybe")
