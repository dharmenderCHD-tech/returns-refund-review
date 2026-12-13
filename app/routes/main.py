import csv
import io
from datetime import date
from decimal import Decimal

from flask import (
    Blueprint,
    abort,
    current_app,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from sqlalchemy import or_

from app.repositories.olist_repository import OlistDatabaseUnavailable, OlistOrder, OlistRepository
from app.extensions import db
from app.models import Order, ReviewRequest
from app.security import csrf_token
from app.services.audit_service import (
    get_filtered_review_history,
    get_review_history,
)
from app.services.dashboard_service import get_dashboard_data
from app.services.eligibility_service import Recommendation
from app.services.policy_service import list_policies
from app.services.review_service import build_review
from app.services.review_request_service import (
    create_review_request,
    reevaluate_review_request,
)
from app.services.response_service import assess_response, optimize_customer_response
from app.services.scenario_comparison_service import (
    BASE_POLICY_NAME,
    BASE_POLICY_VERSION,
    CUSTOMER_MESSAGE,
    SCENARIOS,
    ScenarioPolicyUnavailable,
    build_scenario_comparison,
)

main_bp = Blueprint("main", __name__)


def _json_order(order) -> dict:
    if isinstance(order, OlistOrder):
        return {
            "order_id": order.order_id,
            "customer_name": None,
            "customer_unique_id": order.customer_unique_id,
            "customer_city": order.customer_city,
            "product_name": None,
            "product_category": (
                "Multiple categories"
                if order.category_count > 1
                else order.product_category
            ),
            "category_count": order.category_count,
            "purchase_date": order.purchase_date.isoformat(),
            "delivery_date": order.delivery_date.isoformat() if order.delivery_date else None,
            "region": order.customer_state,
            "channel": None,
            "item_condition": None,
            "evidence_received": None,
            "order_total": None,
            "order_status": order.order_status,
            "source": "olist",
        }
    return {
        "order_id": order.order_id,
        "customer_name": order.customer_name,
        "customer_unique_id": None,
        "customer_city": None,
        "product_name": order.product_name,
        "product_category": order.product_category,
        "purchase_date": order.purchase_date.isoformat(),
        "delivery_date": order.delivery_date.isoformat() if order.delivery_date else None,
        "region": order.region,
        "channel": order.channel,
        "item_condition": order.item_condition,
        "evidence_received": order.evidence_received,
        "order_total": str(Decimal(order.order_total)),
        "source": "demo",
    }


def _json_customer(customer) -> dict:
    return {
        "customer_unique_id": customer.customer_unique_id,
        "customer_city": customer.customer_city,
        "customer_state": customer.customer_state,
        "order_count": customer.order_count,
    }


@main_bp.get("/")
def dashboard():
    period = request.args.get("period", "7d")
    queue_all = request.args.get("queue") == "all"
    try:
        page = max(1, int(request.args.get("page", "1")))
        data = get_dashboard_data(
            period=period,
            queue_page=page,
            queue_all=queue_all,
        )
    except (ValueError, TypeError):
        abort(400, description="Choose a supported dashboard period and page.")
    return render_template(
        "dashboard.html",
        dashboard=data,
        periods={"7d": "Last 7 days", "30d": "Last 30 days", "90d": "Last 90 days", "all": "All time"},
    )


@main_bp.get("/review-request")
def review_request():
    scenario_id = request.args.get("scenario", "")
    if scenario_id and scenario_id not in SCENARIOS:
        abort(404)
    return render_template(
        "index.html",
        csrf_token=csrf_token(),
        scenarios=SCENARIOS,
        scenario_id=scenario_id,
        default_customer_message=CUSTOMER_MESSAGE,
        order_id=request.args.get("order_id", ""),
        request_id=request.args.get("request_id", ""),
        scenario_case_id=request.args.get("scenario_case_id", ""),
        customer_unique_id=request.args.get("customer_unique_id", ""),
    )


@main_bp.get("/api/orders")
def search_orders():
    query = request.args.get("q", "").strip()
    if not query or len(query) > 80:
        return jsonify(error="Search text must be between 1 and 80 characters."), 400
    pattern = f"%{query}%"
    demo_orders = (
        Order.query.filter(
            or_(
                Order.order_id.ilike(pattern),
                Order.customer_name.ilike(pattern),
                Order.product_name.ilike(pattern),
                Order.product_category.ilike(pattern),
            )
        )
        .order_by(Order.order_id)
        .limit(10)
        .all()
    )
    try:
        olist_orders = OlistRepository().search_orders(query, limit=10)
    except OlistDatabaseUnavailable as error:
        return jsonify(error=str(error)), 503

    orders = [
        {
            "order_id": order.order_id,
            "source": "demo",
            "label": " · ".join(
                (order.order_id, order.product_name, order.product_category)
            ),
        }
        for order in demo_orders
    ]
    orders.extend(
        {
            "order_id": order.order_id,
            "source": "olist",
            "label": " · ".join(
                part
                for part in (
                    order.order_id,
                    (
                        "Multiple product categories"
                        if order.category_count > 1
                        else order.product_category
                    ),
                    f"State {order.customer_state}" if order.customer_state else None,
                )
                if part
            ),
        }
        for order in olist_orders
    )
    return jsonify(orders=orders)


@main_bp.get("/api/olist-orders")
def search_olist_orders():
    query = request.args.get("q", "").strip()
    if len(query) > 80:
        return jsonify(error="Search text must be 80 characters or fewer."), 400
    try:
        orders = OlistRepository().search_orders(query)
    except OlistDatabaseUnavailable as error:
        return jsonify(error=str(error)), 503

    return jsonify(
        orders=[
            {
                "order_id": order.order_id,
                "label": " · ".join(
                    part
                    for part in (
                        order.order_id,
                        (
                            "Multiple product categories"
                            if order.category_count > 1
                            else order.product_category
                        ),
                        f"State {order.customer_state}" if order.customer_state else None,
                    )
                    if part
                ),
            }
            for order in orders
        ]
    )


@main_bp.get("/api/olist-customers")
def list_olist_customers():
    try:
        customers = OlistRepository().list_customers()
    except OlistDatabaseUnavailable as error:
        return jsonify(error=str(error)), 503
    return jsonify(customers=[_json_customer(customer) for customer in customers])


@main_bp.get("/api/olist-customers/<customer_unique_id>/orders")
def customer_olist_orders(customer_unique_id: str):
    if not 1 <= len(customer_unique_id) <= 64:
        return jsonify(error="Choose a valid Olist customer."), 400
    try:
        orders = OlistRepository().list_customer_orders(customer_unique_id)
    except OlistDatabaseUnavailable as error:
        return jsonify(error=str(error)), 503
    if not orders:
        return jsonify(error="Olist customer was not found."), 404
    return jsonify(orders=[_json_order(order) for order in orders])


@main_bp.get("/scenario-comparison")
def scenario_comparison_page():
    scenario_id = request.args.get("scenario", "delivery-date")
    if scenario_id not in SCENARIOS:
        abort(404)
    return render_template(
        "scenario_comparison.html",
        scenarios=SCENARIOS,
        scenario_id=scenario_id,
        default_customer_message=CUSTOMER_MESSAGE,
    )


@main_bp.get("/scenarios")
def scenario_comparison():
    scenario_id = request.args.get("scenario", "delivery-date")
    if scenario_id not in SCENARIOS:
        abort(404)
    return redirect(url_for("main.scenario_comparison_page", scenario=scenario_id))


@main_bp.get("/api/scenario-options")
def scenario_options():
    scenario_id = request.args.get("scenario", "delivery-date")
    if scenario_id not in SCENARIOS:
        return jsonify(error="Choose a supported scenario."), 400
    customer_unique_id = request.args.get("customer_unique_id")
    customer_message = request.args.get("customer_message", CUSTOMER_MESSAGE).strip()
    if not customer_message or len(customer_message) > 2000:
        return jsonify(error="Enter a customer message of 2,000 characters or fewer."), 400
    if customer_unique_id is not None and not 1 <= len(customer_unique_id) <= 64:
        return jsonify(error="Choose a valid Olist customer."), 400
    try:
        repository = OlistRepository()
        if customer_unique_id is not None and customer_unique_id not in {
            customer.customer_unique_id for customer in repository.list_customers()
        }:
            return jsonify(error="Choose a listed Olist customer."), 404
        comparison = build_scenario_comparison(
            scenario_id,
            repository,
            customer_unique_id=customer_unique_id,
            customer_message=customer_message,
        )
    except (OlistDatabaseUnavailable, ScenarioPolicyUnavailable) as error:
        return jsonify(error=str(error)), 503

    return jsonify(
        scenario_id=comparison.scenario_id,
        title=comparison.title,
        available=comparison.available,
        summary=comparison.summary,
        policy_provenance={
            "simulation_name": "Olist Scenario Simulation Policy",
            "simulation_version": "SIM-30D",
            "base_policy_name": BASE_POLICY_NAME,
            "base_policy_version": BASE_POLICY_VERSION,
        },
        comparison_cases=[
            {
                "case_id": f"{scenario_id}:{index}",
                "order_id": case.order.order_id,
                "customer_unique_id": case.order.customer_unique_id,
                "customer_message": case.customer_message,
                "product_category": (
                    "Multiple categories"
                    if case.order.category_count > 1
                    else case.order.product_category
                ),
                "purchase_date": case.order.purchase_date.isoformat(),
                "delivery_date": (
                    case.order.delivery_date.isoformat()
                    if case.order.delivery_date
                    else None
                ),
                "evaluated_on": case.evaluated_on.isoformat(),
                "policy_name": (
                    case.selection.policy.name if case.selection.policy else None
                ),
                "policy_version": (
                    case.selection.policy.version if case.selection.policy else None
                ),
                "outcome": case.decision.outcome.value,
                "reasons": list(case.decision.reasons),
                "clauses": case.clauses,
            }
            for index, case in enumerate(comparison.cases)
        ],
        cases=[
            {
                "case_id": f"{scenario_id}:{index}",
                "order_id": option.order.order_id,
                "customer_unique_id": option.order.customer_unique_id,
                "label": " · ".join(
                    part
                    for part in (
                        option.order.order_id,
                        (
                            "Multiple product categories"
                            if option.order.category_count > 1
                            else option.order.product_category
                        ),
                        (
                            f"State {option.order.customer_state}"
                            if option.order.customer_state
                            else None
                        ),
                        option.label,
                        f"Request date {option.evaluated_on.isoformat()}",
                    )
                    if part
                ),
                "evaluated_on": option.evaluated_on.isoformat(),
                "outcome": option.decision.outcome.value,
                "policy_version": (
                    option.selection.policy.version
                    if option.selection.policy
                    else None
                ),
            }
            for index, option in enumerate(comparison.test_options[:10])
        ],
    )


@main_bp.get("/policies")
def policy_library():
    policies = list_policies()
    cited_policies = sum(bool(policy.clauses) for policy in policies)
    return render_template(
        "policy_library.html",
        policies=policies,
        active_count=sum(policy.active for policy in policies),
        version_count=len(policies),
        citation_coverage=(
            round(cited_policies * 100 / len(policies)) if policies else 0
        ),
    )


@main_bp.get("/audit")
def audit_history_page():
    query = request.args.get("q", "").strip()
    period = request.args.get("period", "7d")
    reviewer = request.args.get("reviewer", "")
    decision = request.args.get("decision", "")
    selected_source = request.args.get("source", "demo")
    try:
        page_number = max(1, int(request.args.get("page", "1")))
        selected_id_value = request.args.get("selected")
        selected_id = int(selected_id_value) if selected_id_value else None
        history = get_filtered_review_history(
            query=query,
            period=period,
            reviewer=reviewer,
            decision=decision,
            page=page_number,
            selected_id=selected_id,
            selected_source=selected_source,
        )
    except (ValueError, TypeError):
        abort(400, description="Choose valid audit filters.")
    return render_template(
        "audit_history.html",
        history=history,
        filters={
            "q": query,
            "period": period,
            "reviewer": reviewer,
            "decision": decision,
            "page": history.page,
        },
        periods={"7d": "Last 7 days", "30d": "Last 30 days", "90d": "Last 90 days", "all": "All time"},
        outcomes=[outcome.value for outcome in Recommendation],
    )


@main_bp.get("/audit/export")
def export_audit_history():
    query = request.args.get("q", "").strip()
    period = request.args.get("period", "7d")
    reviewer = request.args.get("reviewer", "")
    decision = request.args.get("decision", "")
    try:
        history = get_filtered_review_history(
            query=query,
            period=period,
            reviewer=reviewer,
            decision=decision,
            per_page=100000,
        )
    except ValueError:
        abort(400, description="Choose valid audit filters.")

    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(
        [
            "Review ID",
            "Source",
            "Order ID",
            "Rule result",
            "Final decision",
            "Reviewer",
            "Override reason",
            "Policy",
            "Customer message",
            "Final response",
            "Created at (UTC)",
        ]
    )
    for record in history.records:
        policy_name = (
            record.policy.name
            if record.source == "demo" and record.policy
            else record.policy_name
            if record.source == "olist"
            else ""
        )
        values = [
            record.id,
            record.source,
            record.order_id,
            record.recommendation,
            record.outcome,
            record.reviewer,
            record.override_reason or "",
            policy_name or "",
            record.customer_message,
            record.final_response,
            record.created_at.isoformat(),
        ]
        writer.writerow(
            [
                f"'{value}"
                if isinstance(value, str) and value.startswith(("=", "+", "-", "@"))
                else value
                for value in values
            ]
        )

    response = current_app.response_class(
        output.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": 'attachment; filename="audit-history.csv"'},
    )
    return response


@main_bp.post("/api/review")
def review_order():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Expected a JSON request body."), 400
    order_id = payload.get("order_id")
    customer_message = payload.get("customer_message")
    if not isinstance(order_id, str) or not 1 <= len(order_id.strip()) <= 40:
        return jsonify(error="Enter a valid order ID (1–40 characters)."), 400
    if (
        not isinstance(customer_message, str)
        or not customer_message.strip()
        or len(customer_message) > 2000
    ):
        return jsonify(error="Customer message is required (maximum 2,000 characters)."), 400

    scenario_id = payload.get("scenario_id")
    scenario_case_id = payload.get("scenario_case_id")
    customer_unique_id = payload.get("customer_unique_id")
    request_id = payload.get("review_request_id")
    if customer_unique_id is not None and (
        not isinstance(customer_unique_id, str)
        or not 1 <= len(customer_unique_id) <= 64
    ):
        return jsonify(error="Choose a valid Olist customer."), 400
    if scenario_id is not None and (
        not isinstance(scenario_id, str) or scenario_id not in SCENARIOS
    ):
        return jsonify(error="Choose a supported scenario."), 400
    if scenario_case_id is not None and (
        not isinstance(scenario_case_id, str) or scenario_id is None
    ):
        return jsonify(error="Choose an order from the active scenario."), 400
    if request_id is not None and (
        isinstance(request_id, bool) or not isinstance(request_id, int) or request_id < 1
    ):
        return jsonify(error="Choose a valid review request."), 400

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

    policy = context.selection.policy
    history = get_review_history(context.order.order_id, context.source)
    draft_assessment = assess_response(
        context.draft.text, context.decision.outcome
    )
    if request_id is None:
        saved_request = create_review_request(context, customer_message.strip())
    else:
        existing_request = db.session.get(ReviewRequest, request_id)
        if existing_request is None:
            return jsonify(error="Review request was not found."), 404
        try:
            saved_request = reevaluate_review_request(
                existing_request, context, customer_message.strip()
            )
        except ValueError as error:
            return jsonify(error=str(error)), 409
    return jsonify(
        request_id=saved_request.id,
        status=saved_request.status,
        order=_json_order(context.order),
        source=context.source,
        simulation_notice=context.simulation_notice,
        evaluated_on=context.evaluated_on.isoformat(),
        scenario_id=context.scenario_id,
        scenario_case_id=context.scenario_case_id,
        policy=(
            {
                "name": policy.name,
                "version": policy.version,
                "region": policy.region,
                "channel": policy.channel,
                "effective_from": policy.effective_from.isoformat(),
                "effective_to": policy.effective_to.isoformat() if policy.effective_to else None,
                "return_window_days": policy.return_window_days,
                "base_policy_name": BASE_POLICY_NAME if context.source == "olist" else None,
                "base_policy_version": BASE_POLICY_VERSION if context.source == "olist" else None,
            }
            if policy
            else None
        ),
        policy_status=context.selection.status,
        policy_message=context.selection.message,
        clauses=context.clauses,
        recommendation=context.decision.outcome.value,
        reasons=list(context.decision.reasons),
        response=context.draft.text,
        response_source=context.draft.source,
        response_warning=context.draft.warning,
        draft_consistent=draft_assessment.consistent,
        draft_issues=list(draft_assessment.issues),
        history=[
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
        ],
        outcomes=[outcome.value for outcome in Recommendation],
        server_date=date.today().isoformat(),
        openai_configured=bool(current_app.config.get("OPENAI_API_KEY")),
    )


@main_bp.post("/api/optimize-response")
def optimize_response():
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return jsonify(error="Expected a JSON request body."), 400
    text = payload.get("response")
    outcome_value = payload.get("recommendation")
    if not isinstance(text, str) or not text.strip() or len(text) > 2500:
        return jsonify(error="Enter a response of 2,500 characters or fewer."), 400
    if not isinstance(outcome_value, str) or outcome_value not in {
        outcome.value for outcome in Recommendation
    }:
        return jsonify(error="Choose a supported review recommendation."), 400

    draft = optimize_customer_response(
        text.strip(),
        Recommendation(outcome_value),
        current_app.config.get("OPENAI_API_KEY"),
        current_app.config.get("OPENAI_MODEL", "gpt-4o-mini"),
    )
    return jsonify(
        response=draft.text,
        response_source=draft.source,
        response_warning=draft.warning,
    )


@main_bp.get("/api/review-requests/<int:request_id>")
def get_review_request(request_id: int):
    review_request = db.session.get(ReviewRequest, request_id)
    if review_request is None:
        return jsonify(error="Review request was not found."), 404

    recommendation = Recommendation(review_request.recommendation)
    assessment = assess_response(review_request.draft_response, recommendation)
    policy = dict(review_request.policy_snapshot or {})
    if review_request.source == "olist" and policy:
        policy["base_policy_name"] = BASE_POLICY_NAME
        policy["base_policy_version"] = BASE_POLICY_VERSION
    history = get_review_history(review_request.order_id, review_request.source)
    return jsonify(
        request_id=review_request.id,
        status=review_request.status,
        order=review_request.order_snapshot,
        customer_message=review_request.customer_message,
        source=review_request.source,
        simulation_notice=review_request.simulation_notice,
        evaluated_on=review_request.evaluated_on.isoformat(),
        scenario_id=review_request.scenario_id,
        scenario_case_id=review_request.scenario_case_id,
        policy=policy or None,
        policy_status=review_request.policy_status,
        policy_message=review_request.policy_message,
        clauses=review_request.clauses,
        recommendation=review_request.recommendation,
        reasons=review_request.reasons,
        response=review_request.draft_response,
        response_source=review_request.response_source,
        response_warning=review_request.response_warning,
        draft_consistent=assessment.consistent,
        draft_issues=list(assessment.issues),
        history=[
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
        ],
        outcomes=[outcome.value for outcome in Recommendation],
        server_date=date.today().isoformat(),
        openai_configured=bool(current_app.config.get("OPENAI_API_KEY")),
    )
