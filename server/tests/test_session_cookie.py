"""The session cookie is the login. It is marked Secure unless SESSION_HTTPS_ONLY turns that off (plain-http local
development and these tests), and looking at pages does not keep renewing it."""

import pytest
from fastapi.testclient import TestClient
from starlette.applications import Starlette
from starlette.middleware.sessions import SessionMiddleware
from starlette.responses import PlainTextResponse
from starlette.routing import Route

import app as app_package
from app import ENVIRONMENT
from app.app import app

from tests.test_session_user import login  # noqa: F401  (the fixture)


def session_options() -> dict:
    (middleware,) = [m for m in app.user_middleware if m.cls is SessionMiddleware]
    return middleware.kwargs


def test_the_cookie_is_https_only_unless_the_setting_turns_it_off(monkeypatch):
    monkeypatch.delenv("SESSION_HTTPS_ONLY", raising=False)
    assert app_package._session_https_only() is True


@pytest.mark.parametrize("value", ["0", "false", "False", "no", "off", " OFF "])
def test_the_setting_can_turn_it_off(monkeypatch, value):
    monkeypatch.setenv("SESSION_HTTPS_ONLY", value)
    assert app_package._session_https_only() is False


@pytest.mark.parametrize("value", ["1", "true", "TRUE", "yes", "on", ""])
def test_the_setting_can_say_on(monkeypatch, value):
    monkeypatch.setenv("SESSION_HTTPS_ONLY", value)
    assert app_package._session_https_only() is True


def test_a_value_that_is_neither_stops_the_start(monkeypatch):
    # a typo must not silently pick one or the other
    monkeypatch.setenv("SESSION_HTTPS_ONLY", "flase")
    with pytest.raises(ValueError, match="SESSION_HTTPS_ONLY"):
        app_package._session_https_only()


def test_the_app_passes_the_setting_to_the_session_middleware():
    assert session_options()["https_only"] is ENVIRONMENT.SESSION_HTTPS_ONLY


def set_cookie_with(**changes) -> str:
    """The Set-Cookie header of a session made with the app's own options, changed as given."""

    async def remember(request):
        request.session["user_id"] = 1
        return PlainTextResponse("ok")

    options = {**session_options(), **changes}
    site = Starlette(routes=[Route("/", remember)])
    site.add_middleware(SessionMiddleware, **options)
    return TestClient(site, base_url="https://testserver").get("/").headers["set-cookie"].lower()


def test_with_the_setting_on_the_cookie_is_marked_secure():
    cookie = set_cookie_with(https_only=True)
    assert cookie.startswith("pytools_session=") and "; secure" in cookie
    assert "httponly" in cookie and "samesite=lax" in cookie


def test_with_the_setting_off_the_cookie_is_not_marked_secure():
    assert "secure" not in set_cookie_with(https_only=False)


def test_a_page_view_does_not_renew_the_login_cookie(login):  # noqa: F811
    # the cookie ends 14 days after the login (Starlette's max_age); pages must not push that date forward
    c = login()
    for url in ("/", "/user", "/whoami"):
        r = c.get(url)
        assert r.status_code == 200 and "set-cookie" not in r.headers, url
