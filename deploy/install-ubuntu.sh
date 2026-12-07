#!/usr/bin/env bash

set -Eeuo pipefail

# shellcheck source=deploy/lib.sh
source "$(dirname -- "${BASH_SOURCE[0]}")/lib.sh"

readonly PNPM_VERSION="12.21.0"
readonly NODE_VERSION="24.22.3"
readonly NODE_MIN_MAJOR=22
readonly NODE_MIN_MINOR=19
readonly UV_VERSION="0.13.9"
readonly APT_PACKAGES=(ca-certificates curl git make nginx apache2-utils openssl python3)

require_install_user() {
  require_normal_linux_user installer
}

# Every prompt honours an environment override so the installer can run unattended.
prompt_default() {
  local variable=$1 prompt=$2 default=$3 value
  if [[ -n ${!variable:-} ]]; then
    printf '%s' "${!variable}"
    return 0
  fi
  read -r -p "${prompt} [${default}]: " value
  printf '%s' "${value:-$default}"
}

usage() {
  printf 'usage: %s [--update | --reconfigure]\n' "${BASH_SOURCE[0]}"
  printf '  --update       upgrade an existing installation, keeping domain, bind, port and login\n'
  printf '  --reconfigure  upgrade and ask for the settings again\n'
}

parse_args() {
  local arg
  for arg in "$@"; do
    case $arg in
      --update) DEPLOYD_INSTALL_MODE=update ;;
      --reconfigure) DEPLOYD_INSTALL_MODE=reconfigure ;;
      -h | --help) usage; exit 0 ;;
      *) usage >&2; die "unknown argument: $arg" ;;
    esac
  done
  case ${DEPLOYD_INSTALL_MODE:-} in
    "" | update | reconfigure) ;;
    *) die "DEPLOYD_INSTALL_MODE must be update or reconfigure" ;;
  esac
}

# Prints domain, management bind and port from the installed Nginx site, one per line.
installed_settings() {
  local site domain listen
  sudo test -f "$NGINX_SITE" && sudo test -f "$SERVICE_FILE" || return 1
  site=$(sudo cat "$NGINX_SITE") || return 1
  domain=$(printf '%s\n' "$site" | awk '$1 == "server_name" && $2 != "_;" { sub(";", "", $2); print $2; exit }')
  listen=$(printf '%s\n' "$site" | awk '$1 == "listen" && $2 ~ /:/ { sub(";", "", $2); print $2; exit }')
  [[ -n $domain && -n $listen ]] || return 1
  printf '%s\n%s\n%s\n' "$domain" "${listen%:*}" "${listen##*:}"
}

# Decides between keeping the installed settings and prompting again. Unattended
# runs (closed stdin) keep them, so a plain rerun is always an in-place upgrade.
choose_mode() {
  local domain=$1 bind=$2 port=$3 answer
  if [[ -n ${DEPLOYD_INSTALL_MODE:-} ]]; then
    printf '%s\n' "$DEPLOYD_INSTALL_MODE"
    return 0
  fi
  printf 'Existing installation found: %s, management on %s:%s\n' "$domain" "$bind" "$port" >&2
  read -r -p "Update and keep these settings? [Y/n]: " answer || answer=y
  case $answer in
    n | N | no | NO) printf 'reconfigure\n' ;;
    *) printf 'update\n' ;;
  esac
}

validate_domain() {
  [[ $1 =~ ^([a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}$ ]] ||
    die "invalid domain name"
}

validate_bind() {
  [[ $1 == "127.0.0.1" || $1 == "0.0.0.0" ]] ||
    die "management bind must be 127.0.0.1 or 0.0.0.0"
}

validate_port() {
  [[ $1 =~ ^[0-9]{1,5}$ ]] || die "management port must contain 1-5 digits"
  local port=$((10#$1))
  ((1 <= port && port <= 65535)) || die "management port is outside 1-65535"
  [[ $port != 80 && $port != 445 && $port != 8300 ]] ||
    die "management port conflicts with HTTP, SMB, or deployd"
}

fetch() {
  curl --fail --silent --show-error --location --proto '=https' --tlsv1.2 --retry 3 \
    --output "$2" "$1"
}

apt_install_missing() {
  local package
  local -a missing=()
  for package in "${APT_PACKAGES[@]}"; do
    [[ $(dpkg-query -W -f='${db:Status-Status}' "$package" 2>/dev/null) == installed ]] ||
      missing+=("$package")
  done
  if ((${#missing[@]})); then
    sudo apt-get update
    sudo apt-get install -y "${missing[@]}"
  fi
}

node_meets_minimum() {
  local binary=$1 version major minor
  [[ -n $binary && -x $binary ]] || return 1
  version=$("$binary" --version 2>/dev/null) || return 1
  IFS=. read -r major minor _ <<<"${version#v}"
  [[ $major =~ ^[0-9]+$ && $minor =~ ^[0-9]+$ ]] || return 1
  ((major > NODE_MIN_MAJOR || (major == NODE_MIN_MAJOR && minor >= NODE_MIN_MINOR)))
}

node_arch() {
  case "$(uname -m)" in
    x86_64) printf 'x64' ;;
    aarch64) printf 'arm64' ;;
    *) die "unsupported architecture for Node.js: $(uname -m)" ;;
  esac
}

install_node() {
  local arch tarball workdir expected base
  arch=$(node_arch)
  tarball="node-v${NODE_VERSION}-linux-${arch}.tar.gz"
  base="https://nodejs.org/dist/v${NODE_VERSION}"
  workdir=$(mktemp -d /tmp/deployd-node.XXXXXX)
  fetch "$base/$tarball" "$workdir/$tarball"
  fetch "$base/SHASUMS256.txt" "$workdir/SHASUMS256.txt"
  expected=$(awk -v name="$tarball" '$2 == name { print $1 }' "$workdir/SHASUMS256.txt")
  [[ $expected =~ ^[0-9a-f]{64}$ ]] || die "SHASUMS256.txt has no entry for $tarball"
  (cd "$workdir" && printf '%s  %s\n' "$expected" "$tarball" | sha256sum -c --quiet --strict -) ||
    die "Node.js checksum verification failed"
  [[ ! -L $NODE_DIR ]] || die "$NODE_DIR must not be a symbolic link"
  rm -rf -- "$NODE_DIR"
  install -d -m 0755 "$NODE_DIR"
  tar -xzf "$workdir/$tarball" -C "$NODE_DIR" --strip-components=1
  rm -rf -- "$workdir"
}

ensure_node() {
  if node_meets_minimum "$NODE_DIR/bin/node" &&
    [[ $("$NODE_DIR/bin/node" --version) == "v${NODE_VERSION}" ]]; then
    return 0
  fi
  if node_meets_minimum "$(command -v node || true)"; then
    return 0
  fi
  install_node
  node_meets_minimum "$NODE_DIR/bin/node" || die "Node.js installation failed"
}

uv_target() {
  case "$(uname -m)" in
    x86_64) printf 'x86_64-unknown-linux-gnu' ;;
    aarch64) printf 'aarch64-unknown-linux-gnu' ;;
    *) die "unsupported architecture for uv: $(uname -m)" ;;
  esac
}

