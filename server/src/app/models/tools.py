from fastapi import Depends, HTTPException
from typing import Annotated, Optional, Any
from profanityfilter import ProfanityFilter
from sqlmodel import (
    Field,
    Session,
    SQLModel,
    create_engine,
    select,
    Relationship,
    JSON,
    Column,
)
import hashlib
from datetime import datetime, timedelta, timezone
from dataclasses import dataclass
from sqlalchemy import func, inspect, or_, text, update
import json
import logging
import black

from app import ENVIRONMENT
from sandboxcore.host import Signature, Source

logger = logging.getLogger("uvicorn.error")

sqlite_url = f"sqlite:///{ENVIRONMENT.DATABASE}"
connect_args = {"check_same_thread": False}
engine = create_engine(sqlite_url, connect_args=connect_args)


def hash_id(id: str) -> int:
    return int(hashlib.sha256(id.encode()).hexdigest(), 16) % 10**8


class User(SQLModel, table=True):
    id: int = Field(default=None, primary_key=True)
    alias: str = Field(default="annonymous")
    # roles live in the database: an admin is made with an UPDATE, never named in code
    admin: bool = Field(default=False)
    banned: bool = Field(default=False)
    banned_until: Optional[datetime] = Field(default=None)  # a ban lifts itself after this (UTC)
    # which GitHub account signs in to this one (github_hash()); empty until an older account's next sign-in
    github_hash: Optional[str] = Field(default=None, index=True, unique=True)
    # Which of the account's logins still count. The session cookie carries the number it was issued with and is
    # a login only while the two are equal; logging out adds one, which ends every cookie issued before, copies
    # included (the cookie itself cannot be taken back: it lives in the browser, signed).
    session_version: int = Field(default=0, sa_column_kwargs={"server_default": "0"})
    tools: Optional[list["Tool"]] = Relationship(back_populates="user")

    def __init__(self, **data: Any):
        if "id" in data and isinstance(data["id"], str):
            data["id"] = hash_id(data["id"])
        super().__init__(**data)


class Tool(SQLModel, table=True):
    id: int = Field(default=None, primary_key=True)
    name: str
    code: str
    arguments: dict[str, tuple[str, str]] = Field(default={}, sa_column=Column(JSON))
    up_votes: list["UpVote"] = Relationship(back_populates="tool")
    down_votes: list["DownVote"] = Relationship(back_populates="tool")
    reports: list["Report"] = Relationship(back_populates="tool")
    usage: int = Field(default=0)
    # "model" when the entrypoint declares a CadQuery return and its upload build passed, else "script"
    kind: str = Field(default="script", sa_column_kwargs={"server_default": "script"})
    # a model's default build: the thumbnail (an SVG line drawing) and the measurements
    preview_svg: str = Field(default="", sa_column_kwargs={"server_default": ""})
    meta: dict = Field(default={}, sa_column=Column(JSON))
    public: bool = Field(default=False)
    annonymous: bool = Field(default=True)
    user_id: int = Field(default=None, foreign_key="user.id")
    user: User = Relationship(back_populates="tools")


class UpVote(SQLModel, table=True):
    id: int = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id")
    tool_id: int = Field(foreign_key="tool.id")
    tool: Tool = Relationship(back_populates="up_votes")


class DownVote(SQLModel, table=True):
    id: int = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id")
    tool_id: int = Field(foreign_key="tool.id")
    tool: Tool = Relationship(back_populates="down_votes")


class Report(SQLModel, table=True):
    id: int = Field(default=None, primary_key=True)
    user_id: int = Field(foreign_key="user.id")
    tool_id: int = Field(foreign_key="tool.id")
    tool: Tool = Relationship(back_populates="reports")
    reason: str


def get_user(session: Session, id: int) -> User:
    statement = select(User).where(User.id == id)
    existing_user = session.exec(statement).first()

    if existing_user:
        return existing_user
    else:
        new_user = User(id=id)
        session.add(new_user)
        session.commit()
        session.refresh(new_user)
        return new_user


