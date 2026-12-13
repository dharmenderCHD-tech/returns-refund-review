from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from app.extensions import db
from app.models import Policy, PolicyClause
from app.repositories.olist_repository import OlistOrder, OlistRepository
from app.services.eligibility_service import (
    EligibilityDecision,
    Recommendation,
    evaluate_return,
)
from app.services.policy_service import (
    PolicySelection,
    search_policy_clauses,
    select_policy_from_candidates,
)

CUSTOMER_MESSAGE = (
    "I would like to return this item because it doesn't meet my expectations "
    "and request a refund."
)
SCENARIOS = {
    "delivery-date": "Delivery Date Comparison",
    "category": "Product Category Comparison",
    "boundary": "Return Window Boundary",
}
BASE_POLICY_NAME = "North America Online Returns"
BASE_POLICY_VERSION = "2025.1"
SCENARIO_TEST_CATEGORY = "cool_stuff"
SIMULATION_START = date(2016, 1, 1)
SIMULATION_END = date(2018, 12, 31)


class ScenarioPolicyUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class EvaluationOrder:
    delivery_date: date | None
    product_category: str
    item_condition: str = "unused"
    evidence_received: bool = False


@dataclass(frozen=True)
class ComparisonCase:
    order: OlistOrder
    customer_message: str
    evaluated_on: date
    selection: PolicySelection
    decision: EligibilityDecision
    clauses: list[dict]


@dataclass(frozen=True)
class ScenarioTestOption:
    order: OlistOrder
    evaluated_on: date
    selection: PolicySelection
    decision: EligibilityDecision
    clauses: list[dict]
    label: str


@dataclass(frozen=True)
class ScenarioComparison:
    scenario_id: str
    title: str
    available: bool
    summary: str
    cases: tuple[ComparisonCase, ...] = ()
    test_options: tuple[ScenarioTestOption, ...] = ()


def _scenario_policy(*, include_category_test_rule: bool = False) -> Policy:
    source = Policy.query.filter_by(
        name=BASE_POLICY_NAME, version=BASE_POLICY_VERSION
    ).first()
    if source is None:
        raise ScenarioPolicyUnavailable(
            "The fictional 30-day base policy is not configured. Seed the app's "
            "policy library before running Olist scenario tests."
        )

    excluded_categories = list(source.excluded_categories)
    if include_category_test_rule and SCENARIO_TEST_CATEGORY.casefold() not in {
        category.casefold() for category in excluded_categories
    }:
        excluded_categories.append(SCENARIO_TEST_CATEGORY)

    return Policy(
        name="Olist Scenario Simulation Policy",
        version="SIM-30D",
        region="ALL",
        channel="ALL",
        effective_from=SIMULATION_START,
        effective_to=SIMULATION_END,
        return_window_days=source.return_window_days,
        excluded_categories=excluded_categories,
        evidence_required_categories=list(source.evidence_required_categories),
        active=True,
        clauses=[
            PolicyClause(
                clause_key=clause.clause_key,
                title=clause.title,
                body=clause.body,
                category=clause.category,
            )
            for clause in source.clauses
        ],
    )


def _case(
    order: OlistOrder,
    policy: Policy,
    evaluated_on: date,
    customer_message: str = CUSTOMER_MESSAGE,
) -> ComparisonCase:
    selection = select_policy_from_candidates(order, [policy])
    if not order.product_category:
        decision = EligibilityDecision(
            Recommendation.MANUAL_REVIEW,
            ("The product category is missing from the Olist order data.",),
        )
        clauses = []
    elif order.category_count > 1:
        decision = EligibilityDecision(
            Recommendation.MANUAL_REVIEW,
            (
                "The order has multiple product categories; each item must be "
                "reviewed separately.",
            ),
        )
        clauses = []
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
    return ComparisonCase(
        order=order,
        customer_message=customer_message,
        evaluated_on=evaluated_on,
        selection=selection,
        decision=decision,
        clauses=clauses,
    )


def _unavailable(scenario_id: str, message: str) -> ScenarioComparison:
    return ScenarioComparison(
        scenario_id=scenario_id,
        title=SCENARIOS[scenario_id],
        available=False,
        summary=message,
    )


def _option_from_case(case: ComparisonCase, label: str) -> ScenarioTestOption:
    return ScenarioTestOption(
        order=case.order,
        evaluated_on=case.evaluated_on,
        selection=case.selection,
        decision=case.decision,
        clauses=case.clauses,
        label=label,
    )


