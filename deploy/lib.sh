# shellcheck shell=bash
# Shared constants and helpers for the Ubuntu installer and uninstaller.
# Sourced, never executed; the constants are consumed by the sourcing scripts.

# shellcheck disable=SC2034
readonly REPO_ROOT="/opt/deployd"
readonly STATE_DIR="/var/lib/deployd"
readonly BACKUP_DIR="/var/lib/deployd/backups"
readonly RELEASE_ROOT="/srv/deployd"
readonly CONNECT_STATE_DIR="/var/lib/deployd-connect"
readonly SERVICE_FILE="/etc/systemd/system/deployd.service"
readonly SERVICE_DROPIN="/etc/systemd/system/deployd.service.d"
readonly NGINX_SITE="/etc/nginx/sites-available/deployd"
readonly NGINX_LINK="/etc/nginx/sites-enabled/deployd"
readonly AUTH_DIR="/var/lib/deployd-auth"
readonly HTPASSWD_FILE="${AUTH_DIR}/htpasswd"
readonly LEGACY_HTPASSWD_FILE="/etc/nginx/deployd.htpasswd"
readonly PASSWORD_HELPER="/usr/local/libexec/deployd/change-password"
readonly PASSWORD_SUDOERS="/etc/sudoers.d/deployd-password"
readonly HELPER_BIN="/usr/local/libexec/deployd/connect-website"
readonly HELPER_SUDOERS="/etc/sudoers.d/deployd-connect"
readonly SITE_ROOTS_FILE="/etc/deployd/site-roots"
readonly ENV_HELPER="/usr/local/libexec/deployd/env-file"
readonly ENV_SUDOERS="/etc/sudoers.d/deployd-env"
readonly ENV_ROOTS_FILE="/etc/deployd/env-roots"
readonly ENV_STATE_DIR="/var/lib/deployd-env"
# Default home of app .env files: /etc/apps-env/<app>/<app>.env
readonly APPS_ENV_DIR="/etc/apps-env"
readonly ENV_DROPIN="${SERVICE_DROPIN}/env-roots.conf"
readonly TLS_DIR="/etc/deployd/tls"
readonly TLS_CERT="${TLS_DIR}/deployd.crt"
readonly TLS_KEY="${TLS_DIR}/deployd.key"
readonly NODE_DIR="${REPO_ROOT}/.node"
readonly TOOL_BIN_DIR="${HOME}/.local/bin"

die() {
  printf 'error: %s\n' "$*" >&2
  exit 1
}

warn() {
  printf 'warning: %s\n' "$*" >&2
}

require_normal_linux_user() {
  local verb=$1
  [[ $(uname -s) == Linux ]] || die "this ${verb} requires Debian/Ubuntu with systemd"
  [[ ${EUID} -ne 0 ]] || die "run this ${verb} as the repository owner, without sudo"
  command -v sudo >/dev/null 2>&1 || die "sudo is required for system configuration"
}

# git and the installer only work for the owner of the checkout, so whoever runs
# the update becomes the owner. Only the previous owner's files change hands,
# which leaves root-owned files such as .env alone.
adopt_checkout() {
  local repo_root=$1 owner
  owner=$(stat -c '%u' "$repo_root")
  [[ $owner -ne ${EUID} ]] || return 0
  [[ ${EUID} -ne 0 ]] || die "run this update as a normal user with sudo, not as root"
  [[ ! -L $repo_root ]] || die "the checkout must not be a symbolic link"
  printf 'Taking over %s from %s for %s.\n' "$repo_root" "$(stat -c '%U' "$repo_root")" "$(id -un)" >&2
  sudo chown -R -h --from="$owner" "$(id -u):$(id -g)" "$repo_root" ||
    die "could not take over $repo_root"
}

# Answers "yes" when DEPLOYD_INSTALL_YES=1, otherwise asks; default is "no".
confirm() {
  local prompt=$1 answer
  if [[ ${DEPLOYD_INSTALL_YES:-} == 1 ]]; then
    return 0
  fi
  read -r -p "${prompt} [y/N]: " answer || return 1
  [[ $answer =~ ^([yY]|[yY][eE][sS])$ ]]
}

# Removes all but the newest $2 root-owned files matching $3 directly under $1.
# Names must sort chronologically (timestamp suffix), so no mtime dependency.
prune_privileged_files() {
  local dir=$1 keep=$2 pattern=$3 path
  sudo test -d "$dir" || return 0
  while IFS= read -r path; do
    [[ -n $path ]] && sudo rm -f -- "$path"
  done < <(sudo find "$dir" -maxdepth 1 -type f -name "$pattern" -print | sort -r | tail -n +"$((keep + 1))")
}

remove_file() {
  local path=$1
  if sudo test -e "$path" || sudo test -L "$path"; then
    sudo rm -f -- "$path"
  fi
}
