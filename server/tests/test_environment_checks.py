"""The app refuses to start on settings that would make every session cookie forgeable or leave it no database."""

import pytest

from app import MIN_SESSION_KEY_LENGTH, _ENVIRONMENT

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
