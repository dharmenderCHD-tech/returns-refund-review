from app.models import Order
from app.repositories.order_repository import get_order as repository_get_order


def get_order(order_id: str) -> Order | None:
    return repository_get_order(order_id.strip())
