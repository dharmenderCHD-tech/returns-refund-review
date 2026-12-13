from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import cast, or_, String
from app.extensions import db
from app.models import AuditRecord, OlistAuditRecord, ReviewRequest
from app.services.eligibility_service import EligibilityDecision
from app.services.policy_service import PolicySelection


def record_review(
    *,
    order_id: str,
    customer_message: str,
    decision: EligibilityDecision,
    outcome: str,
    reviewer: str,
    override_reason: str | None,
    final_response: str,
    selection: PolicySelection,
    commit: bool = True,
) -> AuditRecord:
    record = AuditRecord(
        order_id=order_id,
        policy_id=selection.policy.id if selection.policy else None,
        customer_message=customer_message,
        recommendation=decision.outcome.value,
        outcome=outcome,
        reasons=list(decision.reasons),
        reviewer=reviewer,
        override_reason=override_reason,
        final_response=final_response,
    )
    db.session.add(record)
    if commit:
        db.session.commit()
    return record


def record_olist_review(
    *,
    order_id: str,
    customer_message: str,
    decision: EligibilityDecision,
    outcome: str,
    reviewer: str,
    override_reason: str | None,
    final_response: str,
    selection: PolicySelection,
    scenario_id: str | None,
    evaluated_on: date,
    policy_name: str | None = None,
    policy_version: str | None = None,
    commit: bool = True,
) -> OlistAuditRecord:
    record = OlistAuditRecord(
        order_id=order_id,
        scenario_id=scenario_id,
        evaluated_on=evaluated_on,
        policy_name=(
            policy_name
            if policy_name is not None
            else selection.policy.name if selection.policy else None
        ),
        policy_version=(
            policy_version
            if policy_version is not None
            else selection.policy.version if selection.policy else None
        ),
        customer_message=customer_message,
        recommendation=decision.outcome.value,
        outcome=outcome,
        reasons=list(decision.reasons),
        reviewer=reviewer,
        override_reason=override_reason,
        final_response=final_response,
    )
    db.session.add(record)
    if commit:
        db.session.commit()
    return record


def get_review_history(
    order_id: str, source: str = "demo"
) -> list[AuditRecord | OlistAuditRecord]:
    model = OlistAuditRecord if source == "olist" else AuditRecord
    return list(
        model.query.filter_by(order_id=order_id)
        .order_by(model.created_at.desc(), model.id.desc())
        .all()
    )


def get_recent_review_history(
    limit: int = 100,
) -> list[AuditRecord | OlistAuditRecord]:
    if limit < 1:
        raise ValueError("Review history limit must be at least one.")
    records = (
        AuditRecord.query.order_by(AuditRecord.created_at.desc(), AuditRecord.id.desc())
        .limit(limit)
        .all()
    )
    records.extend(
        OlistAuditRecord.query.order_by(
            OlistAuditRecord.created_at.desc(), OlistAuditRecord.id.desc()
        )
        .limit(limit)
        .all()
    )
    return sorted(
        records, key=lambda record: (record.created_at, record.id), reverse=True
    )[:limit]


@dataclass(frozen=True)
class AuditHistoryPage:
    records: list[AuditRecord | OlistAuditRecord]
    selected: AuditRecord | OlistAuditRecord | None
    request_events: list
    reviewers: list[str]
    total: int
    page: int
    pages: int


def get_filtered_review_history(
    *,
    query: str = "",
    period: str = "7d",
    reviewer: str = "",
    decision: str = "",
    page: int = 1,
    per_page: int = 7,
    selected_id: int | None = None,
    selected_source: str = "demo",
) -> AuditHistoryPage:
    if period not in {"7d", "30d", "90d", "all"}:
        raise ValueError("Unsupported audit history period.")
    if page < 1 or per_page < 1:
        raise ValueError("Audit history page and page size must be positive.")
    if selected_source not in {"demo", "olist"}:
        raise ValueError("Unsupported audit record source.")

    start = (
        datetime.now(timezone.utc) - timedelta(days=int(period[:-1]))
        if period != "all"
        else None
    )
    records: list[AuditRecord | OlistAuditRecord] = []
    reviewers: set[str] = set()
    for model in (AuditRecord, OlistAuditRecord):
        statement = model.query
        if start is not None:
            statement = statement.filter(model.created_at >= start)
        if reviewer:
            statement = statement.filter(model.reviewer == reviewer)
        if decision:
            statement = statement.filter(model.outcome == decision)
        if query:
            pattern = f"%{query}%"
            statement = statement.filter(
                or_(
                    model.order_id.ilike(pattern),
                    cast(model.id, String).ilike(pattern),
                    model.reviewer.ilike(pattern),
                )
            )
        records.extend(statement.all())
        reviewers.update(
            name
            for (name,) in db.session.query(model.reviewer).distinct().all()
            if name
        )

    records.sort(
        key=lambda item: (item.created_at, item.id, item.source), reverse=True
    )
    total = len(records)
    pages = max(1, (total + per_page - 1) // per_page)
    page = min(page, pages)
    page_records = records[(page - 1) * per_page : page * per_page]
    selected = next(
        (
            item
            for item in page_records
            if selected_id is not None
            and item.id == selected_id
            and item.source == selected_source
        ),
        page_records[0] if page_records else None,
    )
    request_events = []
    if selected:
        request_record = ReviewRequest.query.filter_by(
            audit_record_id=selected.id, audit_record_source=selected.source
        ).first()
        if request_record:
            request_events = list(request_record.events)

    return AuditHistoryPage(
        records=page_records,
        selected=selected,
        request_events=request_events,
        reviewers=sorted(reviewers, key=str.casefold),
        total=total,
        page=page,
        pages=pages,
    )
