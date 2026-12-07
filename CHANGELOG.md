# Changelog

## Unreleased

### One release per app, no tag per deploy (December 2026)

- The generated workflow publishes every build of an app into one release,
  `deploy-<app>`, as `deployd-artifact-<sha>.tar.gz`, and keeps the newest 10
  builds. A repository gets one tag per app, created once, instead of one tag
  per deploy. With the tag trigger the artifact still goes on the pushed tag.
- Releases named `deploy-<app>-<sha>` from earlier versions are removed with
  their tags as new builds arrive, so both together never exceed 10.
- **Deploy a release** lists the builds inside the app's release, and still
  lists the two older layouts. `scripts/deployd_release.py` publishes into
  the same release and prunes it the same way.
- Regenerate each app's workflow (download the setup ZIP again) to move it
  to the new layout. Workflows already in repositories keep working.

### Installer keeps uv at the pinned version (December 2026)

- Install and update replace a uv that is not the pinned version, instead of
  accepting whichever one the server already had. Locked Python and web
  dependencies were already synced on every run, and pnpm and the bundled
  Node were already held to their pins.

### Deploy to every server from your machine (December 2026)

- A member can create a deploy key in **Deploy a release**. With the keys of
  each server in `.deployd/<app>.env`, `scripts/deployd_release.py` deploys
  the release to every server after publishing it, one after another, and
  stops at the first that fails. `--only NODE` and `--no-deploy` narrow it.
- The signed request names a release; the server still takes the artifact
  and its checksum from GitHub. The deploy is recorded as `manual:<user>` and
  works only for the applications assigned to that member.
- One key per member per server. A new key replaces the previous one, the
  administrator can revoke it in Team access, and it stops working when the
  member is disabled, removed or unassigned. It is separate from the app's
  signing secret used by GitHub Actions.
- The state database moves to schema 4 on the first start. Download the
  setup ZIP again: it now carries `.deployd/.gitignore` and the new script.
- The setup ZIP adds `scripts/deployd.md` and its Spanish version
  `scripts/deployd-es.md`: how deploys work in the
  repository, written for its developers and for AI coding agents, with the
  commands, the errors and the rules an agent must follow.

### Deploy without GitHub Actions (December 2026)

- New **Deploy a release** tab on every app with a GitHub repository. It
  lists the artifacts published in that repository, newest first, and deploys
  the chosen one through the normal steps. The owner and the app's members
  can use it; the deploy is recorded as `manual:<user>`.
- The artifact still comes only from the app's repository, and its checksum
  is the one GitHub recorded for the asset. A release of another app in the
  same repository, a draft, or an asset without a checksum is refused.
- `scripts/deployd_release.py`, in the setup ZIP with `.deployd/<app>.json`,
  builds and publishes the app's artifact from a developer's
  machine when Actions cannot run. It refuses a checkout that is not clean
  or not pushed, and applies the workflow's packaging rules.
- The workflow leaves `scripts/deployd_release.py` and `.deployd` out of the
  artifact. Download the setup ZIP again to get the script and this change.

### No Nginx backups left in sites-available (December 2026)

- The installer keeps the previous Nginx site outside the Nginx folders while
  it tests the new one and deletes it once Nginx has reloaded, or after
  restoring it when Nginx rejects the new file. `deployd.backup.*` files left
  in `sites-available` by earlier versions are removed on the next update.

### Local site path for every application, and .env line endings (November 2026)

- A service can record the path it runs from as its Local site path, the
  same way a static site does. The status card shows whether it still links
  to `current`, and a deploy and `deployd check` warn when it does not.
- A service gets a Local site path tab that creates the link to `current`
  while nothing exists at the path, including before the first deploy. deployd
  never moves, replaces, repairs or restores a service's path; the Website
  connection tab with its backup and restore stays for static sites.
- An application without a Local site path shows "Not recorded" on its status
  card and a warning in `deployd check`.
- Website connection on an application that has never deployed says to deploy
  a version first, instead of a raw file error.
- The .env editor opens files with Windows line endings as fields instead of
  plain text. Saving such a file rewrites it with plain line endings.

### Team access (November 2026)

- Optional member accounts limited to chosen applications. Members sign in
  with their own username and password and can operate those applications
  and edit their `.env`; configuration, secrets and member management stay
  with the administrator. Managed from Team access in the top bar.
