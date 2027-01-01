from __future__ import annotations

import json

from th06nc_extractor.audit import exe_audit, run_audit


def _write_exe_manifest(path, resources):
    path.write_text(
        json.dumps(
            {
                "resources": resources,
                "packages": ["data/th06CM.dat"],
            }
        ),
        encoding="utf-8",
    )


def test_exe_audit_known_legacy_path_is_not_an_error(tmp_path):
    exe_manifest = tmp_path / "exe-resources.json"
    _write_exe_manifest(
        exe_manifest,
        ["data/th06CM.dat", "data/etama.anm", "data/missing.anm"],
    )
    result = exe_audit(exe_manifest, tmp_path / "manifests", tmp_path / "game")
    assert result["legacy_unresolved"] == ["data/etama.anm"]
    assert result["unresolved"] == ["data/missing.anm"]


def test_run_audit_ignores_known_legacy_only(tmp_path):
    exe_manifest = tmp_path / "exe-resources.json"
    _write_exe_manifest(exe_manifest, ["data/th06CM.dat", "data/etama.anm"])
    resources = tmp_path / "resources"
    resources.mkdir()
    manifests = tmp_path / "manifests"
    manifests.mkdir()
    result = run_audit(resources, manifests, tmp_path / "game", exe_manifest)
    assert result["status"] == "ok"
    assert result["exe"]["legacy_unresolved"] == ["data/etama.anm"]
    assert result["exe"]["unresolved"] == []

    _write_exe_manifest(exe_manifest, ["data/th06CM.dat", "data/really_missing.anm"])
    result = run_audit(resources, manifests, tmp_path / "game", exe_manifest)
    assert result["status"] == "issues"
    assert result["exe"]["unresolved"] == ["data/really_missing.anm"]