install_uv() {
  local target tarball base workdir
  target=$(uv_target)
  tarball="uv-${target}.tar.gz"
  base="https://github.com/astral-sh/uv/releases/download/${UV_VERSION}"
  workdir=$(mktemp -d /tmp/deployd-uv.XXXXXX)
  fetch "$base/$tarball" "$workdir/$tarball"
  fetch "$base/$tarball.sha256" "$workdir/$tarball.sha256"
  (cd "$workdir" && sha256sum -c --quiet --strict "$tarball.sha256") ||
    die "uv checksum verification failed"
  tar -xzf "$workdir/$tarball" -C "$workdir"
  install -d -m 0755 "$TOOL_BIN_DIR"
  install -m 0755 "$workdir/uv-${target}/uv" "$workdir/uv-${target}/uvx" "$TOOL_BIN_DIR/"
  rm -rf -- "$workdir"
}

# The pinned version, not just any uv: a server installed long ago must not keep
# resolving dependencies with the uv it started with. TOOL_BIN_DIR comes first in
# PATH, so the pinned copy also wins over one from the distribution.
uv_is_pinned() {
  local version
  version=$(cd / && uv --version 2>/dev/null) || return 1
  [[ $version == "uv ${UV_VERSION}" || $version == "uv ${UV_VERSION} "* ]]
}

ensure_uv() {
  uv_is_pinned && return 0
  install_uv
  uv_is_pinned || die "uv installation failed"
}

corepack_pnpm() {
  command -v corepack >/dev/null 2>&1 || return 1
  # Shims from an earlier install make corepack enable fail with EEXIST.
  local shim
  for shim in pnpm pnpx yarn yarnpkg; do
    [[ ! -L "$TOOL_BIN_DIR/$shim" ]] || rm -f -- "$TOOL_BIN_DIR/$shim"
  done
  corepack enable pnpm --install-directory "$TOOL_BIN_DIR" &&
    corepack prepare "pnpm@${PNPM_VERSION}" --activate
}

# Usable means it runs and is the pinned version: distribution corepack shims can
# exist and still crash, and an older pnpm cannot switch itself to a newer major.
# Checked from / so no project's packageManager field changes the answer.
pnpm_works() {
  command -v pnpm >/dev/null 2>&1 && [[ $(cd / && pnpm --version 2>/dev/null) == "$PNPM_VERSION" ]]
}

ensure_pnpm() {
  pnpm_works && return 0
  if ! corepack_pnpm || ! pnpm_works; then
    # Distribution Node packages (Ubuntu's nodejs 22) ship a corepack that cannot run pnpm.
    # Drop its shims and fall back to the verified Node tarball, which carries a working one.
    rm -f -- "$TOOL_BIN_DIR/pnpm" "$TOOL_BIN_DIR/pnpx"
    install_node
    export PATH="$NODE_DIR/bin:$PATH"
    hash -r
    corepack_pnpm || die "pnpm installation failed"
  fi
  pnpm_works || die "pnpm installation failed"
}

install_prerequisites() {
  install -d -m 0755 "$TOOL_BIN_DIR"
  apt_install_missing
  ensure_node
  ensure_uv
  ensure_pnpm
}

# A dirty tree only blocks upgrades, where it means the running service would be
# rebuilt from something that is not in git. A first install just reports it.
check_checkout() {
  local repo_root=$1 mode=${2:-install}
  [[ $repo_root == "$REPO_ROOT" ]] || die "clone deployd at $REPO_ROOT before running"
  [[ ! -L $repo_root ]] || die "the checkout must not be a symbolic link"
  [[ -f "$repo_root/pyproject.toml" && -f "$repo_root/web/package.json" ]] ||
    die "installer must run from the deployd repository"
  [[ $(stat -c '%u' "$repo_root") -eq ${EUID} ]] ||
    die "$repo_root must be owned by the user running the installer"
  require_clean_for_update "$repo_root" "$mode"
}

require_clean_for_update() {
  local repo_root=$1 mode=$2 changes
  changes=$(git -C "$repo_root" status --porcelain --untracked-files=no)
  [[ -n $changes ]] || return 0
  if [[ $mode == update ]]; then
    printf '%s\n' "$changes" >&2
    die "tracked repository changes detected; restore them (git checkout -- .) before updating"
  fi
  printf 'Warning: tracked files differ from git; installing anyway:\n%s\n' "$changes" >&2
}

# Listeners on 80 and the management port must be nginx; 8300 must be free unless deployd holds it.
check_ports() {
  local admin_port=$1 port listener
  for port in 80 443 "$admin_port"; do
    listener=$(sudo ss -Hltnp "sport = :${port}")
    [[ -z $listener || $listener == *'"nginx"'* ]] ||
      die "port ${port} is used by another service: ${listener}"
  done
  if ! systemctl is-active --quiet deployd.service; then
    listener=$(sudo ss -Hltnp 'sport = :8300')
    [[ -z $listener ]] || die "port 8300 is used by another service: ${listener}"
  fi
}

repair_legacy_build_ownership() {
  local repo_root=$1
  local path
  for path in \
    "$repo_root/.python" \
    "$repo_root/.node" \
    "$repo_root/.venv" \
    "$repo_root/.pytest_cache" \
    "$repo_root/.ruff_cache" \
    "$repo_root/web/node_modules" \
    "$repo_root/web/dist"; do
    [[ ! -L $path ]] || die "build directory must not be a symbolic link: $path"
    if [[ -d $path ]] && [[ -n $(sudo find "$path" -xdev ! -uid "$(id -u)" -print -quit) ]]; then
      sudo chown -R "$(id -u):$(id -g)" "$path"
    fi
  done
}

