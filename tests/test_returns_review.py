import sqlite3
import re
from datetime import date, timedelta
from types import SimpleNamespace

import openai

from app import create_app
from app.extensions import db
from app.models import AuditRecord, Order, Policy, ReviewRequest
from app.services.eligibility_service import (
    EligibilityDecision,
    Recommendation,
    evaluate_return,
)
from app.services.policy_service import (
    search_policy_clauses,
    select_policy,
)
from app.services.response_service import draft_customer_response


def _order(order_id: str) -> Order:
    return db.session.get(Order, order_id)


def test_app_adds_scenario_fields_to_existing_olist_audit_table(tmp_path):
    database_path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            CREATE TABLE olist_audit_records (
                id INTEGER PRIMARY KEY,
                order_id VARCHAR(40) NOT NULL,
                policy_name VARCHAR(120),
                policy_version VARCHAR(30),
                customer_message TEXT NOT NULL,
                recommendation VARCHAR(30) NOT NULL,
                outcome VARCHAR(30) NOT NULL,
                reasons JSON NOT NULL,
                reviewer VARCHAR(120) NOT NULL,
                override_reason TEXT,
                final_response TEXT NOT NULL,
                created_at DATETIME NOT NULL
            )
            """
        )

    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "migration-test",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{database_path}",
        }
    )
    with app.app_context():
        columns = {
            row[1]
            for row in db.session.connection().exec_driver_sql(
                "PRAGMA table_info(olist_audit_records)"
            )
        }

    assert {"scenario_id", "evaluated_on", "policy_snapshot"} <= columns


def test_app_adds_policy_snapshot_to_existing_review_request_table(tmp_path):
    database_path = tmp_path / "legacy-review-requests.sqlite3"
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "CREATE TABLE review_requests (id INTEGER PRIMARY KEY)"
        )

    app = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "migration-test",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{database_path}",
        }
    )
    with app.app_context():
        columns = {
            row[1]
            for row in db.session.connection().exec_driver_sql(
                "PRAGMA table_info(review_requests)"
            )
        }

    assert "policy_snapshot" in columns


def test_policy_version_is_selected_by_purchase_date(app):
    with app.app_context():
        order = _order("DEMO-1001")
        order.purchase_date = date(2025, 12, 15)
        db.session.commit()

        selection = select_policy(order)

        assert selection.status == "selected"
        assert selection.policy.version == "2025.1"

        order.purchase_date = date(2026, 11, 18)
        db.session.commit()
        assert select_policy(order).policy.version == "2026.1"


def test_return_window_includes_exact_boundary_and_rejects_next_day(app):
    with app.app_context():
        order = _order("DEMO-1001")
        selection = select_policy(order)

        at_boundary = evaluate_return(
            order, selection, order.delivery_date + timedelta(days=45)
        )
        after_boundary = evaluate_return(
            order, selection, order.delivery_date + timedelta(days=46)
        )

        assert at_boundary.outcome == Recommendation.APPROVE
        assert after_boundary.outcome == Recommendation.REJECT


def test_missing_delivery_date_requires_manual_review(app):
    with app.app_context():
        order = _order("DEMO-1004")
        result = evaluate_return(order, select_policy(order), date(2026, 12, 3))

        assert result.outcome == Recommendation.MANUAL_REVIEW
        assert "purchase date is not used" in result.reasons[0]


def test_excluded_category_is_rejected(app):
    with app.app_context():
        order = _order("DEMO-1003")
        result = evaluate_return(order, select_policy(order), date(2026, 12, 3))

        assert result.outcome == Recommendation.REJECT
        assert "excluded" in result.reasons[0]


def test_required_evidence_is_requested_when_missing(app):
    with app.app_context():
        order = _order("DEMO-1002")
        result = evaluate_return(order, select_policy(order), date(2026, 12, 3))

        assert result.outcome == Recommendation.REQUEST_EVIDENCE


def test_fts_retrieval_obeys_policy_and_category_filters(app):
    with app.app_context():
        order = _order("DEMO-1002")
        selection = select_policy(order)
        clauses = search_policy_clauses(
            selection.policy, order, "damaged item photo and packaging"
        )

        assert any(clause["clause_key"] == "damaged-evidence" for clause in clauses)
        assert all(clause["category"] in (None, "damaged") for clause in clauses)


def test_equally_specific_policy_matches_are_a_conflict(app):
    with app.app_context():
        db.session.add(
            Policy(
                name="Duplicate Online Returns",
                version="2026.duplicate",
                region="NA",
                channel="online",
                effective_from=date(2026, 1, 1),
                return_window_days=30,
                excluded_categories=[],
                evidence_required_categories=[],
            )
        )
        db.session.commit()
        selection = select_policy(_order("DEMO-1001"))

        assert selection.policy is None
        assert selection.status == "conflict"
        assert evaluate_return(
            _order("DEMO-1001"), selection, date(2026, 12, 3)
        ).outcome == Recommendation.MANUAL_REVIEW


def test_missing_policy_is_manual_review(app):
    with app.app_context():
        order = _order("DEMO-1001")
        order.region = "EU"
        db.session.commit()
        selection = select_policy(order)

        assert selection.status == "missing"
        assert evaluate_return(order, selection, date(2026, 12, 3)).outcome == Recommendation.MANUAL_REVIEW


def test_missing_api_key_uses_deterministic_template(app):
    with app.app_context():
        order = _order("DEMO-1001")
        selection = select_policy(order)
        decision = EligibilityDecision(Recommendation.APPROVE, ("Within policy window.",))

        draft = draft_customer_response(
            order, selection, decision, [], "Please return this.", None, "unused"
        )

        assert draft.source == "template"
        assert "No refund has been processed" in draft.text


def test_contradictory_llm_response_falls_back_to_template(app, monkeypatch):
    with app.app_context():
        order = _order("DEMO-1001")
        selection = select_policy(order)
        decision = EligibilityDecision(
            Recommendation.REJECT, ("Outside the return window.",)
        )

        class FakeClient:
            def __init__(self, api_key):
                self.chat = SimpleNamespace(
                    completions=SimpleNamespace(
                        create=lambda **kwargs: SimpleNamespace(
                            choices=[
                                SimpleNamespace(
                                    message=SimpleNamespace(
                                        content="Your return is approved and eligible for return."
                                    )
                                )
                            ]
                        )
                    )
                )

        monkeypatch.setattr(openai, "OpenAI", FakeClient)
        draft = draft_customer_response(
            order, selection, decision, [], "Please return this.", "test-key", "test"
        )

        assert draft.source == "template"
        assert "inconsistent with the deterministic decision" in draft.warning
        assert "cannot approve" in draft.text


def test_optimize_response_uses_configured_model_and_retains_safe_output(
    client, app, monkeypatch
):
    app.config.update(OPENAI_API_KEY="test-key", OPENAI_MODEL="test-model")
    page = client.get("/")
    token = re.search(
        r'<meta name="csrf-token" content="([^"]+)"', page.get_data(as_text=True)
    ).group(1)
    captured = {}

    class FakeClient:
        def __init__(self, api_key):
            assert api_key == "test-key"
            self.responses = SimpleNamespace(
                create=lambda **kwargs: (
                    captured.update(kwargs)
                    or SimpleNamespace(output_text="Hello, we reviewed your request.")
                )
            )

    monkeypatch.setattr(openai, "OpenAI", FakeClient)
    result = client.post(
        "/api/optimize-response",
        headers={"X-CSRF-Token": token},
        json={
            "response": "Hello we reviewed your request.",
            "recommendation": "APPROVE",
        },
    )

    assert result.status_code == 200
    assert result.json["response"] == "Hello, we reviewed your request."
    assert result.json["response_source"] == "openai"
    assert captured["model"] == "test-model"
    assert captured["input"][1]["content"] == "Hello we reviewed your request."


def test_review_override_requires_reason_and_persists_audit(client, app):
    page = client.get("/")
    token = re.search(
        r'<meta name="csrf-token" content="([^"]+)"', page.get_data(as_text=True)
    ).group(1)
    headers = {"X-CSRF-Token": token}
    review_response = client.post(
        "/api/review",
        headers=headers,
        json={
            "order_id": "DEMO-1001",
            "customer_message": "I would like to return my headphones.",
        },
    )
    assert review_response.status_code == 200
    recommendation = review_response.json["recommendation"]
    override = "REJECT" if recommendation != "REJECT" else "APPROVE"
    payload = {
        "order_id": "DEMO-1001",
        "customer_message": "I would like to return my headphones.",
        "reviewer": "Casey Reviewer",
        "outcome": override,
        "final_response": "We reviewed your request.",
    }

    missing_reason = client.post("/reviews", headers=headers, json=payload)
    assert missing_reason.status_code == 400
    payload["override_reason"] = "Verified condition does not meet the policy."
    saved = client.post("/reviews", headers=headers, json=payload)

    assert saved.status_code == 201
    with app.app_context():
        record = db.session.get(AuditRecord, saved.json["audit"]["id"])
        assert record.outcome == override
        assert record.recommendation == recommendation
        assert record.override_reason == payload["override_reason"]
        assert record.final_response == payload["final_response"]


def test_review_request_is_queued_then_completed_with_audit_events(client, app):
    page = client.get("/")
    token = re.search(
        r'<meta name="csrf-token" content="([^"]+)"', page.get_data(as_text=True)
    ).group(1)
    headers = {"X-CSRF-Token": token}
    evaluation = client.post(
        "/api/review",
        headers=headers,
        json={
            "order_id": "DEMO-1001",
            "customer_message": "I would like to return my headphones.",
        },
    )
    assert evaluation.status_code == 200
    request_id = evaluation.json["request_id"]
    assert evaluation.json["status"] == "awaiting_review"

    pending = client.get(f"/api/review-requests/{request_id}")
    assert pending.status_code == 200
    assert pending.json["customer_message"] == "I would like to return my headphones."
    assert pending.json["order"]["product_name"] == "Wireless Headphones"

    outcome = evaluation.json["recommendation"]
    saved = client.post(
        "/reviews",
        headers=headers,
        json={
            "review_request_id": request_id,
            "order_id": "DEMO-1001",
            "source": "demo",
            "customer_message": "I would like to return my headphones.",
            "reviewer": "Casey Reviewer",
            "outcome": outcome,
            "final_response": "We reviewed your request.",
        },
    )
    assert saved.status_code == 201

    with app.app_context():
        review_request = db.session.get(ReviewRequest, request_id)
        assert review_request.status == "completed"
        assert review_request.audit_record_id == saved.json["audit"]["id"]
        assert [event.event_type for event in review_request.events] == [
            "request_created",
            "policy_evaluated",
            "response_edited",
            "review_saved",
        ]

    duplicate = client.post(
        "/reviews",
        headers=headers,
        json={
            "review_request_id": request_id,
            "order_id": "DEMO-1001",
            "source": "demo",
            "customer_message": "I would like to return my headphones.",
            "reviewer": "Casey Reviewer",
            "outcome": outcome,
            "final_response": "We reviewed your request.",
        },
    )
    assert duplicate.status_code == 409
    audit = client.get("/audit?period=all&q=DEMO-1001")
    assert audit.status_code == 200
    assert "Decision trail" in audit.get_data(as_text=True)
    export = client.get("/audit/export?period=all&q=DEMO-1001")
    assert export.status_code == 200
    assert "Review ID,Source,Order ID" in export.get_data(as_text=True)


def test_pending_request_can_be_reevaluated_without_duplicate_queue_entry(client, app):
    page = client.get("/")
    token = re.search(
        r'<meta name="csrf-token" content="([^"]+)"', page.get_data(as_text=True)
    ).group(1)
    headers = {"X-CSRF-Token": token}
    initial = client.post(
        "/api/review",
        headers=headers,
        json={
            "order_id": "DEMO-1001",
            "customer_message": "The original message.",
        },
    )
    updated = client.post(
        "/api/review",
        headers=headers,
        json={
            "review_request_id": initial.json["request_id"],
            "order_id": "DEMO-1002",
            "customer_message": "The updated message.",
        },
    )
    assert updated.status_code == 200
    assert updated.json["request_id"] == initial.json["request_id"]
    with app.app_context():
        review_request = db.session.get(ReviewRequest, initial.json["request_id"])
        assert review_request.order_id == "DEMO-1002"
        assert review_request.customer_message == "The updated message."
        assert [event.event_type for event in review_request.events][-1] == "evaluation_updated"


def test_post_without_csrf_token_is_rejected(client):
    response = client.post("/api/review", json={"order_id": "DEMO-1001"})
    assert response.status_code == 400
