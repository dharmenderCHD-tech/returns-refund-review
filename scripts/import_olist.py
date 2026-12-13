import argparse
import csv
import io
import os
import re
import sqlite3
import tempfile
import zipfile
from pathlib import Path


DATASETS = {
    "olist_customers_dataset.csv": "olist_customers_dataset",
    "olist_geolocation_dataset.csv": "olist_geolocation_dataset",
    "olist_order_items_dataset.csv": "olist_order_items_dataset",
    "olist_order_payments_dataset.csv": "olist_order_payments_dataset",
    "olist_order_reviews_dataset.csv": "olist_order_reviews_dataset",
    "olist_orders_dataset.csv": "olist_orders_dataset",
    "olist_products_dataset.csv": "olist_products_dataset",
    "olist_sellers_dataset.csv": "olist_sellers_dataset",
    "product_category_name_translation.csv": "product_category_name_translation",
}
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
INDEXES = (
    ("olist_customers_dataset", "customer_id"),
    ("olist_customers_dataset", "customer_unique_id"),
    ("olist_geolocation_dataset", "geolocation_zip_code_prefix"),
    ("olist_order_items_dataset", "order_id"),
    ("olist_order_items_dataset", "product_id"),
    ("olist_order_items_dataset", "seller_id"),
    ("olist_order_payments_dataset", "order_id"),
    ("olist_order_reviews_dataset", "order_id"),
    ("olist_orders_dataset", "order_id"),
    ("olist_orders_dataset", "customer_id"),
    ("olist_products_dataset", "product_id"),
    ("olist_sellers_dataset", "seller_id"),
)
DEFAULT_DATABASE = Path(__file__).resolve().parents[1] / "instance" / "olist.sqlite3"
BATCH_SIZE = 1000


def _quote_identifier(identifier: str) -> str:
    if not IDENTIFIER.fullmatch(identifier):
        raise ValueError(f"Unsupported SQLite identifier: {identifier!r}")
    return f'"{identifier}"'


def import_archive(archive_path: Path, database_path: Path) -> dict[str, int]:
    archive_path = Path(archive_path)
    database_path = Path(database_path)
    if database_path.exists():
        raise FileExistsError(
            f"{database_path} already exists; choose another path to avoid overwriting it."
        )

    database_path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{database_path.name}.", suffix=".tmp", dir=database_path.parent
    )
    os.close(descriptor)
    temporary_path = Path(temporary_name)

    try:
        with zipfile.ZipFile(archive_path) as archive:
            members = archive.namelist()
            missing = [name for name in DATASETS if members.count(name) != 1]
            if missing:
                raise ValueError(
                    "Archive must contain exactly one of each expected CSV; "
                    f"missing or duplicated: {', '.join(missing)}"
                )

            imported_rows: dict[str, int] = {}
            connection = sqlite3.connect(temporary_path)
            try:
                with connection:
                    table_columns: dict[str, set[str]] = {}
                    for filename, table in DATASETS.items():
                        with archive.open(filename) as binary_file:
                            with io.TextIOWrapper(
                                binary_file, encoding="utf-8-sig", newline=""
                            ) as csv_file:
                                reader = csv.reader(csv_file)
                                headers = next(reader, None)
                                if (
                                    not headers
                                    or len(headers) != len(set(headers))
                                    or any(not IDENTIFIER.fullmatch(item) for item in headers)
                                ):
                                    raise ValueError(
                                        f"{filename} has missing, duplicate, or invalid headers."
                                    )

                                table_name = _quote_identifier(table)
                                column_names = ", ".join(
                                    _quote_identifier(item) for item in headers
                                )
                                placeholders = ", ".join("?" for _ in headers)
                                connection.execute(
                                    f"CREATE TABLE {table_name} ({', '.join(f'{_quote_identifier(item)} TEXT' for item in headers)})"
                                )
                                insert_sql = (
                                    f"INSERT INTO {table_name} ({column_names}) "
                                    f"VALUES ({placeholders})"
                                )

                                count = 0
                                batch = []
                                for row_number, row in enumerate(reader, start=2):
                                    if len(row) != len(headers):
                                        raise ValueError(
                                            f"{filename} row {row_number} has "
                                            f"{len(row)} values; expected {len(headers)}."
                                        )
                                    batch.append(row)
                                    if len(batch) == BATCH_SIZE:
                                        connection.executemany(insert_sql, batch)
                                        count += len(batch)
                                        batch.clear()

                                if batch:
                                    connection.executemany(insert_sql, batch)
                                    count += len(batch)
                                imported_rows[table] = count
                                table_columns[table] = set(headers)

                    for table, column in INDEXES:
                        if column in table_columns[table]:
                            index_name = _quote_identifier(f"idx_{table}_{column}")
                            connection.execute(
                                f"CREATE INDEX {index_name} ON "
                                f"{_quote_identifier(table)} ({_quote_identifier(column)})"
                            )
            finally:
                connection.close()

        os.link(temporary_path, database_path)
        temporary_path.unlink()
        return imported_rows
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Import the Olist CSV archive into a separate SQLite database."
    )
    parser.add_argument("archive", type=Path, help="Path to the Olist ZIP archive")
    parser.add_argument(
        "--database",
        type=Path,
        default=DEFAULT_DATABASE,
        help=f"Output SQLite path (default: {DEFAULT_DATABASE})",
    )
    args = parser.parse_args()

    imported_rows = import_archive(args.archive, args.database)
    for table, count in imported_rows.items():
        print(f"{table}: imported {count:,} rows")
    print(f"SQLite database created at {args.database}")


if __name__ == "__main__":
    main()
