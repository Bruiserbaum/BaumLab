#!/usr/bin/env bash
#
# Bring BaumLab back from its own recovery kit (Backups → Recovery kits → BaumLab itself).
# Needs Docker, Git and the recovery passphrase. Nothing here needs a running BaumLab.

usage() {
  cat <<'USAGE'
Usage: sudo ./restore.sh KIT.tar.gz.enc [options]

Run it from a clone of the BaumLab repository on the machine that will run BaumLab.

  --paused        Try the kit without disturbing the real BaumLab: the copy runs no backups, checks,
                  alerts or syncs, and OpenVAS isn't started. Use another machine than the real one.
  --files-only    Put the files in place but don't start anything, to deploy as a Portainer stack.
  --data DIR      Where the database goes   (default: as before, or ./data)
  --config DIR    Where config.yaml goes    (default: as before, or ./config)
  --replace       Existing BaumLab files at those places are renamed, not refused.
  --latest        Use this clone's version instead of the one the kit was made with.
  -h, --help      Show this.
USAGE
}

die() { echo "ERROR: $*" >&2; exit 1; }
say() { echo "==> $*"; }

# Everything runs from main, called on the last line: bash has then read the whole file before the
# checkout below can replace it.
main() {
  set -euo pipefail
  umask 077

  local kit="" paused="" files_only="" replace="" latest="" data="" config=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --paused) paused=1 ;;
      --files-only) files_only=1 ;;
      --replace) replace=1 ;;
      --latest) latest=1 ;;
      --data) data="${2:?--data needs a folder}"; shift ;;
      --config) config="${2:?--config needs a folder}"; shift ;;
      -h|--help) usage; exit 0 ;;
      -*) usage >&2; die "unknown option $1" ;;
      *) [ -z "$kit" ] || die "give one kit"; kit="$1" ;;
    esac
    shift
  done
  [ -n "$kit" ] || { usage >&2; exit 1; }
  [ -f "$kit" ] || die "no such file: $kit"
  case "$kit" in *.tar.gz.enc) ;; *) die "that isn't a BaumLab kit (baumlab_….tar.gz.enc)" ;; esac
  [ "$(id -u)" = 0 ] || die "run this with sudo: the kit's files belong to root"

  local repo; repo="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  [ -f "$repo/docker-compose.yml" ] && [ -f "$repo/backend/app/recovery/open-kit.py" ] \
    || die "run this from a clone of the BaumLab repository"
  command -v docker >/dev/null || die "Docker isn't installed"
  docker info >/dev/null 2>&1 || die "Docker isn't running"
  [ -n "$files_only" ] || docker compose version >/dev/null 2>&1 || die "the Docker Compose plugin isn't installed"

  # A running BaumLab would keep writing to the files being replaced; an existing container blocks the new one
  local name
  for name in baumlab-api baumlab-ui; do
    if [ -n "$files_only" ]; then
      [ "$(docker container inspect -f '{{.State.Running}}' "$name" 2>/dev/null)" != true ] \
        || die "$name is running on this machine. Stop BaumLab first"
    else
      ! docker container inspect "$name" >/dev/null 2>&1 \
        || die "$name already exists on this machine. Remove that BaumLab stack first (its data folder stays)"
    fi
  done

  # ── Open the kit ──────────────────────────────────────────────────────────
  work="$(mktemp -d "$repo/.restore-XXXXXX")"          # global: the trap needs it after main ends
  trap 'rm -rf "$work"' EXIT
  cp "$kit" "$work/kit.tar.gz.enc"
  cp "$repo/backend/app/recovery/open-kit.py" "$work/open-kit.py"
  local passphrase
  if [ -t 0 ]; then read -rsp "Recovery passphrase: " passphrase; echo; else IFS= read -r passphrase; fi
  say "Opening the kit"
  printf '%s\n' "$passphrase" | docker run --rm -i -v "$work:/kit" python:3.12-slim sh -c \
    'pip install -q --disable-pip-version-check --root-user-action=ignore cryptography </dev/null >&2 &&
     python3 /kit/open-kit.py /kit/kit.tar.gz.enc >/dev/null' || die "the kit couldn't be opened (see above)"
  unset passphrase
  mkdir "$work/x"
  tar -xzf "$work/kit.tar.gz" -C "$work/x" --no-same-owner --strip-components=1
  local from="$work/x"
  grep -q '"baumlab-self-kit-1"' "$from/manifest.json" 2>/dev/null \
    || die "this is a kit of another service. Restore it from BaumLab: Backups → Recovery kits"

  # ── Where things go ───────────────────────────────────────────────────────
  local saved
  saved="$(sed -n 's/^BAUMLAB_DATA_PATH=//p' "$from/portainer.env")"
  data="$(realpath -m "${data:-${saved:-$repo/data}}")"
  saved="$(sed -n 's/^BAUMLAB_CONFIG_PATH=//p' "$from/portainer.env")"
  config="$(realpath -m "${config:-${saved:-$repo/config}}")"
  local stamp; stamp="$(date +%Y%m%d-%H%M%S)"
  local env_file="$repo/.env"
  [ -z "$files_only" ] || env_file="$repo/portainer.env"

  local old=()
  [ -z "$(ls -A "$data" 2>/dev/null)" ] || old+=("$data")
  [ ! -e "$config/config.yaml" ] || old+=("$config/config.yaml")
  [ ! -e "$env_file" ] || old+=("$env_file")
  if [ ${#old[@]} -gt 0 ]; then
    [ -n "$replace" ] || die "already there: ${old[*]}. Use --replace to rename and replace, or --data / --config to go elsewhere"
    local item
    for item in "${old[@]}"; do
      mv "$item" "$item.before-restore-$stamp"
      say "Kept the old $item as $item.before-restore-$stamp"
    done
  fi

  # ── Put everything in place ───────────────────────────────────────────────
  mkdir -p "$data" "$config"
  cp -a "$from/data/." "$data/"
  cp -a "$from/config/." "$config/"
  say "Restored the data to $data and the settings to $config"

  local source_env="$from/compose.env"
  [ -z "$files_only" ] || source_env="$from/portainer.env"
  {
    grep -v -e '^BAUMLAB_DATA_PATH=' -e '^BAUMLAB_CONFIG_PATH=' -e '^BAUMLAB_PAUSED=' "$source_env"
    if [ -n "$files_only" ]; then
      printf 'BAUMLAB_DATA_PATH=%s\nBAUMLAB_CONFIG_PATH=%s\n' "$data" "$config"
    else
      printf "BAUMLAB_DATA_PATH='%s'\nBAUMLAB_CONFIG_PATH='%s'\n" "$data" "$config"
    fi
    [ -z "$paused" ] || echo "BAUMLAB_PAUSED=true"
  } > "$env_file"

  local commit; commit="$(tr -cd '0-9a-f' < "$from/commit")"
  rm -rf "$work"

  if [ -n "$files_only" ]; then
    say "Files are in place. Now in Portainer: Stacks → Add stack → Repository"
    echo "    Name:            baumlab"
    echo "    Repository URL:  https://github.com/Bruiserbaum/BaumLab"
    echo "    Compose path:    docker-compose.yml"
    [ -z "$commit" ] || echo "    The kit was made with commit $commit; the newest version works too."
    echo "    Environment variables → Advanced mode: paste the contents of $env_file"
    echo "    Then delete $env_file. It holds BaumLab's keys and passwords."
    return
  fi

  # The version the kit was made with; newer versions upgrade the database themselves
  if [ -n "$commit" ] && [ -z "$latest" ]; then
    local git=(git -c "safe.directory=$repo" -C "$repo")
    if { "${git[@]}" cat-file -e "$commit^{commit}" 2>/dev/null || "${git[@]}" fetch -q origin "$commit"; } \
        && "${git[@]}" -c advice.detachedHead=false checkout -q "$commit"; then
      say "Using the version the kit was made with (commit ${commit:0:7})"
    else
      say "Couldn't switch to the kit's version (commit ${commit:0:7}), so using the version in this clone"
    fi
  fi

  # ── Start ─────────────────────────────────────────────────────────────────
  say "Building and starting BaumLab (a few minutes)"
  local compose=(docker compose --project-directory "$repo" -f "$repo/docker-compose.yml" -p baumlab)
  if [ -n "$paused" ]; then
    "${compose[@]}" up -d --build --no-deps api frontend
  else
    "${compose[@]}" up -d --build
  fi
  local port _
  port="$(docker port baumlab-ui 80/tcp | head -n1 | sed 's/.*://')"
  for _ in $(seq 60); do
    if docker exec baumlab-api python -c \
        'import urllib.request as u; u.urlopen("http://127.0.0.1:8000/api/auth/version", timeout=3)' 2>/dev/null; then
      say "BaumLab is running: http://THIS-MACHINE:$port. Sign in with your usual BaumLab username and password."
      [ -z "$paused" ] || echo "    This copy is paused. When you're done: ${compose[*]} down, then delete $data, $config/config.yaml and $env_file"
      return
    fi
    sleep 2
  done
  die "BaumLab didn't answer within two minutes. See: docker logs baumlab-api"
}

main "$@"; exit
