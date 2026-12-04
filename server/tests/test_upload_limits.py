"""What one account may store is bounded: a number of tools per account, and no model build is stored once the
disk that holds the builds is nearly full."""

from collections import namedtuple

import pytest
from fastapi.testclient import TestClient

from app.app import app
from app.models import tools as db
from app.routes import auth as auth_routes
from app.routes import upload as upload_routes

from tests.test_auth_routes import FakeGitHub, state_for
from tests.test_metadata_routes import post, set_user, stored
from tests.test_tool_routes import StubRunner, built
from tests.test_upload_models import MODEL, BuildingRunner, _env, upload
from app.routes import tools as tools_routes

GITHUB_ID = 990011
ME = db.hash_id(f"github:{GITHUB_ID}")
LIMIT = 3
Usage = namedtuple("Usage", "total used free")


def delete_tools_of(user_id):
    with db.Session(db.engine) as session:
        for tool in session.exec(db.select(db.Tool).where(db.Tool.user_id == user_id)).all():
            db.del_tool(session, tool)


def tools_of(user_id):
    with db.Session(db.engine) as session:
        return sorted(session.exec(db.select(db.Tool.name).where(db.Tool.user_id == user_id)).all())


@pytest.fixture
def me(monkeypatch, tmp_path):
    """A signed-in account of its own with no tools, a limit of three, and builds stored under tmp_path."""
    monkeypatch.setattr(auth_routes, "github", FakeGitHub({"id": GITHUB_ID, "login": "hoarder"}))
    monkeypatch.setattr(upload_routes, "MAX_TOOLS_PER_ACCOUNT", LIMIT)
    monkeypatch.setattr(tools_routes, "ENVIRONMENT", _env(tools_routes.ENVIRONMENT, tmp_path))
    monkeypatch.setattr(upload_routes, "ENVIRONMENT", _env(upload_routes.ENVIRONMENT, tmp_path))
    set_user(ME, admin=False, banned=False, banned_until=None)
    delete_tools_of(ME)
    c = TestClient(app)
    assert c.get("/auth/github", params={"code": "abc", "state": state_for(c)}, follow_redirects=False).status_code in (302, 307)
    yield c
    delete_tools_of(ME)
    set_user(ME, admin=False)


def fill(c, monkeypatch):
    for n in range(LIMIT):
        assert post(c, monkeypatch, StubRunner(), f"limit_box_{n}").status_code == 200
    return [f"limit_box_{n}" for n in range(LIMIT)]


def test_an_account_at_the_limit_cannot_create_another_tool(monkeypatch, me):
    names = fill(me, monkeypatch)
    runner = StubRunner()
    r = post(me, monkeypatch, runner, "one_too_many")
    assert r.status_code == 400
    assert f"{LIMIT} tools" in r.json()["detail"] and "delete" in r.json()["detail"].lower()
    assert tools_of(ME) == names
    assert runner.calls == []  # refused before the sandbox was asked anything


def test_the_limit_is_checked_before_the_file_is_read(monkeypatch, me):
    fill(me, monkeypatch)
    monkeypatch.setattr(upload_routes, "_read_code", lambda *args: pytest.fail("the upload was read"))
    assert post(me, monkeypatch, StubRunner(), "one_too_many").status_code == 400


def test_deleting_a_tool_makes_room(monkeypatch, me):
    fill(me, monkeypatch)
    assert me.delete(f"/manage/tool/delete/{stored('limit_box_0')[0]}").status_code == 200
    assert post(me, monkeypatch, StubRunner(), "replacement").status_code == 200
    assert post(me, monkeypatch, StubRunner(), "one_too_many").status_code == 400


def test_an_account_at_the_limit_can_still_edit_its_tools(monkeypatch, me):
    fill(me, monkeypatch)
    tool_id = stored("limit_box_0")[0]
    r = post(me, monkeypatch, StubRunner(), "limit_box_0", url=f"/manage/tool/update/{tool_id}")
    assert r.status_code == 200, r.text


def test_other_accounts_tools_do_not_count(monkeypatch, me):
    someone = 990022
    with db.Session(db.engine) as session:
        db.get_user(session, someone)
        for n in range(LIMIT + 2):
            session.add(db.Tool(name=f"theirs_{n}", code="", user_id=someone))
        session.commit()
    try:
        assert post(me, monkeypatch, StubRunner(), "mine").status_code == 200
    finally:
        delete_tools_of(someone)


