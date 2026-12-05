"""Login with GitHub (OAuth web flow).

The site needs a GitHub OAuth app (Settings > Developer settings > OAuth Apps) whose
callback URL is GITHUB_REDIRECT_URI; its client id/secret come from the environment.
Without them the site still runs, with the login button disabled. With a client id the
callback URL must be set too: the app does not start without it (app/__init__.py).
"""

import secrets
from typing import Optional
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlmodel import Session

from app import ENVIRONMENT, TEMPLATES, logger
from app.models import tools as db
from app.models.tools import SessionDep, User, get_user, lift_expired_ban

router = APIRouter()

# the account that uploaded the original tools, created under the old Google login
OWNER_USER_ID = 49600918
OWNER_GITHUB_ID = ENVIRONMENT.OWNER_GITHUB_ID  # None: no login maps to the owner's account
DEFAULT_ALIAS = "annonymous"  # matches the User model default
RECENT_STATES = 5  # login states kept per session (one per rendered login button)


class GitHubLoginError(Exception):
    """GitHub rejected the code or the user lookup failed."""


class GitHubOAuth:
    AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
    TOKEN_URL = "https://github.com/login/oauth/access_token"
    USER_URL = "https://api.github.com/user"

    def __init__(self, client_id: Optional[str], client_secret: Optional[str], redirect_uri: Optional[str]):
        self.client_id, self.client_secret, self.redirect_uri = client_id, client_secret, redirect_uri
        self.transport: Optional[httpx.AsyncBaseTransport] = None  # tests inject a MockTransport

    @property
    def configured(self) -> bool:
        # no login without a return address of our own: GitHub would fall back to whatever its OAuth app names
        return bool(self.client_id and self.client_secret and self.redirect_uri)

    def login_url(self, state: str) -> str:
        query = {"client_id": self.client_id, "redirect_uri": self.redirect_uri, "scope": "read:user", "state": state}
        return f"{self.AUTHORIZE_URL}?{urlencode(query)}"

    async def user_for_code(self, code: str) -> dict:
        """Exchange the callback code for the GitHub user's id and login."""
        async with httpx.AsyncClient(timeout=15, transport=self.transport) as client:
            response = await client.post(
                self.TOKEN_URL,
                data={
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                    "code": code,
                    "redirect_uri": self.redirect_uri,
                },
                headers={"Accept": "application/json"},
            )
            payload = response.json() if response.status_code == 200 else {}
            token = payload.get("access_token")
            if not token:
                # GitHub reports a bad exchange with HTTP 200 and an error field
                reason = payload.get("error", f"HTTP {response.status_code}")
                raise GitHubLoginError(f"token exchange failed: {reason}: {payload.get('error_description', '')}".rstrip(": "))
            user = await client.get(
                self.USER_URL,
                headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
            )
            if user.status_code != 200:
                raise GitHubLoginError(f"user lookup failed: {user.status_code}")
            data = user.json()
            return {"id": data["id"], "login": data["login"]}


github = GitHubOAuth(ENVIRONMENT.GITHUB_CLIENT_ID, ENVIRONMENT.GITHUB_CLIENT_SECRET, ENVIRONMENT.GITHUB_REDIRECT_URI)


def session_user_id(request: Request) -> Optional[int]:
    """The id of the account the session cookie names, or None. Whether the cookie is still a login is for
    session_account to say: every route takes the user from there, never from this id alone."""
    user_id = request.session.get("user_id")
    return user_id if type(user_id) is int else None


def session_account(request: Request, session: Session) -> Optional[User]:
    """The account this request is logged in to, banned or not, or None. The cookie names an account and the
    session_version it was issued with; it is a login only while the account still has that number. A logout
    adds one (models.tools.end_sessions), so a cookie saved before it, in a copied browser profile or a backup,
    no longer logs anyone in. A cookie without the number (issued before there was one) is no login either."""
    user_id = session_user_id(request)
    if user_id is None:
        return None
    version = request.session.get("session_version")
    if type(version) is not int:
        return None
    user = get_user(session, user_id)
    return user if user.session_version == version else None


def start_session(request: Request, user: User) -> None:
    """Make this browser's session a login of `user`: all the cookie holds is who, and which session_version."""
    request.session.clear()  # nothing from an earlier login or an older cookie format is carried over
    request.session["user_id"] = user.id
    request.session["session_version"] = user.session_version


