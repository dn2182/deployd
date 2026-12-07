"""The vendored release script must package what the workflow packages, and deployd must unpack it."""

import contextlib
import importlib.util
import io
import json
import os
import stat
import subprocess
import tarfile
import urllib.error
from pathlib import Path

import pytest

from deployd.config import AppSpec
from deployd.worker import runner

ROOT = Path(__file__).parent.parent
spec = importlib.util.spec_from_file_location(
    "deployd_release", ROOT / "examples/deployd_release.py"
)
release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(release)


def test_example_matches_template():
    template = ROOT / "src/deployd/templates/deployd_release.py.txt"
    assert (ROOT / "examples/deployd_release.py").read_bytes() == template.read_bytes()


def test_rules_match_the_workflow_template():
    workflow = (ROOT / "src/deployd/templates/deploy.yml").read_text()
    for name in release.SKIPPED:
        assert f"--exclude={name} " in workflow or f"--exclude={name}\n" in workflow
    for name in release.ROOT_ONLY:
        assert f"--exclude=./{name} " in workflow
    for name in release.DENIED:
        assert f"'{name}'" in workflow
    for suffix in release.DENIED_SUFFIXES:
        assert f"'{suffix}'" in workflow
    # Both publish into the app's one release and keep the same number of builds.
    assert 'tag="deploy-${APP_NAME}"' in workflow
    assert 'asset="deployd-artifact-${GITHUB_SHA}.tar.gz"' in workflow
    assert release.BUILD.match("deployd-artifact-" + "a" * 40 + ".tar.gz")
    assert f"tail -n +{release.KEEP_BUILDS + 1} |" in workflow


def git(repo, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path, monkeypatch):
    """A pushed, clean checkout of a small site, with a stand-in for the GitHub CLI."""
    root = tmp_path / "repo"
    (root / "web/src").mkdir(parents=True)
    (root / ".deployd").mkdir()
    (root / "web/src/index.html").write_text("<h1>v1</h1>")
    (root / ".gitignore").write_text("dist/\n")
    config = {
        "app": "site",
        "repository": "acme/site",
        "project_dir": "web",
        "output_dir": "dist",
        "commands": [
            "mkdir -p dist/assets",
            "cp src/index.html dist/",
            "echo js > dist/assets/app.js",
            'printf %s "$GITHUB_SHA $GITHUB_REPOSITORY" > dist/RELEASE',
        ],
        "static_site": True,
    }
    (root / ".deployd/site.json").write_text(json.dumps(config))
    git(root, "init", "-q", "-b", "main")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "first")
    git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "gh.log"
    gh = bin_dir / "gh"
    gh.write_text(
        f'#!/bin/sh\necho "$@" >> "{log}"\n'
        'if [ "$2" = view ]; then [ -n "$GH_VIEW" ] || exit 1; echo "$GH_VIEW"; fi\n'
    )
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.delenv("GH_VIEW", raising=False)
    monkeypatch.chdir(root)
    return root


def gh_log(repo):
    return repo.parent / "gh.log"


def head(repo):
    return subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, text=True, capture_output=True, check=True
    ).stdout.strip()


def test_builds_packages_and_publishes_a_commit_release(repo, capsys):
    assert release.main([]) == 0
    sha = head(repo)
    calls = gh_log(repo).read_text().splitlines()
    assert calls[0] == "release view deploy-site --repo acme/site --json assets"
    assert calls[1].startswith(
        f"release create deploy-site --repo acme/site --target {sha} --latest=false"
    )
    assert calls[2].startswith("release upload deploy-site ")
    assert calls[2].endswith(f"/deployd-artifact-{sha}.tar.gz --repo acme/site")
    assert not any("delete" in call for call in calls)
    out = capsys.readouterr().out
    assert f"Published site {sha[:12]} in deploy-site." in out and "Deploy a release" in out


