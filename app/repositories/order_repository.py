from app.extensions import db
from app.models import Order


def get_order(order_id: str) -> Order | None:
    return db.session.get(Order, order_id)
