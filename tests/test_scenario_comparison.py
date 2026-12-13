import hashlib
import re
import sqlite3
from datetime import date

import pytest

from app.extensions import db
from app.models import Order, Policy, PolicyClause
from app.repositories.olist_repository import OlistRepository
from app.services.eligibility_service import Recommendation, evaluate_return
from app.services.policy_service import select_policy_from_candidates
from app.services.response_service import assess_response
from app.services.scenario_comparison_service import (
    CUSTOMER_MESSAGE,
    EvaluationOrder,
    _scenario_policy,
    build_scenario_comparison,
)
from scripts.seed_demo import seed


def _create_olist_database(path, *, include_orders=True):
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE olist_orders_dataset (
                order_id TEXT, customer_id TEXT, order_status TEXT,
                order_purchase_timestamp TEXT,
                order_delivered_customer_date TEXT
            );
            CREATE TABLE olist_customers_dataset (
                customer_id TEXT, customer_unique_id TEXT, customer_city TEXT,
                customer_state TEXT
            );
            CREATE TABLE olist_order_items_dataset (
                order_id TEXT, product_id TEXT
            );
            CREATE TABLE olist_products_dataset (
                product_id TEXT, product_category_name TEXT
            );
            CREATE TABLE product_category_name_translation (
                product_category_name TEXT, product_category_name_english TEXT
            );
            """
        )
        if not include_orders:
            return
        connection.executemany(
            "INSERT INTO olist_customers_dataset VALUES (?, ?, ?, ?)",
            [
                ("customer-old", "repeat-customer", "Rio", "RJ"),
                ("customer-new", "repeat-customer", "Rio", "RJ"),
                ("customer-boundary", "repeat-customer", "Rio", "RJ"),
                ("customer-missing", "missing-customer", "Sao Paulo", "SP"),
                ("customer-missing-two", "missing-customer-two", "Sao Paulo", "SP"),
                ("customer-missing-three", "missing-customer-three", "Sao Paulo", "SP"),
                ("customer-multi", "multi-customer", "Belo Horizonte", "MG"),
                ("customer-no-category", "no-category-customer", "Curitiba", "PR"),
                ("customer-canceled-delivery", "canceled-delivery-customer", "Sao Paulo", "SP"),
                ("customer-canceled-no-category", "canceled-no-category-customer", "Curitiba", "PR"),
                ("customer-canceled-multi", "canceled-multi-customer", "Belo Horizonte", "MG"),
                ("customer-extra-one", "extra-customer-one", "Rio Branco", "AC"),
                ("customer-extra-two", "extra-customer-two", "Rio Branco", "AC"),
                ("customer-extra-three", "extra-customer-three", "Rio Branco", "AC"),
                ("customer-extra-four", "extra-customer-four", "Rio Branco", "AC"),
                ("customer-extra-five", "extra-customer-five", "Rio Branco", "AC"),
            ],
        )
        connection.executemany(
            "INSERT INTO olist_orders_dataset VALUES (?, ?, ?, ?, ?)",
            [
                (
                    "order-old",
                    "customer-old",
                    "delivered",
                    "2016-09-01 10:00:00",
                    "2016-09-15 10:00:00",
                ),
                (
                    "order-new",
                    "customer-new",
                    "delivered",
                    "2016-09-02 10:00:00",
                    "2016-10-09 10:00:00",
                ),
                (
                    "order-boundary",
                    "customer-boundary",
                    "delivered",
                    "2016-09-03 10:00:00",
                    "2016-09-15 10:00:00",
                ),
                (
                    "order-missing",
                    "customer-missing",
                    "delivered",
                    "2016-09-04 10:00:00",
                    "",
                ),
                (
                    "order-multi",
                    "customer-multi",
                    "delivered",
                    "2016-09-05 10:00:00",
                    "2016-09-20 10:00:00",
                ),
                (
                    "order-no-category",
                    "customer-no-category",
                    "delivered",
                    "2016-09-06 10:00:00",
                    "2016-09-21 10:00:00",
                ),
                (
                    "order-canceled-delivery",
                    "customer-canceled-delivery",
                    "canceled",
                    "2016-09-07 10:00:00",
                    "",
                ),
                (
                    "order-canceled-no-category",
                    "customer-canceled-no-category",
                    "canceled",
                    "2016-09-08 10:00:00",
                    "2016-09-22 10:00:00",
                ),
                (
                    "order-canceled-multi",
                    "customer-canceled-multi",
                    "canceled",
                    "2016-09-09 10:00:00",
                    "2016-09-23 10:00:00",
                ),
                (
                    "order-missing-two",
                    "customer-missing-two",
                    "delivered",
                    "2016-09-10 10:00:00",
                    "",
                ),
                (
                    "order-missing-three",
                    "customer-missing-three",
                    "delivered",
                    "2016-09-11 10:00:00",
                    "",
                ),
                (
                    "order-extra-one",
                    "customer-extra-one",
                    "delivered",
                    "2016-09-10 10:00:00",
                    "2016-09-25 10:00:00",
                ),
                (
                    "order-extra-two",
                    "customer-extra-two",
                    "delivered",
                    "2016-09-11 10:00:00",
                    "2016-09-26 10:00:00",
                ),
                (
                    "order-extra-three",
                    "customer-extra-three",
                    "delivered",
                    "2016-09-12 10:00:00",
                    "2016-09-27 10:00:00",
                ),
                (
                    "order-extra-four",
                    "customer-extra-four",
                    "delivered",
                    "2016-09-13 10:00:00",
                    "2016-09-28 10:00:00",
                ),
                (
                    "order-extra-five",
                    "customer-extra-five",
                    "delivered",
                    "2016-09-14 10:00:00",
                    "2016-09-29 10:00:00",
                ),
            ],
        )
        connection.executemany(
            "INSERT INTO olist_order_items_dataset VALUES (?, ?)",
            [
                ("order-old", "product-cool"),
                ("order-new", "product-cool"),
                ("order-boundary", "product-health"),
                ("order-missing", "product-health"),
                ("order-multi", "product-cool"),
                ("order-multi", "product-health"),
                ("order-no-category", "product-uncategorized"),
                ("order-canceled-delivery", "product-health"),
                ("order-canceled-no-category", "product-uncategorized"),
                ("order-canceled-multi", "product-cool"),
                ("order-canceled-multi", "product-health"),
                ("order-missing-two", "product-health"),
                ("order-missing-three", "product-cool"),
                ("order-extra-one", "product-health"),
                ("order-extra-two", "product-health"),
                ("order-extra-three", "product-health"),
                ("order-extra-four", "product-health"),
                ("order-extra-five", "product-health"),
            ],
        )
        connection.executemany(
            "INSERT INTO olist_products_dataset VALUES (?, ?)",
            [
                ("product-cool", "cool_stuff"),
                ("product-health", "health_beauty"),
                ("product-uncategorized", None),
            ],
        )
        connection.executemany(
            "INSERT INTO product_category_name_translation VALUES (?, ?)",
            [
                ("cool_stuff", "cool_stuff"),
                ("health_beauty", "health_beauty"),
            ],
        )


@pytest.fixture
def olist_database(tmp_path, app):
    path = tmp_path / "olist.sqlite3"
    _create_olist_database(path)
    app.config["OLIST_DATABASE_PATH"] = str(path)
    return path


def test_delivery_scenario_applies_same_message_and_selects_policy_version(
    app, olist_database
):
    before = hashlib.sha256(olist_database.read_bytes()).hexdigest()
    with app.app_context():
        comparison = build_scenario_comparison("delivery-date")

    assert comparison.available
    earlier, later = comparison.cases
    assert earlier.customer_message == later.customer_message == CUSTOMER_MESSAGE
    assert earlier.order.customer_state == later.order.customer_state == "RJ"
    assert earlier.order.source_product_category == later.order.source_product_category
    assert earlier.selection.policy.version == later.selection.policy.version == "SIM-30D"
    assert earlier.decision.outcome == Recommendation.REJECT
    assert later.decision.outcome == Recommendation.APPROVE
    assert earlier.order.delivery_date < later.order.delivery_date
    assert earlier.evaluated_on == later.evaluated_on
    assert hashlib.sha256(olist_database.read_bytes()).hexdigest() == before


def test_category_rules_change_decision_in_simulated_comparison(app, olist_database):
    with app.app_context():
        comparison = build_scenario_comparison("category")
        repository = OlistRepository()
        excluded_order = repository.get_order("order-old")
        regular_order = repository.get_order("order-boundary")
        test_policy = Policy(
            name="Test-only category rule",
            version="TEST",
            region="ALL",
            channel="ALL",
            effective_from=date(2016, 1, 1),
            effective_to=date(2018, 12, 31),
            return_window_days=30,
            excluded_categories=["cool_stuff"],
            evidence_required_categories=[],
            active=True,
        )
        excluded_selection = select_policy_from_candidates(
            excluded_order, [test_policy]
        )
        regular_selection = select_policy_from_candidates(
            regular_order, [test_policy]
        )
        excluded_decision = evaluate_return(
            EvaluationOrder(excluded_order.delivery_date, excluded_order.product_category),
            excluded_selection,
            date(2016, 10, 15),
        )
        regular_decision = evaluate_return(
            EvaluationOrder(regular_order.delivery_date, regular_order.product_category),
            regular_selection,
            date(2016, 10, 15),
        )

    assert comparison.available
    assert "cool_stuff is treated as excluded" in comparison.summary
    assert excluded_decision.outcome == Recommendation.REJECT
    assert regular_decision.outcome == Recommendation.APPROVE
    assert [case.decision.outcome for case in comparison.cases] == [
        Recommendation.REJECT,
        Recommendation.APPROVE,
    ]


def test_boundary_scenario_uses_inclusive_window_and_simulated_dates(
    app, olist_database
):
    with app.app_context():
        comparison = build_scenario_comparison("boundary")

    boundary, next_day = comparison.cases
    assert boundary.order.order_id == next_day.order.order_id
    assert boundary.customer_message == next_day.customer_message == CUSTOMER_MESSAGE
    assert boundary.evaluated_on == date(2016, 10, 15)
    assert next_day.evaluated_on == date(2016, 10, 16)
    assert boundary.decision.outcome == Recommendation.APPROVE
    assert next_day.decision.outcome == Recommendation.REJECT


def test_missing_delivery_date_returns_manual_review(app, olist_database):
    with app.app_context():
        repository = OlistRepository()
        order = repository.get_order("order-missing")
        policy = _scenario_policy()
        selection = select_policy_from_candidates(order, [policy])
        decision = evaluate_return(
            EvaluationOrder(order.delivery_date, order.product_category),
            selection,
            date(2016, 9, 20),
        )

    assert order.delivery_date is None
    assert decision.outcome == Recommendation.MANUAL_REVIEW


def test_olist_order_search_matches_ids_categories_and_states(app, olist_database):
    with sqlite3.connect(olist_database) as connection:
        connection.execute(
            "INSERT INTO olist_orders_dataset VALUES (?, ?, ?, ?, ?)",
            ("order-unmapped", "unknown-customer", "canceled", "2016-09-05", ""),
        )

    with app.app_context():
        repository = OlistRepository()
        by_id = repository.search_orders("order-old")
        by_category = repository.search_orders("cool_stuff")
        by_state = repository.search_orders("RJ")
        incomplete = repository.get_order("order-unmapped")

    assert [order.order_id for order in by_id] == ["order-old"]
    assert {order.order_id for order in by_category} == {
        "order-canceled-multi",
        "order-old",
        "order-new",
        "order-multi",
        "order-missing-three",
    }
    assert {order.customer_state for order in by_state} == {"RJ"}
    assert incomplete and incomplete.product_category is None


def test_olist_review_is_labeled_and_saved_to_source_aware_audit(
    client, app, olist_database
):
    page = client.get("/review-request").get_data(as_text=True)
    token = re.search(
        r'<meta name="csrf-token" content="([^"]+)"', page
    ).group(1)
    headers = {"X-CSRF-Token": token}
    reviewed = client.post(
        "/api/review",
        headers=headers,
        json={
            "order_id": "order-old",
            "customer_message": "I would like to return this item.",
        },
    )

    assert reviewed.status_code == 200
    assert reviewed.json["source"] == "olist"
    assert reviewed.json["response_source"] == "simulation"
    assert "fictional SIM-30D" in reviewed.json["simulation_notice"]
    assert reviewed.json["order"]["product_category"] == "cool_stuff"
    assert reviewed.json["order"]["customer_name"] is None

    saved = client.post(
        "/reviews",
        headers=headers,
        json={
            "order_id": "order-old",
            "source": "olist",
            "customer_message": "I would like to return this item.",
            "reviewer": "Casey Reviewer",
            "outcome": reviewed.json["recommendation"],
            "final_response": reviewed.json["response"],
        },
    )
    assert saved.status_code == 201
    history = client.get("/reviews/order-old?source=olist")
    assert history.status_code == 200
    assert len(history.json) == 1
    assert client.get("/reviews/order-old").json == []
    assert "Olist simulation" in client.get("/audit").get_data(as_text=True)


def test_olist_search_api_returns_mapped_order_details(client, olist_database):
    response = client.get("/api/olist-orders?q=cool_stuff")

    assert response.status_code == 200
    assert response.json["orders"]
    assert all("cool_stuff" in item["label"] for item in response.json["orders"])
    assert all(item["order_id"] in item["label"] for item in response.json["orders"])


def test_customer_directory_filters_orders_and_scenarios(client, olist_database):
    customers = client.get("/api/olist-customers")
    assert customers.status_code == 200
    repeat_customer = next(
        customer
        for customer in customers.json["customers"]
        if customer["customer_unique_id"] == "repeat-customer"
    )
    assert repeat_customer["order_count"] == 3

    orders = client.get(
        "/api/olist-customers/repeat-customer/orders"
    )
    assert orders.status_code == 200
    assert {
        order["order_id"] for order in orders.json["orders"]
    } == {"order-old", "order-new", "order-boundary"}

    for scenario_id in ("delivery-date", "category", "boundary"):
        comparison = client.get(
            "/api/scenario-options",
            query_string={
                "scenario": scenario_id,
                "customer_unique_id": "repeat-customer",
            },
        )
        assert comparison.status_code == 200
        assert all(
            case["customer_unique_id"] == "repeat-customer"
            for case in comparison.json["cases"]
        )
        assert comparison.json["policy_provenance"]["simulation_version"] == "SIM-30D"
        assert comparison.json["policy_provenance"]["base_policy_version"] == "2025.1"

    delivery = client.get(
        "/api/scenario-options",
        query_string={
            "scenario": "delivery-date",
            "customer_unique_id": "repeat-customer",
        },
    ).json
    assert len(delivery["comparison_cases"]) == 2
    assert {
        case["order_id"] for case in delivery["cases"]
    } == {"order-old", "order-new", "order-boundary"}
    assert len(
        {
            case["customer_message"] for case in delivery["comparison_cases"]
        }
    ) == 1
    assert {
        case["outcome"] for case in delivery["comparison_cases"]
    } == {"APPROVE", "REJECT"}
    category_cases = client.get(
        "/api/scenario-options",
        query_string={
            "scenario": "category",
            "customer_unique_id": "repeat-customer",
        },
    ).json["cases"]
    assert {
        case["order_id"] for case in category_cases
    } == {"order-old", "order-new", "order-boundary"}

    missing_delivery = client.get(
        "/api/scenario-options",
        query_string={
            "scenario": "boundary",
            "customer_unique_id": "missing-customer",
        },
    )
    assert missing_delivery.status_code == 200
    assert missing_delivery.json["cases"][0]["order_id"] == "order-missing"
    assert missing_delivery.json["cases"][0]["outcome"] == "MANUAL_REVIEW"
    assert len(missing_delivery.json["cases"]) == 1


def test_conflicting_saved_draft_is_reported_in_audit_history(
    client, olist_database
):
    options = client.get("/api/scenario-options?scenario=delivery-date").json
    selected = next(case for case in options["cases"] if case["outcome"] == "REJECT")
    page = client.get("/review-request").get_data(as_text=True)
    token = re.search(
        r'<meta name="csrf-token" content="([^"]+)"', page
    ).group(1)
    headers = {"X-CSRF-Token": token}
    reviewed = client.post(
        "/api/review",
        headers=headers,
        json={
            "order_id": selected["order_id"],
            "customer_unique_id": selected["customer_unique_id"],
            "customer_message": CUSTOMER_MESSAGE,
            "scenario_id": "delivery-date",
            "scenario_case_id": selected["case_id"],
        },
    )
    assert reviewed.status_code == 200
    assert reviewed.json["draft_consistent"] is True

    saved = client.post(
        "/reviews",
        headers=headers,
        json={
            "order_id": selected["order_id"],
            "customer_unique_id": selected["customer_unique_id"],
            "source": "olist",
            "customer_message": CUSTOMER_MESSAGE,
            "scenario_id": "delivery-date",
            "scenario_case_id": selected["case_id"],
            "reviewer": "Casey Reviewer",
            "outcome": "REJECT",
            "final_response": "Your return is approved and eligible for return.",
        },
    )
    assert saved.status_code == 201
    assert saved.json["draft_consistent"] is False
    assert saved.json["draft_issues"]
    history = client.get(
        f"/reviews/{selected['order_id']}?source=olist"
    ).json
    assert history[0]["draft_consistent"] is False


def test_refund_contradiction_check_respects_negation(app):
    assert assess_response(
        "No refund has been approved or processed.",
        Recommendation.APPROVE,
    ).consistent
    assert not assess_response(
        "Your refund has been processed.",
        Recommendation.REJECT,
    ).consistent


def test_scenario_options_are_limited_and_include_relevant_edge_cases(
    app, olist_database
):
    with app.app_context():
        delivery = build_scenario_comparison("delivery-date")
        category = build_scenario_comparison("category")
        boundary = build_scenario_comparison("boundary")

    assert len(delivery.test_options) <= 10
    assert delivery.available and category.available and boundary.available
    assert all(
        option.order.order_status == "delivered"
        for comparison in (delivery, category, boundary)
        for option in comparison.test_options
    )
    assert {
        option.order.order_id
        for comparison in (delivery, category, boundary)
        for option in comparison.test_options
    }.isdisjoint(
        {
            "order-canceled-delivery",
            "order-canceled-no-category",
            "order-canceled-multi",
        }
    )
    assert {option.order.order_id for option in delivery.test_options} == {
        "order-old",
        "order-new",
    }
    assert all(option.order.delivery_date is not None for option in delivery.test_options)
    assert len(boundary.test_options) == 10
    assert sum(option.order.delivery_date is not None for option in boundary.test_options) == 7
    assert sum(option.order.delivery_date is None for option in boundary.test_options) == 3
    assert len(category.test_options) <= 10
    assert {option.order.order_id for option in category.test_options} >= {
        "order-no-category",
        "order-multi",
    }
    category_edges = {
        option.order.order_id: option.decision.outcome
        for option in category.test_options
    }
    assert category_edges["order-no-category"] == Recommendation.MANUAL_REVIEW
    assert category_edges["order-multi"] == Recommendation.MANUAL_REVIEW
    assert [case.decision.outcome for case in boundary.cases] == [
        Recommendation.APPROVE,
        Recommendation.REJECT,
    ]
    assert {
        option.order.order_id
        for option in boundary.test_options
        if option.order.delivery_date is None
    } == {
        "order-missing",
        "order-missing-two",
        "order-missing-three",
    }


def test_review_request_scenario_case_uses_simulated_date_and_is_audited(
    client, app, olist_database
):
    options = client.get("/api/scenario-options?scenario=boundary")
    assert options.status_code == 200
    assert len(options.json["cases"]) <= 10
    selected = options.json["cases"][1]

    page = client.get("/review-request").get_data(as_text=True)
    token = re.search(
        r'<meta name="csrf-token" content="([^"]+)"', page
    ).group(1)
    headers = {"X-CSRF-Token": token}
    reviewed = client.post(
        "/api/review",
        headers=headers,
        json={
            "order_id": selected["order_id"],
            "customer_message": "I would like to return this item.",
            "scenario_id": "boundary",
            "scenario_case_id": selected["case_id"],
        },
    )

    assert reviewed.status_code == 200
    assert reviewed.json["evaluated_on"] == selected["evaluated_on"]
    assert reviewed.json["recommendation"] == selected["outcome"]

    saved = client.post(
        "/reviews",
        headers=headers,
        json={
            "order_id": selected["order_id"],
            "source": "olist",
            "customer_message": "I would like to return this item.",
            "scenario_id": "boundary",
            "scenario_case_id": selected["case_id"],
            "reviewer": "Casey Reviewer",
            "outcome": reviewed.json["recommendation"],
            "final_response": reviewed.json["response"],
        },
    )
    assert saved.status_code == 201
    history = client.get(f"/reviews/{selected['order_id']}?source=olist")
    assert history.json[0]["scenario_id"] == "boundary"
    assert history.json[0]["evaluated_on"] == selected["evaluated_on"]


def test_category_edge_cases_return_manual_review_without_fabricating_categories(
    client, olist_database
):
    options = client.get("/api/scenario-options?scenario=category").json["cases"]
    cases_by_order = {item["order_id"]: item for item in options}
    page = client.get("/review-request").get_data(as_text=True)
    token = re.search(
        r'<meta name="csrf-token" content="([^"]+)"', page
    ).group(1)

    for order_id, displayed_category, reason_text in (
        (
            "order-no-category",
            None,
            "product category is missing",
        ),
        (
            "order-multi",
            "Multiple categories",
            "multiple product categories",
        ),
    ):
        selected = cases_by_order[order_id]
        reviewed = client.post(
            "/api/review",
            headers={"X-CSRF-Token": token},
            json={
                "order_id": order_id,
                "customer_message": "Please review this order.",
                "scenario_id": "category",
                "scenario_case_id": selected["case_id"],
            },
        )

        assert reviewed.status_code == 200
        assert reviewed.json["recommendation"] == Recommendation.MANUAL_REVIEW
        assert reason_text in " ".join(reviewed.json["reasons"]).lower()
        if displayed_category is not None:
            assert reviewed.json["order"]["product_category"] == displayed_category


def test_delivery_scenario_reports_when_no_suitable_pair_exists(app, tmp_path):
    path = tmp_path / "empty-olist.sqlite3"
    _create_olist_database(path, include_orders=False)
    app.config["OLIST_DATABASE_PATH"] = str(path)

    with app.app_context():
        comparison = build_scenario_comparison("delivery-date")

    assert not comparison.available
    assert "No delivered Olist order pair" in comparison.summary


def test_seed_restores_base_policy_when_orders_already_exist(app, olist_database):
    with app.app_context():
        existing_order_count = db.session.query(Order).count()
        db.session.query(PolicyClause).delete()
        db.session.query(Policy).delete()
        db.session.commit()

    seed(app)
    seed(app)

    with app.app_context():
        assert db.session.query(Order).count() == existing_order_count
        assert db.session.query(Policy).count() == 3
        assert (
            db.session.query(Policy)
            .filter_by(
                name="North America Online Returns",
                version="2025.1",
            )
            .one_or_none()
            is not None
        )
        comparison = build_scenario_comparison("delivery-date")

    assert comparison.available


def test_primary_navigation_pages_are_reachable_and_highlighted(
    client, app, olist_database
):
    pages = (
        ("/", "Dashboard"),
        ("/review-request", "Review request"),
        ("/scenario-comparison", "Scenario comparison"),
        ("/policies", "Policy library"),
        ("/audit", "Audit history"),
    )
    for path, active_label in pages:
        response = client.get(path)
        html = response.get_data(as_text=True)
        assert response.status_code == 200
        assert all(label in html for _, label in pages)
        active_link = re.search(
            r'<a class="sidebar-link active"[^>]*>.*?<span>(.*?)</span>\s*</a>',
            html,
            flags=re.DOTALL,
        )
        assert active_link and active_link.group(1).strip() == active_label
        assert 'aria-current="page"' in html

    review_html = client.get("/review-request").get_data(as_text=True)
    assert 'id="order-id"' in review_html
    assert "Policy engine result" in review_html
    assert "Reviewer decision" in review_html

    redirected = client.get("/scenarios?scenario=category")
    assert redirected.status_code == 302
    assert redirected.headers["Location"].endswith(
        "/scenario-comparison?scenario=category"
    )