def test_an_admin_is_not_limited(monkeypatch, me):
    fill(me, monkeypatch)
    set_user(ME, admin=True)
    assert post(me, monkeypatch, StubRunner(), "admins_extra").status_code == 200


def test_the_owners_account_is_not_limited(monkeypatch):
    # the site's own tools (hundreds) are uploaded under this account by pytools-admin
    owner = db.User(id=auth_routes.OWNER_USER_ID, admin=False)
    with db.Session(db.engine) as session:
        monkeypatch.setattr(upload_routes, "MAX_TOOLS_PER_ACCOUNT", 0)
        upload_routes.require_room_for_a_tool(session, owner)
        with pytest.raises(upload_routes.HTTPException):
            upload_routes.require_room_for_a_tool(session, db.User(id=ME, admin=False))


def test_the_limit_is_one_hundred():
    assert upload_routes.MAX_TOOLS_PER_ACCOUNT == 100


# --- the disk --------------------------------------------------------------------------------------------------


def disk_with(monkeypatch, free):
    seen = []

    def disk_usage(path):
        seen.append(path)
        return Usage(total=80 * 1024**3, used=80 * 1024**3 - free, free=free)

    monkeypatch.setattr(upload_routes.shutil, "disk_usage", disk_usage)
    return seen


def test_a_model_is_stored_while_the_disk_has_room(monkeypatch, me, tmp_path):
    seen = disk_with(monkeypatch, upload_routes.MIN_FREE_BYTES + 1024**2)
    r = upload(me, monkeypatch, BuildingRunner(built(size_mm=[10, 10, 10])))
    assert r.status_code == 200, r.text
    assert tools_of(ME) == ["demo_box"]
    # the models directory does not exist before the first build: the disk is found through its parent
    assert seen and all(tmp_path == path or tmp_path in path.parents or path in tmp_path.parents for path in seen)


def test_a_model_is_refused_when_the_disk_is_nearly_full(monkeypatch, me, tmp_path):
    disk_with(monkeypatch, upload_routes.MIN_FREE_BYTES - 1)
    r = upload(me, monkeypatch, BuildingRunner(built(size_mm=[10, 10, 10])))
    assert r.status_code == 507
    assert "storage" in r.json()["detail"].lower()
    # nothing is kept: no row without its files, no files
    assert tools_of(ME) == []
    assert not (tmp_path / "models").exists() or list((tmp_path / "models").iterdir()) == []


def test_the_build_itself_must_fit_above_the_floor(monkeypatch, me):
    # free space is above the floor now, but would not be once this build's files are written
    build_bytes = len("<model.stl>") + len("<model.step>")
    disk_with(monkeypatch, upload_routes.MIN_FREE_BYTES + build_bytes - 1)
    assert upload(me, monkeypatch, BuildingRunner(built(size_mm=[10, 10, 10]))).status_code == 507
    disk_with(monkeypatch, upload_routes.MIN_FREE_BYTES + build_bytes)
    assert upload(me, monkeypatch, BuildingRunner(built(size_mm=[10, 10, 10]))).status_code == 200


def test_a_script_is_still_accepted_when_the_disk_is_nearly_full(monkeypatch, me):
    # a script stores no build; its code is bounded by the upload size and the tool limit
    disk_with(monkeypatch, 0)
    assert post(me, monkeypatch, StubRunner(), "small_script").status_code == 200


def test_a_refused_rebuild_keeps_the_previous_model(monkeypatch, me, tmp_path):
    disk_with(monkeypatch, upload_routes.MIN_FREE_BYTES * 2)
    assert upload(me, monkeypatch, BuildingRunner(built(size_mm=[10, 10, 10]))).status_code == 200
    tool_id = stored("demo_box")[0]
    before = (tmp_path / "models" / str(tool_id) / "model.stl").read_bytes()

    disk_with(monkeypatch, 0)
    changed = MODEL.replace("size: float = 10", "size: float = 20")
    monkeypatch.setattr(tools_routes, "sandbox", tools_routes.Sandbox(tools_routes.ENVIRONMENT.sandbox, runner=BuildingRunner(built(size_mm=[20, 20, 20]))))
    r = me.post(f"/manage/tool/update/{tool_id}", files={"file": ("demo_box.py", changed.encode(), "text/x-python")})
    assert r.status_code == 507
    with db.Session(db.engine) as session:
        model = session.get(db.Tool, tool_id)
        assert "size: float = 10" in model.code and model.meta["size_mm"] == [10, 10, 10]
    assert (tmp_path / "models" / str(tool_id) / "model.stl").read_bytes() == before
