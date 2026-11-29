from pathlib import Path

import pytest

from deployd.config import AppSpec
from deployd.store.db import Store
from deployd.worker import website


@pytest.fixture
def spec(monkeypatch, tmp_path):
    monkeypatch.setattr(website.sys, "platform", "linux")
    helper = tmp_path / "helper"
    helper.touch()
    monkeypatch.setattr(website, "HELPER", helper)
    return AppSpec.model_validate(
        {
            "releases_dir": "/srv/deployd/site/releases",
            "current_link": "/srv/deployd/site/releases/current",
            "site_path": "/var/www/example.com",
            "release_layout": "directory",
            "artifact": {"allowed_url_prefix": "https://example.com/"},
            "restart": {
                "command": ["/usr/bin/test", "-s", "/srv/deployd/site/releases/current/index.html"]
            },
        }
    )


def test_fixed_helper_command(spec):
    assert website.arguments("site", spec, "connect") == [
        "/usr/bin/sudo",
        "-n",
        str(website.HELPER),
        "connect",
        "site",
        "/var/www/example.com",
    ]


def test_custom_site_root_from_config_file(spec, monkeypatch, tmp_path):
    roots = tmp_path / "site-roots"
    roots.write_text("# comment\n/srv/sites\n\n/opt/www\n")
    monkeypatch.setattr(website, "SITE_ROOTS_FILE", roots)
    spec.site_path = Path("/srv/sites/example.com")
    assert website.arguments("site", spec, "connect")[-1] == "/srv/sites/example.com"
    spec.site_path = Path("/var/www/example.com")
    assert website.arguments("site", spec, "connect")[-1] == "/var/www/example.com"
    spec.site_path = Path("/home/dan/site")
    with pytest.raises(ValueError, match="/var/www, /srv/sites, /opt/www"):
        website.arguments("site", spec, "connect")


@pytest.mark.parametrize(
    "field,value",
    [
        ("site_path", Path("/etc")),
        ("site_path", Path("/var/www/nested/site")),
        ("release_layout", "symlink"),
        ("releases_dir", Path("/tmp/releases")),
        ("current_link", Path("/tmp/current")),
    ],
)
def test_rejects_nonstandard_connection_paths(spec, field, value):
    setattr(spec, field, value)
    with pytest.raises(ValueError, match="managed application"):
        website.arguments("site", spec, "connect")


async def test_connection_failure_is_reported_without_claiming_success(spec, monkeypatch, tmp_path):
    store = Store(tmp_path / "store.sqlite3")
    store.init()
    did = store.create_deploy("site", "0" * 40, "local-website://connect", "0" * 64, "connect:site")
    monkeypatch.setattr(website, "get_app_registry", lambda: {"site": spec})

    async def denied(*args):
        raise RuntimeError("original saved; retry connection to finish recovery")

    monkeypatch.setattr(website.runner, "_run_cmd", denied)
    await website.run_connection(store, "site", did)
    assert store.get_deploy(did)["status"] == "failed"


@pytest.mark.parametrize("failure", [True, False])
async def test_removal_unregisters_only_after_successful_restore(
    spec, monkeypatch, tmp_path, failure
):
    store = Store(tmp_path / "store.sqlite3")
    store.init()
    did = store.create_deploy("site", "0" * 40, "local-website://remove", "0" * 64, "remove:site")
    monkeypatch.setattr(website, "get_app_registry", lambda: {"site": spec})
    removed = []
    monkeypatch.setattr(website, "delete_app_config", lambda name: removed.append(name) or True)

    async def restore(*args):
        if failure:
            raise RuntimeError("restore failed")
        return '{"status":"restored"}'

    monkeypatch.setattr(website.runner, "_run_cmd", restore)
    await website.run_removal(store, "site", did)
    assert removed == ([] if failure else ["site"])
    assert store.get_deploy(did)["status"] == ("failed" if failure else "succeeded")


def test_a_service_path_is_only_checked_and_created_never_repaired_or_restored(spec):
    assert website.is_static(spec)
    spec.restart.command = ["sudo", "systemctl", "restart", "api"]
    assert not website.is_static(spec)
    assert website.arguments("site", spec, "check")[3:] == [
        "link-check",
        "site",
        "/var/www/example.com",
    ]
    assert website.arguments("site", spec, "connect")[3:] == [
        "link",
        "site",
        "/var/www/example.com",
    ]
    for operation in ("repair", "detach"):
        with pytest.raises(ValueError, match="only created when missing"):
            website.arguments("site", spec, operation)
    spec.site_path = Path("/home/dan/api")
    with pytest.raises(ValueError, match="allowed site root"):
        website.arguments("site", spec, "check")


def test_link_state_reflects_the_site_path(spec, tmp_path):
    spec.site_path = None
    assert website.link_state(spec) is None
    spec.site_path = tmp_path / "missing"
    assert website.link_state(spec) == "missing"
    spec.site_path = tmp_path / "folder"
    spec.site_path.mkdir()
    assert website.link_state(spec) == "unlinked"
    spec.site_path = tmp_path / "link"
    spec.site_path.symlink_to(spec.current_link)
    assert website.link_state(spec) == "linked"
    spec.site_path = tmp_path / "other"
    spec.site_path.symlink_to("/elsewhere")
    assert website.link_state(spec) == "unlinked"


async def test_repair_runs_as_a_connection_operation(spec, monkeypatch, tmp_path):
    store = Store(tmp_path / "store.sqlite3")
    store.init()
    did = store.create_deploy("site", "0" * 40, "local-website://repair", "0" * 64, "repair:site")
    monkeypatch.setattr(website, "get_app_registry", lambda: {"site": spec})
    seen = []

    async def helper(args):
        seen.append(args[-3])
        return '{"status":"repaired"}'

    monkeypatch.setattr(website.runner, "_run_cmd", helper)
    await website.run_connection(store, "site", did, "repair")
    row = store.get_deploy(did)
    assert seen == ["repair"] and row["status"] == "succeeded"
    assert row["steps"][-1]["step"] == "repair"
