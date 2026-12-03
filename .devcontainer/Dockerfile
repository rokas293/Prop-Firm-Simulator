# The Codespace image: the stock Python 3.11 dev image, minus its stale Yarn apt source.
#
# That base image ships /etc/apt/sources.list.d/yarn.list, whose signing key no longer verifies
# (NO_PUBKEY 62D54FD4003F6525). Every `apt-get update` then fails, including the one the docker-in-docker
# feature runs, and the Codespace falls back to recovery mode. Nothing here uses Yarn (Node 22 and npm come
# from the node feature), so the source and its keyring are removed. The final `apt-get update` fails THIS build
# if any other apt source is broken, instead of failing later inside a feature.
FROM mcr.microsoft.com/devcontainers/python:1-3.11-bookworm

RUN set -eux; \
    for f in /etc/apt/sources.list.d/*; do \
        if [ -f "$f" ] && grep -qi 'yarnpkg' "$f"; then rm -f "$f"; fi; \
    done; \
    [ ! -f /etc/apt/sources.list ] || sed -i '/yarnpkg/d' /etc/apt/sources.list; \
    rm -f /etc/apt/sources.list.d/yarn.list /etc/apt/trusted.gpg.d/yarn*.gpg /usr/share/keyrings/yarn*.gpg /etc/apt/keyrings/yarn*.gpg; \
    apt-get update; \
    rm -rf /var/lib/apt/lists/*
