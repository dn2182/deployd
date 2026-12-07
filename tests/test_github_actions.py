import base64
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import zipfile
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from deployd.github_actions import (
    ENVIRONMENT_HINT,
    GitHubActionsSettings,
    render_workflow,
    setup_bundle,
)

ROOT = Path(__file__).parents[1]
EXAMPLE_WORKFLOW = ROOT / "examples/github-actions-deploy.yml"
EXAMPLE_SETTINGS = {"kind": "pnpm", "project_dir": "web", "automatic": True}


def bundle(**settings):
    result = setup_bundle(
        "bluedatos", "acme/site", GitHubActionsSettings(**settings), static_site=True
    )
    archive = zipfile.ZipFile(io.BytesIO(base64.b64decode(result["content_base64"])))
    return archive, yaml.safe_load(archive.read(".github/workflows/deployd.yml"))


def steps_named(job, name):
    return [step for step in job["steps"] if step.get("name") == name]


@pytest.mark.parametrize("kind", ["pnpm", "npm", "static", "custom"])
def test_generated_presets(kind):
    archive, workflow = bundle(kind=kind, project_dir="frontend", build_command="echo build")
    assert set(archive.namelist()) == {
        ".github/workflows/deployd.yml",
        "scripts/notify_deploy.py",
        "scripts/deployd_release.py",
        ".deployd/bluedatos.json",
        ".deployd/.gitignore",
        "scripts/deployd.md",
        "scripts/deployd-es.md",
        "DEPLOYD-SETUP.md",
    }
    guide = archive.read("scripts/deployd.md").decode()
    assert "## For AI agents" in guide and "\u2014" not in guide
    # The guide is the same for every app, so it must not name this one.
    assert "bluedatos" not in guide
    script = (ROOT / "examples/deployd_release.py").read_text()
    for option in ("--dry-run", "--no-build", "--no-deploy", "--only", "--timeout"):
        assert option in guide and f'"{option}"' in script
    for message in (
        "the checkout has uncommitted or untracked files",
        "this commit is not on GitHub yet",
        "the GitHub CLI (gh) is not installed",
        "build command failed",
        "the build changed tracked or unignored files",
        "artifact contains a credential, dependency or private key",
        "holds deploy keys and git does not ignore it",
    ):
        assert message in guide and message in script, message
    # The Spanish guide carries the same sections, commands and messages.
    spanish = archive.read("scripts/deployd-es.md").decode()
    assert "## Para agentes de IA" in spanish and "bluedatos" not in spanish
    assert not set("\u2014\u00bf\u00a1") & set(spanish)
    heading = re.compile(r"^#{1,3} ", re.MULTILINE)
    assert len(heading.findall(spanish)) == len(heading.findall(guide))
    code = re.compile(r"`[^`\n]+`")
    untranslated = {"`scripts/deployd.md`", "`scripts/deployd-es.md`"}
    assert set(code.findall(guide)) - untranslated <= set(code.findall(spanish))
    assert archive.read(".deployd/.gitignore") == b"*.env\n"
    assert (
        archive.read("scripts/deployd_release.py")
        == (ROOT / "examples/deployd_release.py").read_bytes()
    )
    assert json.loads(archive.read(".deployd/bluedatos.json")) == {
        "app": "bluedatos",
        "repository": "acme/site",
        "project_dir": "frontend",
        "output_dir": "." if kind == "static" else "dist",
        "commands": {
            "pnpm": ["pnpm install --frozen-lockfile", "echo build"],
            "npm": ["npm ci", "echo build"],
            "static": [],
            "custom": ["echo build"],
        }[kind],
        "static_site": True,
    }
    assert (
        archive.read("scripts/notify_deploy.py")
        == (ROOT / "examples/notify_deploy.py").read_bytes()
    )
    assert set(workflow["on"]) == {"workflow_dispatch"}
    assert workflow["on"]["workflow_dispatch"]["inputs"]["dry_run"]["type"] == "boolean"
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["env"] == {
        "APP_NAME": "bluedatos",
        "PROJECT_DIR": "frontend",
        "OUTPUT_DIR": "." if kind == "static" else "dist",
    }
    build, publish = workflow["jobs"]["build"], workflow["jobs"]["publish"]
    assert build["if"] == "github.ref == 'refs/heads/main'"
    assert build["permissions"] == {"contents": "read"}
    assert publish["permissions"] == {"contents": "write"}
    assert publish["needs"] == "build"
    assert publish["if"] == "success() && inputs.dry_run != true"
    assert build["steps"][0]["with"]["persist-credentials"] is False
    assert len(steps_named(build, "Install dependencies")) == (1 if kind in {"pnpm", "npm"} else 0)
    builds = steps_named(build, "Build")
    assert len(builds) == (0 if kind == "static" else 1)
    if builds:
        assert builds[0]["working-directory"] == "frontend"
        assert builds[0]["run"] == "echo build"
    build_names = [step.get("name") for step in build["steps"]]
    assert build_names.index("Check artifact contents") > build_names.index(
        "Check static entry point"
    )
    assert "Publish immutable artifact" not in build_names
    publish_names = [step.get("name") for step in publish["steps"]]
    assert publish_names[-3:] == [
        "Publish immutable artifact",
        "Deploy and wait for result",
        "Prune old deployment artifacts",
    ]
    assert "${{ secrets.DEPLOYD_SECRET_BLUEDATOS || secrets.DEPLOYD_SECRET }}" in str(
        publish["steps"]
    )
    for step in build["steps"] + publish["steps"]:
        if "uses" in step:
            assert len(step["uses"].split("@")[1]) == 40
        if "run" in step:
            assert "${{" not in step["run"], "expressions must pass through env:"
        if "run" in step and shutil.which("bash"):
            subprocess.run(["bash", "-n"], input=step["run"], text=True, check=True)
        if "run" in step and shutil.which("shellcheck"):
            subprocess.run(
                ["shellcheck", "--shell=bash", "-"], input=step["run"], text=True, check=True
            )