# Account ids used to be hash_id() of the GitHub account id: eight digits, so two GitHub accounts could share one.
# Those ids stay; accounts made since are numbered from here, outside the range of every hash_id().
FIRST_ASSIGNED_USER_ID = 10**8


def github_hash(github_id: int) -> str:
    """What the database keeps of a GitHub account id: its whole SHA-256, never the id itself."""
    return hashlib.sha256(f"github:{github_id}".encode()).hexdigest()


def github_account_id(session: Session, github_id: int, reserved: tuple[int, ...] = ()) -> int:
    """The id of the account a GitHub account signs in to, made or tied to it when this is its first sign-in
    since accounts are found by github_hash. `reserved` ids are never tied to a GitHub account here."""
    key = github_hash(github_id)
    known = session.exec(select(User).where(User.github_hash == key)).first()
    if known is not None:
        return known.id
    # an account from before: it sits at the short hash and is not tied to a GitHub account yet
    older = session.get(User, hash_id(f"github:{github_id}"))
    if older is not None and older.github_hash is None and older.id not in reserved:
        older.github_hash = key
        session.add(older)
        session.commit()
        return older.id
    highest = session.exec(select(func.max(User.id))).one() or 0
    new_user = User(id=max(highest + 1, FIRST_ASSIGNED_USER_ID), github_hash=key)
    session.add(new_user)
    session.commit()
    return new_user.id


def search_tools(
    session: Session,
    words: list[str],
    start: int,
    end: int,
    only_public: bool = True,
    category: Optional[str] = None,
    kind: Optional[str] = None,
) -> list[tuple[int, str, str]]:
    """(id, name, kind) of the tools where every word matches the name (substring) or a tag (exact; the last word,
    still being typed, by prefix), optionally within a category slug or leaf path and of one kind, in id order."""
    from app import categories
    from app.metadata.categories import tool_ids_in
    from app.metadata.tags import ToolTag, escape_like

    conditions = [Tool.public == True] if only_public else []  # noqa: E712
    for i, word in enumerate(w.lower() for w in words):
        pattern = escape_like(word)
        last = i == len(words) - 1
        tag = ToolTag.tag.like(pattern + "%", escape="\\") if last else ToolTag.tag == word
        by_tag = Tool.id.in_(select(ToolTag.tool_id).where(tag))
        conditions.append(or_(Tool.name.ilike(f"%{pattern}%", escape="\\"), by_tag))
    if category is not None:
        paths = categories.paths_under(category) or ([category] if categories.is_leaf(category) else [])
        conditions.append(Tool.id.in_(tool_ids_in(paths)))
    if kind is not None:
        conditions.append(Tool.kind == kind)
    statement = select(Tool.id, Tool.name, Tool.kind).where(*conditions).order_by(Tool.id).offset(start).limit(end - start)
    return session.exec(statement).all()


@dataclass
class ToolSummary:
    tool: Tool
    up: int
    down: int
    reports: int


@dataclass
class AccountSummary:
    """An account with its tools and the votes/reports totalled over them (an admin's profile)."""

    user: User
    tools: list[ToolSummary]
    up: int
    down: int
    reports: int


def _counts(session: Session, model, column) -> dict[int, int]:
    rows = session.exec(select(column, func.count()).select_from(model).group_by(column)).all()
    return {tool_id: n for tool_id, n in rows}


def get_users_with_tools(session: Session) -> list[AccountSummary]:
    """Every account (oldest first) with its tools and vote/report totals, for an admin's profile."""
    ups, downs, reports = (_counts(session, M, M.tool_id) for M in (UpVote, DownVote, Report))
    accounts = []
    for user in session.exec(select(User).order_by(User.id)).all():
        tools = [
            ToolSummary(t, ups.get(t.id, 0), downs.get(t.id, 0), reports.get(t.id, 0))
            for t in session.exec(select(Tool).where(Tool.user_id == user.id).order_by(Tool.id)).all()
        ]
        accounts.append(
            AccountSummary(user, tools, sum(t.up for t in tools), sum(t.down for t in tools), sum(t.reports for t in tools))
        )
    return accounts


