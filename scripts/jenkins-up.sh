#!/usr/bin/env bash
# Build and start the propbt Jenkins (jenkins/: controller + build agent), wait until the controller is healthy and the
# agent is online, print where to open it.
#
#   scripts/jenkins-up.sh           build + start (idempotent; re-run after changing jenkins/ or the branch)
#   scripts/jenkins-up.sh --wipe    stop and DELETE the volumes (build history, caches, agent secret); the next start
#                                   rebuilds the job, the shared library and the agent from jenkins/ alone
#   scripts/jenkins-up.sh --down    stop, keep the volumes
#   scripts/jenkins-up.sh --logs    follow the controller and agent logs
#
# The admin password is never in git. Order of precedence: $JENKINS_ADMIN_PASSWORD (a Codespaces secret), then
# jenkins/.env (git-ignored), else a random one is generated into jenkins/.env (mode 600) and shown once.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."
COMPOSE=(docker compose -f jenkins/docker-compose.yml)
ENV_FILE=jenkins/.env
PORT="${JENKINS_PORT:-8081}"
MODE="${1:-up}"

die() { echo "jenkins-up: $*" >&2; exit 1; }

command -v docker >/dev/null || die "docker is not installed (in a Codespace, rebuild the container so .devcontainer/ applies)"
docker info >/dev/null 2>&1 || die "the Docker daemon is not reachable (is Docker running? in a Codespace: docker-in-docker needs a minute after start)"

case "$MODE" in
  --down | --wipe)
    export JENKINS_ADMIN_PASSWORD="${JENKINS_ADMIN_PASSWORD:-unused}"   # compose interpolates it even to stop
    if [ "$MODE" = "--wipe" ]; then
      "${COMPOSE[@]}" down --volumes --remove-orphans
      echo "stopped; the volumes are deleted (build history, caches, agent secret)."
    else
      "${COMPOSE[@]}" down --remove-orphans
      echo "stopped; the volumes are kept."
    fi
    exit 0
    ;;
  --logs)
    export JENKINS_ADMIN_PASSWORD="${JENKINS_ADMIN_PASSWORD:-unused}"
    exec "${COMPOSE[@]}" logs -f
    ;;
  up | "") ;;
  *) die "unknown option $MODE (use --wipe, --down or --logs)" ;;
esac

# ---- admin secret ---------------------------------------------------------------------------------------------
generated=0
if [ -z "${JENKINS_ADMIN_PASSWORD:-}" ]; then
  if [ -f "$ENV_FILE" ] && grep -Eq '^JENKINS_ADMIN_PASSWORD=.+' "$ENV_FILE"; then
    echo "admin password: from $ENV_FILE"
  else
    password="$(head -c 24 /dev/urandom | base64 | tr -d '/+=\n' | cut -c1-24)"
    [ "${#password}" -ge 16 ] || die "could not generate a password"
    umask 077
    {
      echo "JENKINS_ADMIN_ID=${JENKINS_ADMIN_ID:-admin}"
      echo "JENKINS_ADMIN_PASSWORD=$password"
    } > "$ENV_FILE"
    generated=1
    echo "admin password: generated into $ENV_FILE (git-ignored)"
  fi
else
  echo "admin password: from the JENKINS_ADMIN_PASSWORD environment variable / Codespaces secret"
fi

# ---- settings derived from the checkout and the host ----------------------------------------------------------
branch="${PROPBT_BRANCH:-$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo main)}"
[ "$branch" != "HEAD" ] || branch=main
export PROPBT_BRANCH="$branch"

if [ -z "${PROPBT_REPO_URL:-}" ]; then
  url="$(git remote get-url origin 2>/dev/null || true)"
  url="$(printf '%s' "$url" | sed -E 's#^git@([^:]+):#https://\1/#; s#^ssh://git@([^/]+)/#https://\1/#; s#^https://[^@/]+@#https://#')"   # https only, no embedded credentials
  [ -n "$url" ] && export PROPBT_REPO_URL="$url"
fi

if [ -z "${DOCKER_GID:-}" ]; then
  DOCKER_GID="$(stat -c %g /var/run/docker.sock 2>/dev/null || stat -f %g /var/run/docker.sock 2>/dev/null || true)"
  [ -n "$DOCKER_GID" ] || { echo "warning: cannot read the group of /var/run/docker.sock; builds may fail with 'permission denied'" >&2; DOCKER_GID=999; }
  export DOCKER_GID
fi

if [ -z "${JENKINS_URL:-}" ]; then
  if [ -n "${CODESPACE_NAME:-}" ]; then
    JENKINS_URL="https://${CODESPACE_NAME}-${PORT}.${GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN:-app.github.dev}/"
  else
    JENKINS_URL="http://localhost:${PORT}/"
  fi
  export JENKINS_URL
fi
export JENKINS_PORT="$PORT"

echo "branch: $PROPBT_BRANCH   repo: ${PROPBT_REPO_URL:-<default from compose>}   docker gid: $DOCKER_GID"

# ---- build, start, wait -----------------------------------------------------------------------------------------
die_with_logs() {
  "${COMPOSE[@]}" logs --tail 80 jenkins agent >&2 || true
  die "$1; the log tails are above (jenkins/README.md, Troubleshooting)"
}

# `up` returns only once the controller is healthy: the agent depends on that (jenkins/docker-compose.yml).
"${COMPOSE[@]}" up -d --build || die_with_logs "Jenkins did not start"

# Asked from inside the controller, so the host needs no curl. The admin credentials are already in that container's
# environment; curl reads them from stdin, so they appear on no command line.
agent_online() {
  "${COMPOSE[@]}" exec -T jenkins sh -s <<'SH' 2>/dev/null | grep -q '"offline":false'
esc() { printf '%s' "$1" | sed 's/[\\"]/\\&/g'; }
printf 'user = "%s:%s"\n' "$(esc "$JENKINS_ADMIN_ID")" "$(esc "$JENKINS_ADMIN_PASSWORD")" |
  curl -fsS -K - 'http://127.0.0.1:8080/computer/propbt-agent/api/json?tree=offline'
SH
}

echo -n "waiting for the agent to connect"
online=0
for _ in $(seq 1 45); do
  if agent_online; then online=1; break; fi
  echo -n "."
  sleep 4
done
echo
[ "$online" = 1 ] || die_with_logs "the agent propbt-agent did not come online"

echo
echo "Jenkins is up; the agent propbt-agent is online."
echo "  open:  $JENKINS_URL"
admin_id="${JENKINS_ADMIN_ID:-$(sed -n 's/^JENKINS_ADMIN_ID=//p' "$ENV_FILE" 2>/dev/null | head -1 || true)}"
echo "  user:  ${admin_id:-admin}"
if [ "$generated" = 1 ]; then
  echo "  password (shown once, kept in $ENV_FILE): $(sed -n 's/^JENKINS_ADMIN_PASSWORD=//p' "$ENV_FILE")"
else
  echo "  password: your Codespaces secret / $ENV_FILE"
fi
echo
docker system df
