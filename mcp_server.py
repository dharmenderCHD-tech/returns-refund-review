"""Standalone MCP adapter over the application's shared business services."""

from decimal import Decimal

from mcp.server.fastmcp import FastMCP

from app import create_app
from app.services.eligibility_service import evaluate_return as evaluate_order_return
from app.services.order_service import get_order as service_get_order
from app.services.policy_service import search_policy_clauses, select_policy

mcp = FastMCP("returns-refund-review")
app = create_app()


@mcp.tool()
def get_order(order_id: str) -> dict:
    """Get one order and its stored facts by order ID."""
    with app.app_context():
        order = service_get_order(order_id.strip().upper())
        if order is None:
            return {"error": "Order was not found."}
        return {
            "order_id": order.order_id,
            "customer_name": order.customer_name,
            "product_name": order.product_name,
            "product_category": order.product_category,
            "purchase_date": order.purchase_date.isoformat(),
            "delivery_date": order.delivery_date.isoformat() if order.delivery_date else None,
            "region": order.region,
            "channel": order.channel,
            "item_condition": order.item_condition,
            "evidence_received": order.evidence_received,
            "order_total": str(Decimal(order.order_total)),
        }


@mcp.tool()
def search_policy(order_id: str, query: str) -> dict:
    """Select the applicable order policy and find matching supporting clauses."""
    with app.app_context():
        order = service_get_order(order_id.strip().upper())
        if order is None:
            return {"error": "Order was not found."}
        selection = select_policy(order)
        if selection.policy is None:
            return {
                "status": selection.status,
                "message": selection.message,
                "clauses": [],
            }
        clauses = search_policy_clauses(selection.policy, order, query)
        return {
            "status": selection.status,
            "message": selection.message,
            "policy": {
                "name": selection.policy.name,
                "version": selection.policy.version,
                "region": selection.policy.region,
                "channel": selection.policy.channel,
            },
            "clauses": clauses,
        }


@mcp.tool(name="evaluate_return")
def evaluate_return(order_id: str) -> dict:
    """Evaluate an order using deterministic policy rules; the LLM is not consulted."""
    with app.app_context():
        order = service_get_order(order_id.strip().upper())
        if order is None:
            return {"error": "Order was not found."}
        selection = select_policy(order)
        decision = evaluate_order_return(order, selection)
        return {
            "recommendation": decision.outcome.value,
            "reasons": list(decision.reasons),
            "policy_status": selection.status,
            "policy": (
                {
                    "name": selection.policy.name,
                    "version": selection.policy.version,
                }
                if selection.policy
                else None
            ),
        }


if __name__ == "__main__":
    mcp.run()
