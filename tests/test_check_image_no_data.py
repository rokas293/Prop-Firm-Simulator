"""scripts/check_image_no_data.py: the layer scan that proves the container images carry no market data."""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import sys
import tarfile

import pytest

from propbt.config import PROJECT_ROOT

SCRIPT = PROJECT_ROOT / "scripts" / "check_image_no_data.py"
spec = importlib.util.spec_from_file_location("check_image_no_data", SCRIPT)
scan = importlib.util.module_from_spec(spec)
sys.modules["check_image_no_data"] = scan
spec.loader.exec_module(scan)

VENV = "opt/venv/lib/python3.11/site-packages"
MB = 1024 * 1024


def _layer(files: dict[str, bytes | int]) -> bytes:
    """An uncompressed layer tar. An int value means that many zero bytes."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, content in files.items():
            data = bytes(content) if isinstance(content, int) else content
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _add(tar: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(data)
    tar.addfile(info, io.BytesIO(data))


def _legacy_image(path, layers: list[dict]) -> None:
    """`docker save` legacy layout: manifest.json + <id>/layer.tar."""
    with tarfile.open(path, "w") as tar:
        names = []
        for i, files in enumerate(layers):
            name = f"layer{i}/layer.tar"
            _add(tar, name, _layer(files))
            names.append(name)
        _add(tar, "manifest.json", json.dumps([{"Config": "c.json", "Layers": names}]).encode())


def _oci_image(path, layers: list[dict]) -> None:
    """OCI layout: index.json -> manifest blob -> layer blobs (no manifest.json)."""
    with tarfile.open(path, "w") as tar:
        descriptors = []
        for files in layers:
            data = _layer(files)
            digest = hashlib.sha256(data).hexdigest()
            _add(tar, f"blobs/sha256/{digest}", data)
            descriptors.append({"mediaType": "application/vnd.oci.image.layer.v1.tar", "digest": f"sha256:{digest}",
                                "size": len(data)})
        manifest = json.dumps({"schemaVersion": 2, "layers": descriptors}).encode()
        mdigest = hashlib.sha256(manifest).hexdigest()
        _add(tar, f"blobs/sha256/{mdigest}", manifest)
        index = {"schemaVersion": 2, "manifests": [
            {"mediaType": "application/vnd.oci.image.manifest.v1+json", "digest": f"sha256:{mdigest}",
             "size": len(manifest)}]}
        _add(tar, "index.json", json.dumps(index).encode())


BUILDERS = pytest.mark.parametrize("build", [_legacy_image, _oci_image], ids=["legacy", "oci"])


@BUILDERS
def test_clean_image_passes(tmp_path, build):
    build(tmp_path / "i.tar", [{"app/main.py": b"x"}, {"app/other.json": b"{}"}])
    scanned, offenders, exempted = scan.scan_image(str(tmp_path / "i.tar"))
    assert (scanned, offenders, exempted) == (2, [], [])


@BUILDERS
@pytest.mark.parametrize("name", ["data/MNQ_1m.parquet", "app/news_events.csv", "x/y.DBN", "tmp/Upper.CSV", "app/tv_export.XLSX", "x/MNQU1.dbn.zst"])
def test_data_file_outside_the_venv_is_an_offender(tmp_path, build, name):
    build(tmp_path / "i.tar", [{"app/main.py": b"x"}, {name: b"rows"}])
    _, offenders, exempted = scan.scan_image(str(tmp_path / "i.tar"))
    assert len(offenders) == 1 and name in offenders[0]
    assert exempted == []


@BUILDERS
def test_offender_in_an_earlier_layer_is_found_even_if_a_later_layer_deletes_it(tmp_path, build):
    build(tmp_path / "i.tar", [{"data/MNQ_1m.parquet": b"rows"}, {"data/.wh.MNQ_1m.parquet": b""}])
    _, offenders, _ = scan.scan_image(str(tmp_path / "i.tar"))
    assert len(offenders) == 1   # the data layer; the whiteout marker itself is not a data file


@BUILDERS
def test_exact_venv_path_is_exempt_and_counted(tmp_path, build):
    files = {f"{VENV}/numpy/tests/data/a.csv": b"1,2", f"{VENV}/pyarrow/tests/b.parquet": 2048}
    build(tmp_path / "i.tar", [files])
    scanned, offenders, exempted = scan.scan_image(str(tmp_path / "i.tar"))
    assert scanned == 1 and offenders == []
    assert sorted(exempted) == [(f"/{VENV}/numpy/tests/data/a.csv", 3), (f"/{VENV}/pyarrow/tests/b.parquet", 2048)]


@pytest.mark.parametrize("name", [
    "app/site-packages/evil/MNQ_1m.parquet",              # a "site-packages/" substring is not the venv
    "usr/lib/python3.11/site-packages/x/data.csv",        # a different site-packages tree
    "opt/venv/lib/python3.12/site-packages/x/data.csv",   # a different Python version
    "opt/venv2/lib/python3.11/site-packages/x/data.csv",  # a different venv
    "data/opt/venv/lib/python3.11/site-packages/x.csv",   # the venv path nested under another root
    f"{VENV}/../../../../app/MNQ_1m.parquet",             # a ".." escape out of the exempt tree
])
def test_lookalike_site_packages_paths_are_not_exempt(tmp_path, name):
    _legacy_image(tmp_path / "i.tar", [{name: b"rows"}])
    _, offenders, exempted = scan.scan_image(str(tmp_path / "i.tar"))
    assert len(offenders) == 1 and exempted == []


def test_leading_dot_slash_and_slash_on_the_venv_path_are_still_exempt(tmp_path):
    _legacy_image(tmp_path / "i.tar", [{f"./{VENV}/a.csv": b"1", f"/{VENV}/b.csv": b"2"}])
    _, offenders, exempted = scan.scan_image(str(tmp_path / "i.tar"))
    assert offenders == [] and len(exempted) == 2


@BUILDERS
def test_exempt_file_over_one_mb_fails(tmp_path, build):
    build(tmp_path / "i.tar", [{f"{VENV}/big/huge.parquet": MB + 1}])
    _, offenders, exempted = scan.scan_image(str(tmp_path / "i.tar"))
    assert exempted == []
    assert len(offenders) == 1 and "huge.parquet" in offenders[0] and "limit" in offenders[0]


def test_exempt_file_of_exactly_one_mb_passes(tmp_path):
    _legacy_image(tmp_path / "i.tar", [{f"{VENV}/ok/edge.csv": MB}])
    _, offenders, exempted = scan.scan_image(str(tmp_path / "i.tar"))
    assert offenders == [] and exempted == [(f"/{VENV}/ok/edge.csv", MB)]


def test_no_layers_is_a_failure(tmp_path, capsys):
    with tarfile.open(tmp_path / "i.tar", "w") as tar:
        _add(tar, "manifest.json", b"[]")
    assert scan.main([str(tmp_path / "i.tar")]) == 1
    assert "no layers" in capsys.readouterr().err


def test_unreadable_tar_is_an_error_not_a_pass(tmp_path):
    (tmp_path / "i.tar").write_bytes(b"this is not a tar")
    assert scan.main([str(tmp_path / "i.tar")]) == 2


def test_main_prints_exempted_count_and_the_largest_file(tmp_path, capsys):
    files = {f"{VENV}/a/small.csv": 10, f"{VENV}/b/larger.parquet": 5000, f"{VENV}/c/mid.csv": 300}
    _legacy_image(tmp_path / "i.tar", [files])
    assert scan.main([str(tmp_path / "i.tar")]) == 0
    out = capsys.readouterr().out
    assert "3 files exempted" in out
    assert f"largest: /{VENV}/b/larger.parquet, 5000 bytes" in out


def test_main_exit_1_and_lists_offenders(tmp_path, capsys):
    _legacy_image(tmp_path / "i.tar", [{"data/MES_1m.parquet": b"rows"}])
    assert scan.main([str(tmp_path / "i.tar")]) == 1
    assert "/data/MES_1m.parquet" in capsys.readouterr().err


def test_main_checks_every_image_given(tmp_path):
    _legacy_image(tmp_path / "ok.tar", [{"app/main.py": b"x"}])
    _legacy_image(tmp_path / "bad.tar", [{"data/x.csv": b"x"}])
    assert scan.main([str(tmp_path / "ok.tar"), str(tmp_path / "bad.tar")]) == 1