def test_dry_run_artifact_is_normalized_and_deployd_unpacks_it(repo, capsys, tmp_path):
    (repo / "web/dist").mkdir()
    (repo / "web/dist/.DS_Store").write_text("x")
    (repo / "web/dist/.well-known").mkdir()
    (repo / "web/dist/.well-known/security.txt").write_text("contact")
    (repo / "web/dist/run.sh").write_text("#!/bin/sh\n")
    (repo / "web/dist/run.sh").chmod(0o700)
    assert release.main(["site", "--dry-run"]) == 0
    assert not gh_log(repo).exists()
    out = capsys.readouterr().out
    artifact = Path(out.rsplit("Artifact kept at ", 1)[1].strip())
    with tarfile.open(artifact) as archive:
        members = {member.name: member for member in archive.getmembers()}
    assert sorted(members) == [
        ".",
        "./.well-known",
        "./.well-known/security.txt",
        "./RELEASE",
        "./assets",
        "./assets/app.js",
        "./index.html",
        "./run.sh",
    ]
    assert {(m.uid, m.gid, m.mtime, m.uname) for m in members.values()} == {(0, 0, 0, "")}
    # The build sees the commit, as it does in the workflow.
    assert (repo / "web/dist/RELEASE").read_text() == f"{head(repo)} acme/site"
    assert members["./index.html"].mode == 0o644 and members["./run.sh"].mode == 0o755
    assert members["./assets"].mode == 0o755
    first = artifact.read_bytes()
    assert release.main(["--dry-run", "--no-build"]) == 0
    second = Path(capsys.readouterr().out.rsplit("Artifact kept at ", 1)[1].strip())
    assert second.read_bytes() == first

    app = AppSpec.model_validate(
        {
            "releases_dir": str(tmp_path / "releases"),
            "current_link": str(tmp_path / "current"),
            "artifact": {"allowed_url_prefix": "https://example.com/"},
            "restart": {"command": ["true"]},
        }
    )
    dest = tmp_path / "unpacked"
    runner._extract(artifact, dest, app)
    assert (dest / "index.html").read_text() == "<h1>v1</h1>"
    assert (dest / "assets/app.js").is_file() and not (dest / ".DS_Store").exists()
    assert stat.S_IMODE((dest / "run.sh").stat().st_mode) & 0o100


def build_name(sha):
    return f"deployd-artifact-{sha}.tar.gz"


def test_already_published_commit_is_not_rebuilt(repo, capsys, monkeypatch):
    monkeypatch.setenv("GH_VIEW", json.dumps({"assets": [{"name": build_name(head(repo))}]}))
    assert release.main([]) == 0
    assert not (repo / "web/dist").exists()
    assert "already published" in capsys.readouterr().out
    assert len(gh_log(repo).read_text().splitlines()) == 1


def test_new_build_joins_the_apps_release_and_old_builds_are_pruned(repo, monkeypatch, capsys):
    older = [
        {"name": build_name(f"{number:040x}"), "createdAt": f"2026-11-{number:02d}T10:00:00Z"}
        for number in range(1, 13)
    ]
    other = [{"name": "notes.txt", "createdAt": "2026-01-01T00:00:00Z"}]
    monkeypatch.setenv("GH_VIEW", json.dumps({"assets": older + other}))
    assert release.main([]) == 0
    calls = gh_log(repo).read_text().splitlines()
    assert not any(call.startswith("release create") for call in calls)
    assert calls[1].startswith("release upload deploy-site ")
    # The newest ten stay; only builds are removed, oldest first out.
    assert [call for call in calls if "delete-asset" in call] == [
        f"release delete-asset deploy-site {build_name(f'{number:040x}')} --repo acme/site --yes"
        for number in (2, 1)
    ]
    assert "Removed old build" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("prepare", "message"),
    [
        (lambda repo: (repo / "web/src/index.html").write_text("edited"), "uncommitted"),
        (lambda repo: (repo / "notes.txt").write_text("x"), "uncommitted"),
        (lambda repo: git(repo, "update-ref", "-d", "refs/remotes/origin/main"), "push it first"),
        (lambda repo: (repo / ".deployd/site.json").unlink(), "no .deployd/<app>.json"),
    ],
)
def test_refuses_a_checkout_that_does_not_match_github(repo, capsys, prepare, message):
    prepare(repo)
    if message == "no .deployd/<app>.json":
        git(repo, "commit", "-q", "-am", "drop config")
        git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    assert release.main([]) == 1
    assert message in capsys.readouterr().err
    assert not gh_log(repo).exists()


@pytest.mark.parametrize(
    ("name", "message"),
    [
        (".env", "credential"),
        ("server.key", "credential"),
        ("node_modules/x.js", "credential"),
        ("link", "symlink"),
    ],
)
def test_refuses_secrets_and_links_in_the_artifact(repo, capsys, name, message):
    target = repo / "web/dist" / name
    target.parent.mkdir(parents=True, exist_ok=True)
    (repo / "web/dist/index.html").write_text("<h1>v1</h1>")
    if name == "link":
        target.symlink_to(repo / "web/src/index.html")
    else:
        target.write_text("x")
    assert release.main(["--dry-run", "--no-build"]) == 1
    assert message in capsys.readouterr().err


def test_failed_build_and_ambiguous_app_stop_before_publishing(repo, capsys):
    config = json.loads((repo / ".deployd/site.json").read_text())
    (repo / ".deployd/api.json").write_text(json.dumps({**config, "app": "api"}))
    (repo / ".deployd/site.json").write_text(json.dumps({**config, "commands": ["exit 3"]}))
    git(repo, "commit", "-q", "-am", "two apps")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "api")
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    assert release.main([]) == 1
    assert "name one: api, site" in capsys.readouterr().err
    assert release.main(["site"]) == 1
    assert "exit code 3" in capsys.readouterr().err
    assert release.main(["nope"]) == 1
    calls = gh_log(repo).read_text().splitlines()
    assert all(call.startswith("release view") for call in calls)