# Validation and the web build run while the current service keeps serving.
prepare_application() {
  local repo_root=$1
  local effective_pnpm
  effective_pnpm=$(pnpm --dir "$repo_root/web" --version)
  [[ $effective_pnpm == "$PNPM_VERSION" ]] ||
    die "web/package.json requires pnpm ${PNPM_VERSION}, got ${effective_pnpm}"
  make -C "$repo_root" install-web
  if [[ ${DEPLOYD_INSTALL_SKIP_CHECKS:-} == 1 && ${GITHUB_ACTIONS:-} == true ]]; then
    printf 'Skipping lint, tests and audit; CI runs them in dedicated jobs.\n'
  else
    make -C "$repo_root" check
    # A new advisory in a transitive package must not leave a server without its
    # deploy agent; the finding is printed and the install goes on.
    if ! make -C "$repo_root" check-audit; then
      warn "dependency audit reported findings (see above); update deployd soon. Set DEPLOYD_INSTALL_STRICT_AUDIT=1 to stop here instead."
      [[ ${DEPLOYD_INSTALL_STRICT_AUDIT:-} != 1 ]] || die "dependency audit failed"
    fi
  fi
  make -C "$repo_root" build
}

install_application() {
  local repo_root=$1
  make -C "$repo_root" install
  local interpreter
  interpreter=$(readlink -f "$repo_root/.venv/bin/python")
  [[ $interpreter == /usr/* || $interpreter == /opt/* ]] ||
    die "Python resolves to $interpreter; recreate .venv with Python under /usr or /opt (ProtectHome blocks home directories)"
  chmod 0755 "$repo_root" "$repo_root/web" "$repo_root/web/dist"
  chmod -R a+rX "$repo_root/.venv"
  if [[ -d "$repo_root/.python" ]]; then
    chmod -R a+rX "$repo_root/.python"
  fi
  # Bytecode left by a run as another user (sudo python against the checkout) cannot
  # be chmod-ed by the installer, but it can be deleted: the folders are ours.
  find "$repo_root/src" -type d -name __pycache__ -prune -exec rm -rf -- {} +
  find "$repo_root/src" -type d -exec chmod 0755 {} +
  find "$repo_root/src" -type f -exec chmod 0644 {} +
  find "$repo_root/web/dist" -type d -exec chmod 0755 {} +
  find "$repo_root/web/dist" -type f -exec chmod 0644 {} +
}

create_service_user() {
  sudo test ! -L "$STATE_DIR" || die "$STATE_DIR must not be a symbolic link"
  if ! id deployd >/dev/null 2>&1; then
    sudo useradd --system --user-group --home-dir "$REPO_ROOT" --shell /usr/sbin/nologin deployd
  fi
  [[ $(id -u deployd) -ne 0 && $(id -gn deployd) == deployd ]] ||
    die "existing deployd identity must be non-root with primary group deployd"
  sudo install -d -o deployd -g deployd -m 0700 "$STATE_DIR"
  sudo test ! -L "$RELEASE_ROOT" || die "$RELEASE_ROOT must not be a symbolic link"
  sudo install -d -o deployd -g deployd -m 0755 "$RELEASE_ROOT"
}

runtime_db_path() {
  local repo_root=$1 value=""
  if sudo test -f "$repo_root/.env"; then
    value=$(sudo python3 -I - "$repo_root/.env" <<'PY'
import sys

value = ""
with open(sys.argv[1], encoding="utf-8") as handle:
    for line in handle:
        key, separator, raw = line.strip().partition("=")
        if separator and key.strip() == "DEPLOYD_DB_PATH":
            value = raw.strip().strip("'\"")
print(value)
PY
    ) || die "could not read DEPLOYD_DB_PATH from $repo_root/.env"
  fi
  printf '%s' "${value:-$STATE_DIR/deployd.sqlite3}"
}

pending_deploys() {
  sudo -u deployd env -i PATH=/usr/bin:/bin python3 -I - "$1" <<'PY'
import sqlite3
import sys
from pathlib import Path

conn = sqlite3.connect(Path(sys.argv[1]).resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
try:
    row = conn.execute(
        "SELECT count(*) FROM deploys WHERE status IN ('queued', 'running')"
    ).fetchone()
    print(row[0])
except sqlite3.Error as exc:
    print(f"error: {exc}", file=sys.stderr)
    sys.exit(1)
finally:
    conn.close()
PY
}

wait_for_idle_queue() {
  local db=$1 timeout=${DEPLOYD_INSTALL_WAIT_SECONDS:-600} waited=0 count
  systemctl is-active --quiet deployd.service || return 0
  sudo test -f "$db" || return 0
  count=$(pending_deploys "$db") || die "could not read the deploy queue"
  [[ $count =~ ^[0-9]+$ ]] || die "unexpected deploy queue state: $count"
  ((count > 0)) || return 0
  printf '%s deploy(s) queued or running; deployd is not stopped while deploys are active.\n' "$count"
  confirm "Wait up to ${timeout}s for them to finish?" ||
    die "upgrade cancelled; the running service was not changed"
  while ((waited < timeout)); do
    sleep 5
    waited=$((waited + 5))
    count=$(pending_deploys "$db") || die "could not read the deploy queue"
    [[ $count =~ ^[0-9]+$ ]] || die "unexpected deploy queue state: $count"
    ((count > 0)) || return 0
  done
  die "deploys still active after ${timeout}s; rerun the installer later"
}

backup_state_db() {
  local db=$1 target
  sudo test -f "$db" || return 0
  sudo test ! -L "$BACKUP_DIR" || die "$BACKUP_DIR must not be a symbolic link"
  sudo install -d -o deployd -g deployd -m 0700 "$BACKUP_DIR"
  target="$BACKUP_DIR/deployd-$(date -u +%Y%m%dT%H%M%SZ).sqlite3"
  sudo -u deployd env -i PATH=/usr/bin:/bin python3 -I - "$db" "$target" <<'PY' || die "state backup failed"
import sqlite3
import sys
from pathlib import Path

source = sqlite3.connect(Path(sys.argv[1]).resolve().as_uri() + "?mode=ro", uri=True, timeout=30)
target = sqlite3.connect(sys.argv[2])
try:
    with target:
        source.backup(target)
finally:
    target.close()
    source.close()
PY
  sudo chmod 0600 "$target"
  prune_privileged_files "$BACKUP_DIR" 5 'deployd-*.sqlite3'
  printf 'State backed up to %s\n' "$target"
}

configure_runtime() {
  local repo_root=$1
  local generated_token
  generated_token=$(sudo "$repo_root/.venv/bin/python" "$repo_root/deploy/runtime_config.py" \
    prepare --repo "$repo_root" --state "$STATE_DIR") || die "runtime configuration failed"
  sudo chown root:deployd "$repo_root/.env" || die "could not set .env ownership"
  sudo chmod 0640 "$repo_root/.env" || die "could not set .env permissions"

  if sudo test -L "$STATE_DIR/apps.yaml" || sudo test -L "$STATE_DIR/secrets.env"; then
    die "runtime configuration files must not be symbolic links"
  fi
  if ! sudo test -f "$STATE_DIR/apps.yaml"; then
    local apps_file
    apps_file=$(mktemp /tmp/deployd-apps.XXXXXX) || die "could not create temporary app config"
    printf 'apps: {}\n' >"$apps_file" || die "could not write temporary app config"
    sudo install -o deployd -g deployd -m 0600 "$apps_file" "$STATE_DIR/apps.yaml" ||
      die "could not install apps.yaml"
    unlink "$apps_file" || die "could not remove temporary app config"
  fi
  if ! sudo test -f "$STATE_DIR/secrets.env"; then
    sudo install -o deployd -g deployd -m 0600 /dev/null "$STATE_DIR/secrets.env" ||
      die "could not install secrets.env"
  fi

  local path
  for path in "$STATE_DIR/apps.yaml" "$STATE_DIR/secrets.env" \
    "$STATE_DIR/deployd.sqlite3" "$STATE_DIR/deployd.sqlite3.lock" \
    "$STATE_DIR/deployd.sqlite3-wal" "$STATE_DIR/deployd.sqlite3-shm"; do
    sudo test ! -L "$path" || die "runtime file must not be a symbolic link: $path"
    if sudo test -e "$path"; then
      sudo test -f "$path" || die "runtime path is not a regular file: $path"
      sudo chown deployd:deployd "$path" || die "could not repair ownership: $path"
      sudo chmod 0600 "$path" || die "could not protect runtime file: $path"
    fi
  done

  sudo -u deployd env -i PATH=/usr/bin:/bin \
    "$repo_root/.venv/bin/python" "$repo_root/deploy/runtime_config.py" \
    check --repo "$repo_root" || die "runtime preflight failed; service was not restarted"

  [[ -n $generated_token ]] && printf 'generated'
  return 0
}

existing_basic_auth_user() {
  local file=$HTPASSWD_FILE
  sudo test -f "$file" || file=$LEGACY_HTPASSWD_FILE
  sudo test -f "$file" || return 1
  sudo cut -d: -f1 "$file" | head -n 1
}

configure_basic_auth() {
  local username=$1
  local path
  for path in /var /var/lib "$AUTH_DIR"; do
    sudo test ! -L "$path" || die "credential directories must not be symbolic links"
    if sudo test -e "$path"; then
      [[ $(sudo stat -c '%U' "$path") == root ]] || die "credential directories must be root-owned"
      [[ $(sudo find "$path" -maxdepth 0 -perm /022 -print) == '' ]] || die "credential directories must be protected"
    fi
  done
  sudo install -d -o root -g www-data -m 0750 "$AUTH_DIR"
  sudo test ! -L "$HTPASSWD_FILE" || die "Basic Auth file must not be a symbolic link"
  sudo test ! -L "$LEGACY_HTPASSWD_FILE" || die "legacy Basic Auth file must not be a symbolic link"
  if ! sudo test -e "$HTPASSWD_FILE" && sudo test -f "$LEGACY_HTPASSWD_FILE"; then
    sudo install -o root -g www-data -m 0640 "$LEGACY_HTPASSWD_FILE" "$HTPASSWD_FILE"
  fi
  if sudo test -f "$HTPASSWD_FILE"; then
    printf 'Keeping existing management Basic Auth file: %s\n' "$HTPASSWD_FILE"
  else
    local password confirmation
    if [[ -n ${DEPLOYD_INSTALL_ADMIN_PASSWORD:-} ]]; then
      password=$DEPLOYD_INSTALL_ADMIN_PASSWORD
      confirmation=$password
    else
      printf 'Choose a separate password for the management web interface.\n'
      read -r -s -p "Management password: " password
      printf '\n'
      read -r -s -p "Confirm management password: " confirmation
      printf '\n'
    fi
    [[ -n $password && $password == "$confirmation" ]] || die "passwords are empty or do not match"
    printf '%s\n' "$password" | sudo htpasswd -iBc "$HTPASSWD_FILE" "$username"
  fi
  sudo chown root:www-data "$HTPASSWD_FILE"
  sudo chmod 0640 "$HTPASSWD_FILE"
}

install_password_helper() {
  local repo_root=$1 path rule
  for path in /usr/local /usr/local/libexec /usr/local/libexec/deployd; do
    sudo test ! -L "$path" || die "helper directory must not be a symlink"
    if sudo test -e "$path"; then
      [[ $(sudo stat -c '%U' "$path") == root ]] || die "helper directory must be root-owned"
      [[ $(sudo find "$path" -maxdepth 0 -perm /022 -print) == '' ]] || die "helper directory must be protected"
    fi
  done
  sudo install -d -o root -g root -m 0755 /usr/local/libexec /usr/local/libexec/deployd
  sudo test ! -L "$PASSWORD_HELPER" || die "password helper must not be a symlink"
  sudo install -o root -g root -m 0755 "$repo_root/deploy/change_password.py" "$PASSWORD_HELPER"
  rule=$(sudo mktemp "${PASSWORD_SUDOERS}.XXXXXX")
  printf 'deployd ALL=(root) NOPASSWD: NOSETENV: %s ""\n' "$PASSWORD_HELPER" | sudo tee "$rule" >/dev/null
  sudo chmod 0440 "$rule"
  if ! sudo visudo -cf "$rule"; then
    sudo rm -f -- "$rule"
    die "invalid password helper sudoers rule"
  fi
  sudo mv -T -- "$rule" "$PASSWORD_SUDOERS"
}

# A self-signed certificate for the public domain, kept across upgrades and
# regenerated only when the domain changes or expiry is near. A certificate from
# another issuer at the same paths is left alone.
ensure_origin_certificate() {
  local domain=$1 dir=${2:-$TLS_DIR} cert=${3:-$TLS_CERT} key=${4:-$TLS_KEY} subject
  sudo install -d -o root -g root -m 0700 "$dir"
  if sudo test -f "$cert" && sudo test -f "$key"; then
    subject=$(sudo openssl x509 -in "$cert" -noout -subject 2>/dev/null || true)
    if [[ $subject == *"CN = ${domain}"* || $subject == *"CN=${domain}"* ]] &&
      sudo openssl x509 -in "$cert" -noout -checkend 2592000 >/dev/null 2>&1; then
      return 0
    fi
    if [[ $subject != *"deployd self-signed"* ]]; then
      printf 'Keeping the existing origin certificate in %s (not deployd-generated).\n' "$dir"
      return 0
    fi
  fi
  printf 'Generating a self-signed origin certificate for %s\n' "$domain"
  sudo openssl req -x509 -newkey rsa:2048 -sha256 -nodes -days 3650 \
    -subj "/CN=${domain}/O=deployd self-signed" \
    -addext "subjectAltName=DNS:${domain}" \
    -keyout "$key" -out "$cert" >/dev/null 2>&1 || die "could not generate the origin certificate"
  sudo chown root:root "$key" "$cert"
  sudo chmod 0600 "$key"
  sudo chmod 0644 "$cert"
}

render_security_headers() {
  cat <<'EOF'
        add_header X-Content-Type-Options "nosniff" always;
        add_header X-Frame-Options "DENY" always;
        add_header Referrer-Policy "no-referrer" always;
        add_header Permissions-Policy "camera=(), microphone=(), geolocation=()" always;
        add_header Content-Security-Policy "default-src 'self'; connect-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'" always;
EOF
}

render_nginx_config() {
  local output=$1
  local repo_root=$2
  local domain=$3
  local admin_bind=$4
  local admin_port=$5
  local headers
  headers=$(render_security_headers)

  # add_header does not inherit into locations that set their own, so the set is repeated per location.
  cat >"$output" <<EOF
# Behind Cloudflare the connection comes from an edge node; the visitor is in
# CF-Connecting-IP. Safe only while the firewall admits port 80 from Cloudflare alone.
map \$http_cf_connecting_ip \$deployd_client_ip {
    ""      \$remote_addr;
    default \$http_cf_connecting_ip;
}
limit_req_zone \$deployd_client_ip zone=deployd_deploys:1m rate=10r/m;
limit_req_zone \$deployd_client_ip zone=deployd_login:1m rate=10r/m;
# Team members sign in inside the app and send a session header instead of Basic
# Auth. Basic Auth still guards every request that carries the admin token, and
# every request with neither credential.
map "\$http_x_admin_token|\$http_x_deployd_session" \$deployd_management_realm {
    "~^\\|."  off;
    default   "deployd management";
}

server {
    # Self-signed origin certificate: enough for Cloudflare "Full". Drop a Cloudflare
    # Origin CA pair at the same paths for "Full (strict)". Port 80 only redirects.
    listen 443 ssl;
    ssl_certificate ${TLS_CERT};
    ssl_certificate_key ${TLS_KEY};
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_prefer_server_ciphers off;
    server_name ${domain};
    server_tokens off;
    client_max_body_size 64k;

    location = /healthz {
        proxy_pass http://127.0.0.1:8300;
        proxy_set_header Host \$host;
        proxy_set_header X-Forwarded-For \$deployd_client_ip;
        proxy_set_header X-Real-IP \$deployd_client_ip;
        add_header Cache-Control "no-store" always;
    }

    location = /deploys {
        limit_except POST { deny all; }
        limit_req zone=deployd_deploys burst=5 nodelay;
        limit_req_status 429;
        proxy_pass http://127.0.0.1:8300;
        proxy_set_header Host \$host;
        proxy_set_header X-Forwarded-For \$deployd_client_ip;
        proxy_set_header X-Real-IP \$deployd_client_ip;
        proxy_set_header X-Forwarded-Proto \$scheme;
        add_header Cache-Control "no-store" always;
    }

    location ~* "^/deploys/[0-9a-f]{32}\$" {
        limit_except GET { deny all; }
        proxy_pass http://127.0.0.1:8300;
        proxy_set_header Host \$host;
        proxy_set_header X-Forwarded-For \$deployd_client_ip;
        proxy_set_header X-Real-IP \$deployd_client_ip;
        proxy_set_header X-Forwarded-Proto \$scheme;
        add_header Cache-Control "no-store" always;
    }

    location / {
        return 404;
    }
}

server {
    # The management UI carries the admin token and app secrets, so it is TLS only.
    # 497 is a plain HTTP request on this TLS port: send it to https on the same port.
    listen ${admin_bind}:${admin_port} ssl;
    ssl_certificate ${TLS_CERT};
    ssl_certificate_key ${TLS_KEY};
    ssl_protocols TLSv1.2 TLSv1.3;
    ssl_prefer_server_ciphers off;
    error_page 497 =301 https://\$http_host\$request_uri;
    server_name _;
    server_tokens off;
    root ${repo_root}/web/dist;
    index index.html;
    # Room for a whole .env file in one request.
    client_max_body_size 512k;

    auth_basic_user_file ${HTPASSWD_FILE};

    # Member sign-in: no Basic Auth, rate limited, and the API locks repeated failures.
    location = /api/auth/login {
        limit_except POST { deny all; }
        limit_req zone=deployd_login burst=5 nodelay;
        limit_req_status 429;
        proxy_pass http://127.0.0.1:8300/auth/login;
        proxy_set_header Host \$host;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
${headers}
        add_header Cache-Control "no-store" always;
    }

    location = /api/healthz {
        proxy_pass http://127.0.0.1:8300/healthz;
        proxy_set_header Host \$host;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
${headers}
        add_header Cache-Control "no-store" always;
    }

    location /api/ {
        auth_basic \$deployd_management_realm;
        proxy_pass http://127.0.0.1:8300/;
        proxy_set_header Host \$host;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_set_header X-Remote-User \$remote_user;
${headers}
        add_header Cache-Control "no-store" always;
    }

    # The page itself holds no data; everything it shows comes from /api/.
    location / {
        try_files \$uri \$uri/ /index.html;
${headers}
    }
}

server {
    listen 80;
    server_name ${domain};
    server_tokens off;
    return 301 https://\$host\$request_uri;
}
EOF
}

activate_nginx() {
  if systemctl is-active --quiet nginx; then
    sudo systemctl reload nginx
  else
    sudo systemctl start nginx
  fi
}

write_nginx_config() {
  local repo_root=$1
  local domain=$2
  local admin_bind=$3
  local admin_port=$4
  local candidate backup="" link_created="false"
  candidate=$(mktemp /tmp/deployd-nginx.XXXXXX)
  render_nginx_config "$candidate" "$repo_root" "$domain" "$admin_bind" "$admin_port"
  if sudo test -L "$NGINX_SITE"; then
    unlink "$candidate"
    die "$NGINX_SITE must not be a symbolic link"
  fi

  if sudo test -e "$NGINX_LINK" && ! sudo test -L "$NGINX_LINK"; then
    unlink "$candidate"
    die "$NGINX_LINK exists and is not a symbolic link"
  fi
  if sudo test -L "$NGINX_LINK" && [[ $(readlink -f "$NGINX_LINK") != "$NGINX_SITE" ]]; then
    unlink "$candidate"
    die "$NGINX_LINK points to a different site"
  fi
  # The copy to roll back to lives outside the Nginx folders and is removed
  # once Nginx runs the new file, so no backup is ever left beside the sites.
  if sudo test -f "$NGINX_SITE"; then
    backup=$(sudo mktemp /tmp/deployd-nginx-previous.XXXXXX)
    sudo cp -a "$NGINX_SITE" "$backup"
  fi

  sudo install -o root -g root -m 0644 "$candidate" "$NGINX_SITE"
  unlink "$candidate"
  if ! sudo test -L "$NGINX_LINK"; then
    sudo ln -s "$NGINX_SITE" "$NGINX_LINK"
    link_created="true"
  fi

  if ! sudo nginx -t; then
    if [[ -n $backup ]]; then
      sudo cp -a "$backup" "$NGINX_SITE"
      sudo rm -f -- "$backup"
    else
      sudo unlink "$NGINX_SITE"
    fi
    if [[ $link_created == "true" ]]; then
      sudo unlink "$NGINX_LINK"
    fi
    sudo nginx -t || true
    die "Nginx rejected the generated configuration; the previous configuration was restored"
  fi
  if ! activate_nginx; then
    if [[ -n $backup ]]; then
      sudo cp -a "$backup" "$NGINX_SITE"
      sudo rm -f -- "$backup"
    else
      sudo unlink "$NGINX_SITE"
    fi
    if [[ $link_created == "true" ]]; then
      sudo unlink "$NGINX_LINK"
    fi
    sudo systemctl reload nginx || true
    die "Nginx activation failed; the previous configuration was restored"
  fi
  sudo systemctl enable nginx
  [[ -z $backup ]] || sudo rm -f -- "$backup"
  # Earlier versions kept their backups in sites-available.
  prune_privileged_files "$(dirname -- "$NGINX_SITE")" 0 'deployd.backup.*'
}

install_service() {
  local repo_root=$1
  sudo test ! -L "$SERVICE_FILE" || die "$SERVICE_FILE must not be a symbolic link"
  sudo install -o root -g root -m 0644 "$repo_root/deploy/deployd.service" "$SERVICE_FILE"
  sudo systemctl daemon-reload
  sudo systemctl enable deployd
  sudo systemctl restart deployd
}

verify_installation() {
  local domain=$1
  local admin_port=$2
  local attempt ready="false"
  for ((attempt = 1; attempt <= 30; attempt++)); do
    if curl --fail --silent --connect-timeout 1 --max-time 2 \
      http://127.0.0.1:8300/healthz >/dev/null; then
      ready="true"
      break
    fi
    if systemctl is-failed --quiet deployd; then
      break
    fi
    sleep 1
  done
  [[ $ready == "true" ]] ||
    die "deployd failed its health check; run: sudo journalctl -u deployd -n 60 --no-pager"
  curl --fail --silent --show-error --max-time 5 --insecure \
    -H "Host: ${domain}" https://127.0.0.1/healthz >/dev/null
  [[ $(curl --silent --max-time 5 --output /dev/null --write-out '%{http_code}' \
    -H "Host: ${domain}" http://127.0.0.1/healthz) == "301" ]] ||
    die "port 80 did not redirect to https"

  local admin_status
  admin_status=$(curl --silent --insecure --connect-timeout 2 --max-time 5 --output /dev/null --write-out '%{http_code}' "https://127.0.0.1:${admin_port}/api/admin/apps")
  [[ $admin_status == "401" ]] || die "management API did not require Basic Auth over https"
  # A wrong admin token must not get past Basic Auth by also sending a session header.
  curl --silent --insecure --connect-timeout 2 --max-time 5 --output /dev/null --dump-header - \
    -H 'X-Admin-Token: x' -H 'X-Deployd-Session: x' "https://127.0.0.1:${admin_port}/api/admin/apps" |
    grep -qi '^www-authenticate: Basic' ||
    die "management API let an admin-token request skip Basic Auth"
  admin_status=$(curl --silent --connect-timeout 2 --max-time 5 --output /dev/null --write-out '%{http_code}' "http://127.0.0.1:${admin_port}/")
  [[ $admin_status == "301" ]] || die "management port did not redirect plain http to https"
}

stop_for_upgrade() {
  if systemctl is-active --quiet deployd.service; then
    printf 'Stopping deployd while its dependencies and runtime configuration are updated.\n'
    sudo systemctl stop deployd.service
  fi
  if systemctl is-active --quiet deployd.service; then
    die "deployd is still running; no application files were changed"
  fi
}

# Prints the allowed site roots: /var/www plus every line of the root-owned list.
site_roots() {
  printf '/var/www\n'
  if sudo test -f "$SITE_ROOTS_FILE"; then
    sudo grep -v '^[[:space:]]*#' "$SITE_ROOTS_FILE" | sed 's/[[:space:]]*$//' | grep -v '^$' | grep -v '^/var/www$' || true
  fi
}

# Writes the site roots list and adds DEPLOYD_INSTALL_SITE_ROOTS (colon-separated).
configure_site_roots() {
  local root
  sudo install -d -o root -g root -m 0755 /etc/deployd
  if ! sudo test -f "$SITE_ROOTS_FILE"; then
    printf '# Directories whose direct children deployd may connect as websites, one per line.\n/var/www\n' |
      sudo install -o root -g root -m 0644 /dev/stdin "$SITE_ROOTS_FILE"
  fi
  IFS=: read -r -a extra <<<"${DEPLOYD_INSTALL_SITE_ROOTS:-}"
  for root in "${extra[@]}"; do
    [[ -n $root ]] || continue
    [[ $root == /* && $root != *..* && $root != / ]] || die "site root must be an absolute path: $root"
    if ! sudo grep -qx -- "$root" "$SITE_ROOTS_FILE"; then
      printf '%s\n' "$root" | sudo tee -a "$SITE_ROOTS_FILE" >/dev/null
    fi
  done
}

check_website_parent() {
  local root
  for root in "${@:-/var/www}"; do
    sudo test ! -L "$root" || die "$root must be a real directory, not a symlink"
    if sudo test -e "$root"; then
      sudo test -d "$root" || die "$root must be a directory"
      [[ $(sudo stat -c '%U' "$root") == root ]] || die "$root must be root-owned; ask the server administrator to review ownership"
      [[ $(sudo find "$root" -maxdepth 0 -perm /022 -print) == '' ]] || die \
        "$root is group- or world-writable. Review and run: sudo chmod go-w $root. This restricts creating/renaming its direct children; it does not change site contents. Then rerun the installer. No permissions were changed automatically."
    fi
  done
}

install_website_helper() {
  local repo_root=$1 path rule
  if ! sudo test -f "$HELPER_SUDOERS"; then
    printf '%s\n' \
      'Optional: allow the management UI to connect existing static websites.' \
      "This grants deployd a restricted root helper for direct children of the site roots in $SITE_ROOTS_FILE (default /var/www)." \
      'Each live switch requires UI confirmation and preserves the original as b4deployd.'
    confirm 'Enable website connection?' || return 0
  fi
  configure_site_roots
  local roots
  mapfile -t roots < <(site_roots)
  check_website_parent "${roots[@]}"
  for path in /usr/local /usr/local/libexec /usr/local/libexec/deployd "$CONNECT_STATE_DIR"; do
    sudo test ! -L "$path" || die "helper path must not be a symlink: $path"
    if sudo test -e "$path"; then
      [[ $(sudo stat -c '%U' "$path") == root ]] || die "helper path must be root-owned: $path"
      [[ $(sudo find "$path" -maxdepth 0 -perm /022 -print) == '' ]] || die "helper path must not be writable by other users: $path"
    fi
  done
  for path in "${roots[@]}"; do
    if ! sudo test -e "$path"; then
      sudo install -d -o root -g root -m 0755 "$path"
    fi
  done
  sudo install -d -o root -g root -m 0755 /usr/local/libexec /usr/local/libexec/deployd
  sudo install -d -o root -g root -m 0700 "$CONNECT_STATE_DIR"
  sudo test ! -L "$HELPER_BIN" || die "helper executable must not be a symlink"
  sudo install -o root -g root -m 0755 "$repo_root/deploy/connect_website.py" "$HELPER_BIN"
  rule=$(sudo mktemp "${HELPER_SUDOERS}.XXXXXX")
  printf 'deployd ALL=(root) NOPASSWD: NOSETENV: %s\n' "$HELPER_BIN" | sudo tee "$rule" >/dev/null
  sudo chmod 0440 "$rule"
  if ! sudo visudo -cf "$rule"; then
    sudo rm -f -- "$rule"
    die "website helper sudo policy did not validate"
  fi
  sudo mv -T -- "$rule" "$HELPER_SUDOERS"
}

# Prints the directories that may hold editable .env files, one per line.
env_roots() {
  local file=$1
  if sudo test -f "$file"; then
    sudo grep -v '^[[:space:]]*#' "$file" | sed 's/[[:space:]]*$//' | grep -v '^$' || true
  fi
}

# Writes the list on first use and adds DEPLOYD_INSTALL_ENV_ROOTS (colon-separated).
configure_env_roots() {
  local file=$1 root
  sudo install -d -o root -g root -m 0755 "$(dirname -- "$file")"
  if ! sudo test -f "$file"; then
    printf '# Directories that may hold app .env files editable from the management UI, one per line.\n# A file may sit up to three folders below a directory listed here. Add your own\n# (for example /etc/myapp or /opt/myapp) and rerun the installer.\n%s\n' "$APPS_ENV_DIR" |
      sudo install -o root -g root -m 0644 /dev/stdin "$file"
  fi
  local -a extra=()
  IFS=: read -r -a extra <<<"${DEPLOYD_INSTALL_ENV_ROOTS:-}"
  for root in ${extra[@]+"${extra[@]}"}; do
    [[ -n $root ]] || continue
    [[ $root == /* && $root != *..* && $root != / ]] || die "env directory must be an absolute path: $root"
    if ! sudo grep -qx -- "$root" "$file"; then
      printf '%s\n' "$root" | sudo tee -a "$file" >/dev/null
    fi
  done
}

# The helper runs inside the service sandbox, where ProtectSystem=full mounts /etc
# and /usr read-only. A directory below them gets its own write grant. /etc itself
# cannot: systemd keeps a path read-only when it is listed both ways, so the whole
# protection of /etc is lifted instead (ProtectSystem=yes still covers /usr and /boot).
render_env_dropin() {
  local root relax_etc=false
  local -a writable=()
  for root in "$@"; do
    case $root in
      /etc) relax_etc=true ;;
      /etc/* | /usr/*) writable+=("-$root") ;;
      /usr) warn "/usr stays read-only for the deployd service; .env files directly under it can be viewed but not saved" ;;
    esac
  done
  printf '# Written by the deployd installer from %s; edit that file and rerun the installer.\n' "$ENV_ROOTS_FILE"
  printf '[Service]\n'
  if [[ $relax_etc == true ]]; then
    printf 'ProtectSystem=yes\n'
  fi
  if ((${#writable[@]})); then
    printf 'ReadWritePaths=%s\n' "${writable[*]}"
  fi
}

# The editor is optional, so a directory the helper would refuse is reported and
# never stops an install or update.
check_env_roots() {
  local root
  for root in "$@"; do
    sudo test -d "$root" || continue
    if sudo test -L "$root" || [[ $(sudo stat -c '%U' "$root") != root ]] ||
      [[ -n $(sudo find "$root" -maxdepth 0 -perm /022 -print) ]]; then
      warn "$root is not a root-owned directory closed to other writers; .env files under it are refused until that is fixed"
    fi
  done
}

install_env_helper() {
  local repo_root=$1 path rule dropin
  local -a roots
  if ! sudo test -f "$ENV_SUDOERS"; then
    printf '%s\n' \
      'Optional: allow the management UI to view and edit app .env files.' \
      "This grants deployd a restricted root helper for files named .env, .env.<name> or <name>.env under the directories in $ENV_ROOTS_FILE (default $APPS_ENV_DIR, one folder per app)." \
      'Only an app that has an env file path set can use it; each save keeps the previous version in root-only storage.' \
      'Other folders can be added to that list later; listing /etc itself lifts the read-only /etc of the service sandbox.'
    confirm 'Enable the .env editor?' || return 0
  fi
  configure_env_roots "$ENV_ROOTS_FILE"
  mapfile -t roots < <(env_roots "$ENV_ROOTS_FILE")
  # Only the default folder is created; any other listed directory is the administrator's.
  if printf '%s\n' "${roots[@]}" | grep -qx -- "$APPS_ENV_DIR" && ! sudo test -e "$APPS_ENV_DIR"; then
    sudo install -d -o root -g root -m 0755 "$APPS_ENV_DIR"
  fi
  check_env_roots "${roots[@]}"
  for path in /usr/local /usr/local/libexec /usr/local/libexec/deployd "$ENV_STATE_DIR"; do
    sudo test ! -L "$path" || die "helper path must not be a symlink: $path"
    if sudo test -e "$path"; then
      [[ $(sudo stat -c '%U' "$path") == root ]] || die "helper path must be root-owned: $path"
      [[ $(sudo find "$path" -maxdepth 0 -perm /022 -print) == '' ]] || die "helper path must not be writable by other users: $path"
    fi
  done
  sudo install -d -o root -g root -m 0755 /usr/local/libexec /usr/local/libexec/deployd
  sudo install -d -o root -g root -m 0700 "$ENV_STATE_DIR"
  sudo test ! -L "$ENV_HELPER" || die "helper executable must not be a symlink"
  sudo install -o root -g root -m 0755 "$repo_root/deploy/env_file.py" "$ENV_HELPER"
  rule=$(sudo mktemp "${ENV_SUDOERS}.XXXXXX")
  printf 'deployd ALL=(root) NOPASSWD: NOSETENV: %s\n' "$ENV_HELPER" | sudo tee "$rule" >/dev/null
  sudo chmod 0440 "$rule"
  if ! sudo visudo -cf "$rule"; then
    sudo rm -f -- "$rule"
    die ".env helper sudo policy did not validate"
  fi
  sudo mv -T -- "$rule" "$ENV_SUDOERS"
  sudo test ! -L "$SERVICE_DROPIN" || die "$SERVICE_DROPIN must not be a symbolic link"
  sudo install -d -o root -g root -m 0755 "$SERVICE_DROPIN"
  dropin=$(mktemp /tmp/deployd-dropin.XXXXXX)
  render_env_dropin "${roots[@]}" >"$dropin"
  sudo install -o root -g root -m 0644 "$dropin" "$ENV_DROPIN"
  unlink "$dropin"
}

main() {
  parse_args "$@"
  require_install_user
  export PATH="$NODE_DIR/bin:$TOOL_BIN_DIR:$PATH"
  # corepack must fetch the pinned pnpm without asking in the middle of an install.
  export COREPACK_ENABLE_DOWNLOAD_PROMPT=0

  local script_dir repo_root domain admin_bind admin_port admin_username token_state db_path
  local mode=install installed roots
  script_dir=$(cd -P -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
  repo_root=$(cd -P -- "$script_dir/.." && pwd)
  if installed=$(installed_settings); then
    { read -r domain; read -r admin_bind; read -r admin_port; } <<<"$installed"
    mode=$(choose_mode "$domain" "$admin_bind" "$admin_port")
  elif [[ ${DEPLOYD_INSTALL_MODE:-} == update ]]; then
    die "no existing installation to update; run without --update"
  fi
  if [[ $mode == update ]]; then
    printf 'Updating in place: %s, management on %s:%s\n' "$domain" "$admin_bind" "$admin_port"
  else
    domain=$(prompt_default DEPLOYD_INSTALL_DOMAIN "Public deployd domain" "${domain:-deployd.example.com}")
    admin_bind=$(prompt_default DEPLOYD_INSTALL_ADMIN_BIND "Management bind address" "${admin_bind:-0.0.0.0}")
    admin_port=$(prompt_default DEPLOYD_INSTALL_ADMIN_PORT "Management port" "${admin_port:-844}")
  fi
  if admin_username=$(existing_basic_auth_user); then
    printf 'Management Basic Auth user (existing): %s\n' "$admin_username"
  else
    admin_username=$(prompt_default DEPLOYD_INSTALL_ADMIN_USER "Management Basic Auth username" "deployd-admin")
  fi

  validate_domain "$domain"
  validate_bind "$admin_bind"
  validate_port "$admin_port"
  admin_port=$((10#$admin_port))
  [[ $admin_username =~ ^[a-zA-Z0-9._-]{1,64}$ ]] || die "invalid Basic Auth username"

  check_checkout "$repo_root" "$mode"
  install_prerequisites
  create_service_user
  if sudo test -f "$HELPER_SUDOERS"; then
    mapfile -t roots < <(site_roots)
    check_website_parent "${roots[@]}"
  fi
  check_ports "$admin_port"
  repair_legacy_build_ownership "$repo_root"
  prepare_application "$repo_root"
  db_path=$(runtime_db_path "$repo_root")
  wait_for_idle_queue "$db_path"
  backup_state_db "$db_path"
  stop_for_upgrade
  install_application "$repo_root"
  token_state=$(configure_runtime "$repo_root") || die "runtime setup failed"
  configure_basic_auth "$admin_username"
  install_password_helper "$repo_root"
  install_website_helper "$repo_root"
  install_env_helper "$repo_root"
  install_service "$repo_root"
  ensure_origin_certificate "$domain"
  write_nginx_config "$repo_root" "$domain" "$admin_bind" "$admin_port"
  verify_installation "$domain" "$admin_port"
  sudo rm -f -- "$LEGACY_HTPASSWD_FILE"

  if [[ $mode == update ]]; then
    printf '\nUpdate complete.\n'
  else
    printf '\nInstallation complete.\n'
  fi
  printf 'Public API: https://%s (Cloudflare proxy; origin answers on 443 with a self-signed certificate, 80 redirects)\n' "$domain"
  printf 'Management UI: https://%s:%s (self-signed certificate; plain http on that port redirects)\n' "$admin_bind" "$admin_port"
  printf 'Firewall management: not modified; keep port %s restricted.\n' "$admin_port"
  if [[ $token_state == generated ]]; then
    printf '\nAdmin token generated in %s/.env; read it with:\n  sudo grep DEPLOYD_ADMIN_TOKEN %s/.env\n' "$repo_root" "$repo_root"
  else
    printf 'Existing admin token preserved in %s/.env.\n' "$repo_root"
  fi
  printf '\nSet Cloudflare SSL mode to Full: the origin speaks TLS on 443 with the self-signed certificate.\n'
  printf 'For Full (strict), place a Cloudflare Origin CA certificate and key at %s and %s.\n' "$TLS_CERT" "$TLS_KEY"
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
  main "$@"
fi
