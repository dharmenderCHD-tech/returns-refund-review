from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Protocol

from app.services.policy_service import PolicySelection


class ReturnOrder(Protocol):
    delivery_date: date | None
    product_category: str
    item_condition: str
    evidence_received: bool


class Recommendation(StrEnum):
    APPROVE = "APPROVE"
    REJECT = "REJECT"
    REQUEST_EVIDENCE = "REQUEST_EVIDENCE"
    MANUAL_REVIEW = "MANUAL_REVIEW"


@dataclass(frozen=True)
class EligibilityDecision:
    outcome: Recommendation
    reasons: tuple[str, ...]


def evaluate_return(
    order: ReturnOrder, selection: PolicySelection, evaluated_on: date | None = None
) -> EligibilityDecision:
    today = evaluated_on or date.today()
    if selection.status != "selected" or selection.policy is None:
        return EligibilityDecision(Recommendation.MANUAL_REVIEW, (selection.message,))
    if order.delivery_date is None:
        return EligibilityDecision(
            Recommendation.MANUAL_REVIEW,
            ("The delivery date is missing; purchase date is not used as a substitute.",),
        )
    if order.delivery_date > today:
        return EligibilityDecision(
            Recommendation.MANUAL_REVIEW,
            ("The recorded delivery date is in the future and must be verified.",),
        )

    policy = selection.policy
    category = order.product_category.lower()
    if category in {value.lower() for value in policy.excluded_categories}:
        return EligibilityDecision(
            Recommendation.REJECT,
            (f"The {order.product_category} category is excluded by this policy.",),
        )

    if (
        category in {value.lower() for value in policy.evidence_required_categories}
        and not order.evidence_received
    ):
        return EligibilityDecision(
            Recommendation.REQUEST_EVIDENCE,
            ("Evidence required for this product category has not been received.",),
        )

    if category != "damaged" and order.item_condition.lower() not in {
        "unopened",
        "unused",
    }:
        return EligibilityDecision(
            Recommendation.REJECT,
            ("The recorded item condition does not meet the policy condition requirement.",),
        )

    days_since_delivery = (today - order.delivery_date).days
    if days_since_delivery > policy.return_window_days:
        return EligibilityDecision(
            Recommendation.REJECT,
            (
                f"The request is {days_since_delivery} days after delivery, beyond the "
                f"{policy.return_window_days}-day return window.",
            ),
        )

    return EligibilityDecision(
        Recommendation.APPROVE,
        (
            f"The request is within the {policy.return_window_days}-day return window.",
            "The item category and recorded condition meet the selected policy.",
        ),
    )
