"""The word filter and the formatter run on text a stranger chose. They must not hold the event loop (the whole
site waits on it) and an upload that needs too long is refused."""

import asyncio
import contextlib
import threading
import time

import black
import pytest
from fastapi import HTTPException

from app.models import tools as db
from app.routes import upload as upload_routes
from sandboxcore.host import Source

SOURCE = Source("python", "demo", "def demo(value: int = 1) -> int:\n    return value\n")


@contextlib.asynccontextmanager
async def ticking():
    """Counts 10 ms ticks on the event loop while the body runs: they only advance while the loop is free."""
    ticks = []

    async def tick():
        while True:
            await asyncio.sleep(0.01)
            ticks.append(1)

    ticker = asyncio.create_task(tick())
    try:
        yield ticks
    finally:
        ticker.cancel()


class FakeUpload:
    filename = "demo.py"

    async def read(self, size):
        return SOURCE.code.encode()


class SlowFilter:
    def __init__(self, seconds, clean=True):
        self.seconds, self.clean, self.thread = seconds, clean, None

    def is_clean(self, text):
        self.thread = threading.current_thread()
        time.sleep(self.seconds)
        return self.clean


async def test_the_loop_keeps_running_while_the_code_is_formatted(monkeypatch):
    def slow_prepare(source):
        time.sleep(0.3)
        raise HTTPException(status_code=400, detail="Line Too Long: stand-in")

    monkeypatch.setattr(db, "prepare_source", slow_prepare)
    async with ticking() as ticks:
        # the formatter's own refusal still reaches the uploader as it did
        with pytest.raises(HTTPException) as info:
            await upload_routes._create_tool(1, SOURCE)
    assert info.value.status_code == 400 and info.value.detail == "Line Too Long: stand-in"
    assert len(ticks) >= 5  # a blocked loop would have counted none


async def test_the_loop_keeps_running_while_the_word_filter_reads_the_code():
    slow = SlowFilter(0.3)
    async with ticking() as ticks:
        source = await upload_routes._read_code(FakeUpload(), slow)
    assert source.code == SOURCE.code
    assert slow.thread is not threading.main_thread()
    assert len(ticks) >= 5


async def test_the_word_filter_still_blocks():
    with pytest.raises(HTTPException) as info:
        await upload_routes._read_code(FakeUpload(), SlowFilter(0, clean=False))
    assert info.value.status_code == 400 and "profanity" in info.value.detail


async def test_formatting_that_takes_too_long_is_refused(monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(upload_routes, "CHECK_SECONDS", 0.1)
    monkeypatch.setattr(db, "prepare_source", lambda source: release.wait(5))
    started = time.monotonic()
    try:
        with pytest.raises(HTTPException) as info:
            await upload_routes._create_tool(1, SOURCE)
    finally:
        release.set()
    assert info.value.status_code == 400 and "too long" in info.value.detail
    assert time.monotonic() - started < 2  # answered at the limit, not when the work ended


async def test_a_word_filter_that_takes_too_long_is_refused(monkeypatch):
    monkeypatch.setattr(upload_routes, "CHECK_SECONDS", 0.1)
    with pytest.raises(HTTPException) as info:
        await upload_routes._read_code(FakeUpload(), SlowFilter(0.5))
    assert info.value.status_code == 400 and "too long" in info.value.detail


async def test_uploads_that_ran_out_of_time_cannot_take_every_worker(monkeypatch):
    """Abandoned checks keep their thread until they end; they are bounded, and later uploads are refused at the
    time limit instead of adding threads without end."""
    release = threading.Event()
    running = []

    def stuck(source):
        running.append(threading.current_thread())
        release.wait(5)

    monkeypatch.setattr(upload_routes, "CHECK_SECONDS", 0.1)
    monkeypatch.setattr(db, "prepare_source", stuck)
    try:
        results = await asyncio.gather(*(upload_routes._create_tool(1, SOURCE) for _ in range(6)), return_exceptions=True)
    finally:
        release.set()
    assert all(isinstance(r, HTTPException) and r.status_code == 400 for r in results)
    assert len(running) <= 2


def test_code_nested_too_deeply_for_the_formatter_is_a_400(monkeypatch):
    def overflow(*args, **kwargs):
        raise RecursionError("maximum recursion depth exceeded")

    monkeypatch.setattr(black, "format_str", overflow)
    with pytest.raises(HTTPException) as info:
        db.format_source(SOURCE.code)
    assert info.value.status_code == 400 and "Syntax Error" in info.value.detail


def test_a_stored_tool_the_formatter_cannot_follow_does_not_stop_the_start(monkeypatch):
    from sqlmodel import Session, SQLModel, create_engine

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(db.Tool(name="deep", code="x = 1\n", user_id=1))
        session.commit()

    def overflow(*args, **kwargs):
        raise RecursionError("maximum recursion depth exceeded")

    # stored tools are formatted in the child process (tests/test_stored_format.py); should the formatter ever
    # run or fail inside the app all the same, the tool is skipped and the start goes on
    monkeypatch.setattr(black, "format_str", overflow)
    monkeypatch.setattr(db, "format_upload", lambda code, seconds=None: db.format_source(code))
    assert db.format_stored_tools(engine) == 0
    monkeypatch.setattr(black, "__version__", "0.0.0")  # another black: the pass runs again
    monkeypatch.setattr(db, "format_upload", overflow)
    assert db.format_stored_tools(engine) == 0
