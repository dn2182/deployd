"""Deploying a published release artifact from management, without GitHub Actions."""

import httpx
import pytest
from fastapi.testclient import TestClient

from deployd import auth, config, github_releases
from deployd.github_actions import GitHubActionsSettings
from deployd.main import create_app

ADMIN = {"X-Admin-Token": "a" * 32}
PASSWORD = "correct-horse-battery"
REPO = "acme/shop"
SHA = "c" * 40
DIGEST = "d" * 64


def release(
    tag, *, asset_id=1, digest=DIGEST, target="main", name="deployd-artifact.tar.gz", **extra
):
    return {
        "tag_name": tag,
        "name": f"release {tag}",
        "draft": False,
        "target_commitish": target,
        "published_at": "2026-12-05T10:00:00Z",
        "assets": [
            {
                "name": name,
                "state": "uploaded",
                "url": f"https://api.github.com/repos/{REPO}/releases/assets/{asset_id}",
                "digest": f"sha256:{digest}" if digest else None,
                "size": 1234,
                "updated_at": "2026-12-05T10:01:00Z",
                "uploader": {"login": "miguel"},
            }
        ],
        **extra,
    }


RELEASES = [
    release(f"deploy-web-{SHA}", asset_id=1),
    release(f"deploy-web-admin-{SHA}", asset_id=2),
    release(f"deploy-api-{SHA}", asset_id=3),
    release("v1.2.0", asset_id=4),
    release("v1.1.0", asset_id=5, digest=None),
    release("v1.0.0", asset_id=6, name="notes.txt"),
    release("v0.9.0", asset_id=7, draft=True),
]


@pytest.fixture
def github(monkeypatch):
    """A stand-in for api.github.com that records every request."""
    seen = []
    state = {"releases": RELEASES, "status": 200, "headers": {}}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if state["status"] != 200:
            return httpx.Response(state["status"], headers=state["headers"], json={})
        path = request.url.path
        if path == f"/repos/{REPO}/releases":
            return httpx.Response(200, json=state["releases"])
        if path.startswith(f"/repos/{REPO}/releases/tags/"):
            tag = path.rsplit("/tags/", 1)[1]
            found = [item for item in state["releases"] if item["tag_name"] == tag]
            return httpx.Response(200, json=found[0]) if found else httpx.Response(404, json={})
        if path.startswith(f"/repos/{REPO}/commits/tags/"):
            return httpx.Response(200, text="e" * 40)
        return httpx.Response(404, json={})

    monkeypatch.setattr(
        github_releases,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handler)),
    )
    state["seen"] = seen
    return state


@pytest.fixture
def client(tmp_path, monkeypatch, github):
    apps = "apps:\n"
    for name in ("web", "api", "plain"):
        apps += f"""  {name}:
    releases_dir: {tmp_path}/{name}/releases
    current_link: {tmp_path}/{name}/current
    restart:
      command: ["true"]
"""
        if name == "plain":
            apps += '    artifact:\n      allowed_url_prefix: "https://example.com/"\n'
        else:
            apps += f"""    github_repository: {REPO}
    artifact:
      allowed_url_prefix: "https://api.github.com/repos/{REPO}/releases/assets/"
"""
    (tmp_path / "apps.yaml").write_text(apps)
    monkeypatch.setenv("DEPLOYD_DB_PATH", str(tmp_path / "state.sqlite3"))
    monkeypatch.setenv("DEPLOYD_APPS_CONFIG", str(tmp_path / "apps.yaml"))
    monkeypatch.setenv("DEPLOYD_SECRETS_FILE", str(tmp_path / "secrets.env"))
    monkeypatch.setenv("DEPLOYD_ADMIN_TOKEN", "a" * 32)
    monkeypatch.setenv("DEPLOYD_GITHUB_TOKEN", "ghp_server_token")
    config.get_settings.cache_clear()
    config.get_app_registry.cache_clear()
    monkeypatch.setattr(auth, "throttle", auth.LoginThrottle())
    monkeypatch.setattr(auth, "_SCRYPT", {"n": 2**4, "r": 8, "p": 1})
    with TestClient(create_app()) as value:
        queued = []
        monkeypatch.setattr(
            value.app.state.queue, "enqueue", lambda app, deploy_id: queued.append((app, deploy_id))
        )
        value.queued = queued
        yield value
    config.get_settings.cache_clear()
    config.get_app_registry.cache_clear()