BAN_PERIODS_MONTHS = (1, 6, 12)


def set_banned(session: Session, user_id: int, months: Optional[int]) -> None:
    """Ban an account for `months` (its tools are unpublished) or lift the ban with None
    (the tools stay private until the user publishes them again)."""
    user = session.get(User, user_id)
    if user is None:
        return
    if months is None:
        user.banned, user.banned_until = False, None
    else:
        user.banned = True
        user.banned_until = datetime.now(timezone.utc) + timedelta(days=30 * months)
        for tool in session.exec(select(Tool).where(Tool.user_id == user_id)).all():
            tool.public = False
    session.commit()


def lift_expired_ban(session: Session, user: User) -> bool:
    """Clear a ban whose period has passed; True when it was lifted."""
    until = user.banned_until
    if until is not None and until.tzinfo is None:
        until = until.replace(tzinfo=timezone.utc)  # stored values may come back naive
    if user.banned and until is not None and until <= datetime.now(timezone.utc):
        user.banned, user.banned_until = False, None
        session.add(user)
        session.commit()
        return True
    return False


VOTE_MODELS = {"up": UpVote, "down": DownVote}


def user_vote(session: Session, user_id: int, tool_id: int) -> Optional[str]:
    """'up', 'down' or None: the vote this user has on the tool."""
    for direction, model in VOTE_MODELS.items():
        if session.exec(select(model).where(model.user_id == user_id, model.tool_id == tool_id)).first():
            return direction
    return None


def set_vote(session: Session, user_id: int, tool_id: int, direction: str) -> Optional[str]:
    """One vote per user per tool: voting the same way again removes it, the other way switches it.
    Returns the vote left in place."""
    current = user_vote(session, user_id, tool_id)
    for model in VOTE_MODELS.values():
        for vote in session.exec(select(model).where(model.user_id == user_id, model.tool_id == tool_id)).all():
            session.delete(vote)
    result = None
    if current != direction:
        session.add(VOTE_MODELS[direction](user_id=user_id, tool_id=tool_id))
        result = direction
    session.commit()
    return result


def vote_counts(session: Session, tool_id: int) -> tuple[int, int]:
    up = session.exec(select(func.count()).select_from(UpVote).where(UpVote.tool_id == tool_id)).one()
    down = session.exec(select(func.count()).select_from(DownVote).where(DownVote.tool_id == tool_id)).one()
    return int(up), int(down)


def add_report(session: Session, user_id: int, tool_id: int, reason: str) -> None:
    """One report per user per tool; reporting again replaces the reason."""
    report = session.exec(select(Report).where(Report.user_id == user_id, Report.tool_id == tool_id)).first()
    if report is None:
        report = Report(user_id=user_id, tool_id=tool_id, reason=reason)
    report.reason = reason
    session.add(report)
    session.commit()


def has_reported(session: Session, user_id: int, tool_id: int) -> bool:
    return session.exec(select(Report).where(Report.user_id == user_id, Report.tool_id == tool_id)).first() is not None


def end_sessions(session: Session, user_id: int) -> None:
    """End every login of the account: no session cookie issued until now is accepted again."""
    # counted in the database, so two logouts at the same moment cannot lose one
    session.exec(update(User).where(User.id == user_id).values(session_version=User.session_version + 1))
    session.commit()


def get_user_by_id(session: Session, user_id: int) -> Optional[User]:
    return session.get(User, user_id)


def get_user_tools(session: Session, user: User) -> list[Tool]:
    statement = select(Tool).where(Tool.user_id == user.id)
    result = session.exec(statement).all()
    return list(result)


