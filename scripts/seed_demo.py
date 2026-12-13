from datetime import date

from app import create_app
from app.extensions import db
from app.models import Order, Policy, PolicyClause


def seed(app=None) -> None:
    app = app or create_app()
    with app.app_context():
        existing_policy_versions = {
            (name, version)
            for name, version in db.session.query(Policy.name, Policy.version).all()
        }
        existing_order_ids = {
            order_id for (order_id,) in db.session.query(Order.order_id).all()
        }

        policies = [
            Policy(
                name="North America Online Returns",
                version="2025.1",
                region="NA",
                channel="online",
                effective_from=date(2025, 1, 1),
                effective_to=date(2025, 12, 31),
                return_window_days=30,
                excluded_categories=["digital"],
                evidence_required_categories=["damaged"],
                clauses=[
                    PolicyClause(
                        clause_key="window",
                        title="Return window",
                        body="Eligible items may be returned within 30 calendar days of delivery.",
                    ),
                    PolicyClause(
                        clause_key="condition",
                        title="Item condition",
                        body="Items must be unused and in their original packaging unless they arrived damaged.",
                    ),
                    PolicyClause(
                        clause_key="damaged-evidence",
                        title="Damaged item evidence",
                        body="For damaged items, provide a photo of the item and its packaging before a return can be authorized.",
                        category="damaged",
                    ),
                    PolicyClause(
                        clause_key="digital",
                        title="Excluded products",
                        body="Digital products are not eligible for return under this policy.",
                        category="digital",
                    ),
                ],
            ),
            Policy(
                name="North America Online Returns",
                version="2026.1",
                region="NA",
                channel="online",
                effective_from=date(2026, 1, 1),
                return_window_days=45,
                excluded_categories=["digital"],
                evidence_required_categories=["damaged"],
                clauses=[
                    PolicyClause(
                        clause_key="window",
                        title="Return window",
                        body="Eligible items may be returned within 45 calendar days of delivery.",
                    ),
                    PolicyClause(
                        clause_key="condition",
                        title="Item condition",
                        body="Items must be unused and in their original packaging unless they arrived damaged.",
                    ),
                    PolicyClause(
                        clause_key="damaged-evidence",
                        title="Damaged item evidence",
                        body="For damaged items, provide a photo of the item and its packaging before a return can be authorized.",
                        category="damaged",
                    ),
                    PolicyClause(
                        clause_key="digital",
                        title="Excluded products",
                        body="Digital products are not eligible for return under this policy.",
                        category="digital",
                    ),
                ],
            ),
            Policy(
                name="North America Retail Returns",
                version="2026.1",
                region="NA",
                channel="retail",
                effective_from=date(2026, 1, 1),
                return_window_days=30,
                excluded_categories=["digital"],
                evidence_required_categories=["damaged"],
                clauses=[
                    PolicyClause(
                        clause_key="window",
                        title="Return window",
                        body="Eligible store purchases may be returned within 30 calendar days of delivery.",
                    )
                ],
            ),
        ]
        orders = [
            Order(
                order_id="DEMO-1001",
                customer_name="Alex Morgan",
                product_name="Wireless Headphones",
                product_category="electronics",
                purchase_date=date(2026, 11, 18),
                delivery_date=date(2026, 11, 20),
                region="NA",
                channel="online",
                item_condition="unopened",
                evidence_received=False,
                order_total=89.99,
            ),
            Order(
                order_id="DEMO-1002",
                customer_name="Sam Taylor",
                product_name="Ceramic Mug Set",
                product_category="damaged",
                purchase_date=date(2026, 11, 20),
                delivery_date=date(2026, 11, 22),
                region="NA",
                channel="online",
                item_condition="damaged",
                evidence_received=False,
                order_total=34.50,
            ),
            Order(
                order_id="DEMO-1003",
                customer_name="Jamie Lee",
                product_name="Downloadable Planner",
                product_category="digital",
                purchase_date=date(2026, 11, 23),
                delivery_date=date(2026, 11, 24),
                region="NA",
                channel="online",
                item_condition="unused",
                evidence_received=False,
                order_total=12.00,
            ),
            Order(
                order_id="DEMO-1004",
                customer_name="Riley Chen",
                product_name="Cotton Throw",
                product_category="home",
                purchase_date=date(2026, 11, 25),
                delivery_date=None,
                region="NA",
                channel="online",
                item_condition="unopened",
                evidence_received=False,
                order_total=54.00,
            ),
        ]
        db.session.add_all(
            policy
            for policy in policies
            if (policy.name, policy.version) not in existing_policy_versions
        )
        db.session.add_all(
            order for order in orders if order.order_id not in existing_order_ids
        )
        db.session.commit()


if __name__ == "__main__":
    seed()
