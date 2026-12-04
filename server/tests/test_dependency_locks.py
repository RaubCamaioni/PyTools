"""Both images install exactly what their lock file names, by hash, on base images named by digest. These checks
read the repository's files: they catch a pyproject.toml changed without its lock file, a floor that allows a
release with a published hole, and an install or FROM line that slipped back to "whatever is newest"."""

import fnmatch
import re
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

REPOSITORY = Path(__file__).parents[2]
PACKAGES = ["server", "sandbox"]
LOCKS = ["server/requirements.lock", "sandbox/requirements.lock", "containers/build-requirements.lock"]
CONTAINERFILES = ["containers/Containerfile.prod", "containers/Containerfile.sandbox"]


def entries(lock: str) -> list[str]:
    """The lock file's requirements, each with its continuation lines joined and comments dropped."""
    lines = [line for line in (REPOSITORY / lock).read_text().splitlines() if not line.lstrip().startswith("#")]
    return [entry.strip() for entry in re.sub(r"\\\n", " ", "\n".join(lines)).splitlines() if entry.strip()]


def pins(lock: str) -> dict[str, str]:
    """name -> pinned version, or the URL of a requirement that is installed from one."""
    found = {}
    for entry in entries(lock):
        requirement = entry.split(" --hash=")[0].strip()
        if " @ " in requirement:
            name, url = requirement.split(" @ ")
            found[canonicalize_name(name)] = url.strip()
        else:
            name, version = requirement.split("==")
            found[canonicalize_name(name)] = version.strip()
    return found


def declared(package: str) -> list[Requirement]:
    project = tomllib.loads((REPOSITORY / package / "pyproject.toml").read_text())["project"]
    return [Requirement(text) for text in project["dependencies"]]


@pytest.mark.parametrize("lock", LOCKS)
def test_every_locked_requirement_is_exact_and_hashed(lock):
    assert entries(lock)
    for entry in entries(lock):
        assert re.match(r"^[A-Za-z0-9._-]+(==[^ ]+| @ https://[^ ]+) ", entry), f"{lock}: not pinned: {entry[:80]}"
        assert re.search(r" --hash=sha256:[0-9a-f]{64}( |$)", entry), f"{lock}: no hash: {entry[:80]}"


@pytest.mark.parametrize("package", PACKAGES)
def test_the_lock_file_covers_what_pyproject_asks_for(package):
    locked = pins(f"{package}/requirements.lock")
    for requirement in declared(package):
        name = canonicalize_name(requirement.name)
        assert name in locked, f"{package}: {requirement.name} is not in requirements.lock; generate it again"
        if requirement.url:
            assert locked[name] == requirement.url
        else:
            assert requirement.specifier.contains(locked[name], prereleases=True), f"{package}: {requirement} vs {locked[name]}"


def test_both_packages_use_the_same_sandboxcore():
    assert pins("server/requirements.lock")["sandboxcore"] == pins("sandbox/requirements.lock")["sandboxcore"]


@pytest.mark.parametrize(
    "lock,name,fixed_in",
    [
        ("server/requirements.lock", "black", "24.3.0"),  # CVE-2024-21503
        ("sandbox/requirements.lock", "black", "24.3.0"),
        ("server/requirements.lock", "starlette", "0.49.1"),  # CVE-2024-47874 (0.40.0), CVE-2025-62727
        ("server/requirements.lock", "python-multipart", "0.0.18"),  # CVE-2024-53981
    ],
)
def test_no_locked_version_predates_a_published_fix(lock, name, fixed_in):
    assert Version(pins(lock)[name]) >= Version(fixed_in)


@pytest.mark.parametrize("package", PACKAGES)
def test_the_floor_for_black_excludes_the_release_with_the_hole(package):
    (black,) = [r for r in declared(package) if r.name == "black"]
    assert not black.specifier.contains("24.2.0") and black.specifier.contains("24.3.0")


@pytest.mark.parametrize("containerfile", CONTAINERFILES)
def test_base_images_are_named_by_digest(containerfile):
    froms = re.findall(r"^FROM +(\S+)", (REPOSITORY / containerfile).read_text(), flags=re.M)
    assert froms
    for image in froms:
        assert re.search(r"@sha256:[0-9a-f]{64}$", image), f"{containerfile}: {image} is not pinned by digest"


@pytest.mark.parametrize("containerfile", CONTAINERFILES)
def test_every_pip_install_is_by_hash_or_installs_no_dependency(containerfile):
    text = re.sub(r"\\\n", " ", (REPOSITORY / containerfile).read_text())
    installs = re.findall(r"\S*pip install [^&\n]*", text)
    assert installs
    for command in installs:
        assert "--require-hashes" in command or "--no-deps" in command, f"{containerfile}: {command.strip()}"
        # a build from source must use the hashed setuptools, never a build tool pip fetches by itself
        assert "--no-build-isolation" in command or "--only-binary :all:" in command, f"{containerfile}: {command.strip()}"


def test_the_build_context_includes_the_lock_files():
    patterns = [line.strip() for line in (REPOSITORY / ".dockerignore").read_text().splitlines() if line.strip()]
    for lock in LOCKS:
        for pattern in patterns:
            if pattern.startswith("#"):
                continue
            excluded = fnmatch.fnmatch(lock, pattern) or fnmatch.fnmatch(Path(lock).name, pattern) or lock.startswith(pattern)
            assert not excluded, f".dockerignore: {pattern} keeps {lock} out of the build"