def member(client, apps=("web",)):
    created = client.post(
        "/admin/users",
        headers=ADMIN,
        json={"username": "dev", "password": PASSWORD, "apps": list(apps)},
    )
    assert created.status_code == 201, created.text
    token = client.post("/auth/login", json={"username": "dev", "password": PASSWORD}).json()
    return {"X-Deployd-Session": token["token"]}


def test_list_shows_only_this_apps_deployable_releases(client, github):
    body = client.get("/admin/apps/web/artifacts", headers=ADMIN).json()
    assert body["repository"] == REPO
    assert [item["tag"] for item in body["artifacts"]] == [f"deploy-web-{SHA}", "v1.2.0", "v1.1.0"]
    first, tagged, no_digest = body["artifacts"]
    assert first["commit_sha"] == SHA and first["sha256"] == DIGEST
    assert first["published_by"] == "miguel" and first["size"] == 1234
    assert tagged["commit_sha"] is None
    assert no_digest["sha256"] is None
    assert all("url" not in item for item in body["artifacts"])
    assert len(github["seen"]) == 1
    assert github["seen"][0].headers["authorization"] == "Bearer ghp_server_token"


def test_tag_trigger_limits_releases_to_the_apps_tag_pattern(client):
    spec = config.get_app_registry()["web"].model_copy(
        update={"github_actions": GitHubActionsSettings(trigger="tag", tag_pattern="web-v*")}
    )
    assert github_releases.belongs_to("web", spec, "web-v1.0.0")
    assert not github_releases.belongs_to("web", spec, "api-v1.0.0")
    assert github_releases.belongs_to("web", spec, f"deploy-web-{SHA}")
    assert not github_releases.belongs_to("web", spec, f"deploy-web-admin-{SHA}")


def test_deploy_queues_the_artifact_with_githubs_checksum(client, github):
    response = client.post(
        "/admin/apps/web/artifacts/deploy", headers=ADMIN, json={"tag": f"deploy-web-{SHA}"}
    )
    assert response.status_code == 202, response.text
    deploy_id = response.json()["deploy_id"]
    row = client.app.state.store.get_deploy(deploy_id)
    assert row["app"] == "web" and row["kind"] == "artifact" and row["status"] == "queued"
    assert row["commit_sha"] == SHA and row["artifact_sha256"] == DIGEST
    assert row["artifact_url"] == f"https://api.github.com/repos/{REPO}/releases/assets/1"
    assert row["triggered_by"] == "manual:admin-token"
    assert client.queued == [("web", deploy_id)]
    audit = client.get("/admin/audit", headers=ADMIN).json()
    assert audit[0]["action"] == "deploy.artifact" and audit[0]["target"] == "web"


def test_deploy_of_a_version_tag_resolves_its_commit(client, github):
    response = client.post(
        "/admin/apps/web/artifacts/deploy", headers=ADMIN, json={"tag": "v1.2.0"}
    )
    assert response.status_code == 202, response.text
    row = client.app.state.store.get_deploy(response.json()["deploy_id"])
    assert row["commit_sha"] == "e" * 40
    assert [request.url.path for request in github["seen"]] == [
        f"/repos/{REPO}/releases/tags/v1.2.0",
        f"/repos/{REPO}/commits/tags/v1.2.0",
    ]


def test_new_manual_deploy_supersedes_a_queued_one(client, github):
    url = "/admin/apps/web/artifacts/deploy"
    first = client.post(url, headers=ADMIN, json={"tag": f"deploy-web-{SHA}"}).json()["deploy_id"]
    second = client.post(url, headers=ADMIN, json={"tag": "v1.2.0"}).json()["deploy_id"]
    store = client.app.state.store
    assert store.get_status(first) == "superseded" and store.get_status(second) == "queued"


