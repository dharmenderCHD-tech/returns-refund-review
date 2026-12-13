from flask import Blueprint, jsonify, request

from app.extensions import db
from app.models import Policy, ReviewRequest
from app.repositories.olist_repository import OlistDatabaseUnavailable
from app.services.audit_service import (
    get_review_history,
    record_olist_review,
    record_review,
)
from app.services.eligibility_service import (
    EligibilityDecision,
    Recommendation,
)
from app.services.policy_service import PolicySelection
from app.services.review_service import build_review
from app.services.response_service import assess_response
from app.services.review_request_service import complete_review_request
from app.services.scenario_comparison_service import ScenarioPolicyUnavailable
from app.services.scenario_comparison_service import SCENARIOS

reviews_bp = Blueprint("reviews", __name__)
VALID_OUTCOMES = {outcome.value for outcome in Recommendation}


@reviews_bp.post("")
def submit_review():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Expected a JSON request body."), 400
    order_id = payload.get("order_id")
    customer_message = payload.get("customer_message")
    reviewer = payload.get("reviewer")
    outcome = payload.get("outcome")
    final_response = payload.get("final_response")
    override_reason = payload.get("override_reason")
    source = payload.get("source", "demo")
    scenario_id = payload.get("scenario_id")
    scenario_case_id = payload.get("scenario_case_id")
    customer_unique_id = payload.get("customer_unique_id")
    request_id = payload.get("review_request_id")

    if not isinstance(order_id, str) or not 1 <= len(order_id.strip()) <= 40:
        return jsonify(error="Enter a valid order ID."), 400
    if not isinstance(source, str) or source not in {"demo", "olist"}:
        return jsonify(error="Choose a supported order source."), 400
    if scenario_id is not None and (
        not isinstance(scenario_id, str) or scenario_id not in SCENARIOS
    ):
        return jsonify(error="Choose a supported scenario."), 400
    if scenario_case_id is not None and (
        not isinstance(scenario_case_id, str) or scenario_id is None
    ):
        return jsonify(error="Choose an order from the active scenario."), 400
    if customer_unique_id is not None and (
        not isinstance(customer_unique_id, str)
        or not 1 <= len(customer_unique_id) <= 64
    ):
        return jsonify(error="Choose a valid Olist customer."), 400
    if not isinstance(customer_message, str) or not customer_message.strip() or len(customer_message) > 2000:
        return jsonify(error="Customer message is required (maximum 2,000 characters)."), 400
    if not isinstance(reviewer, str) or not 1 <= len(reviewer.strip()) <= 120:
        return jsonify(error="Reviewer name is required (maximum 120 characters)."), 400
    if not isinstance(outcome, str) or outcome not in VALID_OUTCOMES:
        return jsonify(error="Choose a supported review outcome."), 400
    if not isinstance(final_response, str) or not final_response.strip() or len(final_response) > 2500:
        return jsonify(error="Final response is required (maximum 2,500 characters)."), 400
    if override_reason is not None and (
        not isinstance(override_reason, str) or len(override_reason) > 1000
    ):
        return jsonify(error="Override reason must be 1,000 characters or fewer."), 400

    review_request = None
    if request_id is not None:
        if isinstance(request_id, bool) or not isinstance(request_id, int) or request_id < 1:
            return jsonify(error="Choose a valid review request."), 400
        normalized_order_id = (
            order_id.strip().upper() if source == "demo" else order_id.strip()
        )
        review_request = db.session.get(ReviewRequest, request_id)
        if review_request is None:
            return jsonify(error="Review request was not found."), 404
        if review_request.status != "awaiting_review":
            return jsonify(error="This review request has already been completed."), 409
        if (
            review_request.order_id != normalized_order_id
            or review_request.source != source
            or review_request.customer_message != customer_message.strip()
            or review_request.scenario_id != scenario_id
            or review_request.scenario_case_id != scenario_case_id
            or review_request.customer_unique_id != customer_unique_id
        ):
            return jsonify(error="The saved evaluation does not match this review."), 400
        selection = PolicySelection(
            policy=(
                db.session.get(Policy, review_request.policy_id)
                if review_request.policy_id
                else None
            ),
            status=review_request.policy_status,
            message=review_request.policy_message,
        )
        decision = EligibilityDecision(
            Recommendation(review_request.recommendation),
            tuple(review_request.reasons),
        )
        evaluated_on = review_request.evaluated_on
        scenario_id = review_request.scenario_id
    else:
        try:
            context = build_review(
                order_id.strip().upper(),
                customer_message.strip(),
                scenario_id=scenario_id,
                scenario_case_id=scenario_case_id,
                customer_unique_id=customer_unique_id,
            )
        except LookupError:
            if scenario_id is not None:
                return jsonify(error="Choose an order from the active scenario list."), 400
            return jsonify(error="Order was not found. Check the ID and try again."), 404
        except (OlistDatabaseUnavailable, ScenarioPolicyUnavailable) as error:
            return jsonify(error=str(error)), 503
        if source != context.source:
            return jsonify(error="The order source changed; review the order again."), 400
        selection = context.selection
        decision = context.decision
        evaluated_on = context.evaluated_on
        scenario_id = context.scenario_id

    draft_assessment = assess_response(
        final_response.strip(), decision.outcome
    )

    reason = override_reason.strip() if isinstance(override_reason, str) else ""
    if outcome != decision.outcome.value and not reason:
        return jsonify(error="A reason is required when overriding the recommendation."), 400

    review_values = dict(
        order_id=(
            review_request.order_id if review_request else context.order.order_id
        ),
        customer_message=customer_message.strip(),
        decision=decision,
        outcome=outcome,
        reviewer=reviewer.strip(),
        override_reason=reason or None,
        final_response=final_response.strip(),
        selection=selection,
        commit=False,
    )
    if source == "olist":
        audit = record_olist_review(
            **review_values,
            scenario_id=scenario_id,
            evaluated_on=evaluated_on,
            policy_name=review_request.policy_name if review_request else None,
            policy_version=review_request.policy_version if review_request else None,
        )
    else:
        audit = record_review(**review_values)
    db.session.flush()
    if review_request:
        try:
            complete_review_request(
                review_request,
                outcome=outcome,
                reviewer=reviewer.strip(),
                override_reason=reason or None,
                final_response=final_response.strip(),
                audit_record_id=audit.id,
                audit_record_source=source,
            )
        except ValueError as error:
            db.session.rollback()
            return jsonify(error=str(error)), 409
    db.session.commit()
    return jsonify(
        message="Review saved.",
        audit={
            "id": audit.id,
            "outcome": audit.outcome,
            "recommendation": audit.recommendation,
            "created_at": audit.created_at.isoformat(),
        },
        draft_consistent=draft_assessment.consistent,
        draft_issues=list(draft_assessment.issues),
    ), 201


@reviews_bp.get("/<order_id>")
def review_history(order_id: str):
    source = request.args.get("source", "demo")
    if source not in {"demo", "olist"}:
        return jsonify(error="Choose a supported order source."), 400
    normalized_order_id = order_id.strip()
    if source == "demo":
        normalized_order_id = normalized_order_id.upper()
    history = get_review_history(normalized_order_id, source)
    return jsonify(
        [
            {
                "id": item.id,
                "scenario_id": getattr(item, "scenario_id", None),
                "evaluated_on": (
                    item.evaluated_on.isoformat()
                    if getattr(item, "evaluated_on", None)
                    else None
                ),
                "recommendation": item.recommendation,
                "outcome": item.outcome,
                "reviewer": item.reviewer,
                "override_reason": item.override_reason,
                "final_response": item.final_response,
                "draft_consistent": assess_response(
                    item.final_response, Recommendation(item.recommendation)
                ).consistent,
                "draft_issues": list(
                    assess_response(
                        item.final_response, Recommendation(item.recommendation)
                    ).issues
                ),
                "created_at": item.created_at.isoformat(),
            }
            for item in history
        ]
    )
