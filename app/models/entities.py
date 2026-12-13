from datetime import date, datetime, timezone

from app.extensions import db


class Order(db.Model):
    __tablename__ = "orders"

    order_id = db.Column(db.String(40), primary_key=True)
    customer_name = db.Column(db.String(120), nullable=False)
    product_name = db.Column(db.String(160), nullable=False)
    product_category = db.Column(db.String(80), nullable=False)
    purchase_date = db.Column(db.Date, nullable=False)
    delivery_date = db.Column(db.Date)
    region = db.Column(db.String(40), nullable=False)
    channel = db.Column(db.String(40), nullable=False)
    item_condition = db.Column(db.String(40), nullable=False, default="unopened")
    evidence_received = db.Column(db.Boolean, nullable=False, default=False)
    order_total = db.Column(db.Numeric(10, 2), nullable=False)


class Policy(db.Model):
    __tablename__ = "policies"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    version = db.Column(db.String(30), nullable=False)
    region = db.Column(db.String(40), nullable=False)
    channel = db.Column(db.String(40), nullable=False)
    effective_from = db.Column(db.Date, nullable=False)
    effective_to = db.Column(db.Date)
    return_window_days = db.Column(db.Integer, nullable=False)
    excluded_categories = db.Column(db.JSON, nullable=False, default=list)
    evidence_required_categories = db.Column(db.JSON, nullable=False, default=list)
    active = db.Column(db.Boolean, nullable=False, default=True)
    clauses = db.relationship(
        "PolicyClause", back_populates="policy", cascade="all, delete-orphan"
    )


class PolicyClause(db.Model):
    __tablename__ = "policy_clauses"

    id = db.Column(db.Integer, primary_key=True)
    policy_id = db.Column(db.Integer, db.ForeignKey("policies.id"), nullable=False)
    clause_key = db.Column(db.String(60), nullable=False)
    title = db.Column(db.String(160), nullable=False)
    body = db.Column(db.Text, nullable=False)
    category = db.Column(db.String(80))
    policy = db.relationship("Policy", back_populates="clauses")


class AuditRecord(db.Model):
    __tablename__ = "audit_records"

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.String(40), db.ForeignKey("orders.order_id"), nullable=False)
    policy_id = db.Column(db.Integer, db.ForeignKey("policies.id"))
    customer_message = db.Column(db.Text, nullable=False)
    recommendation = db.Column(db.String(30), nullable=False)
    outcome = db.Column(db.String(30), nullable=False)
    reasons = db.Column(db.JSON, nullable=False, default=list)
    reviewer = db.Column(db.String(120), nullable=False)
    override_reason = db.Column(db.Text)
    final_response = db.Column(db.Text, nullable=False)
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )

    order = db.relationship("Order")
    policy = db.relationship("Policy")

    @property
    def source(self) -> str:
        return "demo"


class OlistAuditRecord(db.Model):
    __tablename__ = "olist_audit_records"

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.String(40), nullable=False, index=True)
    scenario_id = db.Column(db.String(40))
    evaluated_on = db.Column(db.Date)
    policy_name = db.Column(db.String(120))
    policy_version = db.Column(db.String(30))
    policy_snapshot = db.Column(db.JSON, nullable=False, default=dict)
    customer_message = db.Column(db.Text, nullable=False)
    recommendation = db.Column(db.String(30), nullable=False)
    outcome = db.Column(db.String(30), nullable=False)
    reasons = db.Column(db.JSON, nullable=False, default=list)
    reviewer = db.Column(db.String(120), nullable=False)
    override_reason = db.Column(db.Text)
    final_response = db.Column(db.Text, nullable=False)
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )

    @property
    def source(self) -> str:
        return "olist"


class ReviewRequest(db.Model):
    __tablename__ = "review_requests"

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.String(40), nullable=False, index=True)
    source = db.Column(db.String(10), nullable=False)
    customer_label = db.Column(db.String(160))
    product_category = db.Column(db.String(80))
    customer_message = db.Column(db.Text, nullable=False)
    scenario_id = db.Column(db.String(40))
    scenario_case_id = db.Column(db.String(80))
    customer_unique_id = db.Column(db.String(64))
    evaluated_on = db.Column(db.Date, nullable=False)
    order_snapshot = db.Column(db.JSON, nullable=False, default=dict)
    policy_id = db.Column(db.Integer, db.ForeignKey("policies.id"))
    policy_name = db.Column(db.String(120))
    policy_version = db.Column(db.String(30))
    policy_snapshot = db.Column(db.JSON, nullable=False, default=dict)
    policy_status = db.Column(db.String(24), nullable=False)
    policy_message = db.Column(db.Text, nullable=False)
    clauses = db.Column(db.JSON, nullable=False, default=list)
    recommendation = db.Column(db.String(30), nullable=False)
    reasons = db.Column(db.JSON, nullable=False, default=list)
    draft_response = db.Column(db.Text, nullable=False)
    response_source = db.Column(db.String(30), nullable=False)
    response_warning = db.Column(db.Text)
    simulation_notice = db.Column(db.Text)
    status = db.Column(db.String(24), nullable=False, default="awaiting_review", index=True)
    outcome = db.Column(db.String(30))
    reviewer = db.Column(db.String(120))
    override_reason = db.Column(db.Text)
    final_response = db.Column(db.Text)
    audit_record_id = db.Column(db.Integer)
    audit_record_source = db.Column(db.String(10))
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    completed_at = db.Column(db.DateTime(timezone=True))

    events = db.relationship(
        "ReviewRequestEvent",
        back_populates="review_request",
        cascade="all, delete-orphan",
        order_by="ReviewRequestEvent.created_at, ReviewRequestEvent.id",
    )


class ReviewRequestEvent(db.Model):
    __tablename__ = "review_request_events"

    id = db.Column(db.Integer, primary_key=True)
    review_request_id = db.Column(
        db.Integer, db.ForeignKey("review_requests.id"), nullable=False, index=True
    )
    event_type = db.Column(db.String(40), nullable=False)
    actor = db.Column(db.String(120))
    details = db.Column(db.JSON, nullable=False, default=dict)
    created_at = db.Column(
        db.DateTime(timezone=True), nullable=False, default=lambda: datetime.now(timezone.utc)
    )

    review_request = db.relationship("ReviewRequest", back_populates="events")
