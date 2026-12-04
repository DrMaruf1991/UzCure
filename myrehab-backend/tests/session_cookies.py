"""The session a web sign-in opened, read from its HttpOnly cookies (W-11).

The web service answers /auth/login, /auth/register/verify and /auth/refresh with
token_type="cookie" and no bearer token in the JSON body; the session lives in the
access and refresh cookies only. A test that drives the web app over HTTP and then
needs the bearer for an Authorization header reads it here, from the response's
Set-Cookie headers, exactly as a cookie jar would.
"""

from __future__ import annotations

from app.core.config import settings


def _set_cookie(response, name: str) -> str | None:
    for header in response.headers.get_list("set-cookie"):
        key, _, rest = header.partition("=")
        if key.strip() == name:
            return rest.split(";", 1)[0].strip().strip('"') or None
    return None


def session_tokens(response) -> dict:
    """The response JSON with access_token/refresh_token taken from the cookies it set."""
    body = dict(response.json())
    body["access_token"] = body.get("access_token") or _set_cookie(response, settings.COOKIE_NAME_ACCESS)
    body["refresh_token"] = body.get("refresh_token") or _set_cookie(response, settings.COOKIE_NAME_REFRESH)
    return body


def access_token(response) -> str:
    token = session_tokens(response)["access_token"]
    assert token, "the sign-in set no access cookie"
    return token
