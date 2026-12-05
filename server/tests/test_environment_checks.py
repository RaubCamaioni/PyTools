"""The app refuses to start on settings that would make every session cookie forgeable, leave it no database,
or turn the GitHub login on without this site's own return address."""

import os
import subprocess
import sys

import pytest

from app import MIN_SESSION_KEY_LENGTH, _ENVIRONMENT
from app.routes import auth as auth_routes

GOOD_KEY = "k" * MIN_SESSION_KEY_LENGTH


def test_a_long_key_and_a_database_are_accepted():
    environment = _ENVIRONMENT(SESSION_KEY=GOOD_KEY, DATABASE="/data/db")
    assert environment.SESSION_KEY == GOOD_KEY


@pytest.mark.parametrize("key", [None, "", "   ", "hunter2", "k" * (MIN_SESSION_KEY_LENGTH - 1)])
def test_a_missing_empty_or_short_session_key_is_refused(key):
    with pytest.raises(ValueError, match="SESSION_KEY"):
        _ENVIRONMENT(SESSION_KEY=key, DATABASE="/data/db")


def test_a_key_padded_with_spaces_is_measured_without_them():
    with pytest.raises(ValueError, match="SESSION_KEY"):
        _ENVIRONMENT(SESSION_KEY="short" + " " * MIN_SESSION_KEY_LENGTH, DATABASE="/data/db")


@pytest.mark.parametrize("database", [None, "", "  "])
def test_a_missing_or_empty_database_is_refused(database):
    with pytest.raises(ValueError, match="DATABASE"):
        _ENVIRONMENT(SESSION_KEY=GOOD_KEY, DATABASE=database)


def test_the_error_never_shows_the_key():
    with pytest.raises(ValueError) as error:
        _ENVIRONMENT(SESSION_KEY="hunter2", DATABASE="/data/db")
    assert "hunter2" not in str(error.value)


OURS = "https://tools.example/tools/auth/github"


@pytest.mark.parametrize("redirect", [None, "", "   "])
def test_a_client_id_without_a_redirect_uri_is_refused(redirect):
    # no built-in address: a default would keep naming one domain after the site has left it
    with pytest.raises(ValueError, match="GITHUB_REDIRECT_URI"):
        _ENVIRONMENT(SESSION_KEY=GOOD_KEY, DATABASE="/data/db", GITHUB_CLIENT_ID="Iv1.abc", GITHUB_REDIRECT_URI=redirect)


def test_a_client_id_with_a_redirect_uri_is_accepted():
    environment = _ENVIRONMENT(
        SESSION_KEY=GOOD_KEY, DATABASE="/data/db", GITHUB_CLIENT_ID="Iv1.abc", GITHUB_REDIRECT_URI=OURS
    )
    assert environment.GITHUB_REDIRECT_URI == OURS


@pytest.mark.parametrize("client_id", [None, "", "  "])
def test_without_a_client_id_no_redirect_uri_is_needed(client_id):
    # login is optional: a site without the GitHub keys starts as before, with login disabled
    environment = _ENVIRONMENT(SESSION_KEY=GOOD_KEY, DATABASE="/data/db", GITHUB_CLIENT_ID=client_id, GITHUB_REDIRECT_URI=None)
    assert environment.GITHUB_REDIRECT_URI is None


def test_the_setting_has_no_default_address():
    assert _ENVIRONMENT.__dataclass_fields__["GITHUB_REDIRECT_URI"].default == os.environ.get("GITHUB_REDIRECT_URI")
    assert "pywebtools.com" not in str(_ENVIRONMENT.__dataclass_fields__["GITHUB_REDIRECT_URI"].default)


def test_the_login_link_carries_the_address_that_was_set_and_no_other():
    url = auth_routes.GitHubOAuth("id", "secret", OURS).login_url("state")
    assert "redirect_uri=https%3A%2F%2Ftools.example%2Ftools%2Fauth%2Fgithub" in url and "pywebtools.com" not in url


def test_without_a_redirect_uri_the_login_is_not_offered():
    assert auth_routes.GitHubOAuth("id", "secret", None).configured is False
    assert auth_routes.GitHubOAuth("id", "secret", OURS).configured is True


def start_the_app(**settings):
    """Import the app in a process of its own, as a start does, with these settings added to the mandatory ones."""
    environment = {k: v for k, v in os.environ.items() if not k.startswith("GITHUB_")}
    environment.update(PYTHONPATH=os.pathsep.join(p for p in sys.path if p), **settings)
    return subprocess.run([sys.executable, "-c", "import app"], env=environment, capture_output=True, text=True, timeout=120)


def test_starting_with_a_client_id_and_no_redirect_uri_exits_with_an_error_that_names_the_setting():
    started = start_the_app(GITHUB_CLIENT_ID="Iv1.abc", GITHUB_CLIENT_SECRET="hunter2hunter2")
    assert started.returncode != 0
    assert "Missing environment variable: GITHUB_REDIRECT_URI" in started.stderr
    assert "hunter2hunter2" not in started.stderr and "pywebtools.com" not in started.stderr


def test_starting_with_both_or_with_neither_works():
    assert start_the_app(GITHUB_CLIENT_ID="Iv1.abc", GITHUB_REDIRECT_URI=OURS).returncode == 0
    assert start_the_app().returncode == 0
