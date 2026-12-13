from pathlib import Path

from flask import Flask
from sqlalchemy import text

from app.config import Config
from app.extensions import db


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    Path(app.instance_path).mkdir(parents=True, exist_ok=True)
    db.init_app(app)
    from app.security import csrf_token, enforce_csrf

    app.before_request(enforce_csrf)
    app.context_processor(lambda: {"csrf_token": csrf_token()})

    with app.app_context():
        from app.models import (
            AuditRecord,
            Order,
            Policy,
            PolicyClause,
            ReviewRequest,
            ReviewRequestEvent,
        )  # noqa: F401

        db.create_all()
        if db.engine.dialect.name == "sqlite":
            with db.engine.begin() as connection:
                review_request_columns = {
                    row[1]
                    for row in connection.exec_driver_sql(
                        "PRAGMA table_info(review_requests)"
                    )
                }
                if review_request_columns and "policy_snapshot" not in review_request_columns:
                    connection.execute(
                        text(
                            "ALTER TABLE review_requests "
                            "ADD COLUMN policy_snapshot JSON NOT NULL DEFAULT '{}'"
                        )
                    )
                audit_columns = {
                    row[1]
                    for row in connection.exec_driver_sql(
                        "PRAGMA table_info(olist_audit_records)"
                    )
                }
                if audit_columns:
                    if "scenario_id" not in audit_columns:
                        connection.execute(
                            text(
                                "ALTER TABLE olist_audit_records "
                                "ADD COLUMN scenario_id VARCHAR(40)"
                            )
                        )
                    if "evaluated_on" not in audit_columns:
                        connection.execute(
                            text(
                                "ALTER TABLE olist_audit_records "
                                "ADD COLUMN evaluated_on DATE"
                            )
                        )
                    if "policy_snapshot" not in audit_columns:
                        connection.execute(
                            text(
                                "ALTER TABLE olist_audit_records "
                                "ADD COLUMN policy_snapshot JSON NOT NULL DEFAULT '{}'"
                            )
                        )
                connection.execute(
                    text(
                        """
                        CREATE VIRTUAL TABLE IF NOT EXISTS policy_clause_fts
                        USING fts5(title, body, content='policy_clauses',
                                   content_rowid='id')
                        """
                    )
                )
                connection.execute(
                    text(
                        """
                        CREATE TRIGGER IF NOT EXISTS policy_clause_ai
                        AFTER INSERT ON policy_clauses BEGIN
                            INSERT INTO policy_clause_fts(rowid, title, body)
                            VALUES (new.id, new.title, new.body);
                        END
                        """
                    )
                )
                connection.execute(
                    text(
                        """
                        CREATE TRIGGER IF NOT EXISTS policy_clause_ad
                        AFTER DELETE ON policy_clauses BEGIN
                            INSERT INTO policy_clause_fts(
                                policy_clause_fts, rowid, title, body
                            ) VALUES ('delete', old.id, old.title, old.body);
                        END
                        """
                    )
                )
                connection.execute(
                    text(
                        """
                        CREATE TRIGGER IF NOT EXISTS policy_clause_au
                        AFTER UPDATE ON policy_clauses BEGIN
                            INSERT INTO policy_clause_fts(
                                policy_clause_fts, rowid, title, body
                            ) VALUES ('delete', old.id, old.title, old.body);
                            INSERT INTO policy_clause_fts(rowid, title, body)
                            VALUES (new.id, new.title, new.body);
                        END
                        """
                    )
                )
                connection.execute(
                    text("INSERT INTO policy_clause_fts(policy_clause_fts) VALUES ('rebuild')")
                )

    from app.routes.main import main_bp
    from app.routes.reviews import reviews_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(reviews_bp, url_prefix="/reviews")

    return app
