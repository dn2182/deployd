import hashlib
import logging
import re

from fastapi import APIRouter, Header, HTTPException, Request

from .. import github_releases
from ..auth import DEPLOY_KEY_HEADER, optional_principal
from ..config import config_lock, get_app_registry, get_app_secret, get_settings
from ..models import DeployAccepted, DeployDetail, DeployRequest, ReleaseDeployRequest
from ..security import AuthError, signed_message, verify_request

router = APIRouter()
log = logging.getLogger("deployd.api")
_KEY_ID_RE = re.compile(r"^dk_[0-9a-f]{16}$")


@router.get("/healthz")
async def healthz(request: Request):
    checks = {"db": "ok", "worker": "ok"}
    try:
        request.app.state.store.check_writable()
    except Exception as exc:
        checks["db"] = exc.__class__.__name__
    if not request.app.state.queue.healthy():
        checks["worker"] = "a worker task has stopped"
    status = "ok" if all(value == "ok" for value in checks.values()) else "degraded"
    return {"status": status, **checks}


def may_see_output(request: Request, app: str) -> bool:
    """The owner, or a member the application is assigned to."""
    principal = optional_principal(request)
    return principal is not None and principal.can(app)


@router.post("/deploys", response_model=DeployAccepted, status_code=202)
async def create_deploy(
    request: Request,
    x_deploy_timestamp: str = Header(...),
    x_deploy_nonce: str = Header(...),
    x_deploy_signature: str = Header(...),
):
    declared = request.headers.get("content-length")
    limit = get_settings().max_request_bytes
    if declared is not None:
        try:
            if int(declared) > limit:
                raise HTTPException(status_code=413, detail="request body too large")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="invalid Content-Length") from exc
    chunks = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise HTTPException(status_code=413, detail="request body too large")
        chunks.append(chunk)
    body = b"".join(chunks)
    store = request.app.state.store
    key_id = request.headers.get(DEPLOY_KEY_HEADER)
    if key_id is not None:
        return await _member_deploy(
            request, key_id, x_deploy_timestamp, x_deploy_nonce, x_deploy_signature, body
        )

    # Parse just enough to find the app -> secret; full HMAC check before
    # trusting anything else in the payload.
    try:
        payload = DeployRequest.model_validate_json(body)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="invalid payload") from exc

    # Unknown apps and unconfigured secrets answer like a bad signature so the
    # public endpoint does not enumerate the registry; the reason goes to the log.
    registry = get_app_registry()
    secret = get_app_secret(payload.app) if payload.app in registry else None
    if payload.app not in registry:
        log.warning("deploy request for unknown app %s", payload.app)
        raise HTTPException(status_code=401, detail="unauthorized")
    if not secret or len(secret.encode()) < 32:
        log.warning(
            "deploy request for %s: app secret missing or shorter than 32 bytes", payload.app
        )
        raise HTTPException(status_code=401, detail="unauthorized")

    try:
        verify_request(
            secret,
            x_deploy_timestamp,
            x_deploy_nonce,
            x_deploy_signature,
            body,
        )
    except AuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    spec = registry[payload.app]
    if not spec.artifact.allows_initial_url(str(payload.artifact_url)):
        raise HTTPException(status_code=403, detail="artifact URL not allowed for this app")
    if spec.frozen:
        raise HTTPException(status_code=423, detail="app is frozen; unfreeze it in management")
    with config_lock():
        if request.app.state.queue.is_removing(payload.app):
            raise HTTPException(status_code=409, detail="app removal is in progress")
        result = store.create_deploy_once(
            f"{payload.app}:{x_deploy_nonce}",
            hashlib.sha256(signed_message(x_deploy_timestamp, x_deploy_nonce, body)).hexdigest(),
            payload.app,
            payload.commit_sha,
            str(payload.artifact_url),
            payload.artifact_sha256,
            payload.triggered_by,
        )
        if result is None:
            raise HTTPException(status_code=401, detail="nonce replayed with different request")
        deploy_id, created = result
        deploy_status = store.get_status(deploy_id)
        if created:
            # Only the newest queued artifact for an app is worth running.
            for superseded in store.supersede_queued(payload.app, deploy_id):
                log.info("deploy %s superseded by %s", superseded, deploy_id)
        if created or deploy_status == "queued":
            request.app.state.queue.enqueue(payload.app, deploy_id)
    return DeployAccepted(deploy_id=deploy_id, status=deploy_status)


