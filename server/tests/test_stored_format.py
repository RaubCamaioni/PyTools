"""The start-up pass that brings stored tools up to the upload standard. The site does not answer while it runs
and the code is whatever users stored, so each tool is formatted in the limited child process uploads use, a
tool that fails is skipped, and the pass runs only on the first start with a new black."""

import time

import black
import pytest
from fastapi import HTTPException
from sqlmodel import Session, SQLModel, create_engine, select

import app.metadata  # noqa: F401  (registers the metadata tables)
from app.models import tools as db

UNFORMATTED = "def a(x:int=1)->int:\n  return x"
FORMATTED = "def a(x: int = 1) -> int:\n    return x\n"


def engine_with(*codes):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        for number, code in enumerate(codes, 1):
            session.add(db.Tool(id=number, name=f"tool{number}", code=code, user_id=1))
        session.commit()
    return engine


def codes(engine):
    with Session(engine) as session:
        return [tool.code for tool in session.exec(select(db.Tool).order_by(db.Tool.id))]


def markers(engine):
    with Session(engine) as session:
        return [row.name for row in session.exec(select(db.DoneMigration)) if row.name.startswith(db.STORED_FORMAT_PREFIX)]


def stand_in(monkeypatch, tmp_path, body):
    script = tmp_path / "child.py"
    script.write_text(body)
    monkeypatch.setattr(db, "format_child", lambda: str(script))


def test_stored_tools_are_formatted_in_the_child_never_inside_the_app(monkeypatch):
    monkeypatch.setattr(db, "format_source", lambda code: pytest.fail("a stored tool was formatted inside the app"))
    monkeypatch.setattr(black, "format_str", lambda *a, **k: pytest.fail("a stored tool was formatted inside the app"))
    engine = engine_with(UNFORMATTED)
    assert db.format_stored_tools(engine) == 1
    assert codes(engine) == [FORMATTED]


def test_the_pass_runs_once_for_a_black_version(monkeypatch):
    engine = engine_with(UNFORMATTED)
    assert db.format_stored_tools(engine) == 1
    assert markers(engine) == [f"stored-format:black-{black.__version__}-{db.MAX_LINE_LENGTH}"]

    # every later start with the same black: no formatter process is started at all
    monkeypatch.setattr(db, "format_upload", lambda *a, **k: pytest.fail("the pass ran again with the same black"))
    assert db.format_stored_tools(engine) == 0
    assert db.format_stored_tools(engine) == 0


def test_a_new_black_runs_the_pass_again_and_replaces_the_record(monkeypatch):
    engine = engine_with(FORMATTED)
    assert db.format_stored_tools(engine) == 0
    seen = []

    def newer(code, seconds=None):
        seen.append(code)
        return code.replace("return x", "return (x)")

    monkeypatch.setattr(black, "__version__", "99.1.0")
    monkeypatch.setattr(db, "format_upload", newer)
    assert db.format_stored_tools(engine) == 1
    assert seen == [FORMATTED] and "return (x)" in codes(engine)[0]
    assert markers(engine) == [f"stored-format:black-99.1.0-{db.MAX_LINE_LENGTH}"]  # one record, the newest
    assert db.format_stored_tools(engine) == 0 and len(seen) == 1


def test_a_tool_whose_formatting_never_ends_is_skipped_and_the_start_goes_on(monkeypatch, tmp_path):
    # the review's check: formatting that would take a minute must not hold the start for a minute
    stand_in(monkeypatch, tmp_path, "import time\ntime.sleep(60)\n")
    monkeypatch.setattr(db, "FORMAT_SECONDS", 0.5)
    engine = engine_with(UNFORMATTED)
    started = time.monotonic()
    assert db.format_stored_tools(engine) == 0
    assert time.monotonic() - started < 8
    assert codes(engine) == [UNFORMATTED]  # left as it was, not dropped

    # and it is not tried again at the next start: one slow start per black version, not one per restart
    started = time.monotonic()
    assert db.format_stored_tools(engine) == 0
    assert time.monotonic() - started < 0.4


def test_a_tool_that_ends_the_formatters_process_is_skipped(monkeypatch, tmp_path):
    stand_in(monkeypatch, tmp_path, "import os\nos._exit(139)\n")
    engine = engine_with(UNFORMATTED, UNFORMATTED)
    assert db.format_stored_tools(engine) == 0
    assert codes(engine) == [UNFORMATTED, UNFORMATTED]


def test_one_failing_tool_does_not_stop_the_others(monkeypatch):
    def picky(code, seconds=None):
        if "broken" in code:
            raise HTTPException(status_code=400, detail="Python Syntax Error: no")
        if "crash" in code:
            raise OSError("no process could be started")  # not a formatter answer at all
        return FORMATTED

    monkeypatch.setattr(db, "format_upload", picky)
    engine = engine_with("def (broken", "crash", UNFORMATTED)
    assert db.format_stored_tools(engine) == 1
    assert codes(engine) == ["def (broken", "crash", FORMATTED]


def test_the_whole_pass_has_a_time_limit(monkeypatch):
    # many tools that each take the formatter's whole time limit must not add up without bound
    monkeypatch.setattr(db, "STORED_FORMAT_SECONDS", 0)
    monkeypatch.setattr(db, "format_upload", lambda *a, **k: pytest.fail("formatted after the time was up"))
    engine = engine_with(UNFORMATTED, UNFORMATTED)
    assert db.format_stored_tools(engine) == 0
    assert codes(engine) == [UNFORMATTED, UNFORMATTED]
    assert len(markers(engine)) == 1  # the next start does not try again


def test_each_tool_gets_no_more_than_the_time_that_is_left(monkeypatch):
    given = []

    def record(code, seconds=None):
        given.append(seconds)
        return code

    monkeypatch.setattr(db, "STORED_FORMAT_SECONDS", 3)
    monkeypatch.setattr(db, "format_upload", record)
    db.format_stored_tools(engine_with(FORMATTED))
    assert len(given) == 1 and 0 < given[0] <= 3
