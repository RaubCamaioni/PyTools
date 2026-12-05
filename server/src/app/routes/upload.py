import asyncio
import concurrent.futures
from fastapi import Request, APIRouter, UploadFile, Query
from fastapi.responses import HTMLResponse
from fastapi.exceptions import HTTPException
from app import metadata
from app.models import tools
from app.routes import tools as tools_routes
from sandboxcore.host import SandboxBusy, SandboxUnavailable, SignatureError, Source, SourceError, accept_source
from sandboxcore.source import MAX_CODE_BYTES
from app.models.tools import SessionDep, User, FilterDep, lift_expired_ban
from app.routes.auth import current_user, session_account
from app import TEMPLATES, ENVIRONMENT, logger
from app.utility.build_files import MAX_BYTES, checked_meta, read_build_file
from typing import Optional
import shutil
from urllib.parse import parse_qsl

router = APIRouter()


@router.delete("/manage/tool/delete/{id}", response_class=HTMLResponse)
async def tool_delete(
    request: Request,
    id: int,
    session: SessionDep,
):
    user = current_user(request, session)
    if user is None:
        logger.info("user is not logged in")
        return HTMLResponse(status_code=407)

    tool = tools.get_tool(session, id)
    if tool is None:
        logger.info("unable to find tool")
        return HTMLResponse(status_code=404)

    # the owner, or an admin removing an offending upload
    if user.id != tool.user_id and not user.admin:
        logger.info("tool does not belong to user")
        return HTMLResponse(status_code=404)

    tools.del_tool(session, tool)
    forget_build(id)
    return HTMLResponse(status_code=200)


@router.get("/manage/tool/upload", response_class=HTMLResponse)
async def tool_upload_get(request: Request):
    return TEMPLATES.TemplateResponse(
        request,
        "pages/upload.html",
        {
            "header_title": "upload",
            "request": request,
            "root_path": request.scope.get("root_path"),
        },
    )


async def validate_model(tool: tools.Tool) -> dict:
    """Build the model once with its defaults in the sandbox. Returns the export dict (stl, step,
    preview, meta) or raises a 400 with the reason the build failed; an upload that cannot build
    is never stored.
    """
    from app.routes.tools import build_failure, build_model

    result = await build_model(tool, {})
    failure = build_failure(result)
    if failure is not None:
        raise HTTPException(status_code=400, detail=f"Model Build Failed: {failure}")
    return result.value


def read_default_build(build: dict) -> dict:
    """Everything the default build produced, read and checked before anything is stored: a bad file rejects
    the upload with nothing saved and the previous build kept."""
    # read again through the same checks (OutputFile.read): never a link or a FIFO the model left behind
    files = {name: read_build_file(build[key], MAX_BYTES[key]) for key, name in (("stl", "model.stl"), ("step", "model.step"))}
    try:
        preview = read_build_file(build["preview"], MAX_BYTES["preview"]).decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="Model Build Failed: preview.svg is not text")
    return {"files": files, "preview": preview, "meta": checked_meta(build["meta"])}


def keep_default_build(tool: tools.Tool, build: dict) -> None:
    """The thumbnail and measurements onto the row (from read_default_build)."""
    tool.preview_svg, tool.meta = build["preview"], build["meta"]


def store_default_files(tool_id: int, build: dict) -> None:
    """The default STL and STEP beside the database (from read_default_build)."""
    require_free_space(build)
    target = ENVIRONMENT.MODELS_DIR / str(tool_id)
    target.mkdir(parents=True, exist_ok=True)
    for name, data in build["files"].items():
        (target / name).write_bytes(data)


def forget_build(tool_id: int) -> None:
    """Remove a tool's stored default build (it was deleted, or its new code is no longer a model)."""
    shutil.rmtree(ENVIRONMENT.MODELS_DIR / str(tool_id), ignore_errors=True)


# A stored build is kept for as long as its tool exists, on the disk the whole server shares. Below this much
# free space no further build is stored, so uploads alone cannot fill the disk.
MIN_FREE_BYTES = 2 * 1024**3
# Tools one account may have. An admin and the owner's account (the site's own tools) are not limited.
MAX_TOOLS_PER_ACCOUNT = 100