def add_tool(session: Session, tool: Tool):
    session.add(tool)
    session.commit()


def get_tool(session: Session, id: Optional[int]):
    statement = select(Tool).where(Tool.id == id)
    result = session.exec(statement)
    return result.first()


def del_tool(session: Session, tool: Tool):
    if not tool:
        return False
    from app import metadata

    metadata.delete_all(session, tool.id)  # no cascade in SQLite: a reused id must not inherit them
    session.delete(tool)
    session.commit()
    return True


def get_tool_by_id(session: Session, tool_id: int) -> Tool | None:
    conditions = [Tool.id == tool_id]
    statement = select(Tool).where(*conditions)
    result = session.exec(statement).first()
    return result


# columns added after the first release; create_all never alters existing tables
MIGRATIONS = [
    ("user", "admin", "BOOLEAN NOT NULL DEFAULT 0"),
    ("user", "banned", "BOOLEAN NOT NULL DEFAULT 0"),
    ("user", "banned_until", "DATETIME"),
    ("tool", "kind", "VARCHAR NOT NULL DEFAULT 'script'"),
    ("tool", "preview_svg", "VARCHAR NOT NULL DEFAULT ''"),
    ("tool", "meta", "JSON"),
    ("user", "github_hash", "VARCHAR"),
    ("user", "session_version", "INTEGER NOT NULL DEFAULT 0"),
]
# indexes on those columns, named as create_all names them in a new database
MIGRATION_INDEXES = [
    ("user", "CREATE UNIQUE INDEX IF NOT EXISTS ix_user_github_hash ON user (github_hash)"),
]


def migrate(engine_) -> None:
    """Add any missing columns from MIGRATIONS; safe to run on every start."""
    inspector = inspect(engine_)
    for table, column, definition in MIGRATIONS:
        if table in inspector.get_table_names():
            present = {c["name"] for c in inspector.get_columns(table)}
            if column not in present:
                with engine_.begin() as conn:
                    conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {definition}"))
    for table, statement in MIGRATION_INDEXES:
        if table in inspector.get_table_names():
            with engine_.begin() as conn:
                conn.execute(text(statement))


class DoneMigration(SQLModel, table=True):
    """One-time data migrations that have run."""

    name: str = Field(primary_key=True)


# The DoneMigration row that names the formatter the stored tools were last brought up to; the black version and
# the line length follow it. There is one such row at a time.
STORED_FORMAT_PREFIX = "stored-format:"
# All the time one start may spend on reformatting stored tools. A tool takes a fraction of a second; one that
# needs the whole of FORMAT_SECONDS is skipped, and enough of those must not keep the site down for long.
STORED_FORMAT_SECONDS = 300


def stored_format_name() -> str:
    """What DoneMigration holds once the stored tools were formatted by this black at this line length."""
    return f"{STORED_FORMAT_PREFIX}black-{black.__version__}-{MAX_LINE_LENGTH}"


