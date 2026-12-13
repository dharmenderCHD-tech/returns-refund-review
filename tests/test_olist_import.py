import csv
import io
import sqlite3
import zipfile

import pytest

from scripts.import_olist import DATASETS, import_archive


def _create_archive(path):
    with zipfile.ZipFile(path, "w") as archive:
        for filename in DATASETS:
            content = io.StringIO()
            writer = csv.writer(content)
            writer.writerow(["record_id", "value"])
            writer.writerow(["0001", "sample"])
            archive.writestr(filename, content.getvalue())


def test_import_archive_keeps_source_values_as_text(tmp_path):
    archive_path = tmp_path / "source.zip"
    database_path = tmp_path / "olist.sqlite3"
    _create_archive(archive_path)

    imported_rows = import_archive(archive_path, database_path)

    assert set(imported_rows) == set(DATASETS.values())
    assert all(count == 1 for count in imported_rows.values())
    with sqlite3.connect(database_path) as connection:
        row = connection.execute(
            "SELECT record_id, value FROM olist_orders_dataset"
        ).fetchone()
    assert row == ("0001", "sample")


def test_import_archive_does_not_overwrite_existing_database(tmp_path):
    archive_path = tmp_path / "source.zip"
    database_path = tmp_path / "existing.sqlite3"
    _create_archive(archive_path)
    database_path.write_text("keep this file")

    with pytest.raises(FileExistsError, match="already exists"):
        import_archive(archive_path, database_path)

    assert database_path.read_text() == "keep this file"
