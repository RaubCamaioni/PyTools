"""The app runs the sandbox image its own image build names by digest, so the signed pin on the app image fixes
the sandbox image too. `latest` is only the fallback where no build wrote that name (local development)."""

import re
from pathlib import Path

import yaml

import app as app_package
from app import _ENVIRONMENT

REPOSITORY = Path(__file__).parents[2]
LATEST = "docker.io/raubcamaioni/pywebtools-sandbox:latest"
PINNED = "docker.io/raubcamaioni/pywebtools-sandbox@sha256:" + "ab" * 32
KEY = "k" * 40


def image_file(monkeypatch, tmp_path, content=None):
    path = tmp_path / "pytools-sandbox-image"
    if content is not None:
        path.write_text(content)
    monkeypatch.setattr(app_package, "SANDBOX_IMAGE_FILE", path)
    monkeypatch.delenv("SANDBOX_IMAGE", raising=False)


def test_the_image_named_by_the_build_is_the_default(monkeypatch, tmp_path):
    image_file(monkeypatch, tmp_path, PINNED + "\n")
    assert app_package._default_sandbox_image() == PINNED
    assert _ENVIRONMENT(SESSION_KEY=KEY, DATABASE="/data/db").sandbox.image == PINNED


def test_without_the_file_the_default_is_latest(monkeypatch, tmp_path):
    image_file(monkeypatch, tmp_path)
    assert app_package._default_sandbox_image() == LATEST
    assert _ENVIRONMENT(SESSION_KEY=KEY, DATABASE="/data/db").sandbox.image == LATEST


def test_an_empty_file_means_latest(monkeypatch, tmp_path):
    # what a build without the argument writes (a pull request build, or a local one)
    image_file(monkeypatch, tmp_path, "\n")
    assert app_package._default_sandbox_image() == LATEST


def test_the_setting_still_overrides_the_default(monkeypatch, tmp_path):
    image_file(monkeypatch, tmp_path, PINNED)
    monkeypatch.setenv("SANDBOX_IMAGE", "localhost/sandbox:dev")
    assert _ENVIRONMENT(SESSION_KEY=KEY, DATABASE="/data/db").sandbox.image == "localhost/sandbox:dev"


def test_the_app_image_build_writes_the_file_the_app_reads():
    containerfile = (REPOSITORY / "containers" / "Containerfile.prod").read_text()
    assert "ARG SANDBOX_IMAGE=" in containerfile
    assert f'RUN echo "$SANDBOX_IMAGE" > {app_package.SANDBOX_IMAGE_FILE.as_posix()}' in containerfile


def workflow() -> dict:
    return yaml.safe_load((REPOSITORY / ".github" / "workflows" / "main.yml").read_text())


def step(job: dict, name: str) -> dict:
    (found,) = [s for s in job["steps"] if s.get("name") == name]
    return found


def test_the_workflow_hands_the_pushed_sandbox_digest_to_the_app_build():
    jobs = workflow()["jobs"]
    build = step(jobs["sandbox"], "Build the sandbox image")
    assert jobs["sandbox"]["outputs"]["digest"] == "${{ steps.%s.outputs.digest }}" % build["id"]
    assert jobs["app"]["needs"] == "sandbox"
    arguments = step(jobs["app"], "Build the app image")["with"]["build-args"]
    assert "SANDBOX_IMAGE=" in arguments and "needs.sandbox.outputs.digest" in arguments
    assert "pywebtools-sandbox@" in arguments.replace("{1}", "")  # by digest, never by tag


def test_a_published_app_is_never_built_without_the_digest():
    app_job = workflow()["jobs"]["app"]
    names = [s.get("name") for s in app_job["steps"]]
    check = step(app_job, "Check that the sandbox image was pushed")
    assert names.index(check["name"]) < names.index("Build the app image")
    assert check["if"] == "env.PUBLISH == 'true'" and "exit 1" in check["run"]


def test_every_action_is_pinned_to_a_commit():
    for path in (REPOSITORY / ".github" / "workflows").glob("*.yml"):
        for job in yaml.safe_load(path.read_text())["jobs"].values():
            for used in [s["uses"] for s in job.get("steps", []) if "uses" in s]:
                assert re.fullmatch(r"[\w.-]+/[\w./-]+@[0-9a-f]{40}", used), f"{path.name}: {used} is not pinned to a commit"