@pytest.mark.parametrize(
    ("tag", "status"),
    [
        (f"deploy-api-{SHA}", 404),  # another app's release in the same repository
        ("v1.1.0", 409),  # GitHub has no checksum for it
        ("v1.0.0", 409),  # no deployd artifact on the release
        ("v0.9.0", 409),  # draft
        ("v9.9.9", 409),  # unknown tag
        ("../../orgs/x", 422),
        ("", 422),
    ],
)
def test_deploy_refuses_what_it_cannot_verify(client, github, tag, status):
    response = client.post("/admin/apps/web/artifacts/deploy", headers=ADMIN, json={"tag": tag})
    assert response.status_code == status, response.text
    assert client.queued == []
    assert client.app.state.store.list_deploys(limit=5) == []


def test_frozen_app_and_app_without_repository_are_refused(client, github):
    assert (
        client.post("/admin/apps/web/freeze", headers=ADMIN, json={"frozen": True}).status_code
        == 200
    )
    frozen = client.post(
        "/admin/apps/web/artifacts/deploy", headers=ADMIN, json={"tag": f"deploy-web-{SHA}"}
    )
    assert frozen.status_code == 423
    assert client.get("/admin/apps/web/artifacts", headers=ADMIN).json()["frozen"] is True
    assert client.get("/admin/apps/plain/artifacts", headers=ADMIN).status_code == 422
    assert (
        client.post(
            "/admin/apps/plain/artifacts/deploy", headers=ADMIN, json={"tag": "v1"}
        ).status_code
        == 422
    )
    assert [request.url.path for request in github["seen"]] == [f"/repos/{REPO}/releases"]


def test_member_deploys_only_assigned_apps_and_is_named(client, github):
    session = member(client)
    assert client.get("/admin/apps/web/artifacts", headers=session).status_code == 200
    assert client.get("/admin/apps/api/artifacts", headers=session).status_code in (403, 404)
    denied = client.post(
        "/admin/apps/api/artifacts/deploy", headers=session, json={"tag": f"deploy-api-{SHA}"}
    )
    assert denied.status_code in (403, 404)
    assert client.get("/admin/apps/web/artifacts").status_code == 401
    done = client.post(
        "/admin/apps/web/artifacts/deploy", headers=session, json={"tag": f"deploy-web-{SHA}"}
    )
    assert done.status_code == 202, done.text
    row = client.app.state.store.get_deploy(done.json()["deploy_id"])
    assert row["triggered_by"] == "manual:dev"


@pytest.mark.parametrize(
    ("status", "headers", "expected", "text"),
    [
        (404, {}, 409, "GitHub token"),
        (401, {}, 409, "GitHub token"),
        (403, {"x-ratelimit-remaining": "0"}, 429, "rate limit"),
        (500, {}, 502, "HTTP 500"),
    ],
)
def test_github_failures_are_explained(client, github, status, headers, expected, text):
    github["status"], github["headers"] = status, headers
    response = client.get("/admin/apps/web/artifacts", headers=ADMIN)
    assert response.status_code == expected
    assert text in response.json()["detail"]
    assert "ghp_server_token" not in response.text


def test_unreachable_github_is_a_502(client, monkeypatch):
    def refuse(request):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(
        github_releases,
        "_client",
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(refuse)),
    )
    response = client.get("/admin/apps/web/artifacts", headers=ADMIN)
    assert response.status_code == 502 and "ConnectError" in response.json()["detail"]


def test_live_marks_the_artifact_of_the_current_release(client, github, tmp_path):
    target = tmp_path / "web" / "releases" / f"{SHA}-{'f' * 32}"
    target.mkdir(parents=True)
    (tmp_path / "web" / "current").symlink_to(target)
    artifacts = client.get("/admin/apps/web/artifacts", headers=ADMIN).json()["artifacts"]
    assert [item["live"] for item in artifacts] == [True, False, False]