def require_free_space(build: dict) -> None:
    """507 unless the disk that holds the stored builds keeps MIN_FREE_BYTES free with this build written."""
    directory = ENVIRONMENT.MODELS_DIR
    while not directory.exists() and directory != directory.parent:  # created with the first build
        directory = directory.parent
    needed = sum(len(data) for data in build["files"].values())
    if shutil.disk_usage(directory).free - needed < MIN_FREE_BYTES:
        logger.warning("model build refused: less than %s bytes would stay free under %s", MIN_FREE_BYTES, directory)
        raise HTTPException(status_code=507, detail="The server's model storage is full. Try again later.")


def require_room_for_a_tool(session, user: User) -> None:
    """400 when the account already has MAX_TOOLS_PER_ACCOUNT tools."""
    from app.routes.auth import OWNER_USER_ID

    if user.admin or user.id == OWNER_USER_ID:
        return
    count = session.exec(tools.select(tools.func.count()).select_from(tools.Tool).where(tools.Tool.user_id == user.id)).one()
    if count >= MAX_TOOLS_PER_ACCOUNT:
        detail = f"This account already has {MAX_TOOLS_PER_ACCOUNT} tools, the most an account may have. Delete one first."
        raise HTTPException(status_code=400, detail=detail)


def _uploader(request: Request, session) -> User:
    """The logged-in, unbanned user from the database (the cookie only says who is logged in)."""
    user: Optional[User] = session_account(request, session)  # None too for a cookie from before a logout
    if user is None:
        raise HTTPException(status_code=404, detail="Uploading code requires login.")
    lift_expired_ban(session, user)
    if user.banned:
        raise HTTPException(status_code=403, detail="This account is banned.")
    return user


async def _parse_metadata(request: Request) -> dict:
    """Every metadata field in the form, checked before anything else is done: a bad field costs nothing."""
    try:
        return metadata.parse_all(metadata.form_lists(await request.form()))
    except metadata.MetadataError as e:
        raise HTTPException(status_code=400, detail=str(e))


# The word filter and the formatter are plain computing on text a stranger chose. They run off the event loop,
# so the site keeps answering meanwhile, and an upload that needs longer than this is refused.
CHECK_SECONDS = 10
# A thread cannot be stopped: a check that ran out of time keeps its worker until it ends. Two workers bound
# what such uploads can occupy; while both are taken, further uploads wait and are refused at the time limit.
_check_workers = concurrent.futures.ThreadPoolExecutor(max_workers=2, thread_name_prefix="upload-check")


async def _checked(function, *args):
    """function(*args) in a worker thread, or a 400 when the answer does not come within CHECK_SECONDS."""
    work = asyncio.get_running_loop().run_in_executor(_check_workers, function, *args)
    try:
        return await asyncio.wait_for(work, CHECK_SECONDS)
    except asyncio.TimeoutError:
        raise HTTPException(status_code=400, detail="The code took too long to check. Simplify it and try again.")


async def _read_code(file: Optional[UploadFile], filter) -> Optional[Source]:
    """The uploaded file as accepted source, or None when the form's file input was left empty."""
    if file is None or not file.filename:
        return None
    # read at most one byte past the limit: accept_source refuses anything larger
    data = await file.read(MAX_CODE_BYTES + 1)
    try:
        source = accept_source(data, file.filename)
    except SourceError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not await _checked(filter.is_clean, source.code):
        raise HTTPException(status_code=400, detail="Blocked by profanity filter.")
    return source


@router.post("/manage/tool/upload", response_class=HTMLResponse)
async def tool_create(
    request: Request,
    session: SessionDep,
    filter: FilterDep,
    file: Optional[UploadFile] = None,
):
    """The dialog's [create]: a new tool from its file and its metadata."""
    user = _uploader(request, session)
    require_room_for_a_tool(session, user)
    parsed = await _parse_metadata(request)
    upload = await _read_code(file, filter)
    if upload is None:
        raise HTTPException(status_code=400, detail="Choose the tool's .py file.")
    tool = await _create_tool(user.id, upload)
    build = read_default_build(await validate_model(tool)) if tool.kind == "model" else None
    if build is not None:
        require_free_space(build)  # before the row exists: a refused build leaves nothing behind
        keep_default_build(tool, build)
    session.add(tool)
    session.commit()
    session.refresh(tool)
    if build is not None:
        store_default_files(tool.id, build)
    metadata.save_all(session, tool.id, parsed)
    session.commit()
    return HTMLResponse(status_code=200)


