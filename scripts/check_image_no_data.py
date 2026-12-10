"""Fail if a container image carries market data in ANY layer.

Input is the tarball `docker save` writes (legacy `manifest.json` layout or OCI `index.json` + `blobs/`).
Every layer is read, not just the final filesystem, so a data file that a later layer deletes is still found.
It exits 1 and lists every offender when a layer holds a .parquet / .csv / .dbn / .dbn.zst / .xlsx file (compared
case-insensitively), with ONE exemption:

  * files under /opt/venv/lib/python3.11/site-packages/ (the exact venv path of docker/backend.Dockerfile,
    not any "site-packages/" substring). Third-party wheels ship small test data there (numpy, pyarrow,
    matplotlib). An exempted file larger than 1 MB is still a failure.

Paths are normalized before the check, so "a/../" tricks cannot slip a file in or out of the exempt tree.
It also fails when it finds no layers at all (an unreadable or unexpected tar must never pass as "clean").
It prints how many layers it scanned, how many files it exempted and the largest exempted file.

Usage:  python scripts/check_image_no_data.py IMAGE.tar [IMAGE2.tar ...]
"""
from __future__ import annotations

import argparse
import json
import posixpath
import sys
import tarfile
from pathlib import PurePosixPath

DATA_SUFFIXES = (".parquet", ".csv", ".dbn", ".dbn.zst", ".xlsx")
EXEMPT_PREFIX = "opt/venv/lib/python3.11/site-packages/"
EXEMPT_MAX_BYTES = 1024 * 1024


def normalize(name: str) -> str:
    """The member's path as an absolute-looking path without the leading slash ("./x", "/x", "a/../x" -> "x")."""
    return posixpath.normpath(name).lstrip("/")


def _json(tar: tarfile.TarFile, name: str):
    f = tar.extractfile(name)
    if f is None:
        raise ValueError(f"{name} is not a file in the image tar")
    return json.load(f)


def _blob_name(digest: str) -> str:
    algo, _, hexdigest = digest.partition(":")
    return f"blobs/{algo}/{hexdigest}"


def _oci_layers(tar: tarfile.TarFile, descriptor: dict, seen: set[str]) -> list[str]:
    digest = descriptor.get("digest", "")
    media = descriptor.get("mediaType", "")
    if not digest or digest in seen:
        return []
    seen.add(digest)
    if "layer" in media:   # image layers only; attestations (in-toto) and configs are not filesystems
        return [_blob_name(digest)]
    if "manifest" in media or "index" in media:
        doc = _json(tar, _blob_name(digest))
        found: list[str] = []
        for child in [*doc.get("manifests", []), *doc.get("layers", [])]:
            found += _oci_layers(tar, child, seen)
        return found
    return []


def layer_names(tar: tarfile.TarFile) -> list[str]:
    """Names (inside the outer tar) of every filesystem layer the image references."""
    names = set(tar.getnames())
    if "manifest.json" in names:
        layers: list[str] = []
        for entry in _json(tar, "manifest.json"):
            layers += entry.get("Layers", [])
        if layers:
            return list(dict.fromkeys(layers))
    if "index.json" in names:
        found: list[str] = []
        seen: set[str] = set()
        for descriptor in _json(tar, "index.json").get("manifests", []):
            found += _oci_layers(tar, descriptor, seen)
        return list(dict.fromkeys(found))
    return []


def is_data_file(member: tarfile.TarInfo) -> bool:
    if not (member.isreg() or member.islnk()):
        return False
    base = PurePosixPath(member.name).name
    if base.startswith(".wh."):   # a whiteout marker (a deletion), not a file
        return False
    return base.lower().endswith(DATA_SUFFIXES)


def scan_image(path: str) -> tuple[int, list[str], list[tuple[str, int]]]:
    """(layers scanned, offenders, exempted [(path, size)]) for one `docker save` tarball."""
    offenders: list[str] = []
    exempted: list[tuple[str, int]] = []
    with tarfile.open(path, "r:*") as outer:
        layers = layer_names(outer)
        for layer in layers:
            blob = outer.extractfile(layer)
            if blob is None:
                offenders.append(f"{layer}: layer is not a readable file in the image tar")
                continue
            with tarfile.open(fileobj=blob, mode="r:*") as inner:
                for member in inner:
                    if not is_data_file(member):
                        continue
                    where = normalize(member.name)
                    if where.startswith(EXEMPT_PREFIX):
                        if member.size > EXEMPT_MAX_BYTES:
                            offenders.append(
                                f"/{where} ({member.size} bytes, over the {EXEMPT_MAX_BYTES} byte limit "
                                f"for the site-packages exemption) in {layer}")
                        else:
                            exempted.append((f"/{where}", member.size))
                    else:
                        offenders.append(f"/{where} in {layer}")
    return len(layers), offenders, exempted


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fail if a docker-saved image has market data in any layer.")
    parser.add_argument("images", nargs="+", help="tarballs written by `docker save`")
    args = parser.parse_args(argv)
    status = 0
    for image in args.images:
        try:
            scanned, offenders, exempted = scan_image(image)
        except (OSError, tarfile.TarError, ValueError, KeyError, json.JSONDecodeError) as exc:
            print(f"check_image_no_data: {image}: cannot read image: {exc}", file=sys.stderr)
            return 2
        if scanned == 0:
            print(f"check_image_no_data: {image}: no layers found; refusing to call that clean", file=sys.stderr)
            status = max(status, 1)
            continue
        largest = max(exempted, key=lambda item: item[1]) if exempted else None
        summary = f"{scanned} layers scanned, {len(exempted)} files exempted under {EXEMPT_PREFIX}"
        if largest:
            summary += f" (largest: {largest[0]}, {largest[1]} bytes)"
        if offenders:
            print(f"check_image_no_data: {image}: market data found ({summary})", file=sys.stderr)
            for line in offenders:
                print(f"  - {line}", file=sys.stderr)
            status = max(status, 1)
        else:
            print(f"check_image_no_data: {image}: ok, {summary}")
    return status


if __name__ == "__main__":
    sys.exit(main())
