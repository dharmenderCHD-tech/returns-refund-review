import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Protocol

from sqlalchemy import text

from app.extensions import db
from app.models import Order, Policy
from app.repositories.policy_repository import find_applicable_policies


class PolicyOrder(Protocol):
    purchase_date: date
    region: str | None
    channel: str | None
    product_category: str | None


@dataclass(frozen=True)
class PolicySelection:
    policy: Policy | None
    status: str
    message: str
    conflicting_policies: tuple[Policy, ...] = ()


def select_policy(order: Order) -> PolicySelection:
    matches = find_applicable_policies(order.purchase_date, order.region, order.channel)
    return select_policy_from_matches(order, matches)


def select_policy_from_candidates(
    order: PolicyOrder, candidates: tuple[Policy, ...] | list[Policy]
) -> PolicySelection:
    matches = [
        policy
        for policy in candidates
        if policy.active
        and policy.effective_from <= order.purchase_date
        and (policy.effective_to is None or policy.effective_to >= order.purchase_date)
        and policy.region in {order.region, "ALL"}
        and policy.channel in {order.channel, "ALL"}
    ]
    return select_policy_from_matches(order, matches)


def select_policy_from_matches(
    order: PolicyOrder, matches: tuple[Policy, ...] | list[Policy]
) -> PolicySelection:
    if not matches:
        return PolicySelection(None, "missing", "No policy matches the order facts.")

    def specificity(policy: Policy) -> int:
        return int(policy.region == order.region) + int(policy.channel == order.channel)

    best_specificity = max(specificity(policy) for policy in matches)
    best_matches = tuple(
        policy for policy in matches if specificity(policy) == best_specificity
    )
    if len(best_matches) != 1:
        versions = ", ".join(sorted(f"{item.name} v{item.version}" for item in best_matches))
        return PolicySelection(
            None,
            "conflict",
            f"Multiple equally applicable policies matched: {versions}.",
            best_matches,
        )
    return PolicySelection(best_matches[0], "selected", "Applicable policy selected.")


def search_policy_clauses(
    policy: Policy, order: PolicyOrder, customer_message: str, limit: int = 6
) -> list[dict[str, Any]]:
    if not order.product_category:
        return []
    if policy.id is None:
        category = order.product_category.lower()
        return [
            {
                "id": clause.id,
                "clause_key": clause.clause_key,
                "title": clause.title,
                "body": clause.body,
                "category": clause.category,
            }
            for clause in policy.clauses
            if clause.category is None or clause.category.lower() == category
        ][:limit]

    terms = re.findall(r"[a-zA-Z0-9]+", f"{customer_message} {order.product_category}")
    match_query = " OR ".join(f'"{term}"' for term in dict.fromkeys(terms[:24]))
    category = order.product_category.lower()

    if match_query:
        statement = text(
            """
            SELECT c.id, c.clause_key, c.title, c.body, c.category
            FROM policy_clause_fts
            JOIN policy_clauses AS c ON c.id = policy_clause_fts.rowid
            WHERE policy_clause_fts MATCH :match_query
              AND c.policy_id = :policy_id
              AND (c.category IS NULL OR lower(c.category) = :category)
            ORDER BY bm25(policy_clause_fts), c.id
            LIMIT :limit
            """
        )
        results = db.session.execute(
            statement,
            {
                "match_query": match_query,
                "policy_id": policy.id,
                "category": category,
                "limit": limit,
            },
        ).mappings()
        clauses = [dict(row) for row in results]
        if clauses:
            return clauses

    statement = text(
        """
        SELECT id, clause_key, title, body, category
        FROM policy_clauses
        WHERE policy_id = :policy_id
          AND (category IS NULL OR lower(category) = :category)
        ORDER BY id
        LIMIT :limit
        """
    )
    results = db.session.execute(
        statement,
        {"policy_id": policy.id, "category": category, "limit": limit},
    ).mappings()
    return [dict(row) for row in results]


def list_policies() -> list[Policy]:
    return list(
        Policy.query.order_by(Policy.effective_from.desc(), Policy.id.desc()).all()
    )
