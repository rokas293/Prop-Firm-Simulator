# syntax=docker/dockerfile:1
# Jenkins for propbt: the controller AND the build tools in one image, identical on amd64 and arm64.
# Build context is this directory (jenkins/): `docker compose -f jenkins/docker-compose.yml build`.
#
# Builds run on the controller (see jenkins/README.md, "Design"): the tools below are the whole toolchain the
# Jenkinsfile uses, so there is no agent image whose workspace path the host's Docker daemon would have to share.

# Multi-arch sources for the two runtimes: no per-architecture download URLs, no curl | sh.
FROM ghcr.io/astral-sh/uv:0.13.10 AS uv
FROM node:22.23.5-bookworm-slim AS node

# Exact tag of what `lts-jdk21` pointed at when this was written (same image digest), so a rebuild does not drift.
FROM jenkins/jenkins:2.580.3-lts-jdk21
USER root

# git comes with the base image. The Docker CLI, buildx and compose come from Docker's own apt repo for the build
# architecture (dpkg --print-architecture), so this works unchanged on arm64.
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
# not depend on which Python the Debian release under the Jenkins image happens to ship.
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

USER jenkins

# Plugins: every one pinned (plugins.lock.txt is generated from plugins.txt by scripts/jenkins_plugin_lock.py).
COPY plugins.lock.txt /tmp/plugins.lock.txt
RUN jenkins-plugin-cli --plugin-file /tmp/plugins.lock.txt

# Caches live in JENKINS_HOME (a volume), so rebuilds are fast while workspaces are deleted after every build.
ENV JAVA_OPTS="-Djenkins.install.runSetupWizard=false -Xms256m -Xmx1g" \
    CASC_JENKINS_CONFIG=/usr/share/jenkins/ref/casc.yaml \
    UV_CACHE_DIR=/var/jenkins_home/.cache/uv \
    npm_config_cache=/var/jenkins_home/.cache/npm
COPY --chown=jenkins:jenkins casc.yaml /usr/share/jenkins/ref/casc.yaml
