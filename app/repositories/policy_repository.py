from datetime import date

from sqlalchemy import select

from app.extensions import db
from app.models import Policy


def find_applicable_policies(
    purchase_date: date, region: str, channel: str
) -> list[Policy]:
    statement = select(Policy).where(
        Policy.active.is_(True),
        Policy.effective_from <= purchase_date,
        (Policy.effective_to.is_(None) | (Policy.effective_to >= purchase_date)),
        Policy.region.in_([region, "ALL"]),
        Policy.channel.in_([channel, "ALL"]),
    )
    return list(db.session.scalars(statement))
