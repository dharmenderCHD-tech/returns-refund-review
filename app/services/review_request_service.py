from datetime import datetime, timezone
from decimal import Decimal

from app.extensions import db
from app.models import ReviewRequest, ReviewRequestEvent
from app.repositories.olist_repository import OlistOrder
from app.services.review_service import ReviewContext


def _request_values(context: ReviewContext, customer_message: str) -> dict:
    if isinstance(context.order, OlistOrder):
        order_snapshot = {
            "order_id": context.order.order_id,
            "customer_name": None,
            "customer_unique_id": context.order.customer_unique_id,
            "customer_city": context.order.customer_city,
            "product_name": None,
            "product_category": (
                "Multiple categories"
                if context.order.category_count > 1
                else context.order.product_category
            ),
            "category_count": context.order.category_count,
            "purchase_date": context.order.purchase_date.isoformat(),
            "delivery_date": (
                context.order.delivery_date.isoformat()
                if context.order.delivery_date
                else None
            ),
            "region": context.order.customer_state,
            "channel": None,
            "item_condition": None,
            "evidence_received": None,
            "order_total": None,
            "order_status": context.order.order_status,
            "source": "olist",
        }
        customer_label = (
            f"Customer {context.order.customer_unique_id}"
            if context.order.customer_unique_id
            else "Olist customer"
        )
        category = (
            "Multiple categories"
            if context.order.category_count > 1
            else context.order.product_category
        )
    else:
        order_snapshot = {
            "order_id": context.order.order_id,
            "customer_name": context.order.customer_name,
            "customer_unique_id": None,
            "customer_city": None,
            "product_name": context.order.product_name,
            "product_category": context.order.product_category,
            "purchase_date": context.order.purchase_date.isoformat(),
            "delivery_date": (
                context.order.delivery_date.isoformat()
                if context.order.delivery_date
                else None
            ),
            "region": context.order.region,
            "channel": context.order.channel,
            "item_condition": context.order.item_condition,
            "evidence_received": context.order.evidence_received,
            "order_total": str(Decimal(context.order.order_total)),
            "source": "demo",
        }
        customer_label = context.order.customer_name
        category = context.order.product_category

    policy = context.selection.policy
    policy_snapshot = {}
    if policy:
        policy_snapshot = {
            "name": policy.name,
            "version": policy.version,
            "region": policy.region,
            "channel": policy.channel,
            "effective_from": policy.effective_from.isoformat(),
            "effective_to": (
                policy.effective_to.isoformat() if policy.effective_to else None
            ),
            "return_window_days": policy.return_window_days,
        }
    return {
        "order_id": context.order.order_id,
        "source": context.source,
        "customer_label": customer_label,
        "product_category": category,
        "customer_message": customer_message,
        "scenario_id": context.scenario_id,
        "scenario_case_id": context.scenario_case_id,
        "customer_unique_id": (
            context.order.customer_unique_id
            if isinstance(context.order, OlistOrder)
            else None
        ),
        "evaluated_on": context.evaluated_on,
        "order_snapshot": order_snapshot,
        "policy_id": policy.id if policy and policy.id else None,
        "policy_name": policy.name if policy else None,
        "policy_version": policy.version if policy else None,
        "policy_snapshot": policy_snapshot,
        "policy_status": context.selection.status,
        "policy_message": context.selection.message,
        "clauses": context.clauses,
        "recommendation": context.decision.outcome.value,
        "reasons": list(context.decision.reasons),
        "draft_response": context.draft.text,
        "response_source": context.draft.source,
        "response_warning": context.draft.warning,
        "simulation_notice": context.simulation_notice,
    }


def create_review_request(
    context: ReviewContext, customer_message: str
) -> ReviewRequest:
    review_request = ReviewRequest(
        **_request_values(context, customer_message)
    )
    db.session.add(review_request)
    db.session.flush()
    db.session.add_all(
        [
            ReviewRequestEvent(
                review_request=review_request,
                event_type="request_created",
                details={"source": context.source},
            ),
            ReviewRequestEvent(
                review_request=review_request,
                event_type="policy_evaluated",
                details={
                    "recommendation": context.decision.outcome.value,
                    "policy_name": review_request.policy_name,
                    "policy_version": review_request.policy_version,
                    "reasons": list(context.decision.reasons),
                    "evaluated_on": context.evaluated_on.isoformat(),
                },
            ),
        ]
    )
    db.session.commit()
    return review_request


def reevaluate_review_request(
    review_request: ReviewRequest,
    context: ReviewContext,
    customer_message: str,
) -> ReviewRequest:
    if review_request.status != "awaiting_review":
        raise ValueError("This review request has already been completed.")

    previous_recommendation = review_request.recommendation
    previous_policy_version = review_request.policy_version
    for field, value in _request_values(context, customer_message).items():
        setattr(review_request, field, value)
    db.session.add(
        ReviewRequestEvent(
            review_request=review_request,
            event_type="evaluation_updated",
            details={
                "previous_recommendation": previous_recommendation,
                "recommendation": review_request.recommendation,
                "previous_policy_version": previous_policy_version,
                "policy_version": review_request.policy_version,
                "evaluated_on": review_request.evaluated_on.isoformat(),
            },
        )
    )
    db.session.commit()
    return review_request


def complete_review_request(
    review_request: ReviewRequest,
    *,
    outcome: str,
    reviewer: str,
    override_reason: str | None,
    final_response: str,
    audit_record_id: int,
    audit_record_source: str,
) -> None:
    if review_request.status != "awaiting_review":
        raise ValueError("This review request has already been completed.")

    now = datetime.now(timezone.utc)
    review_request.status = "completed"
    review_request.outcome = outcome
    review_request.reviewer = reviewer
    review_request.override_reason = override_reason
    review_request.final_response = final_response
    review_request.audit_record_id = audit_record_id
    review_request.audit_record_source = audit_record_source
    review_request.completed_at = now

    if final_response != review_request.draft_response:
        db.session.add(
            ReviewRequestEvent(
                review_request=review_request,
                event_type="response_edited",
                actor=reviewer,
                details={"response_changed": True},
                created_at=now,
            )
        )
    db.session.add(
        ReviewRequestEvent(
            review_request=review_request,
            event_type="review_saved",
            actor=reviewer,
            details={
                "recommendation": review_request.recommendation,
                "outcome": outcome,
                "override_reason": override_reason,
            },
            created_at=now,
        )
    )
