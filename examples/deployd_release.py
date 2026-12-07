#!/usr/bin/env python3
"""Build an app and publish its deployd artifact as a GitHub release, without GitHub Actions.

For when Actions cannot run. It does on your machine what the workflow's build
and publish jobs do: the build goes into the app's release, deploy-<app>, as
deployd-artifact-<commit>.tar.gz, next to the builds Actions published, and the
newest 10 are kept. It then deploys that build to every deployd node listed in
.deployd/<app>.env, one after another, stopping at the first that fails.

    python3 scripts/deployd_release.py [app] [--only NODE] [--no-deploy] [--dry-run] [--no-build]

.deployd/<app>.env holds one address and one member deploy key per node. Create
the key in deployd (open the app, Deploy a release) and paste the lines it shows:

    DEPLOYD_URL_NODE1=https://deploy1.example.com
    DEPLOYD_SECRET_NODE1=dk_...

Keep that file out of git; the script refuses to run otherwise. Without it the
release is only published, and you start the deploy in deployd yourself: open
the app, Deploy a release, Refresh, Deploy.

Stdlib only. Needs git, and the GitHub CLI (gh) signed in with write access to
the repository. Reads .deployd/<app>.json, which comes with this file in the
setup ZIP. Run it from a clean checkout whose commit is already pushed.
Exit code: 0 published and deployed, 1 failed, 2 bad invocation.
"""

import argparse
import gzip
import hashlib
import hmac
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

KEEP_BUILDS = 10
BUILD = re.compile(r"^deployd-artifact-[0-9a-f]{40}\.tar\.gz$")
# The same rules as the workflow's "Check artifact contents" and "Package artifact" steps.
SKIPPED = {".git", ".github", ".gitignore", ".gitattributes", ".editorconfig", ".DS_Store"}
DENIED = {
    ".env",
    ".ssh",
    ".npmrc",
    ".pypirc",
    ".netrc",
    ".aws",
    ".docker",
    "node_modules",
    "id_rsa",
    "id_ed25519",
}
DENIED_SUFFIXES = (".pem", ".key", ".p12", ".pfx")
ROOT_ONLY = {
    "DEPLOYD-SETUP.md",
    ".deployd",
    "scripts/notify_deploy.py",
    "scripts/deployd_release.py",
    "scripts/deployd.md",
    "scripts/deployd-es.md",
}

# A member deploy key: its id, then the secret. deployd shows it once, when it is created.
KEY = re.compile(r"^(dk_[0-9a-f]{16})_\S{32,}$")
NODE_URL = re.compile(r"^DEPLOYD_URL(?:_([A-Z0-9][A-Z0-9_]*))?$")
# CDNs such as Cloudflare block the default "Python-urllib" agent before deployd sees the request.
USER_AGENT = "deployd-release/1.0 (+https://github.com/dn2182/deployd)"
# Transient upstream/proxy statuses (429, 502-504, Cloudflare 520-524) are retried with backoff.
RETRY_STATUSES = {429, 502, 503, 504, 520, 521, 522, 523, 524}
ATTEMPTS = 5
TERMINAL = {
    "succeeded": "deployed",
    "failed": "deploy failed",
    "rolled_back": "deploy failed and was rolled back",
    "superseded": "superseded by a newer deploy of the same app",
    "cancelled": "cancelled by an operator",
}


class Stop(Exception):
    pass


def run(command, cwd, capture=False):
    result = subprocess.run(command, cwd=cwd, text=True, capture_output=capture, check=False)
    if result.returncode != 0:
        detail = (result.stderr or "").strip() if capture else ""
        raise Stop(f"{' '.join(command[:3])} failed" + (f": {detail}" if detail else ""))
    return (result.stdout or "").strip()


def load_config(root, app):
    folder = root / ".deployd"
    names = sorted(path.stem for path in folder.glob("*.json")) if folder.is_dir() else []
    if not names:
        raise Stop("no .deployd/<app>.json here; download the setup ZIP from deployd again")
    if app is None:
        if len(names) > 1:
            raise Stop(f"this repository has several apps, name one: {', '.join(names)}")
        app = names[0]
    if app not in names:
        raise Stop(f"unknown app {app}; this repository has: {', '.join(names)}")
    config = json.loads((folder / f"{app}.json").read_text(encoding="utf-8"))
    for key in ("app", "repository", "project_dir", "output_dir", "commands"):
        if key not in config:
            raise Stop(f".deployd/{app}.json has no {key}; download the setup ZIP again")
    return config


