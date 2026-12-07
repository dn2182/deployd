"""Deploying a published release artifact from management, without GitHub Actions."""

import importlib.util
import json
import re
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from deployd import auth, config, github_releases
from deployd.github_actions import GitHubActionsSettings
from deployd.main import create_app
from deployd.security import compute_signature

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


# --- one release per app, holding each build as its own file ----------------------------

NEWER = "9" * 40
OLDER = "8" * 40


def app_release(app, builds, asset_id=50):
    """deploy-<app> with one deployd-artifact-<commit>.tar.gz per build."""
    assets = [
        {
            "name": f"deployd-artifact-{sha}.tar.gz",
            "state": "uploaded",
            "url": f"https://api.github.com/repos/{REPO}/releases/assets/{asset_id + index}",
            "digest": f"sha256:{sha[0] * 64}" if digest else None,
            "size": 2000,
            "updated_at": when,
            "uploader": {"login": "github-actions[bot]"},
        }
        for index, (sha, when, digest) in enumerate(builds)
    ]
    assets.append({"name": "notes.txt", "state": "uploaded", "url": "x", "size": 1})
    return {
        "tag_name": f"deploy-{app}",
        "name": f"{app} builds",
        "draft": False,
        "target_commitish": "main",
        "published_at": "2026-11-29T10:00:00Z",
        "assets": assets,
    }


APP_RELEASES = [
    app_release(
        "web",
        [
            (OLDER, "2026-12-06T08:00:00Z", True),
            (NEWER, "2026-12-07T08:00:00Z", True),
            ("7" * 40, "2026-12-01T08:00:00Z", False),
        ],
    ),
    app_release("api", [(NEWER, "2026-12-07T09:00:00Z", True)], asset_id=70),
    app_release("web-admin", [(NEWER, "2026-12-07T09:30:00Z", True)], asset_id=80),
]


def test_builds_in_the_apps_release_are_listed_newest_first(client, github):
    github["releases"] = [*RELEASES, *APP_RELEASES]
    listed = client.get("/admin/apps/web/artifacts", headers=ADMIN).json()["artifacts"]
    assert [(item["tag"], item["commit_sha"]) for item in listed] == [
        ("deploy-web", NEWER),
        ("deploy-web", OLDER),
        (f"deploy-web-{SHA}", SHA),
        ("v1.2.0", None),
        ("v1.1.0", None),
        ("deploy-web", "7" * 40),
    ]
    assert listed[0]["sha256"] == "9" * 64 and listed[0]["title"] == f"web {NEWER[:12]}"
    assert listed[-1]["sha256"] is None
    assert len(github["seen"]) == 1


def test_deploy_picks_the_build_by_commit(client, github):
    github["releases"] = [*RELEASES, *APP_RELEASES]
    url = "/admin/apps/web/artifacts/deploy"
    done = client.post(url, headers=ADMIN, json={"tag": "deploy-web", "commit_sha": OLDER})
    assert done.status_code == 202, done.text
    row = client.app.state.store.get_deploy(done.json()["deploy_id"])
    assert row["commit_sha"] == OLDER and row["artifact_sha256"] == "8" * 64
    assert row["artifact_url"] == f"https://api.github.com/repos/{REPO}/releases/assets/50"
    audit = client.get("/admin/audit", headers=ADMIN).json()[0]
    assert audit["detail"].startswith(f"deploy-web {OLDER[:12]} -> ")


@pytest.mark.parametrize(
    ("selection", "status"),
    [
        ({"tag": "deploy-web"}, 422),  # which build?
        ({"tag": "deploy-web", "commit_sha": "6" * 40}, 409),  # no such build
        ({"tag": "deploy-web", "commit_sha": "7" * 40}, 409),  # no checksum
        ({"tag": "deploy-api", "commit_sha": NEWER}, 404),  # another app's release
        ({"tag": "deploy-web-admin", "commit_sha": NEWER}, 404),
        ({"tag": f"deploy-web-{SHA}", "commit_sha": NEWER}, 409),  # not that commit
        ({"tag": "deploy-web", "commit_sha": "nope"}, 422),
    ],
)
def test_app_release_refusals(client, github, selection, status):
    github["releases"] = [*RELEASES, *APP_RELEASES]
    response = client.post("/admin/apps/web/artifacts/deploy", headers=ADMIN, json=selection)
    assert response.status_code == status, response.text
    assert client.queued == []