def _test_options(
    comparison: ScenarioComparison,
    repository: OlistRepository,
    policy: Policy,
    customer_unique_id: str | None,
    customer_message: str,
) -> tuple[ScenarioTestOption, ...]:
    options: list[ScenarioTestOption] = []
    if comparison.scenario_id == "delivery-date":
        labels = ("Earlier delivery", "Recent delivery")
    elif comparison.scenario_id == "category":
        labels = ("Policy-sensitive category", "Other category")
    else:
        labels = ("Final eligible day", "First day outside the window")

    for index, case in enumerate(comparison.cases):
        label = labels[index] if index < len(labels) else "Comparison case"
        if comparison.scenario_id == "boundary" and case.order.delivery_date is None:
            label = "Missing delivery date"
        options.append(
            _option_from_case(
                case, f"{label} · {case.decision.outcome.value.replace('_', ' ')}"
            )
        )

    seen = {(option.order.order_id, option.evaluated_on) for option in options}
    if comparison.scenario_id == "boundary":
        delivered_option_count = sum(
            option.order.delivery_date is not None for option in options
        )
        used_order_ids = {option.order.order_id for option in options}
        delivered_orders = sorted(
            _orders_in_policy_period(repository, policy, customer_unique_id),
            key=lambda order: (order.purchase_date, order.order_id),
        )
        for order in delivered_orders:
            if delivered_option_count == 7:
                break
            if order.order_id in used_order_ids or order.delivery_date is None:
                continue
            evaluated_on = order.delivery_date + timedelta(
                days=policy.return_window_days
            )
            case = _case(order, policy, evaluated_on, customer_message)
            options.append(
                _option_from_case(
                    case,
                    f"Delivery date recorded · "
                    f"{case.decision.outcome.value.replace('_', ' ')}",
                )
            )
            seen.add((order.order_id, evaluated_on))
            used_order_ids.add(order.order_id)
            delivered_option_count += 1

        edge_orders = repository.list_orders_missing_delivery(
            policy.effective_from,
            policy.effective_to or SIMULATION_END,
            limit=(
                3
                if customer_unique_id is None
                else max(1, min(10, 10 - len(options)))
            ),
            single_category=True,
            customer_unique_id=customer_unique_id,
        )
        for order in edge_orders:
            if order.category_count != 1 or not order.product_category:
                continue
            evaluated_on = order.purchase_date
            key = (order.order_id, evaluated_on)
            if key in seen:
                continue
            case = _case(order, policy, evaluated_on, customer_message)
            options.append(
                _option_from_case(
                    case,
                    f"Missing delivery date · {case.decision.outcome.value.replace('_', ' ')}",
                )
            )
            seen.add(key)
            if len(options) == 10:
                break

    if comparison.scenario_id == "category" and len(options) < 10:
        for issue, label in (
            ("missing", "Missing product category"),
            ("multiple", "Multiple product categories"),
        ):
            edge_orders = repository.list_orders_by_category_issue(
                issue,
                policy.effective_from,
                policy.effective_to or SIMULATION_END,
                limit=10,
                customer_unique_id=customer_unique_id,
            )
            for order in edge_orders:
                evaluated_on = order.purchase_date
                key = (order.order_id, evaluated_on)
                if key in seen:
                    continue
                case = _case(order, policy, evaluated_on, customer_message)
                options.append(
                    _option_from_case(
                        case,
                        f"{label} · {case.decision.outcome.value.replace('_', ' ')}",
                    )
                )
                seen.add(key)
                if len(options) == 10:
                    break
            if len(options) == 10:
                break

    if (
        customer_unique_id is not None
        and comparison.available
        and comparison.cases
        and comparison.scenario_id in {"delivery-date", "category"}
        and len(options) < 10
    ):
        evaluated_on = comparison.cases[0].evaluated_on
        for order in _orders_in_policy_period(
            repository, policy, customer_unique_id
        ):
            if order.delivery_date is None:
                continue
            key = (order.order_id, evaluated_on)
            if key in seen:
                continue
            case = _case(order, policy, evaluated_on, customer_message)
            options.append(
                _option_from_case(
                    case,
                    f"Same customer order · "
                    f"{case.decision.outcome.value.replace('_', ' ')}",
                )
            )
            seen.add(key)
            if len(options) == 10:
                break

    return tuple(options[:10])


def _orders_in_policy_period(
    repository: OlistRepository,
    policy: Policy,
    customer_unique_id: str | None = None,
) -> list[OlistOrder]:
    return [
        order
        for order in repository.list_delivered_single_category_orders(
            require_delivery_date=False,
            customer_unique_id=customer_unique_id,
        )
        if order.purchase_date >= policy.effective_from
        and (policy.effective_to is None or order.purchase_date <= policy.effective_to)
    ]