@router.post("/manage/tool/update/{id}", response_class=HTMLResponse)
async def tool_update(
    request: Request,
    id: int,
    session: SessionDep,
    filter: FilterDep,
    file: Optional[UploadFile] = None,
):
    """The dialog's [save]: the metadata, and the code too when a file was chosen. The owner may do both; an
    admin may change another user's metadata but never their code."""
    user = _uploader(request, session)
    db_tool: Optional[tools.Tool] = tools.get_tool(session, id)
    if db_tool is None or (db_tool.user_id != user.id and not user.admin):
        raise HTTPException(status_code=404, detail="Tool does not exist.")
    parsed = await _parse_metadata(request)
    upload = await _read_code(file, filter)
    if upload is not None:
        if db_tool.user_id != user.id:
            raise HTTPException(status_code=404, detail="Tool does not exist.")
        tool = await _create_tool(user.id, upload)
        build = read_default_build(await validate_model(tool)) if tool.kind == "model" else None
        db_tool.name = tool.name
        db_tool.code = tool.code
        db_tool.arguments = tool.arguments
        db_tool.kind = tool.kind
        if build is not None:
            keep_default_build(db_tool, build)
            store_default_files(db_tool.id, build)
        else:  # no longer a model: its thumbnail, measurements and default files go
            db_tool.preview_svg, db_tool.meta = "", {}
            forget_build(db_tool.id)
    metadata.save_all(session, db_tool.id, parsed)
    session.commit()
    return HTMLResponse(status_code=200)


async def _create_tool(user_id: int, source: Source) -> tools.Tool:
    """Prepare the code, read its signature in the sandbox (never parsed here), and build the tool."""
    source = await _checked(tools.prepare_source, source)
    try:
        signature = await tools_routes.sandbox.inspect(source)
    except (SignatureError, SourceError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    except SandboxBusy:
        raise HTTPException(status_code=503, detail="Server busy, try again")
    except SandboxUnavailable:
        raise HTTPException(status_code=503, detail="Sandbox unavailable")
    return tools.create_tool(user_id, source, signature)


@router.post("/manage/user/settings", response_class=HTMLResponse)
async def user_settings(
    request: Request,
    session: SessionDep,
    filter: FilterDep,
):
    from app.utility.alias import checked_alias

    user = current_user(request, session)
    if user is None:
        raise HTTPException(status_code=404, detail="Requires Login.")

    form_data = await request.form()

    if "alias" in form_data:
        user.alias = checked_alias(form_data["alias"], filter)

    session.commit()

    return HTMLResponse(status_code=200)


@router.post("/manage/tool/settings/{id}", response_class=HTMLResponse)
async def tool_set_public(
    request: Request,
    session: SessionDep,
    id: int,
    public: Optional[bool] = None,
    anonymous: Optional[bool] = None,
):
    user = current_user(request, session)
    if user is None:
        raise HTTPException(status_code=404, detail="Requires login.")

    db_tool: Optional[tools.Tool] = tools.get_tool(session, id)

    # only the owner replaces a tool's code; an admin removes an offending tool instead
    if db_tool is not None and db_tool.user_id != user.id:
        raise HTTPException(status_code=404, detail="Tool does not exist.")

    if db_tool is None:
        raise HTTPException(status_code=404, detail="Tool does not exist.")

    if db_tool.user_id != user.id:
        raise HTTPException(status_code=404, detail="Tool owner does not match user.")

    if public is not None:
        db_tool.public = public

    if anonymous is not None:
        db_tool.annonymous = anonymous

    session.commit()
    return HTMLResponse(status_code=200)