def test_environment_hint_is_rendered_as_comment():
    text = render_workflow("bluedatos", GitHubActionsSettings(), static_site=True)
    lines = text.splitlines()
    assert ENVIRONMENT_HINT in lines
    assert lines[lines.index(ENVIRONMENT_HINT) - 1] == "    needs: build"
    assert "environment" not in yaml.safe_load(text)["jobs"]["publish"]


def test_automatic_is_explicit_and_scoped_to_literal_branch():
    _, workflow = bundle(automatic=True, branch="release/site")
    assert workflow["on"]["push"] == {"branches": ["release/site"]}
    assert "inputs" in workflow["on"]["workflow_dispatch"]
    assert workflow["jobs"]["build"]["if"] == "github.ref == 'refs/heads/release/site'"
    assert workflow["concurrency"] == {"group": "deploy-bluedatos", "cancel-in-progress": False}


def test_tag_trigger_deploys_only_tagged_commits():
    _, workflow = bundle(automatic=True, trigger="tag", tag_pattern="web-v*")
    assert workflow["on"]["push"] == {"tags": ["web-v*"]}
    assert workflow["jobs"]["build"]["if"] == "startsWith(github.ref, 'refs/tags/')"
    archive, _ = bundle(automatic=True, trigger="tag", tag_pattern="web-v*")
    instructions = archive.read("DEPLOYD-SETUP.md").decode()
    assert "pushed tags matching web-v*" in instructions
    assert "git tag v1.2.0" in instructions


def test_tag_trigger_without_automatic_stays_manual_but_tag_scoped():
    _, workflow = bundle(trigger="tag")
    assert "push" not in workflow["on"]
    assert workflow["jobs"]["build"]["if"] == "startsWith(github.ref, 'refs/tags/')"