def _delivery_comparison(
    repository: OlistRepository,
    policy: Policy,
    customer_unique_id: str | None = None,
    customer_message: str = CUSTOMER_MESSAGE,
) -> ScenarioComparison:
    orders = _orders_in_policy_period(repository, policy, customer_unique_id)
    groups: dict[tuple[str | None, str | None, str], list[OlistOrder]] = defaultdict(list)
    for order in orders:
        if (
            order.customer_unique_id
            and order.delivery_date
            and order.source_product_category
        ):
            groups[
                (
                    order.customer_unique_id,
                    order.customer_state,
                    order.source_product_category,
                )
            ].append(order)

    within_age = max(1, policy.return_window_days // 2)
    minimum_gap = policy.return_window_days - within_age + 1
    pair = None
    for group_key in sorted(
        groups, key=lambda key: (key[0] or "", key[1] or "", key[2])
    ):
        group = sorted(
            groups[group_key],
            key=lambda order: (order.delivery_date, order.order_id),
        )
        delivery_dates = [order.delivery_date for order in group]
        for older_index, older in enumerate(group):
            first_later_index = bisect_left(
                delivery_dates,
                older.delivery_date + timedelta(days=minimum_gap),
                lo=older_index + 1,
            )
            if first_later_index < len(group):
                pair = (older, group[first_later_index])
                break
        if pair:
            break

    if pair is None:
        return _unavailable(
            "delivery-date",
            "No delivered Olist order pair shares a customer state and a single "
            "customer, product category, and delivery dates far enough apart for "
            "the 30-day policy window.",
        )

    earlier_delivery, recent_delivery = pair
    evaluated_on = recent_delivery.delivery_date + timedelta(days=within_age)
    cases = (
        _case(earlier_delivery, policy, evaluated_on, customer_message),
        _case(recent_delivery, policy, evaluated_on, customer_message),
    )
    earlier_age = (evaluated_on - earlier_delivery.delivery_date).days
    recent_age = (evaluated_on - recent_delivery.delivery_date).days
    summary = (
        f"Both orders belong to the same Olist customer in state "
        f"{earlier_delivery.customer_state}, "
        f"category {earlier_delivery.product_category}, and use the same "
        f"{policy.return_window_days}-day scenario policy. At the simulated "
        f"request date {evaluated_on.isoformat()}, the earlier delivery is "
        f"{earlier_age} days old ({cases[0].decision.outcome.value}); the later "
        f"delivery is {recent_age} days old ({cases[1].decision.outcome.value}). "
        "Purchase and delivery dates are from Olist; the request date is simulated."
    )
    return ScenarioComparison(
        scenario_id="delivery-date",
        title=SCENARIOS["delivery-date"],
        available=True,
        summary=summary,
        cases=cases,
    )


def _category_comparison(
    repository: OlistRepository,
    policy: Policy,
    customer_unique_id: str | None = None,
    customer_message: str = CUSTOMER_MESSAGE,
) -> ScenarioComparison:
    sensitive_categories = {
        category.casefold()
        for category in (
            list(policy.excluded_categories)
            + list(policy.evidence_required_categories)
        )
    }
    source_categories = {
        category.casefold() for category in repository.list_product_categories()
    }
    available_sensitive_categories = sensitive_categories & source_categories
    if not available_sensitive_categories:
        configured = ", ".join(sorted(sensitive_categories))
        return _unavailable(
            "category",
            f"The fictional policy is sensitive to these categories: {configured}. "
            "None is present in the Olist product catalog, so the dataset cannot "
            "support a real category-policy comparison. No order has been invented.",
        )

    orders = _orders_in_policy_period(repository, policy, customer_unique_id)
    sensitive = [
        order
        for order in orders
        if {
            (order.product_category or "").casefold(),
            (order.source_product_category or "").casefold(),
        }
        & available_sensitive_categories
    ]
    sensitive_order_ids = {order.order_id for order in sensitive}
    regular = [
        order
        for order in orders
        if order.order_id not in sensitive_order_ids
        and order.delivery_date is not None
        and order.product_category
    ]
    within_age = max(1, policy.return_window_days // 2)
    for sensitive_order in sorted(sensitive, key=lambda order: order.order_id):
        for regular_order in sorted(regular, key=lambda order: order.order_id):
            if (
                not sensitive_order.customer_unique_id
                or sensitive_order.customer_unique_id
                != regular_order.customer_unique_id
            ):
                continue
            if sensitive_order.customer_state != regular_order.customer_state:
                continue
            if not sensitive_order.delivery_date or not regular_order.delivery_date:
                continue
            gap = abs(
                (sensitive_order.delivery_date - regular_order.delivery_date).days
            )
            if gap > within_age:
                continue
            evaluated_on = max(
                sensitive_order.delivery_date, regular_order.delivery_date
            ) + timedelta(days=within_age)
            cases = (
                _case(sensitive_order, policy, evaluated_on, customer_message),
                _case(regular_order, policy, evaluated_on, customer_message),
            )
            if cases[0].decision.outcome != cases[1].decision.outcome:
                return ScenarioComparison(
                    scenario_id="category",
                    title=SCENARIOS["category"],
                    available=True,
                    summary=(
                        f"Both orders belong to the same Olist customer in state "
                        f"{sensitive_order.customer_state} and are within the same "
                        f"{policy.return_window_days}-day scenario window. The "
                        f"category difference ({sensitive_order.product_category} "
                        f"versus {regular_order.product_category}) changes the "
                        f"fictional policy outcome. For this scenario only, "
                        f"{SCENARIO_TEST_CATEGORY} is treated as excluded; this is "
                        "not an Olist seller policy. The request date "
                        f"{evaluated_on.isoformat()} is simulated."
                    ),
                    cases=cases,
                )

    return _unavailable(
        "category",
        "The Olist dataset contains a policy-sensitive category, but no delivered "
        "same-state order pair has comparable delivery dates and different "
        "policy outcomes.",
    )


def _boundary_comparison(
    repository: OlistRepository,
    policy: Policy,
    customer_unique_id: str | None = None,
    customer_message: str = CUSTOMER_MESSAGE,
) -> ScenarioComparison:
    orders = _orders_in_policy_period(repository, policy, customer_unique_id)
    if not orders:
        return _unavailable(
            "boundary",
            "No delivered Olist order with a recorded single product category is "
            "available for the return-window boundary demonstration.",
        )

    orders_with_delivery = [order for order in orders if order.delivery_date]
    if not orders_with_delivery:
        order = min(orders, key=lambda item: (item.purchase_date, item.order_id))
        case = _case(order, policy, order.purchase_date, customer_message)
        return ScenarioComparison(
            scenario_id="boundary",
            title=SCENARIOS["boundary"],
            available=True,
            summary=(
                f"The selected Olist customer has no recorded delivery date. "
                f"Order {order.order_id} is shown as a missing-data manual-review "
                "case; no delivery date is inferred."
            ),
            cases=(case,),
        )

    order = min(
        orders_with_delivery, key=lambda item: (item.purchase_date, item.order_id)
    )
    final_eligible_day = order.delivery_date + timedelta(
        days=policy.return_window_days
    )
    day_after = final_eligible_day + timedelta(days=1)
    cases = (
        _case(order, policy, final_eligible_day, customer_message),
        _case(order, policy, day_after, customer_message),
    )
    return ScenarioComparison(
        scenario_id="boundary",
        title=SCENARIOS["boundary"],
        available=True,
        summary=(
            f"The same real Olist order is evaluated on two simulated request "
            f"dates: {final_eligible_day.isoformat()} (day "
            f"{policy.return_window_days} after delivery) and "
            f"{day_after.isoformat()} (day {policy.return_window_days + 1}). "
            "The order's recorded purchase and delivery dates are unchanged."
        ),
        cases=cases,
    )


def build_scenario_comparison(
    scenario_id: str,
    repository: OlistRepository | None = None,
    *,
    customer_unique_id: str | None = None,
    customer_message: str = CUSTOMER_MESSAGE,
) -> ScenarioComparison:
    if scenario_id not in SCENARIOS:
        raise ValueError(f"Unknown comparison scenario: {scenario_id}")

    repository = repository or OlistRepository()
    policy = _scenario_policy(
        include_category_test_rule=scenario_id == "category"
    )
    if scenario_id == "delivery-date":
        comparison = _delivery_comparison(
            repository, policy, customer_unique_id, customer_message
        )
    elif scenario_id == "category":
        comparison = _category_comparison(
            repository, policy, customer_unique_id, customer_message
        )
    else:
        comparison = _boundary_comparison(
            repository, policy, customer_unique_id, customer_message
        )
    return ScenarioComparison(
        scenario_id=comparison.scenario_id,
        title=comparison.title,
        available=comparison.available,
        summary=comparison.summary,
        cases=comparison.cases,
        test_options=_test_options(
            comparison, repository, policy, customer_unique_id, customer_message
        ),
    )


def resolve_scenario_test_option(
    scenario_id: str,
    case_id: str,
    order_id: str,
    customer_unique_id: str | None = None,
    customer_message: str = CUSTOMER_MESSAGE,
) -> ScenarioTestOption:
    prefix = f"{scenario_id}:"
    if scenario_id not in SCENARIOS or not case_id.startswith(prefix):
        raise LookupError("Select an order from the active scenario.")
    try:
        index = int(case_id[len(prefix) :])
    except ValueError as error:
        raise LookupError("Select an order from the active scenario.") from error

    comparison = build_scenario_comparison(
        scenario_id,
        customer_unique_id=customer_unique_id,
        customer_message=customer_message,
    )
    if not 0 <= index < len(comparison.test_options):
        raise LookupError("Select an order from the active scenario.")
    option = comparison.test_options[index]
    if option.order.order_id.casefold() != order_id.casefold():
        raise LookupError("The selected order does not match this scenario case.")
    return option
