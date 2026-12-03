# syntax=docker/dockerfile:1
# The propbt Jenkins CONTROLLER: Jenkins and its plugins, nothing else. It has 0 executors (casc.yaml), no build tools
# and no Docker socket; every build runs on the agent (agent.Dockerfile). See jenkins/README.md, "Design".
# Build context is this directory (jenkins/): `docker compose -f jenkins/docker-compose.yml build`.
# git and curl come with the base image (the controller loads the shared library, reads the Jenkinsfile and polls).

# Exact tag of what `lts-jdk21` pointed at when this was written (same image digest), so a rebuild does not drift.
FROM jenkins/jenkins:2.580.3-lts-jdk21

# Plugins: every one pinned (plugins.lock.txt is generated from plugins.txt by scripts/jenkins_plugin_lock.py).
COPY plugins.lock.txt /tmp/plugins.lock.txt
RUN jenkins-plugin-cli --plugin-file /tmp/plugins.lock.txt

# Where init.groovy.d/agent-secret.groovy leaves the agent's secret (a volume shared with the agent only; a new named
# volume takes this directory's owner and mode).
USER root
RUN install -d -o jenkins -g jenkins -m 0700 /var/jenkins_agent_secret
USER jenkins

ENV JAVA_OPTS="-Djenkins.install.runSetupWizard=false -Xms256m -Xmx768m" \
    CASC_JENKINS_CONFIG=/usr/share/jenkins/ref/casc.yaml
COPY --chown=jenkins:jenkins casc.yaml /usr/share/jenkins/ref/casc.yaml
# ".override": copied into JENKINS_HOME again on every start, so a changed script is not shadowed by an old copy.
COPY --chown=jenkins:jenkins init.groovy.d/agent-secret.groovy /usr/share/jenkins/ref/init.groovy.d/agent-secret.groovy.override