def current_user(request: Request, session: Session) -> Optional[User]:
    """The logged-in user as the database has them now, or None when logged out or banned. The role and the
    ban are read on every request, so a change to either applies to the sessions that already exist."""
    user = session_account(request, session)
    if user is None:
        return None
    lift_expired_ban(session, user)
    return None if user.banned else user


def _session_user(request: Request) -> Optional[User]:
    """current_user for the page header, which is rendered without the route's database session."""
    with Session(db.engine, expire_on_commit=False) as session:
        return current_user(request, session)


def session_alias(request: Request) -> str:
    """What the header centre shows: the logged-in alias, or 'anonymous'."""
    user = _session_user(request)
    return user.alias if user is not None else "anonymous"


def session_admin(request: Request) -> bool:
    user = _session_user(request)
    return bool(user is not None and user.admin)


TEMPLATES.env.globals["session_alias"] = session_alias
TEMPLATES.env.globals["session_admin"] = session_admin


def login_control(request: Request) -> str:
    """The [login] or [logout] control. Pages render it straight into the header (the page
    response carries the session cookie with the new login state), so it never flickers from
    one to the other after load; /login/button and /logout/button return the same markup.
    """
    user = _session_user(request)
    if user is not None:
        root_path = request.scope.get("root_path") or ""
        return TEMPLATES.get_template("components/logout_button.html").render(name=user.alias, root_path=root_path)
    url = None
    if github.configured:
        state = secrets.token_urlsafe(24)
        # every page render issues a new state; keep the last few so an older tab's login still works
        request.session["oauth_states"] = (request.session.get("oauth_states") or [])[-(RECENT_STATES - 1) :] + [state]
        url = github.login_url(state)
    return TEMPLATES.get_template("components/login_button.html").render(url=url)


TEMPLATES.env.globals["login_control"] = login_control


def _login_button(request: Request) -> HTMLResponse:
    return HTMLResponse(login_control(request))


@router.get("/login/button", response_class=HTMLResponse)
async def login_button(request: Request):
    return _login_button(request)


@router.post("/logout/button", response_class=HTMLResponse)
async def logout(request: Request, session: SessionDep):
    # Clearing the session only empties this browser's cookie; a copy of it kept elsewhere would stay a login.
    # So the account's session_version moves on, which signs the account out everywhere, on every device.
    # Only a cookie that is still a login may do that: an old copy must not be able to sign its owner out.
    user = session_account(request, session)
    if user is not None:
        db.end_sessions(session, user.id)
    request.session.clear()
    return _login_button(request)


@router.get("/auth/github")
async def auth_github(request: Request, code: str, state: str, session: SessionDep):
    expected = request.session.pop("oauth_states", None) or []
    if not any(secrets.compare_digest(candidate, state) for candidate in expected):
        raise HTTPException(status_code=403, detail="Login state mismatch, try again")

    try:
        account = await github.user_for_code(code)
    except GitHubLoginError as e:
        logger.warning(f"github login failed: {e}")
        raise HTTPException(status_code=403, detail="GitHub login failed")

    is_owner = OWNER_GITHUB_ID is not None and account["id"] == OWNER_GITHUB_ID
    # the owner's account is named by the setting alone, so no other login is ever tied to its id
    user_id = OWNER_USER_ID if is_owner else db.github_account_id(session, account["id"], reserved=(OWNER_USER_ID,))
    user = get_user(session, user_id)
    lift_expired_ban(session, user)
    if user.banned:
        until = f" until {user.banned_until:%Y-%m-%d}" if user.banned_until else ""
        raise HTTPException(status_code=403, detail=f"This account is banned{until}")
    if user.alias == DEFAULT_ALIAS:
        user.alias = account["login"]
        session.commit()

    start_session(request, user)
    return RedirectResponse(url=(request.scope.get("root_path") or "") + "/")


@router.get("/whoami")
async def whoami(request: Request, session: SessionDep):
    user = current_user(request, session)
    if user is None:
        return JSONResponse({"detail": "not logged in"}, status_code=401)
    return JSONResponse({"id": user.id, "alias": user.alias})
