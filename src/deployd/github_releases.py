"""Release artifacts of an app's GitHub repository, for a deploy started from management.

The fallback for when GitHub Actions cannot run: someone publishes the artifact
as a release asset from their own machine and picks it here. The artifact still
comes only from the app's own repository, and its checksum from GitHub.

Three layouts are read. The current one is a single release per app,
``deploy-<app>``, holding each build as ``deployd-artifact-<commit>.tar.gz``, so
a repository gets one tag per app and none per deploy. A pushed tag (tag
trigger) carries ``deployd-artifact.tar.gz`` itself, or ``<app>.tar.gz`` when
several apps share one version release. Earlier versions made one
release per deploy, ``deploy-<app>-<commit>``; those are still listed.
"""

import fnmatch
import re
from urllib.parse import quote

import httpx

from .config import AppSpec, get_app_github_token

API = "https://api.github.com"
ASSET_NAME = "deployd-artifact.tar.gz"
TAG_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._/+-]{0,199}$"
_COMMIT_TAG_RE = re.compile(r"^deploy-(.+)-([0-9a-f]{40})$")
_BUILD_ASSET_RE = re.compile(r"^deployd-artifact-([0-9a-f]{40})\.tar\.gz$")
_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_DIGEST_RE = re.compile(r"^sha256:([0-9a-f]{64})$")


class GitHubError(RuntimeError):
    def __init__(self, message: str, status: int = 502):
        super().__init__(message)
        self.status = status


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(follow_redirects=False, timeout=httpx.Timeout(15))


async def _get(app: str, path: str, *, accept: str = "application/vnd.github+json", params=None):
    headers = {"Accept": accept, "X-GitHub-Api-Version": "2022-11-28"}
    token = get_app_github_token(app)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        async with _client() as client:
            response = await client.get(f"{API}{path}", headers=headers, params=params)
    except httpx.HTTPError as exc:
        raise GitHubError(f"GitHub could not be reached ({exc.__class__.__name__})") from exc
    if response.status_code == 200:
        return response
    if response.headers.get("x-ratelimit-remaining") == "0":
        raise GitHubError("GitHub rate limit reached; try again in a few minutes", 429)
    if response.status_code in (401, 403, 404):
        raise GitHubError(
            f"GitHub answered HTTP {response.status_code}; check the app's GitHub token "
            "and its Contents read access to the repository",
            409,
        )
    raise GitHubError(f"GitHub answered HTTP {response.status_code}")


def app_release_tag(app: str) -> str:
    """The one release that holds every build of an app."""
    return f"deploy-{app}"


def belongs_to(app: str, spec: AppSpec, tag: str) -> bool:
    """A repository can feed several apps; each sees only its own releases."""
    if tag == app_release_tag(app):
        return True
    commit_tag = _COMMIT_TAG_RE.fullmatch(tag)
    if commit_tag:
        return commit_tag.group(1) == app
    if tag.startswith("deploy-"):
        return False  # another app's release
    settings = spec.github_actions
    if settings is not None and settings.trigger == "tag":
        return fnmatch.fnmatchcase(tag, settings.tag_pattern)
    return True


def _describe(tag: str, title: str, commit_sha: str | None, asset: dict, fallback_date) -> dict:
    digest = _DIGEST_RE.fullmatch(asset.get("digest") or "")
    return {
        "tag": tag,
        "title": title,
        "commit_sha": commit_sha,
        "published_at": asset.get("updated_at") or fallback_date,
        "published_by": (asset.get("uploader") or {}).get("login"),
        "size": asset.get("size"),
        "sha256": digest.group(1) if digest else None,
        "url": asset.get("url"),
    }


def _candidates(app: str, spec: AppSpec, release: dict) -> list[dict]:
    """The deployable artifacts of one release: one per build in the app's release, else one."""
    tag = release.get("tag_name") or ""
    if release.get("draft") or not re.fullmatch(TAG_PATTERN, tag) or not belongs_to(app, spec, tag):
        return []
    uploaded = [a for a in release.get("assets") or [] if a.get("state") in (None, "uploaded")]
    date = release.get("published_at")
    if tag == app_release_tag(app):
        builds = ((_BUILD_ASSET_RE.fullmatch(a.get("name") or ""), a) for a in uploaded)
        return [
            _describe(tag, f"{app} {match.group(1)[:12]}", match.group(1), asset, date)
            for match, asset in builds
            if match
        ]
    # A version release shared by several apps carries one file per app, <app>.tar.gz.
    asset = next((a for a in uploaded if a.get("name") in (ASSET_NAME, f"{app}.tar.gz")), None)
    if asset is None:
        return []
    commit_tag = _COMMIT_TAG_RE.fullmatch(tag)
    target = release.get("target_commitish") or ""
    commit = commit_tag.group(2) if commit_tag else target if _SHA_RE.fullmatch(target) else None
    return [_describe(tag, release.get("name") or tag, commit, asset, date)]


async def list_artifacts(app: str, spec: AppSpec, limit: int = 30) -> list[dict]:
    response = await _get(
        app, f"/repos/{spec.github_repository}/releases", params={"per_page": 100}
    )
    found = [item for release in response.json() for item in _candidates(app, spec, release)]
    found.sort(key=lambda item: item["published_at"] or "", reverse=True)
    return found[:limit]


async def get_artifact(app: str, spec: AppSpec, tag: str, commit_sha: str | None = None) -> dict:
    """One artifact with its commit resolved; raises when it cannot deploy.

    In the app's own release the commit picks the build. For any other release it is
    optional, and when given it must be the commit the release was built from.
    """
    if not belongs_to(app, spec, tag):
        raise GitHubError("that release does not belong to this app", 404)
    per_app = tag == app_release_tag(app)
    if per_app and commit_sha is None:
        raise GitHubError(f"name the commit to deploy from {tag}", 422)
    response = await _get(
        app, f"/repos/{spec.github_repository}/releases/tags/{quote(tag, safe='')}"
    )
    found = _candidates(app, spec, response.json())
    if per_app:
        found = [item for item in found if item["commit_sha"] == commit_sha]
        if not found:
            raise GitHubError(f"release {tag} has no build of commit {commit_sha[:12]}", 409)
    elif not found:
        raise GitHubError(f"release {tag} has no artifact for this app", 409)
    artifact = found[0]
    if artifact["sha256"] is None:
        raise GitHubError(
            f"GitHub has no checksum for the artifact of {tag}; publish it again", 409
        )
    if artifact["commit_sha"] is None:
        commit = await _get(
            app,
            f"/repos/{spec.github_repository}/commits/tags/{quote(tag, safe='/')}",
            accept="application/vnd.github.sha",
        )
        sha = commit.text.strip()
        if not _SHA_RE.fullmatch(sha):
            raise GitHubError(f"could not resolve the commit of {tag}")
        artifact["commit_sha"] = sha
    if commit_sha is not None and artifact["commit_sha"] != commit_sha:
        raise GitHubError(f"release {tag} is not a build of commit {commit_sha[:12]}", 409)
    return artifact
