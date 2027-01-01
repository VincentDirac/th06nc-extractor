"""Audit extracted resources against DAT manifests and the EXE manifest."""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any

# Paths embedded in th06nc.exe that do not correspond to any DAT entry or
# external file in either known game version; they are harmless leftovers.
LEGACY_EXE_PATHS = frozenset({"data/etama.anm"})


def _manifest_reports(manifests_dir: Path) -> list[tuple[str, dict[str, Any]]]:
    reports: list[tuple[str, dict[str, Any]]] = []
    if not manifests_dir.is_dir():
        return reports
    for manifest_path in sorted(manifests_dir.glob("*.json")):
        try:
            report = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            report = {
                "package": manifest_path.stem,
                "resources": [],
                "_invalid": f"JSON 解析失败: {error}",
            }
        package = str(report.get("package", manifest_path.stem))
        reports.append((package, report))
    return reports


def _relative_path(value: str) -> Path:
    return Path(*PurePosixPath(value.replace("\\", "/")).parts)


def dat_audit(resources_dir: Path, manifests_dir: Path) -> dict[str, object]:
    reports = _manifest_reports(manifests_dir)
    packages: list[str] = []
    records: list[dict[str, Any]] = []
    for package, report in reports:
        packages.append(package)
        for item in report.get("resources", []):
            record = dict(item)
            record["package_dir"] = package
            records.append(record)

    missing: list[str] = []
    size_mismatches: list[dict[str, object]] = []
    errors: list[str] = []
    extension_counts: Counter[str] = Counter()
    expected_source: set[Path] = set()
    selected_records = 0

    for package, report in reports:
        if report.get("_invalid"):
            errors.append(f"{package}/manifest.json: {report['_invalid']}")

    for record in records:
        package = str(record["package_dir"])
        if record.get("selected", True) is False:
            # Catalog-only entry (excluded by package/resource filter).
            continue
        selected_records += 1
        output_value = record.get("output")
        if not isinstance(output_value, str) or not output_value:
            errors.append(f"{package}/{record.get('name', '?')}: 清单缺少输出路径")
            continue
        output = _relative_path(output_value)
        expected_source.add(output)
        extension_counts[output.suffix.lower() or "<none>"] += 1
        if record.get("error"):
            errors.append(f"{package}/{output.as_posix()}: {record['error']}")
        source_path = resources_dir / output
        if not source_path.is_file():
            missing.append(output.as_posix())
            continue
        expected_size = record.get("decoded_size")
        if isinstance(expected_size, int) and source_path.stat().st_size != expected_size:
            size_mismatches.append(
                {
                    "file": output.as_posix(),
                    "expected": expected_size,
                    "actual": source_path.stat().st_size,
                }
            )

    actual_source: set[Path] = set()
    if resources_dir.is_dir():
        actual_source = {
            path.relative_to(resources_dir)
            for path in resources_dir.rglob("*")
            if path.is_file()
        }
    unexpected = sorted(
        path.as_posix() for path in actual_source - expected_source
    )
    return {
        "packages": packages,
        "manifest_records": len(records),
        "selected_records": selected_records,
        "extension_counts": dict(sorted(extension_counts.items())),
        "missing": sorted(missing),
        "size_mismatches": size_mismatches,
        "manifest_errors": errors,
        "unexpected_files": unexpected,
    }


def dat_resource_names(manifests_dir: Path) -> set[str]:
    names: set[str] = set()
    for _, report in _manifest_reports(manifests_dir):
        for record in report.get("resources", []):
            name = record.get("name")
            if isinstance(name, str):
                names.add(f"data/{name.replace(chr(92), '/').lstrip('/')}")
    return names


def exe_audit(
    exe_manifest: Path | None, manifests_dir: Path, game_dir: Path
) -> dict[str, object]:
    if exe_manifest is None or not exe_manifest.is_file():
        return {"collected": False, "unresolved": [], "legacy_unresolved": []}
    report = json.loads(exe_manifest.read_text(encoding="utf-8"))
    exe_resources = set(report.get("resources", []))
    packages = set(report.get("packages", []))
    dat_names = dat_resource_names(manifests_dir)
    by_basename: dict[str, list[str]] = {}
    for name in dat_names:
        by_basename.setdefault(name.rsplit("/", 1)[-1], []).append(name)

    direct: set[str] = set()
    path_mapped: dict[str, str] = {}
    format_mapped: dict[str, str] = {}
    external: set[str] = set()
    unresolved: set[str] = set()
    legacy_unresolved: set[str] = set()
    for resource in sorted(exe_resources - packages):
        if resource in dat_names:
            direct.add(resource)
            continue
        basename = resource.rsplit("/", 1)[-1]
        candidates = by_basename.get(basename, [])
        if len(candidates) == 1:
            path_mapped[resource] = candidates[0]
            continue
        if Path(resource).suffix.lower() == ".png":
            dds_name = Path(resource).with_suffix(".dds").name
            candidates = by_basename.get(dds_name, [])
            if len(candidates) == 1:
                format_mapped[resource] = candidates[0]
                continue
        if (game_dir / _relative_path(resource)).is_file():
            external.add(resource)
        elif resource in LEGACY_EXE_PATHS:
            legacy_unresolved.add(resource)
        else:
            unresolved.add(resource)

    return {
        "collected": True,
        "exe_resource_count": len(exe_resources),
        "exe_package_count": len(packages),
        "dat_resource_count": len(dat_names),
        "present_in_dat": sorted(direct),
        "path_mapped_to_dat": dict(sorted(path_mapped.items())),
        "format_mapped_to_dat": dict(sorted(format_mapped.items())),
        "external_present": sorted(external),
        "unresolved": sorted(unresolved),
        "legacy_unresolved": sorted(legacy_unresolved),
        "extension_counts": dict(
            sorted(
                Counter(path.rsplit(".", 1)[-1] for path in exe_resources).items()
            )
        ),
    }


def run_audit(
    resources_dir: Path,
    manifests_dir: Path,
    game_dir: Path,
    exe_manifest: Path | None = None,
) -> dict[str, object]:
    dat = dat_audit(resources_dir, manifests_dir)
    exe = exe_audit(exe_manifest, manifests_dir, game_dir)
    problems = (
        bool(dat["missing"])
        or bool(dat["size_mismatches"])
        or bool(dat["manifest_errors"])
        or bool(dat["unexpected_files"])
        or bool(exe.get("unresolved"))
    )
    return {
        "status": "issues" if problems else "ok",
        "dat": dat,
        "exe": exe,
    }