def test_version_release_shared_by_apps_gives_each_its_own_file(client, github):
    shared = release("v-2.0.0", asset_id=90, name="web.tar.gz")
    shared["assets"].append({**shared["assets"][0], "name": "api.tar.gz", "url": "other"})
    github["releases"] = [shared]
    listed = client.get("/admin/apps/web/artifacts", headers=ADMIN).json()["artifacts"]
    assert [item["tag"] for item in listed] == ["v-2.0.0"]
    assert client.get("/admin/apps/plain/artifacts", headers=ADMIN).status_code == 422
    done = client.post("/admin/apps/web/artifacts/deploy", headers=ADMIN, json={"tag": "v-2.0.0"})
    assert done.status_code == 202, done.text
    row = client.app.state.store.get_deploy(done.json()["deploy_id"])
    assert row["artifact_url"].endswith("/releases/assets/90") and row["commit_sha"] == "e" * 40
    only_api = release("v-2.0.1", asset_id=91, name="api.tar.gz")
    github["releases"] = [only_api]
    assert client.get("/admin/apps/web/artifacts", headers=ADMIN).json()["artifacts"] == []


def test_signed_deploy_names_the_build_by_commit(client, github):
    github["releases"] = [*RELEASES, *APP_RELEASES]
    secret = new_key(client, member(client))
    accepted = signed(client, secret, {"app": "web", "tag": "deploy-web", "commit_sha": NEWER})
    assert accepted.status_code == 202, accepted.text
    row = client.app.state.store.get_deploy(accepted.json()["deploy_id"])
    assert row["commit_sha"] == NEWER and row["triggered_by"] == "manual:dev"
    missing = signed(client, secret, {"app": "web", "tag": "deploy-web"}, nonce="n-2")
    assert missing.status_code == 422


# --- deploys a member signs from their own machine -------------------------------------