- New sign-in screen for members and the administrator.
- The state database moves to schema 3 on the first start: tables for
  members and sessions, the audit log tied to applications, and indexes
  tuned so history and status reads stay under a millisecond on large
  databases. Hourly maintenance removes expired sessions and nonces and
  trims the write-ahead log. `deployd check` verifies database integrity.

### Safer .env saves and stricter health (November 2026)

- A save shows what it changes before writing: variables added, changed and
  removed, by name. Removing variables requires typing the app name, and the
  server refuses a save that drops a variable nobody confirmed.
- Unquoted values with spaces or shell characters, and variables defined
  twice, are flagged before saving.
- When the restart after a save fails or the app is unhealthy, the previous
  file is restored and the app restarted again. The job ends as rolled back.
- Health checks need consecutive good answers (`health.passes`, default 3),
  for deploys and restarts alike. `retries` is still how many tries the app
  gets to answer well for the first time. Deploys take two intervals longer.
- A restart now applies health expectations that do not name `{commit_sha}`.
- Every .env save is audited with the variable count before and after and
  the keys removed, added and changed; a save that only touches comments or
  order says so.

## 0.1.0 (2026-11-17)

First tagged release.

### Env file editor and management TLS (November 2026)

- An app can name its `.env` file; the Environment file tab then shows it with
  hidden values, saves it atomically with the same owner and mode, keeps
  earlier versions for restore and can restart the app with its health check.
  It is opt-in at install time and limited to the folders in
  `/etc/deployd/env-roots`, by default `/etc/apps-env/<app>/`.
- The management site now serves only TLS on its port, with the installer's
  certificate; plain HTTP on that port redirects to `https://`.

### In-place updates (October 2026)

- `deploy/update-ubuntu.sh` pulls and upgrades without prompts. The installer
  detects an existing installation and keeps its domain, management bind and
  port, login and token by default; `--reconfigure` asks again.

### Origin TLS (October 2026)

- The installer generates a self-signed certificate for the public domain;
  the public site serves only on 443 and port 80 redirects, so Cloudflare runs
  in Full mode. A Cloudflare Origin CA pair at the same paths enables Full
  (strict).

### Website connection repair (October 2026)

- Fix connection re-links a connected site whose path was replaced by a
  folder or another link, keeping the replacement in helper storage. The
  status card shows the site path state, every deploy records a `website`
  step that warns when the path is not linked, and `deployd check` warns.

### Custom site roots (October 2026)

- Website connection works for any directory listed in root-owned
  `/etc/deployd/site-roots` (`/var/www` is always allowed). The helper takes
  the full site path, the installer writes and checks the list, and the
  uninstaller discovers connected sites under every root.

### Multi-node targets (October 2026)

- GitHub Actions setup accepts deployment targets; the generated workflow then
  publishes once and notifies every node from a matrix job that reads
  `DEPLOYD_URL_<TARGET>` and `DEPLOYD_SECRET_<TARGET>`.

### Help section (October 2026)

- A Help dialog in the admin top bar with searchable question and answer
  entries in English and Spanish, covering setup, triggers, hooks, secrets,
  rollback and updates.

### Workflow preview (October 2026)

- The GitHub Actions setup tab can preview the rendered `deploy.yml` with a
  copy button before saving; the ZIP response also carries the workflow text.

### Tag-based deployment (October 2026)

- GitHub Actions setup can trigger on Git tags matching a pattern (`v*`,
  `web-v*`) instead of branch pushes, so only tagged commits deploy and one
  repository can feed several apps with distinct prefixes.

### Hardening pass (September 2026)

- Change the management login password from the English/Spanish admin UI,
  requiring the current password without rotating API or app secrets. The Ubuntu
  installer preserves existing logins and installs a narrowly scoped password
  helper; uninstall includes its credentials in the optional backup and removes it.
- The last-deploy summary excludes cleanup and other local operations. History
  pagination ignores stale responses after filter, session or refresh changes.
- Release cleanup shares the per-app deployment queue and drains safely on
  shutdown. History is retained so old saved versions remain activatable.
- `deployd check` only inspects configuration, paths and release metadata; it
  never creates/migrates state or repairs directories while the service runs.
- Keep manual refresh and explicit version selection; remove fast polling,
  history rollback shortcuts, outbound webhook notifications and the untested
  Windows installer/advisory CI job.
