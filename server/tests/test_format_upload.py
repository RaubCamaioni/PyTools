"""An upload is formatted in a child process: on some input black runs for minutes or ends its whole process,
and neither may happen inside the web app."""

import json
import os
import time

import pytest
from fastapi import HTTPException

from app.models import tools as db

SAMPLES = [
    "def demo(value:int=1)->int:\n  return  value",
    "# tag\nimport os\ndef demo(value:int=1)->int:\n  return  value\n\n\n",
    "x = max(" + ", ".join(f"value_{n}" for n in range(30)) + ")\r\n",
    "text = 'café ☃'\n",
    "",
]


@pytest.mark.parametrize("code", SAMPLES)
def test_the_child_formats_exactly_as_the_app_does(code):
    assert db.format_upload(code) == db.format_source(code)


def test_a_syntax_error_is_reported_as_before():
    with pytest.raises(HTTPException) as in_app:
        db.format_source("def (broken")
    with pytest.raises(HTTPException) as in_child:
        db.format_upload("def (broken")
    assert in_child.value.status_code == 400 and in_child.value.detail == in_app.value.detail


def test_prepare_source_uses_the_child(monkeypatch):
    from sandboxcore.host import Source

    monkeypatch.setattr(db, "format_source", lambda code: pytest.fail("an upload was formatted inside the app"))
    prepared = db.prepare_source(Source("python", "demo", "def demo(value:int=1)->int:\n  return  value"))
    assert prepared.code == "def demo(value: int = 1) -> int:\n    return value\n"


def test_code_the_formatter_cannot_finish_is_refused_at_the_time_limit(monkeypatch):
    # valid Python that black needs about half a minute for when it runs inside the app
    slow = "x = " + "1 if y else " * 2000 + "2\n"
    monkeypatch.setattr(db, "FORMAT_SECONDS", 1)
    started = time.monotonic()
    with pytest.raises(HTTPException) as info:
        db.format_upload(slow)
    # stopped at the limit; where the stack is small (Windows) the child dies of the nesting before that
    assert info.value.status_code == 400
    assert "too long" in info.value.detail or "could not be formatted" in info.value.detail
    assert time.monotonic() - started < 8


def test_code_that_ends_the_formatters_process_does_not_end_the_app():
    # deep nesting overflows the stack of the compiled formatter on some platforms: no exception, the process dies
    deep = "x = " + "(" * 3000 + "1" + ")" * 3000 + "\n"
    try:
        assert db.format_upload(deep).startswith("x = ")
    except HTTPException as refused:
        assert refused.status_code == 400


def stand_in(monkeypatch, tmp_path, body):
    script = tmp_path / "child.py"
    script.write_text(body)
    monkeypatch.setattr(db, "format_child", lambda: str(script))


def test_a_child_that_does_not_finish_is_stopped_at_the_time_limit(monkeypatch, tmp_path):
    stand_in(monkeypatch, tmp_path, "import time\ntime.sleep(60)\n")
    monkeypatch.setattr(db, "FORMAT_SECONDS", 0.5)
    started = time.monotonic()
    with pytest.raises(HTTPException) as info:
        db.format_upload("x = 1\n")
    assert info.value.status_code == 400 and "too long" in info.value.detail
    assert time.monotonic() - started < 8


def test_a_child_that_dies_is_a_400(monkeypatch, tmp_path):
    stand_in(monkeypatch, tmp_path, "import os\nos._exit(139)\n")
    with pytest.raises(HTTPException) as info:
        db.format_upload("x = 1\n")
    assert info.value.status_code == 400 and "could not be formatted" in info.value.detail


@pytest.mark.parametrize("output", ["", "not json", "[]", '{"formatted": 5}', '{"other": "x"}'])
def test_a_child_that_answers_nonsense_is_a_400(monkeypatch, tmp_path, output):
    stand_in(monkeypatch, tmp_path, f"import sys\nsys.stdout.write({output!r})\n")
    with pytest.raises(HTTPException) as info:
        db.format_upload("x = 1\n")
    assert info.value.status_code == 400


def test_the_child_is_not_given_the_apps_secrets(monkeypatch, tmp_path):
    monkeypatch.setenv("GITHUB_CLIENT_SECRET", "hunter2")
    assert "SESSION_KEY" in os.environ
    stand_in(
        monkeypatch,
        tmp_path,
        "import json, os, sys\nsys.stdout.write(json.dumps({'formatted': json.dumps(sorted(os.environ))}))\n",
    )
    names = json.loads(db.format_upload("x = 1\n"))
    assert "SESSION_KEY" not in names and "GITHUB_CLIENT_SECRET" not in names and "DATABASE" not in names
