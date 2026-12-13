import argparse
import os
import sqlite3
import tempfile
from bisect import bisect_left
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from scripts.import_olist import DATASETS
from app.services.scenario_comparison_service import SCENARIO_TEST_CATEGORY

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCE = PROJECT_ROOT / "instance" / "olist.sqlite3"
DEFAULT_DATABASE = PROJECT_ROOT / "instance" / "olist_customer_scenarios.sqlite3"
SIMULATION_START = date(2016, 1, 1)
SIMULATION_END = date(2018, 12, 31)
MAX_ORDER_COUNT = 100
PREFERRED_SCENARIO_CUSTOMER = "fe81bb32c243a86b2f86fbf053fe6140"

ORDER_FACTS_QUERY = """
    SELECT
        o.order_id,
        o.order_purchase_timestamp,
        o.order_delivered_customer_date,
        c.customer_unique_id,
        c.customer_state,
        MIN(NULLIF(TRIM(p.product_category_name), '')) AS source_category,
        MIN(COALESCE(
            NULLIF(TRIM(t.product_category_name_english), ''),
            NULLIF(TRIM(p.product_category_name), '')
        )) AS product_category,
        COUNT(DISTINCT NULLIF(TRIM(p.product_category_name), ''))
            AS category_count
    FROM olist_orders_dataset AS o
    LEFT JOIN olist_customers_dataset AS c ON c.customer_id = o.customer_id
    LEFT JOIN olist_order_items_dataset AS i ON i.order_id = o.order_id
    LEFT JOIN olist_products_dataset AS p ON p.product_id = i.product_id
    LEFT JOIN product_category_name_translation AS t
        ON t.product_category_name = p.product_category_name
    WHERE o.order_status = 'delivered'
      AND substr(o.order_purchase_timestamp, 1, 10) BETWEEN ? AND ?
    GROUP BY o.order_id, o.order_purchase_timestamp,
             o.order_delivered_customer_date, c.customer_unique_id,
             c.customer_state
"""


@dataclass(frozen=True)
class OrderFact:
    order_id: str
    purchase_date: date
    delivery_date: date | None
    customer_unique_id: str | None
    customer_state: str | None
    source_category: str | None
    product_category: str | None
    category_count: int


def _read_date(value: str | None, *, order_id: str, field: str) -> date:
    if not value or len(value) < 10:
        raise ValueError(f"{field} is missing for delivered order {order_id}.")
    try:
        return date.fromisoformat(value[:10])
    except ValueError as error:
        raise ValueError(
            f"{field} is invalid for delivered order {order_id}: {value!r}."
        ) from error


def _read_order_facts(connection: sqlite3.Connection) -> list[OrderFact]:
    rows = connection.execute(
        ORDER_FACTS_QUERY,
        (SIMULATION_START.isoformat(), SIMULATION_END.isoformat()),
    ).fetchall()
    facts = []
    for row in rows:
        facts.append(
            OrderFact(
                order_id=row["order_id"],
                purchase_date=_read_date(
                    row["order_purchase_timestamp"],
                    order_id=row["order_id"],
                    field="order_purchase_timestamp",
                ),
                delivery_date=(
                    _read_date(
                        row["order_delivered_customer_date"],
                        order_id=row["order_id"],
                        field="order_delivered_customer_date",
                    )
                    if row["order_delivered_customer_date"]
                    and row["order_delivered_customer_date"].strip()
                    else None
                ),
                customer_unique_id=row["customer_unique_id"],
                customer_state=row["customer_state"],
                source_category=row["source_category"],
                product_category=row["product_category"],
                category_count=row["category_count"],
            )
        )
    return facts