def format_stored_tools(engine_) -> int:
    """Bring every stored tool up to the upload standard (black at the page's line length,
    one trailing newline). Returns how many tools changed.

    The site does not answer while this runs, and the code is whatever users stored. So the pass runs only on the
    first start with a new black (or line length), the only time its result can differ: DoneMigration remembers
    the formatter it last ran with. Each tool is formatted in the child process uploads use (format_upload), with
    its time and memory limit, never inside the app. A tool the formatter cannot parse, takes too long over or
    dies on is left as it is and logged; it is not tried again until black changes.
    """
    import time

    name = stored_format_name()
    changed = skipped = 0
    with Session(engine_) as session:
        if session.get(DoneMigration, name) is not None:
            return 0
        earlier = select(DoneMigration).where(DoneMigration.name.startswith(STORED_FORMAT_PREFIX, autoescape=True))
        for row in session.exec(earlier).all():
            session.delete(row)
        session.add(DoneMigration(name=name))
        deadline = time.monotonic() + STORED_FORMAT_SECONDS
        tools = session.exec(select(Tool).order_by(Tool.id)).all()
        for position, tool in enumerate(tools):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                skipped += len(tools) - position
                logger.warning("out of time: the stored tools from id %s on were not reformatted", tool.id)
                break
            try:
                formatted = format_upload(tool.code, seconds=min(FORMAT_SECONDS, remaining))
            except HTTPException as e:
                logger.warning("tool %s (%s) not reformatted: %s", tool.id, tool.name, e.detail)
                skipped += 1
                continue
            except Exception as e:  # no formatter process at all, output that is not text: never a reason not to start
                logger.warning("tool %s (%s) not reformatted: %r", tool.id, tool.name, e)
                skipped += 1
                continue
            if formatted != tool.code:
                tool.code = formatted
                session.add(tool)
                changed += 1
        session.commit()
    logger.info("stored tools checked against %s: %s reformatted, %s left as they were", name, changed, skipped)
    return changed


def copy_json_tags(engine_) -> int:
    """Tags used to live in a JSON column on the tool row, read from line 1 with the tool name appended. Copy
    them into ToolTag once; the old column is left in place, unused."""
    from app.metadata import MetadataError
    from app.metadata.tags import ToolTag, normalise

    copied = 0
    with Session(engine_) as session:
        if session.get(DoneMigration, "json-tags") is not None:
            return 0
        session.add(DoneMigration(name="json-tags"))
        if "tags" not in {c["name"] for c in inspect(engine_).get_columns("tool")}:
            session.commit()  # a fresh database: nothing to copy, ever
            return 0
        for tool_id, name, raw in session.exec(text("SELECT id, name, tags FROM tool")).all():
            tags: list[str] = []
            try:
                values = json.loads(raw) if raw else []
            except ValueError:
                values = []
            for value in values if isinstance(values, list) else []:
                try:
                    tag = normalise(str(value))
                except MetadataError:
                    logger.info("tool %s: old tag %r skipped", tool_id, value)
                    continue
                if tag != name.lower() and tag not in tags:
                    tags.append(tag)
            for position, tag in enumerate(tags[:10]):
                session.add(ToolTag(tool_id=tool_id, tag=tag, position=position))
            copied += len(tags[:10])
        session.commit()
    if copied:
        logger.info("copied %s tag(s) from the old JSON column", copied)
    return copied


def create_db_and_tables():
    import app.metadata  # noqa: F401  (registers the metadata tables with SQLModel)

    SQLModel.metadata.create_all(engine)
    migrate(engine)
    copy_json_tags(engine)
    format_stored_tools(engine)


def get_session():
    with Session(engine) as session:
        yield session


# words the stock profanity list flags that a CAD model cannot do without
HARDWARE_WORDS = ("screw", "screws", "knob", "knobs")


def get_filter():
    pf = ProfanityFilter()
    for word in HARDWARE_WORDS:
        try:
            pf.remove_word(word)
        except ValueError:  # not on the stock list in this version of the filter
            pass
    yield pf


SessionDep = Annotated[Session, Depends(get_session)]
FilterDep = Annotated[ProfanityFilter, Depends(get_filter)]


MAX_LINE_LENGTH = 120


def check_line_lengths(tool_source: str) -> None:
    """Uploaded code is shown as-is on the tool page; keep every line within the page's width."""
    for number, line in enumerate(tool_source.splitlines(), 1):
        if len(line) > MAX_LINE_LENGTH:
            detail = f"Line Too Long: line {number} has {len(line)} characters, wrap lines at {MAX_LINE_LENGTH}"
            raise HTTPException(status_code=400, detail=detail)


