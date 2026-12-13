import os
import secrets
from collections.abc import Mapping
from pathlib import Path

from dotenv import dotenv_values

PROJECT_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


def load_project_environment(
    env_file: Path = PROJECT_ENV_FILE,
) -> Mapping[str, str | None]:
    if env_file.is_file():
        return dotenv_values(env_file, interpolate=False)
    return dict(os.environ)


_ENVIRONMENT = load_project_environment()


class Config:
    SECRET_KEY = _ENVIRONMENT.get("SECRET_KEY") or secrets.token_hex(32)
    SQLALCHEMY_DATABASE_URI = (
        _ENVIRONMENT.get("DATABASE_URL") or "sqlite:///olist.sqlite3"
    )
    OLIST_DATABASE_PATH = _ENVIRONMENT.get("OLIST_DATABASE_PATH")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    OPENAI_API_KEY = _ENVIRONMENT.get("OPENAI_API_KEY")
    OPENAI_MODEL = _ENVIRONMENT.get("OPENAI_MODEL") or "gpt-4o-mini"
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = (
        (_ENVIRONMENT.get("SESSION_COOKIE_SECURE") or "false").lower() == "true"
    )
