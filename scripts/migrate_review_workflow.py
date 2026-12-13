from app import create_app
from app.extensions import db


def migrate() -> None:
    app = create_app()
    with app.app_context():
        db.create_all()


if __name__ == "__main__":
    migrate()
    print("Review workflow tables are up to date.")