def check_checkout(root):
    if run(["git", "status", "--porcelain"], root, capture=True):
        raise Stop("the checkout has uncommitted or untracked files; commit or remove them first")
    sha = run(["git", "rev-parse", "HEAD"], root, capture=True)
    if not run(["git", "branch", "-r", "--contains", sha], root, capture=True):
        raise Stop("this commit is not on GitHub yet; push it first")
    return sha


def release_assets(repository, tag, root):
    """The assets of the app's release, or None when the release does not exist yet."""
    result = subprocess.run(
        ["gh", "release", "view", tag, "--repo", repository, "--json", "assets"],
        cwd=root,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    return json.loads(result.stdout)["assets"]


def prune(repository, tag, root):
    """Keep the newest builds in the app's release, as the workflow does."""
    builds = [a for a in release_assets(repository, tag, root) or [] if BUILD.match(a["name"])]
    builds.sort(key=lambda asset: asset.get("createdAt") or "", reverse=True)
    for asset in builds[KEEP_BUILDS:]:
        run(
            ["gh", "release", "delete-asset", tag, asset["name"], "--repo", repository, "--yes"],
            root,
        )
        print(f"Removed old build {asset['name']}.")


def load_nodes(root, path, only):
    """The nodes to deploy to, in file order, as (name, url, secret). Empty without a file."""
    if not path.is_file():
        if only:
            raise Stop(f"{path} does not exist; --only needs the nodes listed there")
        return []
    inside = root in path.resolve().parents
    if inside and subprocess.run(["git", "check-ignore", "-q", str(path)], cwd=root).returncode:
        raise Stop(f"{path} holds deploy keys and git does not ignore it; add it to .gitignore")
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        key, separator, value = line.strip().removeprefix("export ").partition("=")
        if separator and not key.startswith("#"):
            values[key.strip()] = value.strip().strip("'\"")
    nodes = []
    for key, url in values.items():
        match = NODE_URL.fullmatch(key)
        if not match:
            continue
        name = (match.group(1) or "default").lower()
        secret = values.get(key.replace("URL", "SECRET", 1), "")
        if not url.startswith(("https://", "http://")):
            raise Stop(f"{key} in {path.name} must be an http(s) address")
        if not KEY.fullmatch(secret):
            raise Stop(
                f"{key.replace('URL', 'SECRET', 1)} in {path.name} is missing or is not a member "
                "deploy key (dk_...); create one in deployd: the app, Deploy a release"
            )
        nodes.append((name, url.rstrip("/"), secret))
    if not nodes:
        raise Stop(
            f"{path.name} lists no node; it needs DEPLOYD_URL_<NODE> and DEPLOYD_SECRET_<NODE>"
        )
    names = [name for name, _, _ in nodes]
    unknown = [name for name in only if name.lower() not in names]
    if unknown:
        raise Stop(f"unknown node {', '.join(unknown)}; {path.name} has: {', '.join(names)}")
    wanted = {name.lower() for name in only}
    return [node for node in nodes if not wanted or node[0] in wanted]


def http(url, body=None, headers=None):
    """One JSON request to deployd, retried while the failure looks transient."""
    for attempt in range(1, ATTEMPTS + 1):
        request = urllib.request.Request(
            url, data=body, headers={"User-Agent": USER_AGENT, **(headers or {})}
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            text = exc.read().decode(errors="replace")
            try:
                text = json.loads(text)["detail"]
            except (ValueError, KeyError, TypeError):
                text = text.strip()[:200]
            reason = f"deployd answered HTTP {exc.code}: {text}"
            if exc.code not in RETRY_STATUSES:
                raise Stop(reason) from exc
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            reason = f"deployd could not be reached ({exc.__class__.__name__})"
        if attempt == ATTEMPTS:
            raise Stop(reason)
        delay = 2 ** (attempt - 1)
        print(f"  retry {attempt}/{ATTEMPTS - 1} in {delay}s: {reason}", file=sys.stderr)
        time.sleep(delay)
    raise AssertionError("unreachable")


def deploy_node(app, tag, sha, url, secret, timeout=600, poll=3):
    """Ask one node to deploy the build and wait for it. True when it deployed."""
    body = json.dumps({"app": app, "tag": tag, "commit_sha": sha}).encode()
    timestamp, nonce = str(int(time.time())), str(uuid.uuid4())
    message = timestamp.encode() + b"." + nonce.encode() + b"." + body
    headers = {
        "Content-Type": "application/json",
        "X-Deploy-Key": KEY.fullmatch(secret).group(1),
        "X-Deploy-Timestamp": timestamp,
        "X-Deploy-Nonce": nonce,
        "X-Deploy-Signature": "sha256="
        + hmac.new(secret.encode(), message, hashlib.sha256).hexdigest(),
    }
    # Identical signed retries are idempotent and return the original deploy.
    deploy_id = http(f"{url}/deploys", body, headers)["deploy_id"]
    print(f"  deploy {deploy_id} accepted", flush=True)
    deadline = time.time() + timeout
    while time.time() < deadline:
        status = http(f"{url}/deploys/{deploy_id}")
        if status["status"] in TERMINAL:
            for step in status.get("steps") or []:
                print(f"  {step['step']}: {step['status']}")
            print(f"  {status['status']} ({TERMINAL[status['status']]})")
            return status["status"] == "succeeded"
        time.sleep(poll)
    print(f"  still running after {timeout}s; follow it in deployd", file=sys.stderr)
    return False


def deploy_all(app, tag, sha, nodes, timeout):
    for index, (name, url, secret) in enumerate(nodes):
        print(f"{name}: {url}", flush=True)
        try:
            deployed = deploy_node(app, tag, sha, url, secret, timeout)
        except Stop as exc:
            print(f"  error: {exc}", file=sys.stderr)
            deployed = False
        if not deployed:
            left = [later[0] for later in nodes[index + 1 :]]
            if left:
                print(f"Stopped. Not deployed to: {', '.join(left)}.", file=sys.stderr)
            return 1
    print(f"Deployed {app} {sha[:12]} to {len(nodes)} node(s).")
    return 0


def build(config, project, sha):
    shell = shutil.which("bash")
    # Build commands written for the workflow may stamp the commit into the output.
    env = {**os.environ, "GITHUB_SHA": sha, "GITHUB_REPOSITORY": config["repository"]}
    for command in config["commands"]:
        print(f"$ {command}", flush=True)
        if shell:
            code = subprocess.run(
                [shell, "-eo", "pipefail", "-c", command], cwd=project, env=env
            ).returncode
        else:
            code = subprocess.run(command, cwd=project, shell=True, env=env).returncode
        if code != 0:
            raise Stop(f"build command failed with exit code {code}")


def collect(source):
    """Files and folders to package, as sorted POSIX paths relative to source."""
    if not source.is_dir() or source.is_symlink():
        raise Stop(f"artifact folder {source} does not exist; did the build write it?")
    entries = []
    for current, directories, filenames in os.walk(source, followlinks=False):
        relative = Path(current).relative_to(source)
        keep = []
        for name in sorted(directories + filenames):
            path = Path(current) / name
            inner = (relative / name).as_posix()
            if name in SKIPPED or inner in ROOT_ONLY:
                continue
            if path.is_symlink() or not (path.is_dir() or path.is_file()):
                raise Stop(f"artifact contains a symlink or special file: {inner}")
            if name in DENIED or name.startswith(".env.") or name.lower().endswith(DENIED_SUFFIXES):
                raise Stop(f"artifact contains a credential, dependency or private key: {inner}")
            entries.append(inner)
            if path.is_dir():
                keep.append(name)
        directories[:] = keep
    return sorted(entries)


def package(source, entries, target):
    """A normalized tar.gz: same names, modes and timestamps on every machine."""

    def member(name, path):
        info = tarfile.TarInfo(name)
        info.mtime = 0
        info.uid = info.gid = 0
        info.uname = info.gname = ""
        if path.is_dir():
            info.type = tarfile.DIRTYPE
            info.mode = 0o755
        else:
            info.size = path.stat().st_size
            info.mode = 0o755 if path.stat().st_mode & stat.S_IXUSR else 0o644
        return info

    with (
        target.open("wb") as raw,
        gzip.GzipFile(filename="", mode="wb", fileobj=raw, mtime=0) as zipped,
        tarfile.open(fileobj=zipped, mode="w", format=tarfile.GNU_FORMAT) as archive,
    ):
        archive.addfile(member("./", source))
        for name in entries:
            path = source / name
            if path.is_dir():
                archive.addfile(member(f"./{name}", path))
            else:
                with path.open("rb") as content:
                    archive.addfile(member(f"./{name}", path), content)
    digest = hashlib.sha256()
    with target.open("rb") as content:
        for chunk in iter(lambda: content.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def finish(app, tag, sha, nodes, timeout):
    if nodes:
        return deploy_all(app, tag, sha, nodes, timeout)
    print(f"Deploy it in deployd: {app} > Deploy a release > Refresh > Deploy.")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("app", nargs="?", help="app name, when the repository has several")
    parser.add_argument("--dry-run", action="store_true", help="build and package, publish nothing")
    parser.add_argument(
        "--no-deploy", action="store_true", help="publish only; deploy from deployd"
    )
    parser.add_argument(
        "--only", action="append", default=[], metavar="NODE", help="deploy to this node only"
    )
    parser.add_argument("--env", metavar="FILE", help="nodes file; default .deployd/<app>.env")
    parser.add_argument("--timeout", type=int, default=600, help="seconds to wait for each node")
    parser.add_argument(
        "--no-build", action="store_true", help="package the output folder as it is"
    )
    args = parser.parse_args(argv)
    try:
        root = Path(run(["git", "rev-parse", "--show-toplevel"], Path.cwd(), capture=True))
        config = load_config(root, args.app)
        app, repository = config["app"], config["repository"]
        if not args.dry_run and not shutil.which("gh"):
            raise Stop("the GitHub CLI (gh) is not installed; see https://cli.github.com")
        nodes = []
        if not args.no_deploy and not args.dry_run:
            path = Path(args.env).resolve() if args.env else root / ".deployd" / f"{app}.env"
            nodes = load_nodes(root, path, args.only)
        sha = check_checkout(root)
        # One release per app holds every build as its own file: one tag per app, none per deploy.
        tag, asset = f"deploy-{app}", f"deployd-artifact-{sha}.tar.gz"
        assets = None if args.dry_run else release_assets(repository, tag, root)
        if any(item.get("name") == asset for item in assets or []):
            print(f"{app} {sha[:12]} is already published in {tag}.")
            return finish(app, tag, sha, nodes, args.timeout)
        project = root / config["project_dir"]
        if not args.no_build:
            build(config, project, sha)
        source = project / config["output_dir"]
        if config.get("static_site") and not (source / "index.html").is_file():
            raise Stop(f"{source} has no index.html")
        entries = collect(source)
        if not entries:
            raise Stop(f"{source} is empty; nothing to publish")
        if not args.no_build and run(["git", "status", "--porcelain"], root, capture=True):
            raise Stop(
                "the build changed tracked or unignored files; the artifact would not match the commit"
            )
        folder = Path(tempfile.mkdtemp(prefix="deployd-release-"))
        artifact = folder / asset
        checksum = package(source, entries, artifact)
        print(
            f"Packaged {len(entries)} entries, {artifact.stat().st_size} bytes, sha256 {checksum}"
        )
        if args.dry_run:
            print(f"Dry run: nothing published. Artifact kept at {artifact}")
            return 0
        try:
            if assets is None:
                run(
                    [
                        "gh", "release", "create", tag,
                        "--repo", repository, "--target", sha, "--latest=false",
                        "--title", f"{app} builds",
                        "--notes", f"Deployment artifacts for {app}.",
                    ],
                    root,
                )  # fmt: skip
            run(["gh", "release", "upload", tag, str(artifact), "--repo", repository], root)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        print(f"Published {app} {sha[:12]} in {tag}.")
        prune(repository, tag, root)
        return finish(app, tag, sha, nodes, args.timeout)
    except Stop as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