async def _member_deploy(
    request: Request, key_id: str, timestamp: str, nonce: str, signature: str, body: bytes
) -> DeployAccepted:
    """A deploy a member signs from their own machine with their deploy key.

    The request names a release, never a URL or a checksum: both come from GitHub,
    from the app's own repository, exactly as when the release is picked in management.
    """
    store = request.app.state.store
    try:
        payload = ReleaseDeployRequest.model_validate_json(body)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="invalid payload") from exc
    owner = store.deploy_key_user(key_id) if _KEY_ID_RE.fullmatch(key_id) else None
    if owner is None:
        log.warning("deploy request with an unknown or disabled deploy key")
        raise HTTPException(status_code=401, detail="unauthorized")
    try:
        verify_request(owner["secret"], timestamp, nonce, signature, body)
    except AuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    name, actor = payload.app, owner["username"]
    spec = get_app_registry().get(name)
    # The same answer for an app that does not exist and one this member cannot use.
    if spec is None or name not in owner["apps"]:
        raise HTTPException(status_code=404, detail="unknown app")
    if not spec.github_repository:
        raise HTTPException(status_code=422, detail="the app has no GitHub repository")
    if spec.frozen:
        raise HTTPException(status_code=423, detail="app is frozen; unfreeze it in management")
    try:
        artifact = await github_releases.get_artifact(name, spec, payload.tag, payload.commit_sha)
    except github_releases.GitHubError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
    with config_lock():
        spec = get_app_registry().get(name)
        if spec is None:
            raise HTTPException(status_code=404, detail="unknown app")
        if spec.frozen:
            raise HTTPException(status_code=423, detail="app is frozen; unfreeze it in management")
        if request.app.state.queue.is_removing(name):
            raise HTTPException(status_code=409, detail="app removal is in progress")
        if not spec.artifact.allows_initial_url(artifact["url"]):
            raise HTTPException(status_code=409, detail="artifact URL not allowed for this app")
        result = store.create_deploy_once(
            f"{key_id}:{nonce}",
            hashlib.sha256(signed_message(timestamp, nonce, body)).hexdigest(),
            name,
            artifact["commit_sha"],
            artifact["url"],
            artifact["sha256"],
            f"manual:{actor}",
        )
        if result is None:
            raise HTTPException(status_code=401, detail="nonce replayed with different request")
        deploy_id, created = result
        deploy_status = store.get_status(deploy_id)
        if created:
            store.supersede_queued(name, deploy_id)
            store.touch_deploy_key(key_id)
            detail = f"{payload.tag} {artifact['commit_sha'][:12]} -> {deploy_id}"
            store.audit(actor, "deploy.signed", name, detail, name)
        if created or deploy_status == "queued":
            request.app.state.queue.enqueue(name, deploy_id)
    return DeployAccepted(deploy_id=deploy_id, status=deploy_status)


@router.get("/deploys/{deploy_id}", response_model=DeployDetail)
async def get_deploy(request: Request, deploy_id: str):
    row = request.app.state.store.get_deploy(deploy_id)
    if row is None:
        raise HTTPException(status_code=404, detail="unknown deploy")
    # Command output can carry connection strings and stack traces; CI polling
    # only needs step names and statuses.
    reveal_output = may_see_output(request, row["app"])
    return DeployDetail(
        deploy_id=row["deploy_id"],
        app=row["app"],
        commit_sha=row["commit_sha"],
        kind=row["kind"],
        status=row["status"],
        created_at=row["created_at"],
        finished_at=row["finished_at"],
        steps=[
            {**step, "output": step["output"] if reveal_output else None} for step in row["steps"]
        ],
    )
