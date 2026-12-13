import math
from datetime import date, datetime, timedelta, timezone
from statistics import median

from app.models import AuditRecord, OlistAuditRecord, ReviewRequest


PERIODS = {"7d": 7, "30d": 30, "90d": 90}
def _period_start(period: str, now: datetime) -> datetime | None:
    if period == "all":
        return None
    if period not in PERIODS:
        raise ValueError("Unsupported dashboard period.")
    return now - timedelta(days=PERIODS[period])


def get_dashboard_data(
    *, period: str = "7d", queue_page: int = 1, queue_all: bool = False
) -> dict:
    if queue_page < 1:
        raise ValueError("Queue page must be positive.")
    now = datetime.now(timezone.utc)
    start = _period_start(period, now)
    audits = []
    for model in (AuditRecord, OlistAuditRecord):
        statement = model.query
        if start is not None:
            statement = statement.filter(model.created_at >= start)
        audits.extend(statement.all())

    completed_requests = ReviewRequest.query.filter_by(status="completed")
    if start is not None:
        completed_requests = completed_requests.filter(
            ReviewRequest.completed_at >= start
        )
    durations = [
        max(0.0, (item.completed_at - item.created_at).total_seconds())
        for item in completed_requests.all()
        if item.completed_at and item.created_at
    ]

    queue_query = ReviewRequest.query.filter_by(status="awaiting_review")
    queue_count = queue_query.count()
    per_page = 20 if queue_all else 10
    queue_pages = max(1, math.ceil(queue_count / per_page))
    queue_page = min(queue_page, queue_pages)
    queue = (
        queue_query.order_by(ReviewRequest.created_at.desc(), ReviewRequest.id.desc())
        .offset((queue_page - 1) * per_page)
        .limit(per_page)
        .all()
    )

    overridden = sum(item.outcome != item.recommendation for item in audits)
    approved = sum(
        item.outcome == "APPROVE" and item.outcome == item.recommendation
        for item in audits
    )
    not_approved = len(audits) - overridden - approved
    outcomes = {
        "approved": approved,
        "not_approved": not_approved,
        "overridden": overridden,
    }
    median_seconds = median(durations) if durations else None
    override_rate = (100 * overridden / len(audits)) if audits else 0

    chart_start = start.date() if start else (
        min((item.created_at.date() for item in audits), default=now.date())
    )
    total_days = max(1, (now.date() - chart_start).days + 1)
    bucket_width = max(1, math.ceil(total_days / 7))
    volume = [
        {
            "label": (chart_start + timedelta(days=index * bucket_width)).strftime(
                "%d %b"
            ),
            "completed": 0,
            "approved": 0,
            "not_approved": 0,
            "overridden": 0,
        }
        for index in range(7)
    ]
    for item in audits:
        index = min(6, max(0, (item.created_at.date() - chart_start).days // bucket_width))
        volume[index]["completed"] += 1
        if item.outcome != item.recommendation:
            volume[index]["overridden"] += 1
        elif item.outcome == "APPROVE":
            volume[index]["approved"] += 1
        else:
            volume[index]["not_approved"] += 1

    return {
        "period": period,
        "period_start": start.date() if start else None,
        "awaiting_count": queue_count,
        "completed_count": len(audits),
        "median_review_seconds": median_seconds,
        "override_rate": override_rate,
        "override_count": overridden,
        "outcomes": outcomes,
        "volume": volume,
        "queue": queue,
        "queue_count": queue_count,
        "queue_page": queue_page,
        "queue_pages": queue_pages,
        "queue_all": queue_all,
        "now": now,
    }