def format_source(tool_source: str) -> str:
    """Uploads are stored black-formatted at the page's line length and end with a newline,
    so every tool on the site reads the same way whatever editor it came from.
    """
    try:
        formatted = black.format_str(tool_source, mode=black.Mode(line_length=MAX_LINE_LENGTH))
    except black.InvalidInput as e:
        raise HTTPException(status_code=400, detail=f"Python Syntax Error: {e}")
    except RecursionError:
        # brackets or expressions nested deeper than the formatter can follow
        raise HTTPException(status_code=400, detail="Python Syntax Error: the code is nested too deeply to format")
    if not formatted.endswith("\n"):
        formatted += "\n"
    return formatted


# how long the formatter may work on one upload before its process is stopped
FORMAT_SECONDS = 10
# all the formatter's process gets from the app's environment: never the session key or the OAuth secret
FORMAT_CHILD_ENVIRONMENT = ("PATH", "HOME", "LANG", "LC_ALL", "SYSTEMROOT", "TEMP", "TMP")


def format_child() -> str:
    """The script the formatter's process runs (app/utility/format_child.py)."""
    from pathlib import Path

    return str(Path(__file__).parent.parent / "utility" / "format_child.py")


def format_upload(tool_source: str, seconds: Optional[float] = None) -> str:
    """format_source for code a user wrote (an upload, or a stored tool at start-up): the same result, worked out
    in a child process. On some input black runs for minutes, takes memory without bound or ends its process;
    the child is stopped at FORMAT_SECONDS (or the shorter `seconds`) and takes only itself down. Blocks while
    the child works: call it off the event loop.
    """
    import os
    import subprocess
    import sys

    environment = {name: os.environ[name] for name in FORMAT_CHILD_ENVIRONMENT if name in os.environ}
    try:
        child = subprocess.run(
            [sys.executable, "-I", format_child(), str(MAX_LINE_LENGTH)],
            input=tool_source.encode("utf-8"),
            capture_output=True,
            timeout=FORMAT_SECONDS if seconds is None else seconds,  # the child is killed when it runs out
            env=environment,
        )
    except subprocess.TimeoutExpired:
        raise HTTPException(status_code=400, detail="Python Syntax Error: the code took too long to format, simplify it")
    try:
        reply = json.loads(child.stdout) if child.returncode == 0 else None
    except ValueError:
        reply = None
    if not isinstance(reply, dict) or not isinstance(reply.get("formatted", reply.get("error")), str):
        logger.warning("the formatter's process ended with %s: %s", child.returncode, child.stderr[-300:])
        raise HTTPException(status_code=400, detail="Python Syntax Error: the code could not be formatted")
    if "error" in reply:
        raise HTTPException(status_code=400, detail=f"Python Syntax Error: {reply['error']}")
    formatted = reply["formatted"]
    if not formatted.endswith("\n"):
        formatted += "\n"
    return formatted


def prepare_source(source: Source) -> Source:
    """The code as it is stored: black-formatted at the page's line length, every line within it."""
    code = format_upload(source.code)
    # black wraps code but leaves long strings and comments alone, so those still need the author
    check_line_lengths(code)
    return Source(source.language, source.entrypoint, code)


def create_tool(user_id: int, source: Source, signature: Signature) -> Tool:
    """A tool from prepared code and the signature the sandbox read from it (Sandbox.inspect). A tool that declares
    a CadQuery return is a model candidate: the upload builds it before it is stored (routes/upload.py)."""
    from app.models.kind import declares_model

    if declares_model(signature.returns):
        # a model's file parameter is optional: without a file it builds a demo (the upload build passes no file)
        for parameter in signature.parameters:
            if parameter.kind == "file" and parameter.default != "None":
                detail = (
                    f"Argument Error: '{parameter.name}' is a Path: give it a default of None and build a demo when "
                    "it is None"
                )
                raise HTTPException(status_code=400, detail=detail)
    return Tool(
        kind="model" if declares_model(signature.returns) else "script",
        name=source.entrypoint,
        code=source.code,
        arguments=signature.to_arguments(),
        user_id=user_id,
    )