def _release_script():
    path = Path(__file__).parent.parent / "examples/deployd_release.py"
    spec = importlib.util.spec_from_file_location("deployd_release_for_keys", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def new_key(client, session):
    created = client.post("/admin/me/deploy-key", headers=session)
    assert created.status_code == 201, created.text
    return created.json()["secret"]


def signed(client, secret, payload, *, nonce="n-1", key_id=None, sign_with=None):
    body = json.dumps(payload).encode()
    timestamp = str(int(time.time()))
    headers = {
        "X-Deploy-Key": key_id or secret[:19],
        "X-Deploy-Timestamp": timestamp,
        "X-Deploy-Nonce": nonce,
        "X-Deploy-Signature": "sha256="
        + compute_signature(sign_with or secret, timestamp, nonce, body),
    }
    return client.post("/deploys", content=body, headers=headers)


def test_member_creates_replaces_and_deletes_their_deploy_key(client):
    session = member(client)
    assert client.get("/admin/me/deploy-key", headers=session).json() == {
        "available": True,
        "key": None,
    }
    secret = new_key(client, session)
    assert re.fullmatch(r"dk_[0-9a-f]{16}_[A-Za-z0-9_-]{43}", secret)
    shown = client.get("/admin/me/deploy-key", headers=session)
    assert shown.json()["key"]["key_id"] == secret[:19] and secret not in shown.text
    assert secret not in client.get("/admin/users", headers=ADMIN).text
    assert client.get("/admin/users", headers=ADMIN).json()[0]["deploy_key"]
    assert new_key(client, session) != secret
    assert client.delete("/admin/me/deploy-key", headers=session).status_code == 200
    assert client.delete("/admin/me/deploy-key", headers=session).status_code == 404
    assert client.get("/admin/users", headers=ADMIN).json()[0]["deploy_key"] is None
    assert client.post("/admin/me/deploy-key", headers=ADMIN).status_code == 409
    assert client.get("/admin/me/deploy-key", headers=ADMIN).json()["available"] is False
    actions = [row["action"] for row in client.get("/admin/audit", headers=ADMIN).json()]
    assert actions.count("member.deploy_key.create") == 2 and "member.deploy_key.delete" in actions


def test_signed_deploy_takes_url_and_checksum_from_github(client, github):
    secret = new_key(client, member(client))
    payload = {"app": "web", "tag": f"deploy-web-{SHA}"}
    response = signed(client, secret, payload)
    assert response.status_code == 202, response.text
    deploy_id = response.json()["deploy_id"]
    store = client.app.state.store
    row = store.get_deploy(deploy_id)
    assert row["triggered_by"] == "manual:dev" and row["status"] == "queued"
    assert row["commit_sha"] == SHA and row["artifact_sha256"] == DIGEST
    assert row["artifact_url"] == f"https://api.github.com/repos/{REPO}/releases/assets/1"
    assert client.queued == [("web", deploy_id)]
    audit = client.get("/admin/audit", headers=ADMIN).json()[0]
    assert (audit["actor"], audit["action"], audit["app"]) == ("dev", "deploy.signed", "web")
    assert store.deploy_key_info("dev")["last_used_at"]
    # The same signed request again is the same deploy, not a second one.
    assert signed(client, secret, payload).json()["deploy_id"] == deploy_id
    assert len(store.list_deploys(limit=5)) == 1
    assert signed(client, secret, {"app": "web", "tag": "v1.2.0"}).status_code == 401


def test_signed_deploy_is_refused_without_a_valid_key_or_access(client, github):
    session = member(client)
    secret = new_key(client, session)
    web = {"app": "web", "tag": f"deploy-web-{SHA}"}
    other = "dk_" + "0" * 16 + "_" + "x" * 43
    assert signed(client, secret, web, sign_with=other).status_code == 401
    assert signed(client, other, web).status_code == 401
    assert signed(client, secret, web, key_id="../x").status_code == 401
    assert signed(client, secret, {"app": "api", "tag": f"deploy-api-{SHA}"}).status_code == 404
    assert signed(client, secret, {"app": "nope", "tag": "v1"}).status_code == 404
    assert signed(client, secret, {"app": "web", "tag": f"deploy-api-{SHA}"}).status_code == 404
    assert signed(client, secret, {"app": "web", "tag": "v1.1.0"}).status_code == 409
    full = {
        "app": "web",
        "commit_sha": SHA,
        "artifact_url": "https://example.com/a",
        "artifact_sha256": DIGEST,
        "triggered_by": "x",
    }
    assert signed(client, secret, full).status_code == 422
    # A member key never signs the CI request, which names its own URL and checksum.
    body = json.dumps(full).encode()
    stamp = str(int(time.time()))
    plain = client.post(
        "/deploys",
        content=body,
        headers={
            "X-Deploy-Timestamp": stamp,
            "X-Deploy-Nonce": "n-9",
            "X-Deploy-Signature": "sha256=" + compute_signature(secret, stamp, "n-9", body),
        },
    )
    assert plain.status_code == 401
    assert client.post("/admin/apps/web/freeze", headers=ADMIN, json={"frozen": True}).is_success
    assert signed(client, secret, web).status_code == 423
    assert client.queued == [] and client.app.state.store.list_deploys(limit=5) == []


@pytest.mark.parametrize("how", ["replaced", "revoked", "disabled", "unassigned", "deleted"])
def test_a_key_stops_working_when_access_ends(client, github, how):
    session = member(client)
    secret = new_key(client, session)
    web = {"app": "web", "tag": f"deploy-web-{SHA}"}
    if how == "replaced":
        new_key(client, session)
    elif how == "revoked":
        assert client.delete("/admin/users/dev/deploy-key", headers=ADMIN).status_code == 200
    elif how == "disabled":
        assert client.patch("/admin/users/dev", headers=ADMIN, json={"disabled": True}).is_success
    elif how == "unassigned":
        assert client.patch("/admin/users/dev", headers=ADMIN, json={"apps": ["api"]}).is_success
    else:
        assert client.delete("/admin/users/dev", headers=ADMIN).status_code == 200
    assert signed(client, secret, web).status_code == (404 if how == "unassigned" else 401)
    assert client.queued == []


def test_release_script_signs_what_the_server_accepts(client, github, monkeypatch, capsys):
    """The vendored script and the server must agree on the request, end to end."""
    script = _release_script()
    secret = new_key(client, member(client))
    store = client.app.state.store

    def http(url, body=None, headers=None):
        path = url.removeprefix("https://node1.example.com")
        if body is None:
            return client.get(path).json()
        response = client.post(path, content=body, headers=headers)
        if response.status_code != 202:
            raise script.Stop(f"deployd answered HTTP {response.status_code}")
        store.set_status(response.json()["deploy_id"], "succeeded", finished=True)
        return response.json()

    monkeypatch.setattr(script, "http", http)
    github["releases"] = [*RELEASES, *APP_RELEASES]
    node = "https://node1.example.com"
    assert script.deploy_node("web", "deploy-web", NEWER, node, secret, poll=0)
    row = store.list_deploys(limit=5)[0]
    assert row["triggered_by"] == "manual:dev" and row["commit_sha"] == NEWER
    assert "succeeded (deployed)" in capsys.readouterr().out
    with pytest.raises(script.Stop, match="HTTP 404"):
        script.deploy_node("api", "deploy-api", NEWER, node, secret, poll=0)
