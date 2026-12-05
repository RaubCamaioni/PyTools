"""Logging out ends the login everywhere. The session cookie is signed and lives in the browser, so the server
cannot take it back; instead the account has a session_version, the cookie carries the one it was issued with,
and a logout moves the account's on. A copy of the cookie saved before the logout is then no login."""

import base64
import json

from fastapi.testclient import TestClient
from itsdangerous import TimestampSigner
from sqlalchemy import inspect, text
from sqlmodel import create_engine

from app import ENVIRONMENT
from app.app import app
from app.models import tools as db
from app.routes import tools as tools_routes
from sandboxcore.host import Sandbox

from tests.test_session_user import ME, SOMEONE, login, session_data  # noqa: F401  (login is the fixture)
from tests.test_tool_routes import StubRunner

COOKIE = "pytools_session"
CODE = b"def kept_out() -> int:\n    return 1\n"


def with_cookie(value):
    """A different browser that holds a copy of the cookie."""
    c = TestClient(app)
    c.cookies.set(COOKIE, value)
    return c


def signed(data):
    return TimestampSigner(ENVIRONMENT.SESSION_KEY).sign(base64.b64encode(json.dumps(data).encode())).decode()


def version_of(user_id):
    with db.Session(db.engine) as session:
        return session.get(db.User, user_id).session_version


def test_a_cookie_saved_before_logout_no_longer_logs_in(login):  # noqa: F811
    c = login()
    saved = c.cookies[COOKIE]
    assert with_cookie(saved).get("/whoami").json()["id"] == ME  # the copy works while the login lasts

    assert "[login]" in c.post("/logout/button").text
    assert c.get("/whoami").status_code == 401
    thief = with_cookie(saved)
    assert thief.get("/whoami").status_code == 401
    page = thief.get("/user").text
    assert "anonymous@pytools" in page and "[login]" in page and "[logout]" not in page


def test_a_saved_admin_cookie_is_no_admin_after_logout(login):  # noqa: F811
    c = login(admin=True)
    saved = c.cookies[COOKIE]
    assert with_cookie(saved).post(f"/admin/ban/{SOMEONE + 1}", params={"months": "1"}).status_code == 200
    c.post("/logout/button")
    assert with_cookie(saved).post(f"/admin/unban/{SOMEONE + 1}").status_code == 404


def test_a_saved_cookie_cannot_upload_after_logout(monkeypatch, login):  # noqa: F811
    c = login()
    saved = c.cookies[COOKIE]
    c.post("/logout/button")
    monkeypatch.setattr(tools_routes, "sandbox", Sandbox(tools_routes.ENVIRONMENT.sandbox, runner=StubRunner()))
    r = with_cookie(saved).post("/manage/tool/upload", files={"file": ("kept_out.py", CODE)})
    assert r.status_code == 404 and "requires login" in r.text
    with db.Session(db.engine) as session:
        assert session.exec(db.select(db.Tool).where(db.Tool.name == "kept_out")).first() is None


def test_logging_out_on_one_device_logs_out_the_others(login):  # noqa: F811
    laptop, phone = login(), login()
    assert phone.get("/whoami").status_code == 200
    laptop.post("/logout/button")
    assert phone.get("/whoami").status_code == 401


def test_logging_in_again_gives_a_working_session_and_leaves_the_old_cookie_dead(login):  # noqa: F811
    c = login()
    saved = c.cookies[COOKIE]
    c.post("/logout/button")
    again = login()
    assert again.get("/whoami").json()["id"] == ME
    assert session_data(again)["session_version"] == version_of(ME)
    assert with_cookie(saved).get("/whoami").status_code == 401


def test_logging_in_does_not_end_the_logins_on_other_devices(login):  # noqa: F811
    first = login()
    login()
    assert first.get("/whoami").status_code == 200


def test_a_dead_cookie_cannot_log_its_owner_out(login):  # noqa: F811
    # whoever holds an old copy must not be able to end the owner's present login with it
    c = login()
    saved = c.cookies[COOKIE]
    c.post("/logout/button")
    current = login()
    before = version_of(ME)
    with_cookie(saved).post("/logout/button")
    assert version_of(ME) == before and current.get("/whoami").status_code == 200


def test_logging_out_when_logged_out_changes_nothing(login):  # noqa: F811
    login()
    before = version_of(ME)
    assert "[login]" in TestClient(app).post("/logout/button").text
    assert version_of(ME) == before


def test_a_cookie_without_a_session_version_is_logged_out(login):  # noqa: F811
    # the cookie format before this one named only the account; such a cookie may be a copy nobody can end
    login()
    assert with_cookie(signed({"user_id": ME})).get("/whoami").status_code == 401
    # the same account and the right number: this is what a login issues
    assert with_cookie(signed({"user_id": ME, "session_version": version_of(ME)})).get("/whoami").status_code == 200


def test_a_session_version_that_is_not_the_accounts_number_is_logged_out(login):  # noqa: F811
    login()
    now = version_of(ME)
    for wrong in (now + 1, now - 1, str(now), None, True, [now], float(now) + 0.5):
        assert with_cookie(signed({"user_id": ME, "session_version": wrong})).get("/whoami").status_code == 401, wrong


def test_an_existing_database_gets_the_column_and_its_accounts_start_at_zero():
    # a database from before session versions: the column is added on start, every account at 0
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE user (id INTEGER PRIMARY KEY, alias VARCHAR NOT NULL)"))
        conn.execute(text("INSERT INTO user (id, alias) VALUES (1, 'rob')"))
    db.migrate(engine)
    db.migrate(engine)  # safe on every start
    assert "session_version" in {c["name"] for c in inspect(engine).get_columns("user")}
    with db.Session(engine) as session:
        assert session.get(db.User, 1).session_version == 0
        db.end_sessions(session, 1)
        assert session.get(db.User, 1).session_version == 1


def test_a_new_account_starts_at_zero_even_when_the_row_is_written_without_the_column():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    db.SQLModel.metadata.create_all(engine)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO user (id, alias, admin, banned) VALUES (7, 'raw', 0, 0)"))
        assert conn.execute(text("SELECT session_version FROM user WHERE id = 7")).scalar_one() == 0
