from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path

from organize_extracted import category_for


def load_manifests(extracted: Path) -> tuple[list[dict[str, object]], list[str]]:
    records: list[dict[str, object]] = []
    packages: list[str] = []
    for manifest_path in sorted(extracted.glob("*/manifest.json")):
        package = manifest_path.parent.name
        packages.append(package)
        report = json.loads(manifest_path.read_text(encoding="utf-8"))
        for item in report.get("resources", []):
            record = dict(item)
            record["package_dir"] = package
            records.append(record)
    return records, packages


def dat_audit(extracted: Path, organized: Path) -> dict[str, object]:
    records, packages = load_manifests(extracted)
    missing: list[str] = []
    size_mismatches: list[dict[str, object]] = []
    errors: list[str] = []
    extension_counts: Counter[str] = Counter()
    expected_source: set[Path] = set()
    expected_organized: set[Path] = set()

    for record in records:
        package = str(record["package_dir"])
        output = Path(str(record.get("output", record.get("name", ""))))
        category = category_for(output)
        source_path = extracted / package / output
        organized_path = organized / category / package / output
        expected_source.add(source_path)
        expected_organized.add(organized_path)
        extension_counts[output.suffix.lower() or "<none>"] += 1
        if record.get("error"):
            errors.append(f"{package}/{output}: {record['error']}")
        if not source_path.is_file():
            missing.append(f"source:{package}/{output}")
            continue
        expected_size = record.get("decoded_size")
        if isinstance(expected_size, int) and source_path.stat().st_size != expected_size:
            size_mismatches.append(
                {
                    "file": f"{package}/{output}",
                    "expected": expected_size,
                    "actual": source_path.stat().st_size,
                }
            )
        if not organized_path.is_file():
            missing.append(f"organized:{category}/{package}/{output}")

    actual_source = {
        path
        for package in packages
        for path in (extracted / package).rglob("*")
        if path.is_file() and path.name != "manifest.json"
    }
    source_extras = sorted(str(path.relative_to(extracted)) for path in actual_source - expected_source)
    return {
        "packages": packages,
        "manifest_records": len(records),
        "extension_counts": dict(sorted(extension_counts.items())),
        "missing": missing,
        "size_mismatches": size_mismatches,
        "manifest_errors": errors,
        "source_extras": source_extras,
    }


def load_dat_names(extracted: Path) -> set[str]:
    names: set[str] = set()
    for manifest_path in sorted(extracted.glob("*/manifest.json")):
        report = json.loads(manifest_path.read_text(encoding="utf-8"))
        for record in report.get("resources", []):
            name = record.get("name")
            if isinstance(name, str):
                names.add(f"data/{name}")
    return names


def exe_audit(manifest_path: Path, extracted: Path, workspace: Path) -> dict[str, object]:
    report = json.loads(manifest_path.read_text(encoding="utf-8"))
    exe_resources = set(report.get("resources", []))
    packages = set(report.get("packages", []))
    dat_names = load_dat_names(extracted)
    by_basename: dict[str, list[str]] = {}
    for name in dat_names:
        by_basename.setdefault(name.rsplit("/", 1)[-1], []).append(name)

    direct: set[str] = set()
    path_mapped: dict[str, str] = {}
    format_mapped: dict[str, str] = {}
    external: set[str] = set()
    unresolved: set[str] = set()
    for resource in exe_resources - packages:
        if resource in dat_names:
            direct.add(resource)
            continue
        basename = resource.rsplit("/", 1)[-1]
        candidates = by_basename.get(basename, [])
        if len(candidates) == 1:
            path_mapped[resource] = candidates[0]
            continue
        if Path(resource).suffix.lower() == ".png":
            candidates = by_basename.get(Path(resource).with_suffix(".dds").name, [])
            if len(candidates) == 1:
                format_mapped[resource] = candidates[0]
                continue
        if (workspace / Path(resource)).is_file():
            external.add(resource)
        else:
            unresolved.add(resource)

    return {
        "exe_resource_count": len(exe_resources),
        "exe_package_count": len(packages),
        "dat_resource_count": len(dat_names),
        "present_in_dat": sorted(direct),
        "path_mapped_to_dat": dict(sorted(path_mapped.items())),
        "format_mapped_to_dat": dict(sorted(format_mapped.items())),
        "external_present": sorted(external),
        "unresolved": sorted(unresolved),
        "extension_counts": dict(sorted(Counter(path.rsplit(".", 1)[-1] for path in exe_resources).items())),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Audit extracted DAT resources against th06nc.exe")
    parser.add_argument("--extracted", type=Path, default=Path("extracted"))
    parser.add_argument("--organized", type=Path, default=Path("extracted-organized"))
    parser.add_argument("--exe-manifest", type=Path, default=Path("resource-manifest.json"))
    parser.add_argument("--output", type=Path, default=Path("resource-audit.json"))
    args = parser.parse_args()
    result = {
        "dat": dat_audit(args.extracted, args.organized),
        "exe": exe_audit(args.exe_manifest, args.extracted, Path(".")),
    }
    result["status"] = "ok" if not (
        result["dat"]["missing"]
        or result["dat"]["size_mismatches"]
        or result["dat"]["manifest_errors"]
        or result["exe"]["unresolved"]
    ) else "issues"
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()