import pytest

from app import create_app
from scripts.seed_demo import seed


@pytest.fixture
def app(tmp_path):
    database_path = tmp_path / "test.sqlite3"
    application = create_app(
        {
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": f"sqlite:///{database_path}",
            "OPENAI_API_KEY": None,
        }
    )
    seed(application)
    yield application
    with application.app_context():
        from app.extensions import db

        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()
