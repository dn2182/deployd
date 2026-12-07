#!/usr/bin/env python3
"""Build an app and publish its deployd artifact as a GitHub release, without GitHub Actions.

For when Actions cannot run. It does on your machine what the workflow's build
and publish jobs do, then you start the deploy in deployd: open the app, Deploy
a release, Refresh, Deploy.

    python3 scripts/deployd_release.py [app] [--dry-run] [--no-build]

Stdlib only. Needs git, and the GitHub CLI (gh) signed in with write access to
the repository. Reads .deployd/<app>.json, which comes with this file in the
setup ZIP. Run it from a clean checkout whose commit is already pushed.
Exit code: 0 published (or already published), 1 failed, 2 bad invocation.
"""

import argparse
import gzip
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ASSET = "deployd-artifact.tar.gz"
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


def published(repository, tag, root):
    """True when the release already carries the artifact, False when it exists without one."""
    result = subprocess.run(
        ["gh", "release", "view", tag, "--repo", repository, "--json", "assets"],
        cwd=root,
        text=True,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    return any(asset.get("name") == ASSET for asset in json.loads(result.stdout)["assets"])


def build(config, project):
    shell = shutil.which("bash")
    for command in config["commands"]:
        print(f"$ {command}", flush=True)
        if shell:
            code = subprocess.run([shell, "-eo", "pipefail", "-c", command], cwd=project).returncode
        else:
            code = subprocess.run(command, cwd=project, shell=True).returncode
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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("app", nargs="?", help="app name, when the repository has several")
    parser.add_argument("--dry-run", action="store_true", help="build and package, publish nothing")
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
        sha = check_checkout(root)
        tag = f"deploy-{app}-{sha}"
        exists = None if args.dry_run else published(repository, tag, root)
        if exists:
            print(f"{app} {sha[:12]} is already published as {tag}.")
            print(f"Deploy it in deployd: {app} > Deploy a release.")
            return 0
        project = root / config["project_dir"]
        if not args.no_build:
            build(config, project)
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
        artifact = folder / ASSET
        checksum = package(source, entries, artifact)
        print(
            f"Packaged {len(entries)} entries, {artifact.stat().st_size} bytes, sha256 {checksum}"
        )
        if args.dry_run:
            print(f"Dry run: nothing published. Artifact kept at {artifact}")
            return 0
        try:
            if exists is False:
                run(["gh", "release", "upload", tag, str(artifact), "--repo", repository], root)
            else:
                run(
                    [
                        "gh", "release", "create", tag, str(artifact),
                        "--repo", repository, "--target", sha, "--latest=false",
                        "--title", f"{app} {sha[:12]}",
                        "--notes", f"Deployment artifact for {app}, published by hand.",
                    ],
                    root,
                )  # fmt: skip
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        print(f"Published {tag}.")
        print(f"Deploy it in deployd: {app} > Deploy a release > Refresh > Deploy.")
        return 0
    except Stop as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
