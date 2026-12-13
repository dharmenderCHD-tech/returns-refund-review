from dataclasses import dataclass
from datetime import date

from flask import current_app

from app.models import Order
from app.repositories.olist_repository import OlistOrder, OlistRepository
from app.services.eligibility_service import (
    EligibilityDecision,
    Recommendation,
    evaluate_return,
)
from app.services.order_service import get_order
from app.services.policy_service import (
    PolicySelection,
    search_policy_clauses,
    select_policy,
    select_policy_from_candidates,
)
from app.services.response_service import (
    DraftResponse,
    draft_customer_response,
)
from app.services.scenario_comparison_service import (
    EvaluationOrder,
    SCENARIOS,
    _scenario_policy,
    resolve_scenario_test_option,
)

OLIST_SIMULATION_NOTICE = (
    "Olist does not include seller return policies, purchase channel, item condition, "
    "or evidence status. This result uses the fictional SIM-30D policy, assumes the "
    "item is unused with no evidence received, and uses a simulated request date. "
    "It is a simulation only, not a real seller decision or customer-ready response."
)


@dataclass(frozen=True)
class ReviewContext:
    order: Order | OlistOrder
    selection: PolicySelection
    decision: EligibilityDecision
    clauses: list[dict]
    draft: DraftResponse
    source: str
    evaluated_on: date
    scenario_id: str | None = None
    scenario_case_id: str | None = None
    simulation_notice: str | None = None


def build_review(
    order_id: str,
    customer_message: str,
    *,
    scenario_id: str | None = None,
    scenario_case_id: str | None = None,
    customer_unique_id: str | None = None,
) -> ReviewContext:
    order = get_order(order_id)
    if order is not None:
        if customer_unique_id is not None:
            raise LookupError("Select an Olist order for the selected customer.")
        selection = select_policy(order)
        evaluated_on = date.today()
        decision = evaluate_return(order, selection, evaluated_on)
        clauses = (
            search_policy_clauses(selection.policy, order, customer_message)
            if selection.policy
            else []
        )
        draft = draft_customer_response(
            order,
            selection,
            decision,
            clauses,
            customer_message,
            current_app.config.get("OPENAI_API_KEY"),
            current_app.config.get("OPENAI_MODEL", "gpt-4o-mini"),
        )
        return ReviewContext(
            order,
            selection,
            decision,
            clauses,
            draft,
            source="demo",
            evaluated_on=evaluated_on,
        )

    order = OlistRepository().get_order(order_id)
    if order is None:
        raise LookupError("Order was not found.")
    if (
        customer_unique_id is not None
        and order.customer_unique_id != customer_unique_id
    ):
        raise LookupError("Order does not belong to the selected Olist customer.")

    if scenario_id is not None or scenario_case_id is not None:
        if scenario_id is None or scenario_case_id is None:
            raise LookupError("Select an order from the active scenario list.")
        option = resolve_scenario_test_option(
            scenario_id,
            scenario_case_id,
            order.order_id,
            customer_unique_id,
            customer_message,
        )
        evaluated_on = option.evaluated_on
        selection = option.selection
        decision = option.decision
        clauses = option.clauses
    else:
        policy = _scenario_policy()
        selection = select_policy_from_candidates(order, [policy])
        evaluated_on = date.today()
        if not order.product_category:
            decision = EligibilityDecision(
                Recommendation.MANUAL_REVIEW,
                ("The product category is missing from the Olist order data.",),
            )
        else:
            evaluation_order = EvaluationOrder(
                delivery_date=order.delivery_date,
                product_category=order.product_category,
            )
            decision = evaluate_return(evaluation_order, selection, evaluated_on)
        clauses = (
            search_policy_clauses(selection.policy, order, customer_message)
            if selection.policy
            else []
        )
    draft = DraftResponse(
        text=(
            "This is a hypothetical Olist simulation using the fictional SIM-30D "
            f"policy. Simulated outcome: {decision.outcome.value}. "
            f"{decision.reasons[0]} This is not a real seller decision or a "
            "customer-ready response. No refund has been approved or processed."
        ),
        source="simulation",
    )
    return ReviewContext(
        order,
        selection,
        decision,
        clauses,
        draft,
        source="olist",
        evaluated_on=evaluated_on,
        scenario_id=scenario_id,
        scenario_case_id=scenario_case_id,
        simulation_notice=(
            f"{OLIST_SIMULATION_NOTICE} Evaluated on {evaluated_on.isoformat()}"
            + (
                f" for the {SCENARIOS[scenario_id]} test case."
                if scenario_id
                else "."
            )
        ),
    )
