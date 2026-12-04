"""An alias is shown as the author on every public tool of the account, in the page header and in the admin's
list, so it is a short plain name that passes the same word filter as tags."""

import pytest

from tests.test_metadata_routes import set_user
from tests.test_session_user import ME, login  # noqa: F401  (the fixture)


@pytest.fixture
def client(login):  # noqa: F811
    c = login()
    set_user(ME, alias="mallory")
    yield c
    set_user(ME, alias="mallory")


def alias_of(c):
    return c.get("/whoami").json()["alias"]


@pytest.mark.parametrize("alias", ["renamed", "Rob-2", "a", "x.y_z", "a" * 39])
def test_a_plain_name_is_saved(client, alias):
    assert client.post("/manage/user/settings", data={"alias": alias}).status_code == 200
    assert alias_of(client) == alias


def test_surrounding_spaces_are_dropped(client):
    assert client.post("/manage/user/settings", data={"alias": "  renamed \n"}).status_code == 200
    assert alias_of(client) == "renamed"


@pytest.mark.parametrize(
    "alias",
    [
        "",
        "   ",
        "a" * 40,
        "a" * 5000,
        "two words",
        "-leading",
        ".leading",
        "rob#49600918",
        "rob@pytools",
        "<b>rob</b>",
        "rоb",  # a Cyrillic o: looks like "rob"
        "line\nbreak",
    ],
)
def test_other_text_is_refused_and_the_alias_stays(client, alias):
    r = client.post("/manage/user/settings", data={"alias": alias})
    assert r.status_code == 400
    assert "alias" in r.json()["detail"].lower()
    assert alias_of(client) == "mallory"


@pytest.mark.parametrize("alias", ["shit", "holy-shit", "holy_shit", "holy.shit"])
def test_a_filtered_word_is_refused_and_the_alias_stays(client, alias):
    r = client.post("/manage/user/settings", data={"alias": alias})
    assert r.status_code == 400
    assert "profanity" in r.json()["detail"].lower()
    assert alias_of(client) == "mallory"


def test_a_form_without_an_alias_changes_nothing(client):
    assert client.post("/manage/user/settings", data={"other": "x"}).status_code == 200
    assert alias_of(client) == "mallory"


def test_an_uploaded_file_is_not_an_alias(client):
    r = client.post("/manage/user/settings", files={"alias": ("name.txt", b"renamed")})
    assert r.status_code == 400
    assert alias_of(client) == "mallory"
