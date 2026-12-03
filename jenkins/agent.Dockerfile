# syntax=docker/dockerfile:1
# The propbt build AGENT: Jenkins's inbound agent plus the whole toolchain the Jenkinsfile uses, identical on amd64 and
# arm64. It connects to the controller over WebSocket (docker-compose.yml) and is the only container with the Docker
# socket. Build context is this directory (jenkins/).

# Multi-arch sources for the two runtimes: no per-architecture download URLs, no curl | sh.
FROM ghcr.io/astral-sh/uv:0.13.10 AS uv
FROM node:22.23.5-bookworm-slim AS node

# Exact tag of what `jdk21` (Debian trixie) pointed at when this was written, so a rebuild does not drift.
FROM jenkins/inbound-agent:3396.ve02b_5cde31b_2-5-jdk21
USER root

# git and curl come with the base image. The Docker CLI, buildx and compose come from Docker's own apt repo for the
# build architecture (dpkg --print-architecture), so this works unchanged on arm64.
RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates curl \
 && install -m 0755 -d /etc/apt/keyrings \
 && curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc \
 && . /etc/os-release \
 && echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian ${VERSION_CODENAME} stable" \
      > /etc/apt/sources.list.d/docker.list \
 && apt-get update \
 && apt-get install -y --no-install-recommends docker-ce-cli docker-buildx-plugin docker-compose-plugin \
 && rm -rf /var/lib/apt/lists/*

# uv, and the Python the project is pinned to (.python-version: 3.11). uv installs its own interpreter, so this does
# not depend on which Python the Debian release under the agent image happens to ship.
COPY --from=uv /uv /uvx /usr/local/bin/
ENV UV_PYTHON_INSTALL_DIR=/opt/uv-python \
    UV_PYTHON_PREFERENCE=only-managed \
    UV_PYTHON_DOWNLOADS=never
RUN UV_PYTHON_DOWNLOADS=automatic uv python install 3.11 && chmod -R a+rX /opt/uv-python

# Node 22 (.nvmrc) with npm.
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
 && node --version && npm --version && uv --version && docker --version && docker compose version && git --version

# The mount point of the secret volume, with the same owner and mode as in the controller image.
RUN install -d -o jenkins -g jenkins -m 0700 /var/jenkins_agent_secret
USER jenkins

# Caches live beside the workspaces in the agent's volume: workspaces are deleted after every build, caches stay, and
# uv can hard-link from its cache into a .venv on the same filesystem.
ENV UV_CACHE_DIR=/home/jenkins/agent/.cache/uv \
    npm_config_cache=/home/jenkins/agent/.cache/npm
