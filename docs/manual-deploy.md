# Deploy without GitHub Actions in depth

Reference for deploying when GitHub Actions cannot run: an outage, no minutes
left, a billing problem. The README covers the normal flow; this page keeps
the file formats, the checks, the key rules and the errors.

Nothing about the server changes. GitHub Releases do not use Actions, so the
artifact is still published in the app's repository and deployd still takes
it only from there, checked against the checksum GitHub recorded.

There are two ways to start the deploy once the release exists:

| | Who | Where | For |
|---|---|---|---|
| **Deploy a release** tab | owner or a member of the app | management UI of each server | one server, or any build already published |
| Release script with deploy keys | a member | their own machine | every server in one command |

## What you need

On the machine that builds:

- `python3` 3.10 or newer, `git`, and the GitHub CLI (`gh`) signed in with
  write access to the repository.
- The app's build toolchain (Node, pnpm...). The build runs locally, so keep
  versions close to the workflow's.
- From the setup ZIP of the app (GitHub Actions setup tab), committed to the
  repository:

| File | What it is |
|---|---|
| `scripts/deployd_release.py` | the script; one copy serves every app in the repository |
| `.deployd/<app>.json` | the app's build commands and output folder, no secrets |
| `.deployd/.gitignore` | keeps `.deployd/*.env` out of git |
| `scripts/deployd.md`, `scripts/deployd-es.md` | how deploys work in that repository, in English and Spanish, for its people and for AI coding agents |

An app set up before this existed does not have them: download its ZIP again.

## Publish the release

From a clean checkout whose commit is already pushed:

```bash
python3 scripts/deployd_release.py my-app
```

The app name is optional when the repository has one app. The script:

1. Refuses a checkout with uncommitted or untracked files, and a commit that
   is not on GitHub yet. The artifact must match a commit anyone can see.
2. Skips the build when the app's release already holds this commit.
3. Runs the app's install and build commands in the project folder.
4. Applies the workflow's packaging rules: no symlinks, `.env` files,
   `node_modules`, private keys or credential folders. It stops if the build
   changed tracked files.
5. Packages a normalized artifact and adds it to the app's release,
   `deploy-<app>`, as `deployd-artifact-<sha>.tar.gz`, next to the builds the
   workflow published. The release is created the first time.
6. Keeps the newest 10 builds in that release and removes older ones.

One release per app means one tag per app in the repository, created once,
and none per deploy.

| Option | Effect |
|---|---|
| `--dry-run` | build and package, publish nothing, keep the artifact for inspection |
| `--no-build` | package the output folder as it is |
| `--no-deploy` | publish only, even when a nodes file exists |
| `--only NODE` | deploy to that node only; repeat it for several |
| `--env FILE` | nodes file to use instead of `.deployd/<app>.env` |
| `--timeout N` | seconds to wait for each node, 600 by default |

Exit code `0` means published and, when nodes are listed, deployed to all of
them. `1` is a failure, `2` a bad command line.

## Deploy from management

Open the app, **Deploy a release**, **Refresh**, and press **Deploy** on the
release. The tab lists every build in the app's release, newest first, including the ones Actions
published, with who published it and which one is live. It does not list
Actions runs.

- GitHub is asked only when the tab opens and on Refresh.
- A repository that feeds several apps shows each app only its own builds:
  the ones in `deploy-<app>`, and version tags by the app's tag pattern.
- Other layouts are listed too: a pushed tag that carries
  `deployd-artifact.tar.gz`, a version release shared by several apps with
  one `<app>.tar.gz` each, and the per-deploy releases
  `deploy-<app>-<sha>` that earlier versions created.
- A draft, an artifact without a checksum and a frozen app cannot deploy.
- The deploy is recorded as `manual:<user>` with an audit entry.

With several servers, do this on each one, or use deploy keys.

## Deploy from the script with deploy keys

A deploy key lets the script ask a server to deploy the release it just
published. It belongs to one member on one server.

### Create the key

Signed in as a member, on each server: the app, **Deploy a release**,
**Create my deploy key**. The page shows two lines once; type a short name
for that server and copy them:

