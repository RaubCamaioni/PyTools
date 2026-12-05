from fastapi.templating import Jinja2Templates
from pathlib import Path
import logging
import os
from dataclasses import dataclass, field
from typing import Optional

from sandboxcore.host import SandboxConfig

# written by the image build (containers/Containerfile.prod): the sandbox image built with this app, by digest
SANDBOX_IMAGE_FILE = Path("/etc/pytools-sandbox-image")


def _default_sandbox_image() -> str:
    """The sandbox image to run when SANDBOX_IMAGE is not set: the one the image build named by digest, so the
    pin on the app image fixes it too. `latest` only where no build named one (local development)."""
    try:
        image = SANDBOX_IMAGE_FILE.read_text().strip()
    except OSError:
        image = ""
    return image or "docker.io/raubcamaioni/pywebtools-sandbox:latest"


REQUIRED_ENVIRONMENT = ("SESSION_KEY", "DATABASE")
# the session cookie is only a signed user id: whoever can guess the key can sign in as anyone
MIN_SESSION_KEY_LENGTH = 32


def _owner_github_id() -> Optional[int]:
    """OWNER_GITHUB_ID as a number, or None when it is not set: then no login is the owner's."""
    value = os.environ.get("OWNER_GITHUB_ID", "").strip()
    if not value:
        return None
    if not value.isdigit():
        raise ValueError("OWNER_GITHUB_ID must be the GitHub account's numeric id, not its login name")
    return int(value)


def _session_https_only() -> bool:
    """SESSION_HTTPS_ONLY: whether browsers send the session cookie over https only. On unless it says otherwise."""
    value = os.environ.get("SESSION_HTTPS_ONLY", "").strip().lower()
    if value in ("", "1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    raise ValueError("SESSION_HTTPS_ONLY must be true or false")


@dataclass
class _ENVIRONMENT:
    SESSION_KEY: str = os.environ.get("SESSION_KEY")
    DATABASE: str = os.environ.get("DATABASE")
    # GitHub login is optional: without the keys the site runs with login disabled
    GITHUB_CLIENT_ID: Optional[str] = os.environ.get("GITHUB_CLIENT_ID")
    GITHUB_CLIENT_SECRET: Optional[str] = os.environ.get("GITHUB_CLIENT_SECRET")
    # Where GitHub sends the browser back with the login code: this site's own /auth/github. There is no default.
    # A default names one domain for good, and whoever holds that domain once the site has moved on would be
    # sent every user's login code.
    GITHUB_REDIRECT_URI: Optional[str] = os.environ.get("GITHUB_REDIRECT_URI")
    # the GitHub account that owns the tools uploaded under the original (Google) account: its numeric id
    # (the "id" at https://api.github.com/users/<login>), which stays the same when the login name changes
    OWNER_GITHUB_ID: Optional[int] = _owner_github_id()
    # the URL prefix the app is served under, e.g. "/tools" behind a reverse proxy; "" at the root
    ROOT_PATH: str = os.environ.get("ROOT_PATH", "").rstrip("/")
    # the session cookie carries the Secure flag, so a browser never sends it over plain http;
    # set SESSION_HTTPS_ONLY=false only to develop locally without https
    SESSION_HTTPS_ONLY: bool = _session_https_only()
    # each model's default build (model.stl, model.step) under <MODELS_DIR>/<tool id>/, beside the database
    MODELS_DIR: Path = Path(os.environ.get("MODELS_DIR") or (Path(os.environ.get("DATABASE") or "/data/db").parent / "models"))
    # SANDBOX_* variables all have defaults; see SandboxConfig
    sandbox: SandboxConfig = field(
        default_factory=lambda: SandboxConfig.from_environment(
            os.environ, image=_default_sandbox_image(), run_dir="/tmp/pywebtools-runs"
        )
    )

    def __post_init__(self):
        for name in REQUIRED_ENVIRONMENT:
            # empty counts as missing: `SESSION_KEY=` in the env file would sign every cookie with no secret
            if not (getattr(self, name) or "").strip():
                raise ValueError(f"Missing environment variable: {name}")
        if len(self.SESSION_KEY.strip()) < MIN_SESSION_KEY_LENGTH:
            raise ValueError(
                f"SESSION_KEY is too short: it signs the session cookie, so it must be a random value of at least "
                f"{MIN_SESSION_KEY_LENGTH} characters (for example from `openssl rand -hex 32`)"
            )
        # empty counts as missing here too: `GITHUB_REDIRECT_URI=` would send GitHub no return address at all
        if (self.GITHUB_CLIENT_ID or "").strip() and not (self.GITHUB_REDIRECT_URI or "").strip():
            raise ValueError(
                "Missing environment variable: GITHUB_REDIRECT_URI. GITHUB_CLIENT_ID turns the GitHub login on, and "
                "the login needs this site's own callback address, for example https://<host>/auth/github "
                "(https://<host>/tools/auth/github under ROOT_PATH=/tools), the same as in the GitHub OAuth app"
            )


ENVIRONMENT = _ENVIRONMENT()

APP_DIRECTORY = Path(__file__).parent
def _root_path(request) -> dict:
    """Every template gets `root_path`, the prefix the app is mounted at, to build its URLs with."""
    return {"root_path": request.scope.get("root_path") or ""}


TEMPLATES = Jinja2Templates(directory=APP_DIRECTORY / "webapp" / "templates", context_processors=[_root_path])


def _static_version() -> str:
    """Content hash of the built stylesheet: browsers re-fetch /static/*.css?v=... after every release."""
    import hashlib

    try:
        css = (APP_DIRECTORY / "webapp" / "static" / "output.css").read_bytes()
    except OSError:
        return "0"
    return hashlib.sha256(css).hexdigest()[:12]


TEMPLATES.env.globals["static_version"] = _static_version()


def _commit_sha() -> str:
    """The commit the running image was built from: PYTOOLS_COMMIT, else the file the image build
    writes (containers/Containerfile.prod), else "dev" outside the image."""
    if os.environ.get("PYTOOLS_COMMIT"):
        return os.environ["PYTOOLS_COMMIT"]
    try:
        return Path("/etc/pytools-commit").read_text().strip() or "dev"
    except OSError:
        return "dev"


TEMPLATES.env.globals["commit_sha"] = _commit_sha()


def _app_version() -> str:
    """The semantic version from server/pyproject.toml (the installed package metadata)."""
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version("pytools")
    except PackageNotFoundError:
        return "0.0.0"


TEMPLATES.env.globals["app_version"] = _app_version()

logger = logging.getLogger("uvicorn.error")