- Migrate, restart and hook subprocesses run with a scrubbed environment; the
  admin token, GitHub tokens and pinned signing secrets loaded from `.env` no
  longer reach code shipped in an artifact.
- `GET /deploys/{id}` returns step output only to requests carrying the admin
  token; CI polling sees step names and statuses.
- Unknown apps and unconfigured secrets answer `401` like a bad signature.
  Nonces are scoped per app. Timestamp, nonce and signature headers are
  validated by shape before use; non-ASCII admin tokens are rejected cleanly.
- Worker tasks are supervised and respawned after a crash. Steps from
  `migrate` onward run shielded; shutdown drains them for up to
  `DEPLOYD_DRAIN_TIMEOUT_SECONDS`, and work interrupted earlier returns to the
  queue and resumes on restart.
- Restart scripts that leave a daemon holding stdout no longer hang the deploy
  or get their app killed on timeout.
- Artifacts are hashed while streaming; extraction, pruning and cleanup run
  off the event loop; downloads retry transient errors and check free disk
  space; ZIP executables keep their mode bits.
- The SQLite schema is versioned with `PRAGMA user_version`. Version 2 adds
  the deploy `kind` column, an index on `deploy_steps` and the `audit_log`
  table; older databases upgrade in place.
- New: a newer queued push supersedes older queued ones (`superseded`),
  queued deploys can be cancelled (`cancelled`), apps can be frozen (`423`),
  optional `before_cutover` and `after_health` hooks, health assertions on
  body or header with a `{commit_sha}` placeholder, per-command timeouts, an audit log
  of admin actions with the proxy user, `GET /admin/apps/{name}/status`,
  history filtering and pagination, `deployd check`, hourly maintenance
  (nonce expiry), `.incoming` sweep at startup, `/healthz`
  reporting database and worker state, and systemd watchdog support.
- `requires-python` is now `>=3.11.4` (tar data filter).

- Searchable, paginated application navigation with one selected app, exclusive
  website/version/GitHub tabs, and explicit refresh instead of background polling.
- Safely reconnect restored websites using their receipts, retain restored-file
  edits across cycles, and keep the original baseline. Diagnose unsafe website
  parent permissions during install without changing shared permissions.

- Ask whether to restore current website files to their original paths or retain
  web-root symlinks when removing apps and uninstalling. Use verified staged copies,
  atomic replacement and retryable recovery; keep release backups and stop removal
  on restoration failures.

- Confirmed website connection in the management UI, backed by an optional,
  root-owned installer helper restricted to direct `/var/www` children. Preserve
  the original site as `b4deployd`, support local activation, and exclude it from
  automatic retention. Connection journals and live sites survive uninstall.

- Normalize newly extracted POSIX release directories to `0755` before cutover,
  including implicit archive directories, without relaxing file permissions,
  private staging, release metadata, or the service umask.

- Deploy API: HMAC-authenticated `POST /deploys` (timestamp + signed nonce +
  body, atomic replay protection), `GET /deploys/{id}` status with per-step log.
- Worker: per-app serialized pipeline: download, SHA256 verify, unpack
  (zip/tar, traversal-safe), migrate, atomic cutover (symlink/junction),
  restart, health check, auto-rollback, release pruning, crash recovery, and
  bounded downloads/extraction/command output.
- `deployd-migrate`: forward-only SQL migrations with checksummed immutable
  files, versioned table, `GO` batch support (SQL Server via pyodbc).
- Admin API + React UI: app registry CRUD, secret rotation (shown once),
  deploy history with step drill-down, redeploy, and manual status refresh.
- Guided bilingual application setup for repositories, signing secrets, per-app
  private GitHub credentials, local site paths, health checks, and retention.
  Internal paths are automatic and read-only; no JSON editor is exposed.
- Optional HTTP health checks with explicit skipped status; static entry-file
  validation and command-failure rollback remain enabled.
- Local version activation and confirmed cleanup, with optional per-app retention
  of a chosen number of previous versions and active-version protection.
- Standard real-current directory layout with native atomic exchange,
  rollback, fixed external web-root symlinks, and interrupted-swap recovery.
- Windows support: junction cutover, NSSM/IIS guide.
- Installer ownership repair and runtime preflight, safe service stopping,
  guarded uninstall with backup and Nginx rollback, and Ubuntu lifecycle CI tests.
- Examples: GitHub Actions reference workflow, vendorable notify script.