```bash
DEPLOYD_URL_NODE1=https://deploy1.example.com
DEPLOYD_SECRET_NODE1=dk_0123456789abcdef_...
```

The address is the app's public deploy URL, the same one GitHub Actions
uses, not the management address.

### The nodes file

Save the lines of every server in `.deployd/<app>.env` in the checkout:

```bash
DEPLOYD_URL_NODE1=https://deploy1.example.com
DEPLOYD_SECRET_NODE1=dk_...
DEPLOYD_URL_NODE2=https://deploy2.example.com
DEPLOYD_SECRET_NODE2=dk_...
```

- One `DEPLOYD_URL_<NODE>` and one `DEPLOYD_SECRET_<NODE>` per server. A
  single server may use plain `DEPLOYD_URL` and `DEPLOYD_SECRET`.
- Servers deploy in the order of the file. Put the one you want to try first
  at the top.
- Comments (`#`), blank lines, `export` and quotes are accepted.
- The file must be ignored by git; the script stops otherwise. It is personal:
  each member has their own keys, so it is never shared or committed.

### Run it

The same command now publishes and deploys:

```bash
python3 scripts/deployd_release.py my-app
```

```
Published my-app 3f9c2b7a1d4e in deploy-my-app.
node1: https://deploy1.example.com
  deploy 2c72ec7f... accepted
  download: succeeded
  ...
  succeeded (deployed)
node2: https://deploy2.example.com
  ...
Deployed my-app 3f9c2b7a1d4e to 2 node(s).
```

It goes one server at a time, waits for each result and stops at the first
server that fails, naming the ones it did not reach. Running it again for a
commit that is already published skips the build and only deploys, so
`--only NODE2` finishes a rollout that stopped halfway. Command output stays
in management; the script prints step names and results.

### Key rules

- One key per member per server. Creating a new one replaces it at once.
- It works only for the applications assigned to that member, and the deploy
  is recorded under their name.
- It stops working when the member is disabled, removed or unassigned from
  the application, when they delete it, or when the administrator revokes it
  in **Team access**.
- The administrator has no deploy key. To use the script yourself, create a
  member account for yourself.
- It is separate from the app's signing secret that GitHub Actions uses.
  Rotating either one never affects the other.
- The request names a release, never a URL or a checksum, so a leaked key can
  only deploy something already published in the app's repository. It is an
  HMAC secret and is stored as it is in the state database.

### Request contract

```
POST /deploys
X-Deploy-Key: dk_<16 hex>                       (the key id, the secret's prefix)
X-Deploy-Timestamp: <unix epoch seconds>        (±5 minutes)
X-Deploy-Nonce: <uuid4>                         (single use per key)
X-Deploy-Signature: sha256=<hex hmac of "{timestamp}.{nonce}.{raw body}">

{"app": "...", "tag": "deploy-<app>", "commit_sha": "<40 hex>"}
```

`commit_sha` picks the build inside the app's release. The HMAC key is the
whole secret. The answer and `GET /deploys/{deploy_id}`
are the same as for the GitHub Actions request, and sending the same signed
request again returns the same deploy.

## Errors

| Message | Meaning |
|---|---|
| `the checkout has uncommitted or untracked files` | commit or remove them; a nodes file that git does not ignore also causes this |
| `this commit is not on GitHub yet` | push first |
| `no .deployd/<app>.json here` | download the setup ZIP again and commit its files |
| `... holds deploy keys and git does not ignore it` | add `.deployd/.gitignore` with `*.env` |
| `... is not a member deploy key (dk_...)` | the value is missing or is the app's CI secret; create a deploy key |
| `HTTP 401` | unknown, replaced or revoked key, a disabled member, or a clock more than 5 minutes off |
| `HTTP 404: unknown app` | the app does not exist on that server or is not assigned to you |
| `HTTP 404: that release does not belong to this app` | the tag is another app's release in the same repository |
| `HTTP 409` naming the GitHub token | deployd cannot read the repository; check the app's GitHub token on that server |
| `HTTP 409` naming the checksum | GitHub has no checksum for the asset; publish it again |
| `HTTP 423` | the app is frozen on that server |
| `HTTP 429` | GitHub rate limit on that server; wait a few minutes |
