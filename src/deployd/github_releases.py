"""Release artifacts of an app's GitHub repository, for a deploy started from management.

The fallback for when GitHub Actions cannot run: someone publishes the artifact
as a release asset from their own machine and picks it here. The artifact still
comes only from the app's own repository, and its checksum from GitHub.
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


def belongs_to(app: str, spec: AppSpec, tag: str) -> bool:
    """A repository can feed several apps; each sees only its own releases."""
    commit_tag = _COMMIT_TAG_RE.fullmatch(tag)
    if commit_tag:
        return commit_tag.group(1) == app
    settings = spec.github_actions
    if settings is not None and settings.trigger == "tag":
        return fnmatch.fnmatchcase(tag, settings.tag_pattern)
    return True


def _candidate(app: str, spec: AppSpec, release: dict) -> dict | None:
    tag = release.get("tag_name") or ""
    if release.get("draft") or not re.fullmatch(TAG_PATTERN, tag) or not belongs_to(app, spec, tag):
        return None
    asset = next((a for a in release.get("assets") or [] if a.get("name") == ASSET_NAME), None)
    if asset is None or asset.get("state") not in (None, "uploaded"):
        return None
    digest = _DIGEST_RE.fullmatch(asset.get("digest") or "")
    commit_tag = _COMMIT_TAG_RE.fullmatch(tag)
    target = release.get("target_commitish") or ""
    return {
        "tag": tag,
        "title": release.get("name") or tag,
        "commit_sha": commit_tag.group(2)
        if commit_tag
        else target
        if _SHA_RE.fullmatch(target)
        else None,
        "published_at": asset.get("updated_at") or release.get("published_at"),
        "published_by": (asset.get("uploader") or {}).get("login"),
        "size": asset.get("size"),
        "sha256": digest.group(1) if digest else None,
        "url": asset.get("url"),
    }


async def list_artifacts(app: str, spec: AppSpec, limit: int = 30) -> list[dict]:
    response = await _get(
        app, f"/repos/{spec.github_repository}/releases", params={"per_page": 100}
    )
    found = (_candidate(app, spec, release) for release in response.json())
    return [item for item in found if item is not None][:limit]


async def get_artifact(app: str, spec: AppSpec, tag: str) -> dict:
    """The artifact of one release with its commit resolved; raises when it cannot deploy."""
    if not belongs_to(app, spec, tag):
        raise GitHubError("that release does not belong to this app", 404)
    response = await _get(
        app, f"/repos/{spec.github_repository}/releases/tags/{quote(tag, safe='')}"
    )
    artifact = _candidate(app, spec, response.json())
    if artifact is None:
        raise GitHubError(f"release {tag} has no {ASSET_NAME}", 409)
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
    return artifact
