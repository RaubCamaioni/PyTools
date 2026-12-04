"""An account is found by the full hash of its GitHub account id. Account ids used to be that hash cut to eight
digits, so two GitHub accounts could land on one PyTools account; those ids stay, new accounts get ids outside
that range, and an existing account is tied to its GitHub account at its next sign-in."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel, create_engine, select

from app.app import app
from app.models import tools as db
from app.routes import auth as auth_routes

from tests.test_auth_routes import FakeGitHub, state_for

# two GitHub account ids whose eight-digit hash is the same
FIRST, SECOND = 710558, 720741
SHARED = 16231491
OWNER_GITHUB = 424242


def test_the_two_ids_really_collide_under_the_old_scheme():
    assert db.hash_id(f"github:{FIRST}") == db.hash_id(f"github:{SECOND}") == SHARED


def remove_accounts(*github_ids):
    with Session(db.engine) as session:
        keys = [db.github_hash(i) for i in github_ids]
        rows = session.exec(select(db.User).where(db.User.github_hash.in_(keys))).all()
        rows += [session.get(db.User, db.hash_id(f"github:{i}")) for i in github_ids]
        for user in {row.id: row for row in rows if row is not None}.values():
            for tool in session.exec(select(db.Tool).where(db.Tool.user_id == user.id)).all():
                db.del_tool(session, tool)
            session.delete(user)
        session.commit()


@pytest.fixture
def sign_in(monkeypatch):
    """sign_in(github id) goes through the real route and returns (client, account id)."""
    monkeypatch.setattr(auth_routes, "OWNER_GITHUB_ID", OWNER_GITHUB)
    used = []

    def sign_in(github_id, login="someone"):
        used.append(github_id)
        monkeypatch.setattr(auth_routes, "github", FakeGitHub({"id": github_id, "login": login}))
        c = TestClient(app)
        r = c.get("/auth/github", params={"code": "abc", "state": state_for(c)}, follow_redirects=False)
        assert r.status_code in (302, 307)
        return c, c.get("/whoami").json()["id"]

    remove_accounts(FIRST, SECOND, 730001, 730002)
    yield sign_in
    remove_accounts(*used)


def user_row(user_id):
    with Session(db.engine) as session:
        return session.get(db.User, user_id)


def test_two_github_accounts_with_the_same_short_hash_get_two_accounts(sign_in):
    first_client, first = sign_in(FIRST, "first")
    second_client, second = sign_in(SECOND, "second")
    assert first != second
    assert first_client.get("/whoami").json() == {"id": first, "alias": "first"}
    assert second_client.get("/whoami").json() == {"id": second, "alias": "second"}


def test_the_same_github_account_comes_back_to_the_same_account(sign_in):
    _, first = sign_in(FIRST)
    _, again = sign_in(FIRST)
    assert first == again


def test_a_new_account_gets_an_id_outside_the_old_range(sign_in):
    _, first = sign_in(730001)
    _, second = sign_in(730002)
    assert first >= db.FIRST_ASSIGNED_USER_ID and second > first
    # so it can be neither the owner's fixed id nor the short hash of anyone who signs in later
    assert auth_routes.OWNER_USER_ID < db.FIRST_ASSIGNED_USER_ID == 10**8


def test_an_existing_account_keeps_its_id_and_is_tied_to_its_github_account(sign_in):
    with Session(db.engine) as session:
        session.add(db.User(id=SHARED, alias="veteran"))
        session.add(db.Tool(name="veterans_tool", code="", user_id=SHARED))
        session.commit()
    assert user_row(SHARED).github_hash is None
    _, veteran = sign_in(FIRST)
    assert veteran == SHARED
    assert user_row(SHARED).github_hash == db.github_hash(FIRST) and user_row(SHARED).alias == "veteran"
    # the GitHub account that shares the short hash no longer lands on it
    stranger_client, stranger = sign_in(SECOND, "stranger")
    assert stranger != SHARED and stranger >= db.FIRST_ASSIGNED_USER_ID
    assert "veterans_tool" not in stranger_client.post("/user/tools").text
    # and the first one still does
    assert sign_in(FIRST)[1] == SHARED


def test_a_stranger_whose_short_hash_is_the_owners_id_does_not_get_the_owners_account(sign_in, monkeypatch):
    monkeypatch.setattr(auth_routes, "OWNER_USER_ID", SHARED)
    with Session(db.engine) as session:
        session.add(db.User(id=SHARED, alias="owner", admin=True))
        session.commit()
    _, stranger = sign_in(FIRST, "stranger")
    assert stranger != SHARED
    assert user_row(SHARED).github_hash is None and user_row(SHARED).alias == "owner"
    assert user_row(stranger).admin is False


def test_the_owner_is_still_recognised_by_the_setting_alone(sign_in):
    _, owner = sign_in(OWNER_GITHUB, "owner")
    assert owner == auth_routes.OWNER_USER_ID
    # nothing is recorded for the owner: without OWNER_GITHUB_ID no login is the owner's
    assert user_row(owner).github_hash is None


def test_the_database_holds_a_hash_and_not_the_github_id(sign_in):
    # the privacy policy: "stored only as a one-way hash, so the database does not hold the id itself"
    _, account = sign_in(730001)
    stored = user_row(account).github_hash
    assert len(stored) == 64 and int(stored, 16) >= 0 and "730001" not in stored
    with db.engine.connect() as conn:
        row = conn.execute(text("SELECT * FROM user WHERE id = :id"), {"id": account}).one()
    assert 730001 not in row and "730001" not in [str(value) for value in row]


def test_one_github_account_cannot_be_tied_to_two_accounts():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(db.User(id=1, github_hash=db.github_hash(5)))
        session.add(db.User(id=2, github_hash=db.github_hash(5)))
        with pytest.raises(IntegrityError):
            session.commit()


def test_accounts_from_before_have_no_hash_and_do_not_clash():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(db.User(id=1))
        session.add(db.User(id=2))
        session.commit()
        assert db.github_account_id(session, 5) >= db.FIRST_ASSIGNED_USER_ID


def test_migration_adds_the_column_and_its_unique_index_to_an_old_database():
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE user (id INTEGER PRIMARY KEY, alias VARCHAR NOT NULL)"))
        conn.execute(text("INSERT INTO user (id, alias) VALUES (16231491, 'veteran')"))
    db.migrate(engine)
    db.migrate(engine)  # safe on every start
    assert "github_hash" in {c["name"] for c in inspect(engine).get_columns("user")}
    indexes = {i["name"]: i for i in inspect(engine).get_indexes("user")}
    assert indexes["ix_user_github_hash"]["unique"] and indexes["ix_user_github_hash"]["column_names"] == ["github_hash"]
    with Session(engine) as session:
        assert db.github_account_id(session, FIRST) == SHARED  # the old account, now tied
        assert db.github_account_id(session, SECOND) >= db.FIRST_ASSIGNED_USER_ID
        assert db.github_account_id(session, FIRST) == SHARED


def test_a_new_database_gets_the_same_index_as_a_migrated_one():
    engine = create_engine("sqlite://")
    SQLModel.metadata.create_all(engine)
    indexes = {i["name"]: i for i in inspect(engine).get_indexes("user")}
    assert indexes["ix_user_github_hash"]["unique"]
    db.migrate(engine)  # nothing to add, nothing fails