@pytest.mark.parametrize(
    "settings",
    [
        {"trigger": "tag", "tag_pattern": "v*' || true || '"},
        {"trigger": "tag", "tag_pattern": "../v1"},
        {"trigger": "tag", "tag_pattern": "v1/"},
        {"trigger": "tag", "tag_pattern": "${{ github.ref }}"},
        {"trigger": "schedule"},
        {"project_dir": "../outside"},
        {"project_dir": "/etc"},
        {"project_dir": "a/../../b"},
        {"output_dir": "${{ secrets.TOKEN }}"},
        {"output_dir": ".env"},
        {"output_dir": "."},
        {"branch": "main' || true || '"},
        {"branch": "main\npush: {}"},
        {"branch": "release/*"},
        {"branch": "../main"},
        {"pnpm_version": "latest"},
        {"build_command": ""},
        {"build_command": "echo ${{ secrets.DEPLOYD_SECRET }}"},
        {"build_command": "echo\x00bad"},
        {"unexpected": "ignored"},
    ],
)
def test_rejects_unsafe_or_ambiguous_settings(settings):
    with pytest.raises(ValidationError):
        GitHubActionsSettings(**settings)


def test_multiline_commands_are_yaml_data_not_structure():
    command = "echo 'name: example'\nprintf '%s' \"$HOME\"\nnpm run build"
    _, workflow = bundle(build_command=command, project_dir="web client")
    build = steps_named(workflow["jobs"]["build"], "Build")[0]
    assert build["run"] == command
    assert build["working-directory"] == "web client"


def run_step(workflow, name, workspace, temporary, **extra):
    if not shutil.which("bash"):
        pytest.skip("generated workflow runs on Ubuntu with Bash")
    step = steps_named(workflow["jobs"]["build"], name)[0]
    env = {
        **os.environ,
        **workflow["env"],
        "GITHUB_WORKSPACE": str(workspace),
        "RUNNER_TEMP": str(temporary),
        "GITHUB_OUTPUT": str(temporary / "outputs"),
        **extra,
    }
    return subprocess.run(
        ["bash", "-eo", "pipefail", "-c", step["run"]],
        cwd=workspace,
        env=env,
        text=True,
        capture_output=True,
    )


def test_artifact_preflight_rejects_private_files_and_symlinks(tmp_path):
    _, workflow = bundle(kind="static", project_dir=".")
    (tmp_path / "index.html").write_text("site")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git/config").write_text("ignored metadata")
    (tmp_path / ".well-known").mkdir()
    (tmp_path / ".well-known/security.txt").write_text("Contact: mailto:ops@example.com")
    (tmp_path / ".htaccess").write_text("Options -Indexes")
    (tmp_path / ".nojekyll").write_text("")
    assert run_step(workflow, "Check artifact contents", tmp_path, tmp_path).returncode == 0
    for filename in [".env", ".env.production", ".npmrc", ".netrc", "private.key", "id_rsa"]:
        path = tmp_path / filename
        path.write_text("private")
        result = run_step(workflow, "Check artifact contents", tmp_path, tmp_path)
        assert result.returncode != 0 and filename in result.stderr
        path.unlink()
    for dirname in [".ssh", ".aws", ".docker", "node_modules"]:
        path = tmp_path / dirname
        path.mkdir()
        assert run_step(workflow, "Check artifact contents", tmp_path, tmp_path).returncode != 0
        path.rmdir()
    try:
        (tmp_path / "linked.html").symlink_to(tmp_path / "index.html")
    except OSError:
        pytest.skip("symlinks unavailable")
    assert run_step(workflow, "Check artifact contents", tmp_path, tmp_path).returncode != 0


