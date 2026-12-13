import secrets

from flask import abort, request, session


def csrf_token() -> str:
    token = session.get("_csrf_token")
    if token is None:
        token = secrets.token_urlsafe(32)
        session["_csrf_token"] = token
    return token


def enforce_csrf() -> None:
    if request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
        return
    expected = session.get("_csrf_token")
    provided = request.headers.get("X-CSRF-Token")
    if expected is None or provided is None or not secrets.compare_digest(
        expected, provided
    ):
        abort(400, description="Invalid or missing CSRF token.")