# --- deploying to the nodes in .deployd/<app>.env ----------------------------------------

KEY_A = "dk_" + "a" * 16 + "_" + "s" * 43
KEY_B = "dk_" + "b" * 16 + "_" + "t" * 43


def nodes_file(repo, text, *, ignored=True):
    if ignored:
        (repo / ".deployd/.gitignore").write_text("*.env\n")
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "ignore deploy keys")
        git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    (repo / ".deployd/site.env").write_text(text)


TWO_NODES = f"""# nodes
DEPLOYD_URL_NODE1=https://one.example.com/
DEPLOYD_SECRET_NODE1={KEY_A}
export DEPLOYD_URL_NODE2="https://two.example.com"
DEPLOYD_SECRET_NODE2='{KEY_B}'
"""


def record_deploys(monkeypatch, failing=()):
    calls = []

    def deploy_node(app, tag, sha, url, secret, timeout=600, poll=3):
        calls.append((app, tag, sha, url, secret))
        return url not in failing

    monkeypatch.setattr(release, "deploy_node", deploy_node)
    return calls


def test_publishes_then_deploys_to_every_node_in_order(repo, monkeypatch, capsys):
    nodes_file(repo, TWO_NODES)
    calls = record_deploys(monkeypatch)
    assert release.main([]) == 0
    sha = head(repo)
    assert calls == [
        ("site", "deploy-site", sha, "https://one.example.com", KEY_A),
        ("site", "deploy-site", sha, "https://two.example.com", KEY_B),
    ]
    out = capsys.readouterr().out
    assert f"Deployed site {sha[:12]} to 2 node(s)." in out and "Deploy a release" not in out
    assert KEY_A not in out and KEY_B not in out


def test_stops_at_the_first_node_that_fails(repo, monkeypatch, capsys):
    nodes_file(repo, TWO_NODES)
    calls = record_deploys(monkeypatch, failing={"https://one.example.com"})
    assert release.main([]) == 1
    assert len(calls) == 1
    assert "Not deployed to: node2." in capsys.readouterr().err


def test_already_published_release_is_deployed_without_building(repo, monkeypatch):
    nodes_file(repo, TWO_NODES)
    calls = record_deploys(monkeypatch)
    monkeypatch.setenv("GH_VIEW", json.dumps({"assets": [{"name": build_name(head(repo))}]}))
    assert release.main(["--only", "NODE2"]) == 0
    assert [call[3] for call in calls] == ["https://two.example.com"]
    assert not (repo / "web/dist").exists()
    assert "release create" not in gh_log(repo).read_text()


def test_no_deploy_only_publishes(repo, monkeypatch, capsys):
    nodes_file(repo, TWO_NODES)
    calls = record_deploys(monkeypatch)
    assert release.main(["--no-deploy"]) == 0
    assert calls == [] and "Deploy a release" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("text", "ignored", "args", "message"),
    [
        (TWO_NODES, False, [], "git does not ignore it"),
        ("DEPLOYD_URL_NODE1=https://one.example.com\n", True, [], "not a member deploy key"),
        (f"DEPLOYD_URL_A=ftp://x\nDEPLOYD_SECRET_A={KEY_A}\n", True, [], "http(s) address"),
        ("# nothing\n", True, [], "lists no node"),
        (TWO_NODES, True, ["--only", "node9"], "unknown node node9"),
    ],
)
def test_nodes_file_problems_stop_before_anything_is_built(
    repo, monkeypatch, capsys, text, ignored, args, message
):
    nodes_file(repo, text, ignored=ignored)
    calls = record_deploys(monkeypatch)
    assert release.main(args) == 1
    assert message in capsys.readouterr().err
    assert calls == [] and not gh_log(repo).exists() and not (repo / "web/dist").exists()


def test_http_explains_refusals_and_retries_transient_failures(monkeypatch):
    answers = [
        urllib.error.HTTPError("u", 502, "bad gateway", {}, io.BytesIO(b"<html>")),
        urllib.error.URLError("refused"),
        io.BytesIO(b'{"deploy_id": "x"}'),
    ]

    def urlopen(request, timeout):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return contextlib.closing(answer)

    monkeypatch.setattr(release.urllib.request, "urlopen", urlopen)
    monkeypatch.setattr(release.time, "sleep", lambda seconds: None)
    assert release.http("https://one.example.com/deploys") == {"deploy_id": "x"}
    answers.append(
        urllib.error.HTTPError("u", 404, "nf", {}, io.BytesIO(b'{"detail": "unknown app"}'))
    )
    with pytest.raises(release.Stop, match="HTTP 404: unknown app"):
        release.http("https://one.example.com/deploys")