def _delivery_comparison_pair(
    facts: list[OrderFact], return_window_days: int = 30
) -> tuple[OrderFact, OrderFact]:
    groups: dict[tuple[str | None, str | None, str], list[OrderFact]] = defaultdict(list)
    for fact in facts:
        if (
            fact.category_count == 1
            and fact.delivery_date
            and fact.source_category
            and fact.customer_unique_id
        ):
            groups[
                (
                    fact.customer_unique_id,
                    fact.customer_state,
                    fact.source_category,
                )
            ].append(fact)

    within_age = max(1, return_window_days // 2)
    minimum_gap = return_window_days - within_age + 1
    for group_key in sorted(
        groups, key=lambda key: (key[0] or "", key[1] or "", key[2])
    ):
        group = sorted(
            groups[group_key],
            key=lambda fact: (fact.delivery_date, fact.order_id),
        )
        delivery_dates = [fact.delivery_date for fact in group]
        for older_index, older in enumerate(group):
            later_index = bisect_left(
                delivery_dates,
                older.delivery_date + timedelta(days=minimum_gap),
                lo=older_index + 1,
            )
            if later_index < len(group):
                return older, group[later_index]
    raise ValueError("The source has no delivered pair for the delivery-date scenario.")


def _category_comparison_pair(
    facts: list[OrderFact], category: str = SCENARIO_TEST_CATEGORY
) -> tuple[OrderFact, OrderFact]:
    category_key = category.casefold()
    single_category = [
        fact
        for fact in facts
        if fact.category_count == 1 and fact.delivery_date and fact.product_category
    ]
    sensitive = sorted(
        (
            fact
            for fact in single_category
            if category_key
            in {
                (fact.product_category or "").casefold(),
                (fact.source_category or "").casefold(),
            }
        ),
        key=lambda fact: fact.order_id,
    )
    sensitive_ids = {fact.order_id for fact in sensitive}
    regular = sorted(
        (
            fact
            for fact in single_category
            if fact.order_id not in sensitive_ids
        ),
        key=lambda fact: fact.order_id,
    )
    for sensitive_fact in sensitive:
        for regular_fact in regular:
            if sensitive_fact.customer_unique_id != regular_fact.customer_unique_id:
                continue
            if sensitive_fact.customer_state != regular_fact.customer_state:
                continue
            gap = abs((sensitive_fact.delivery_date - regular_fact.delivery_date).days)
            if gap <= 15:
                return sensitive_fact, regular_fact
    raise ValueError(
        f"The source has no delivered pair for category scenario {category!r}."
    )


def _scenario_customer_facts(
    facts: list[OrderFact],
) -> tuple[list[OrderFact], tuple[OrderFact, OrderFact], tuple[OrderFact, OrderFact]]:
    customer_groups: dict[str, list[OrderFact]] = defaultdict(list)
    for fact in facts:
        if fact.customer_unique_id:
            customer_groups[fact.customer_unique_id].append(fact)

    customer_ids = sorted(
        customer_groups,
        key=lambda customer_id: (
            customer_id != PREFERRED_SCENARIO_CUSTOMER,
            -len(customer_groups[customer_id]),
            customer_id,
        ),
    )
    for customer_id in customer_ids:
        group = customer_groups[customer_id]
        try:
            delivery_pair = _delivery_comparison_pair(group)
            category_pair = _category_comparison_pair(group)
        except ValueError:
            continue
        return group, delivery_pair, category_pair
    raise ValueError(
        "The source has no single delivered customer group that supports both "
        "same-category delivery-date and category comparisons."
    )


def _scenario_order_ids(facts: list[OrderFact], limit: int) -> list[str]:
    single_category = [
        fact
        for fact in facts
        if fact.category_count == 1
        and fact.delivery_date is not None
        and fact.product_category
    ]
    if not single_category:
        raise ValueError("The source has no delivered single-category orders.")

    customer_facts, delivery_pair, category_pair = _scenario_customer_facts(facts)
    boundary_order = min(
        (
            fact
            for fact in customer_facts
            if fact.category_count == 1
            and fact.delivery_date is not None
            and fact.product_category
        ),
        key=lambda fact: (fact.purchase_date, fact.order_id),
    )

    def newest_first(fact: OrderFact) -> tuple[int, str]:
        return -fact.purchase_date.toordinal(), fact.order_id

    missing_delivery = sorted(
        (
            fact
            for fact in facts
            if fact.category_count == 1
            and fact.delivery_date is None
            and fact.product_category
        ),
        key=newest_first,
    )
    missing_category = sorted(
        (fact for fact in facts if fact.category_count == 0),
        key=newest_first,
    )
    multiple_categories = sorted(
        (fact for fact in facts if fact.category_count > 1),
        key=newest_first,
    )
    if not missing_delivery or not missing_category or not multiple_categories:
        raise ValueError(
            "The source must include delivered missing-delivery, missing-category, "
            "and multiple-category examples."
        )

    required = {
        delivery_pair[0].order_id,
        delivery_pair[1].order_id,
        category_pair[0].order_id,
        category_pair[1].order_id,
        boundary_order.order_id,
        *(fact.order_id for fact in customer_facts),
        *(fact.order_id for fact in missing_delivery[:8]),
        *(fact.order_id for fact in missing_category[:4]),
        *(fact.order_id for fact in multiple_categories[:4]),
    }
    if len(required) > limit:
        raise ValueError(
            f"Scenario coverage requires {len(required)} unique orders, "
            f"but the requested cap is {limit}."
        )

    selected = set(required)
    customer_groups: dict[str, list[OrderFact]] = defaultdict(list)
    for fact in facts:
        if fact.customer_unique_id:
            customer_groups[fact.customer_unique_id].append(fact)
    for customer_id in sorted(
        customer_groups,
        key=lambda key: (
            -len(customer_groups[key]),
            newest_first(min(customer_groups[key], key=newest_first)),
            key,
        ),
    ):
        group_ids = {fact.order_id for fact in customer_groups[customer_id]}
        new_ids = group_ids - selected
        if len(selected) + len(new_ids) <= limit:
            selected.update(new_ids)
    return sorted(selected)


def _rows_for_values(
    connection: sqlite3.Connection,
    table: str,
    column: str,
    values: set[str],
) -> list[sqlite3.Row]:
    if not values:
        return []
    placeholders = ", ".join("?" for _ in values)
    return connection.execute(
        f'SELECT * FROM "{table}" WHERE "{column}" IN ({placeholders})',
        sorted(values),
    ).fetchall()


def _copy_rows(
    connection: sqlite3.Connection, table: str, rows: list[sqlite3.Row]
) -> None:
    if not rows:
        return
    placeholders = ", ".join("?" for _ in rows[0].keys())
    connection.executemany(
        f'INSERT INTO "{table}" VALUES ({placeholders})',
        [tuple(row) for row in rows],
    )


def create_database(
    source_path: Path,
    database_path: Path,
    *,
    max_orders: int = MAX_ORDER_COUNT,
) -> int:
    source_path = source_path.expanduser().resolve()
    database_path = database_path.expanduser().resolve()
    if not 1 <= max_orders <= MAX_ORDER_COUNT:
        raise ValueError(f"Order cap must be between 1 and {MAX_ORDER_COUNT}.")
    if source_path == database_path:
        raise ValueError(
            "The scenario database must not overwrite the source database."
        )
    if not source_path.is_file():
        raise FileNotFoundError(f"Olist source database not found: {source_path}")
    if database_path.exists():
        raise FileExistsError(
            f"{database_path} already exists; choose another path to preserve it."
        )

    database_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{database_path.name}.", suffix=".tmp", dir=database_path.parent
    )
    os.close(descriptor)
    temporary_path = Path(temporary_name)

    try:
        source_uri = f"{source_path.as_uri()}?mode=ro"
        with closing(sqlite3.connect(source_uri, uri=True)) as source:
            source.row_factory = sqlite3.Row
            order_ids = set(
                _scenario_order_ids(_read_order_facts(source), max_orders)
            )
            order_rows = _rows_for_values(
                source, "olist_orders_dataset", "order_id", order_ids
            )
            customer_ids = {row["customer_id"] for row in order_rows}
            customer_rows = _rows_for_values(
                source,
                "olist_customers_dataset",
                "customer_id",
                customer_ids,
            )
            item_rows = _rows_for_values(
                source, "olist_order_items_dataset", "order_id", order_ids
            )
            product_ids = {row["product_id"] for row in item_rows}
            product_rows = _rows_for_values(
                source, "olist_products_dataset", "product_id", product_ids
            )
            category_codes = {
                row["product_category_name"]
                for row in product_rows
                if row["product_category_name"]
            }
            translation_rows = _rows_for_values(
                source,
                "product_category_name_translation",
                "product_category_name",
                category_codes,
            )

            rows_by_table = {
                "olist_orders_dataset": order_rows,
                "olist_customers_dataset": customer_rows,
                "olist_order_items_dataset": item_rows,
                "olist_products_dataset": product_rows,
                "product_category_name_translation": translation_rows,
            }
            with closing(sqlite3.connect(temporary_path)) as destination:
                for table in DATASETS.values():
                    schema = source.execute(
                        "SELECT sql FROM sqlite_master "
                        "WHERE type = 'table' AND name = ?",
                        (table,),
                    ).fetchone()
                    if schema is None or schema["sql"] is None:
                        raise ValueError(f"Source table {table!r} is missing.")
                    destination.execute(schema["sql"])

                for table, rows in rows_by_table.items():
                    _copy_rows(destination, table, rows)

                table_names = tuple(DATASETS.values())
                placeholders = ", ".join("?" for _ in table_names)
                indexes = source.execute(
                    "SELECT sql FROM sqlite_master "
                    "WHERE type = 'index' AND sql IS NOT NULL "
                    f"AND tbl_name IN ({placeholders})",
                    table_names,
                ).fetchall()
                for index in indexes:
                    destination.execute(index["sql"])

                stored_orders = destination.execute(
                    "SELECT COUNT(*) FROM olist_orders_dataset"
                ).fetchone()[0]
                non_delivered = destination.execute(
                    "SELECT COUNT(*) FROM olist_orders_dataset "
                    "WHERE order_status != 'delivered'"
                ).fetchone()[0]
                if stored_orders > max_orders or non_delivered:
                    raise ValueError(
                        "Generated database violated the order cap or "
                        "delivered-only rule."
                    )
                destination.commit()

        os.link(temporary_path, database_path)
        temporary_path.unlink()
        return len(order_ids)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create a small, delivered-only Olist scenario database."
    )
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--database", type=Path, default=DEFAULT_DATABASE)
    parser.add_argument(
        "--max-orders",
        type=int,
        default=MAX_ORDER_COUNT,
        help=(
            f"Maximum delivered order rows (1-{MAX_ORDER_COUNT}; "
            f"default {MAX_ORDER_COUNT})."
        ),
    )
    args = parser.parse_args()
    order_count = create_database(
        args.source,
        args.database,
        max_orders=args.max_orders,
    )
    print(
        f"Created {args.database} with {order_count} delivered order rows "
        f"(maximum {args.max_orders})."
    )


if __name__ == "__main__":
    main()