def test_package_is_repeatable_readable_and_excludes_git(tmp_path):
    if not shutil.which("tar") or "GNU tar" not in subprocess.check_output(
        ["tar", "--version"], text=True
    ):
        pytest.skip("GNU tar packaging is tested on Linux CI")
    source, temporary = tmp_path / "repo", tmp_path / "runner"
    source.mkdir()
    temporary.mkdir()
    (source / "index.html").write_text("site")
    (source / "index.html").chmod(0o600)
    (source / "assets").mkdir(mode=0o700)
    (source / "assets/app.js").write_text("app")
    (source / ".git").mkdir()
    (source / ".git/config").write_text("private git metadata")
    (source / ".htaccess").write_text("Options -Indexes")
    _, workflow = bundle(kind="static", project_dir=".")
    assert run_step(workflow, "Package artifact", source, temporary).returncode == 0
    artifact = temporary / "deployd-artifact.tar.gz"
    first = artifact.read_bytes()
    os.utime(source / "index.html", (100, 100))
    assert run_step(workflow, "Package artifact", source, temporary).returncode == 0
    assert artifact.read_bytes() == first
    with tarfile.open(artifact) as archive:
        assert set(archive.getnames()) == {
            ".",
            "./index.html",
            "./assets",
            "./assets/app.js",
            "./.htaccess",
        }
        assert archive.getmember("./index.html").mode == 0o644
        assert archive.getmember("./assets").mode == 0o755


def example_workflow_text() -> str:
    """The committed example is the rendered template behind a fixed comment header."""
    header = []
    for line in EXAMPLE_WORKFLOW.read_text(encoding="utf-8").splitlines():
        if not line.startswith("#") and line.strip():
            break
        header.append(line)
    rendered = render_workflow(
        "example-site", GitHubActionsSettings(**EXAMPLE_SETTINGS), static_site=True
    )
    return "\n".join(header) + "\n" + rendered


def test_workflow_reads_a_per_app_secret_with_the_generic_fallback():
    text = render_workflow("shop-api", GitHubActionsSettings(), static_site=False)
    assert "${{ secrets.DEPLOYD_SECRET_SHOP_API || secrets.DEPLOYD_SECRET }}" in text
    assert "${{ secrets.DEPLOYD_SECRET }}" not in text
    archive, _ = bundle()
    assert "DEPLOYD_SECRET_BLUEDATOS" in archive.read("DEPLOYD-SETUP.md").decode()


def test_targets_fan_out_to_a_matrix_deploy_job():
    _, workflow = bundle(targets=["node-1", "Node_2", "node-1"])
    publish = workflow["jobs"]["publish"]
    assert publish["outputs"] == {"url": "${{ steps.release.outputs.url }}"}
    assert all(step.get("name") != "Deploy and wait for result" for step in publish["steps"])
    deploy = workflow["jobs"]["deploy"]
    assert deploy["needs"] == ["build", "publish"]
    assert deploy["strategy"] == {"fail-fast": False, "matrix": {"target": ["NODE_1", "NODE_2"]}}
    assert deploy["permissions"] == {"contents": "read"}
    notify = deploy["steps"][-1]
    assert notify["env"]["DEPLOYD_URL"] == "${{ vars[format('DEPLOYD_URL_{0}', matrix.target)] }}"
    assert (
        notify["env"]["DEPLOYD_SECRET"]
        == "${{ secrets[format('DEPLOYD_SECRET_{0}', matrix.target)] }}"
    )
    assert notify["env"]["ARTIFACT_URL"] == "${{ needs.publish.outputs.url }}"
    check = next(
        step
        for step in workflow["jobs"]["build"]["steps"]
        if step.get("name") == "Check deployment settings"
    )
    assert check["env"]["DEPLOYD_URL"] == "${{ vars.DEPLOYD_URL_NODE_1 }}"
    assert check["env"]["DEPLOYD_SECRET"] == "${{ secrets.DEPLOYD_SECRET_NODE_1 }}"
    archive, _ = bundle(targets=["node-1", "node-2"])
    instructions = archive.read("DEPLOYD-SETUP.md").decode()
    assert "DEPLOYD_URL_NODE_1 and secret DEPLOYD_SECRET_NODE_1" in instructions
    assert "deploy" not in bundle()[1]["jobs"]


@pytest.mark.parametrize("targets", [["bad name"], ["a" * 40], ["ñ"]])
def test_invalid_target_names_are_rejected(targets):
    with pytest.raises(ValueError):
        GitHubActionsSettings(targets=targets)


def test_example_workflow_is_generated_from_template():
    assert EXAMPLE_WORKFLOW.read_text(encoding="utf-8") == example_workflow_text()
