import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Iterator

from flask import current_app


class OlistDatabaseUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class OlistOrder:
    order_id: str
    customer_id: str
    customer_unique_id: str | None
    customer_city: str | None
    order_status: str
    purchase_date: date
    delivery_date: date | None
    customer_state: str | None
    product_category: str | None
    source_product_category: str | None
    category_count: int

    @property
    def region(self) -> str | None:
        return self.customer_state

    @property
    def channel(self) -> str | None:
        return None


@dataclass(frozen=True)
class OlistCustomer:
    customer_unique_id: str
    customer_city: str | None
    customer_state: str | None
    order_count: int


class OlistRepository:
    ORDER_FACTS_QUERY = """
        SELECT
            o.order_id,
            o.customer_id,
            o.order_status,
            o.order_purchase_timestamp,
            o.order_delivered_customer_date,
            c.customer_unique_id,
            c.customer_city,
            c.customer_state,
            MIN(NULLIF(TRIM(p.product_category_name), '')) AS source_category,
            MIN(COALESCE(
                NULLIF(TRIM(t.product_category_name_english), ''),
                NULLIF(TRIM(p.product_category_name), '')
            )) AS category_label,
            COUNT(DISTINCT NULLIF(TRIM(p.product_category_name), ''))
                AS category_count
        FROM olist_orders_dataset AS o
        LEFT JOIN olist_customers_dataset AS c ON c.customer_id = o.customer_id
        LEFT JOIN olist_order_items_dataset AS i ON i.order_id = o.order_id
        LEFT JOIN olist_products_dataset AS p ON p.product_id = i.product_id
        LEFT JOIN product_category_name_translation AS t
            ON t.product_category_name = p.product_category_name
    """

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        configured_path = current_app.config.get("OLIST_DATABASE_PATH")
        if configured_path:
            database_path = Path(configured_path).expanduser()
        else:
            instance_path = Path(current_app.instance_path)
            scenario_database = instance_path / "olist_scenarios.sqlite3"
            database_path = (
                next(
                    (
                        path
                        for path in (
                            instance_path / "olist_customer_scenarios.sqlite3",
                            scenario_database,
                            instance_path / "olist.sqlite3",
                        )
                        if path.is_file()
                    ),
                    scenario_database,
                )
            )
        if not database_path.is_file():
            raise OlistDatabaseUnavailable(
                f"Olist database not found at {database_path}. Import the Olist ZIP first."
            )

        connection = sqlite3.connect(
            f"{database_path.resolve().as_uri()}?mode=ro", uri=True
        )
        connection.row_factory = sqlite3.Row
        try:
            yield connection
        finally:
            connection.close()

    @staticmethod
    def _parse_date(value: str | None, *, field: str, order_id: str) -> date:
        if not value or len(value) < 10:
            raise ValueError(f"{field} is missing for Olist order {order_id}.")
        try:
            return date.fromisoformat(value[:10])
        except ValueError as error:
            raise ValueError(
                f"{field} is invalid for Olist order {order_id}: {value!r}."
            ) from error

    @classmethod
    def _to_order(cls, row: sqlite3.Row) -> OlistOrder:
        order_id = row["order_id"]
        return OlistOrder(
            order_id=order_id,
            customer_id=row["customer_id"],
            customer_unique_id=row["customer_unique_id"],
            customer_city=row["customer_city"],
            order_status=row["order_status"],
            purchase_date=cls._parse_date(
                row["order_purchase_timestamp"],
                field="order_purchase_timestamp",
                order_id=order_id,
            ),
            delivery_date=(
                cls._parse_date(
                    row["order_delivered_customer_date"],
                    field="order_delivered_customer_date",
                    order_id=order_id,
                )
                if row["order_delivered_customer_date"]
                and row["order_delivered_customer_date"].strip()
                else None
            ),
            customer_state=row["customer_state"],
            product_category=row["category_label"],
            source_product_category=row["source_category"],
            category_count=row["category_count"],
        )

    def get_order(self, order_id: str) -> OlistOrder | None:
        query = (
            self.ORDER_FACTS_QUERY
            + """
            WHERE lower(o.order_id) = lower(?)
            GROUP BY o.order_id, o.customer_id, o.order_status,
                     o.order_purchase_timestamp, o.order_delivered_customer_date,
                     c.customer_unique_id, c.customer_city, c.customer_state
            """
        )
        with self._connection() as connection:
            row = connection.execute(query, (order_id,)).fetchone()
        return self._to_order(row) if row else None

    def search_orders(self, query: str = "", limit: int = 20) -> list[OlistOrder]:
        if not 1 <= limit <= 50:
            raise ValueError("Order search limit must be between 1 and 50.")

        query = query.strip()
        statement = self.ORDER_FACTS_QUERY
        parameters: list[str | int] = []
        if query:
            pattern = f"%{query}%"
            statement += """
            WHERE lower(o.order_id) LIKE lower(?)
               OR lower(c.customer_state) LIKE lower(?)
               OR lower(p.product_category_name) LIKE lower(?)
               OR lower(t.product_category_name_english) LIKE lower(?)
            """
            parameters.extend([pattern] * 4)

        statement += """
        GROUP BY o.order_id, o.customer_id, o.order_status,
                 o.order_purchase_timestamp, o.order_delivered_customer_date,
                 c.customer_unique_id, c.customer_city, c.customer_state
        ORDER BY o.order_purchase_timestamp DESC, o.order_id
        LIMIT ?
        """
        parameters.append(limit)
        with self._connection() as connection:
            rows = connection.execute(statement, parameters).fetchall()
        return [self._to_order(row) for row in rows]

    def list_customers(self, limit: int = 100) -> list[OlistCustomer]:
        if not 1 <= limit <= 100:
            raise ValueError("Customer list limit must be between 1 and 100.")
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT c.customer_unique_id,
                       GROUP_CONCAT(DISTINCT c.customer_city) AS customer_city,
                       GROUP_CONCAT(DISTINCT c.customer_state) AS customer_state,
                       COUNT(DISTINCT o.order_id) AS order_count
                FROM olist_customers_dataset AS c
                JOIN olist_orders_dataset AS o ON o.customer_id = c.customer_id
                WHERE o.order_status = 'delivered'
                  AND NULLIF(TRIM(c.customer_unique_id), '') IS NOT NULL
                GROUP BY c.customer_unique_id
                ORDER BY order_count DESC, customer_state, customer_city,
                         c.customer_unique_id
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [
            OlistCustomer(
                customer_unique_id=row["customer_unique_id"],
                customer_city=row["customer_city"],
                customer_state=row["customer_state"],
                order_count=row["order_count"],
            )
            for row in rows
        ]

    def list_customer_orders(self, customer_unique_id: str) -> list[OlistOrder]:
        query = (
            self.ORDER_FACTS_QUERY
            + """
            WHERE c.customer_unique_id = ?
              AND o.order_status = 'delivered'
            GROUP BY o.order_id, o.customer_id, o.order_status,
                     o.order_purchase_timestamp, o.order_delivered_customer_date,
                     c.customer_unique_id, c.customer_city, c.customer_state
            ORDER BY o.order_purchase_timestamp, o.order_id
            LIMIT 100
            """
        )
        with self._connection() as connection:
            rows = connection.execute(query, (customer_unique_id,)).fetchall()
        return [self._to_order(row) for row in rows]

    def list_delivered_single_category_orders(
        self,
        *,
        require_delivery_date: bool = True,
        customer_unique_id: str | None = None,
    ) -> list[OlistOrder]:
        delivery_filter = (
            "AND NULLIF(TRIM(o.order_delivered_customer_date), '') IS NOT NULL"
            if require_delivery_date
            else ""
        )
        customer_filter = (
            "AND c.customer_unique_id = ?" if customer_unique_id is not None else ""
        )
        query = (
            self.ORDER_FACTS_QUERY
            + f"""
            WHERE o.order_status = 'delivered'
              {delivery_filter}
              {customer_filter}
              AND NULLIF(TRIM(p.product_category_name), '') IS NOT NULL
            GROUP BY o.order_id, o.customer_id, o.order_status,
                     o.order_purchase_timestamp, o.order_delivered_customer_date,
                     c.customer_unique_id, c.customer_city, c.customer_state
            HAVING COUNT(DISTINCT NULLIF(TRIM(p.product_category_name), '')) = 1
            """
        )
        with self._connection() as connection:
            parameters = (
                (customer_unique_id,) if customer_unique_id is not None else ()
            )
            rows = connection.execute(query, parameters).fetchall()
        return [self._to_order(row) for row in rows]

    def list_orders_missing_delivery(
        self,
        start_date: date,
        end_date: date,
        limit: int = 10,
        *,
        single_category: bool = False,
        customer_unique_id: str | None = None,
    ) -> list[OlistOrder]:
        if not 1 <= limit <= 10:
            raise ValueError("Scenario order limit must be between 1 and 10.")

        customer_filter = (
            "AND c.customer_unique_id = ?" if customer_unique_id is not None else ""
        )
        query = (
            self.ORDER_FACTS_QUERY
            + f"""
            WHERE (o.order_delivered_customer_date IS NULL
                   OR TRIM(o.order_delivered_customer_date) = '')
              AND o.order_status = 'delivered'
              AND substr(o.order_purchase_timestamp, 1, 10) BETWEEN ? AND ?
              {customer_filter}
            GROUP BY o.order_id, o.customer_id, o.order_status,
                     o.order_purchase_timestamp, o.order_delivered_customer_date,
                     c.customer_unique_id, c.customer_city, c.customer_state
            """
        )
        if single_category:
            query += """
            HAVING COUNT(DISTINCT NULLIF(TRIM(p.product_category_name), '')) = 1
            """
        query += """
            ORDER BY o.order_purchase_timestamp DESC, o.order_id
            LIMIT ?
            """
        with self._connection() as connection:
            parameters: list[str | int] = [
                start_date.isoformat(),
                end_date.isoformat(),
            ]
            if customer_unique_id is not None:
                parameters.append(customer_unique_id)
            parameters.append(limit)
            rows = connection.execute(
                query, parameters
            ).fetchall()
        return [self._to_order(row) for row in rows]

    def list_orders_by_category_issue(
        self,
        issue: str,
        start_date: date,
        end_date: date,
        limit: int = 10,
        *,
        customer_unique_id: str | None = None,
    ) -> list[OlistOrder]:
        if not 1 <= limit <= 10:
            raise ValueError("Scenario order limit must be between 1 and 10.")
        having_condition = {
            "missing": "= 0",
            "multiple": "> 1",
        }.get(issue)
        if having_condition is None:
            raise ValueError("Unsupported Olist category issue.")

        customer_filter = (
            "AND c.customer_unique_id = ?" if customer_unique_id is not None else ""
        )
        query = (
            self.ORDER_FACTS_QUERY
            + f"""
            WHERE o.order_status = 'delivered'
              AND substr(o.order_purchase_timestamp, 1, 10) BETWEEN ? AND ?
              {customer_filter}
            GROUP BY o.order_id, o.customer_id, o.order_status,
                     o.order_purchase_timestamp, o.order_delivered_customer_date,
                     c.customer_unique_id, c.customer_city, c.customer_state
            HAVING COUNT(DISTINCT NULLIF(TRIM(p.product_category_name), ''))
                   {having_condition}
            ORDER BY o.order_purchase_timestamp DESC, o.order_id
            LIMIT ?
            """
        )
        with self._connection() as connection:
            parameters: list[str | int] = [
                start_date.isoformat(),
                end_date.isoformat(),
            ]
            if customer_unique_id is not None:
                parameters.append(customer_unique_id)
            parameters.append(limit)
            rows = connection.execute(
                query, parameters
            ).fetchall()
        return [self._to_order(row) for row in rows]

    def list_product_categories(self) -> set[str]:
        with self._connection() as connection:
            rows = connection.execute(
                """
                SELECT DISTINCT COALESCE(
                    NULLIF(TRIM(t.product_category_name_english), ''),
                    NULLIF(TRIM(p.product_category_name), '')
                )
                FROM olist_products_dataset AS p
                LEFT JOIN product_category_name_translation AS t
                    ON t.product_category_name = p.product_category_name
                WHERE NULLIF(TRIM(p.product_category_name), '') IS NOT NULL
                """
            ).fetchall()
        return {row[0] for row in rows}
