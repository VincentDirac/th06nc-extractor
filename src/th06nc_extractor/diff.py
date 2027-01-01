"""Disk-light comparison of two game versions.

Resources are read and hashed straight from the PKGL archives in memory, so
comparing two versions does not require unpacking either one to disk.  Only
when ``--extract-changed`` is requested are new/changed files written out.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import Callable, Iterable
from functools import lru_cache
from pathlib import Path
from typing import Any

from .discovery import EDITION_CLASSIC, discover_game
from .errors import Th06Error
from .msgpack_codec import decode_bytes as decode_msgpack_bytes
from .pkgl import (
    PkglRecord,
    read_package,
    read_package_index,
    read_resource,
    safe_name,
    unpack_resource,
    xor_decode,
)
from .resources import resource_selected
from .textures import convert_dds

ProgressCallback = Callable[[str], None]


def _decode_record(raw: bytes, record: PkglRecord) -> bytes:
    offset = int(record["offset"])
    size = int(record["size"])
    end = offset + size
    if offset < 0 or size < 0 or end > len(raw):
        raise ValueError("数据超出资源包范围")
    decoded = xor_decode(raw[offset:end], int(record["seed"]))
    return unpack_resource(decoded, int(record["field_06"]))


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _file_status(
    old_path: Path | None, new_path: Path | None, metadata_only: bool
) -> dict[str, Any]:
    if old_path is None and new_path is None:
        return {
            "status": "missing",
            "old_size": None,
            "new_size": None,
            "old_sha256": None,
            "new_sha256": None,
        }
    if old_path is None:
        size = new_path.stat().st_size if new_path else 0
        return {
            "status": "added",
            "old_size": None,
            "new_size": size,
            "old_sha256": None,
            "new_sha256": None,
        }
    if new_path is None:
        return {
            "status": "removed",
            "old_size": old_path.stat().st_size,
            "new_size": None,
            "old_sha256": None,
            "new_sha256": None,
        }
    old_size = old_path.stat().st_size
    new_size = new_path.stat().st_size
    if metadata_only:
        return {
            "status": "same_size" if old_size == new_size else "changed",
            "old_size": old_size,
            "new_size": new_size,
            "old_sha256": None,
            "new_sha256": None,
        }
    old_hash = _sha256_file(old_path)
    new_hash = _sha256_file(new_path)
    return {
        "status": "same" if old_hash == new_hash else "changed",
        "old_size": old_size,
        "new_size": new_size,
        "old_sha256": old_hash,
        "new_sha256": new_hash,
    }


def _localization_map(data: object) -> dict[str, dict[str, str]] | None:
    """Return ``{key: {language: text}}`` when *data* looks like localization."""
    if not isinstance(data, dict) or not data:
        return None
    result: dict[str, dict[str, str]] = {}
    for key, value in data.items():
        if not isinstance(value, dict):
            return None
        languages: dict[str, str] = {}
        for language, text in value.items():
            if not isinstance(text, str):
                return None
            languages[str(language)] = text
        result[str(key)] = languages
    return result


def _diff_localization_maps(
    old_map: dict[str, dict[str, str]], new_map: dict[str, dict[str, str]]
) -> dict[str, Any]:
    old_keys = set(old_map)
    new_keys = set(new_map)
    added_keys = sorted(new_keys - old_keys)
    removed_keys = sorted(old_keys - new_keys)
    changed_keys: list[dict[str, Any]] = []
    cells_changed = 0
    for key in sorted(old_keys & new_keys):
        old_langs = old_map[key]
        new_langs = new_map[key]
        language_changes: dict[str, dict[str, str | None]] = {}
        for language in sorted(set(old_langs) | set(new_langs)):
            if old_langs.get(language) != new_langs.get(language):
                language_changes[language] = {
                    "old": old_langs.get(language),
                    "new": new_langs.get(language),
                }
        if language_changes:
            changed_keys.append({"key": key, "languages": language_changes})
            cells_changed += len(language_changes)
    return {
        "counts": {
            "keys_added": len(added_keys),
            "keys_removed": len(removed_keys),
            "keys_changed": len(changed_keys),
            "cells_changed": cells_changed,
        },
        "keys_added": added_keys,
        "keys_removed": removed_keys,
        "keys_changed": changed_keys,
        "added_values": {key: new_map[key] for key in added_keys},
        "removed_values": {key: old_map[key] for key in removed_keys},
    }


def _diff_translation_bytes(
    old_bytes: bytes, new_bytes: bytes, source_name: str
) -> dict[str, Any] | None:
    try:
        old_obj = decode_msgpack_bytes(old_bytes, source_name)
        new_obj = decode_msgpack_bytes(new_bytes, source_name)
    except Exception:  # noqa: BLE001 - non-msgpack or corrupted resource
        return None
    old_map = _localization_map(old_obj)
    new_map = _localization_map(new_obj)
    if old_map is None or new_map is None:
        return None
    return _diff_localization_maps(old_map, new_map)


@lru_cache(maxsize=32)
def _cached_package_index(
    package_path: str, _mtime_ns: int, _size: int
) -> tuple[int, tuple[PkglRecord, ...]]:
    seed, records = read_package_index(Path(package_path))
    return seed, tuple(records)


def load_package_resource(
    game_dir: Path | str,
    package_file: str | None,
    resource_name: str,
    *,
    executable: str = "th06nc.exe",
    data_subdir: str = "data",
) -> bytes | None:
    """Decode one resource from a game's PKGL package on demand.

    Used by the GUI diff viewer to compare a selected resource without
    re-running the full comparison or extracting anything to disk.  Only the
    package index and the requested resource's bytes are read; the parsed
    index is cached per package file so clicking through resources does not
    re-read multi-hundred-megabyte DAT files.
    """
    if not package_file:
        return None
    files = discover_game(game_dir, executable=executable, data_subdir=data_subdir)
    if files.data_dir is None:
        return None
    package_path = files.data_dir / package_file
    if not package_path.is_file():
        target = package_file.casefold()
        for candidate in files.packages:
            if candidate.name.casefold() == target:
                package_path = candidate
                break
        else:
            return None
    stat = package_path.stat()
    _seed, records = _cached_package_index(
        str(package_path), stat.st_mtime_ns, stat.st_size
    )
    wanted = resource_name.casefold()
    for record in records:
        if str(record["name"]).casefold() == wanted:
            return read_resource(package_path, record, file_size=stat.st_size)
    return None


def _extract_payload(
    extract_root: Path,
    package_name: str,
    resource_name: str,
    payload: bytes,
    convert_png: bool,
) -> list[str]:
    destination = extract_root / package_name / safe_name(resource_name, "resource.bin")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(payload)
    written = [destination.relative_to(extract_root).as_posix()]
    if convert_png and destination.suffix.lower() == ".dds":
        png = destination.with_suffix(".png")
        result = convert_dds(destination, png)
        if result.ok:
            written.append(png.relative_to(extract_root).as_posix())
    return written


def _copy_loose(source: Path, extract_dir: Path, relative: Path) -> str:
    destination = extract_dir / "loose" / relative
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)
    return destination.relative_to(extract_dir).as_posix()


def _compare_loose_files(
    old_data: Path | None,
    new_data: Path | None,
    *,
    metadata_only: bool,
    include_patterns: Iterable[str],
    extract_dir: Path | None,
    progress: ProgressCallback | None,
) -> list[dict[str, Any]]:
    patterns = list(include_patterns)

    def scan(root: Path | None) -> dict[str, Path]:
        if root is None or not root.is_dir():
            return {}
        found: dict[str, Path] = {}
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix.lower() == ".dat":
                continue
            relative = path.relative_to(root)
            name = relative.as_posix()
            if patterns and not resource_selected(name, patterns):
                continue
            found[name] = path
        return found

    if progress is not None:
        progress("比较外部文件")
    old_files = scan(old_data)
    new_files = scan(new_data)
    results: list[dict[str, Any]] = []
    for name in sorted(set(old_files) | set(new_files), key=str.casefold):
        old_path = old_files.get(name)
        new_path = new_files.get(name)
        item = _file_status(old_path, new_path, metadata_only)
        item["path"] = name
        if (
            extract_dir is not None
            and new_path is not None
            and item["status"] in {"added", "changed"}
        ):
            item["extracted"] = _copy_loose(new_path, extract_dir, Path(name))
        results.append(item)
    return results


def _count_statuses(items: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {
        "added": 0,
        "removed": 0,
        "changed": 0,
        "same": 0,
        "same_size": 0,
        "error": 0,
    }
    for item in items:
        status = str(item.get("status", "error"))
        counts[status] = counts.get(status, 0) + 1
    return counts


def compare_games(
    old_game_dir: Path | str,
    new_game_dir: Path | str,
    *,
    executable: str = "th06nc.exe",
    data_subdir: str = "data",
    include_patterns: Iterable[str] = (),
    packages: Iterable[str] = (),
    metadata_only: bool = False,
    extract_dir: Path | str | None = None,
    convert_png: bool = False,
    progress: ProgressCallback | None = None,
) -> dict[str, Any]:
    """Compare two game directories without unpacking DAT archives to disk.

    With ``metadata_only=False`` (default), each common resource is decoded in
    memory and compared by SHA-256.  MessagePack localization tables get an
    additional per-key / per-language diff.  ``extract_dir`` writes only
    added/changed resources from the *new* side (packages under
    ``<extract_dir>/<package>/``, loose files under ``<extract_dir>/loose/``).
    With ``convert_png=True``, extracted ``.dds`` files also get a ``.png``
    sibling decoded natively.
    """
    patterns = [item.strip() for item in include_patterns if item.strip()]
    requested_packages = {
        item.strip().lower().removesuffix(".dat")
        for item in packages
        if item.strip()
    }
    extract_root = Path(extract_dir).expanduser().resolve() if extract_dir else None

    old_files = discover_game(old_game_dir, executable=executable, data_subdir=data_subdir)
    new_files = discover_game(new_game_dir, executable=executable, data_subdir=data_subdir)
    if not old_files.game_dir.is_dir():
        raise Th06Error(f"旧版本游戏目录不存在：{old_files.game_dir}")
    if not new_files.game_dir.is_dir():
        raise Th06Error(f"新版本游戏目录不存在：{new_files.game_dir}")

    old_packages = {path.stem.casefold(): path for path in old_files.packages}
    new_packages = {path.stem.casefold(): path for path in new_files.packages}
    package_names = sorted(set(old_packages) | set(new_packages), key=str.casefold)
    if requested_packages:
        package_names = [name for name in package_names if name in requested_packages]

    warnings: list[str] = []
    package_reports: list[dict[str, Any]] = []
    translation_diffs: list[dict[str, Any]] = []
    total_extracted_files = 0
    total_extracted_resources = 0

    def record_translation_diff(
        package_name: str, resource_name: str, old_bytes: bytes, new_bytes: bytes
    ) -> None:
        diff = _diff_translation_bytes(old_bytes, new_bytes, resource_name)
        if diff is None:
            return
        counts: dict[str, int] = diff["counts"]
        if not any(counts.values()):
            return
        diff["package"] = package_name
        diff["name"] = resource_name
        diff["resource"] = f"{package_name}/{resource_name}"
        translation_diffs.append(diff)

    for package_index, folded in enumerate(package_names, start=1):
        old_path = old_packages.get(folded)
        new_path = new_packages.get(folded)
        package_path = old_path or new_path
        assert package_path is not None
        display_name = package_path.stem
        if progress is not None:
            progress(f"[{package_index}/{len(package_names)}] 比较资源包 {display_name}")

        old_raw: bytes | None = None
        new_raw: bytes | None = None
        old_records: dict[str, PkglRecord] = {}
        new_records: dict[str, PkglRecord] = {}
        if old_path is not None:
            old_raw, _seed, _index_size, records = read_package(old_path)
            old_records = {
                str(record["name"]): record
                for record in records
                if not patterns or resource_selected(str(record["name"]), patterns)
            }
        if new_path is not None:
            new_raw, _seed, _index_size, records = read_package(new_path)
            new_records = {
                str(record["name"]): record
                for record in records
                if not patterns or resource_selected(str(record["name"]), patterns)
            }

        resource_results: list[dict[str, Any]] = []
        for name in sorted(set(old_records) | set(new_records), key=str.casefold):
            old_record = old_records.get(name)
            new_record = new_records.get(name)
            old_size = int(old_record["field_06"]) if old_record is not None else None
            new_size = int(new_record["field_06"]) if new_record is not None else None
            item: dict[str, Any] = {
                "name": name,
                "old_size": old_size,
                "new_size": new_size,
                "old_sha256": None,
                "new_sha256": None,
            }
            extracted_paths: list[str] = []
            can_decode_new = (
                extract_root is not None
                and new_raw is not None
                and new_record is not None
            )
            is_msgpack = name.lower().endswith(".msgpack")

            if old_record is None:
                item["status"] = "added"
                if can_decode_new:
                    assert extract_root is not None
                    assert new_raw is not None and new_record is not None
                    try:
                        payload = _decode_record(new_raw, new_record)
                    except Exception as error:  # noqa: BLE001
                        item["status"] = "error"
                        item["error"] = f"{type(error).__name__}: {error}"
                    else:
                        extracted_paths = _extract_payload(
                            extract_root, display_name, name, payload, convert_png
                        )
            elif new_record is None:
                item["status"] = "removed"
            elif metadata_only:
                item["status"] = "same_size" if old_size == new_size else "changed"
                if old_size != new_size and can_decode_new:
                    assert extract_root is not None
                    assert new_raw is not None and new_record is not None
                    try:
                        payload = _decode_record(new_raw, new_record)
                    except Exception as error:  # noqa: BLE001
                        item["status"] = "error"
                        item["error"] = f"{type(error).__name__}: {error}"
                    else:
                        extracted_paths = _extract_payload(
                            extract_root, display_name, name, payload, convert_png
                        )
            elif old_raw is None or new_raw is None:
                item["status"] = "error"
                item["error"] = "资源包内容缺失"
            elif old_size != new_size:
                item["status"] = "changed"
                if is_msgpack:
                    try:
                        old_bytes = _decode_record(old_raw, old_record)
                        new_bytes = _decode_record(new_raw, new_record)
                    except Exception:  # noqa: BLE001, S110 - reported via extraction below
                        pass
                    else:
                        record_translation_diff(display_name, name, old_bytes, new_bytes)
                if can_decode_new:
                    assert extract_root is not None
                    assert new_raw is not None and new_record is not None
                    try:
                        payload = _decode_record(new_raw, new_record)
                    except Exception as error:  # noqa: BLE001
                        item["status"] = "error"
                        item["error"] = f"{type(error).__name__}: {error}"
                    else:
                        extracted_paths = _extract_payload(
                            extract_root, display_name, name, payload, convert_png
                        )
            else:
                try:
                    old_decoded = _decode_record(old_raw, old_record)
                    new_decoded = _decode_record(new_raw, new_record)
                except Exception as error:  # noqa: BLE001
                    item["status"] = "error"
                    item["error"] = f"{type(error).__name__}: {error}"
                else:
                    old_hash = _sha256(old_decoded)
                    new_hash = _sha256(new_decoded)
                    item["old_sha256"] = old_hash
                    item["new_sha256"] = new_hash
                    if old_hash == new_hash:
                        item["status"] = "same"
                    else:
                        item["status"] = "changed"
                        if is_msgpack:
                            record_translation_diff(
                                display_name, name, old_decoded, new_decoded
                            )
                        if extract_root is not None:
                            extracted_paths = _extract_payload(
                                extract_root, display_name, name, new_decoded, convert_png
                            )

            if extracted_paths:
                item["extracted"] = extracted_paths
                total_extracted_resources += 1
                total_extracted_files += len(extracted_paths)
            resource_results.append(item)

        counts = _count_statuses(resource_results)
        if old_path is None:
            package_status = "added"
        elif new_path is None:
            package_status = "removed"
        elif any(counts[key] for key in ("added", "removed", "changed", "error")):
            package_status = "changed"
        else:
            package_status = "unchanged"
        package_reports.append(
            {
                "package": display_name,
                "status": package_status,
                "old_file": old_path.name if old_path else None,
                "new_file": new_path.name if new_path else None,
                "counts": counts,
                "resources": resource_results,
            }
        )
        # Let the previous package buffers be reclaimed before the next pair.
        del old_raw, new_raw, old_records, new_records

    # 原典的 PKGL 直接放在游戏根目录，根目录可能混有已手动解包的杂项文件；
    # 版本对比不把这些松散的调试产物当成“外部文件”来比较。
    loose_results = _compare_loose_files(
        None if old_files.edition == EDITION_CLASSIC else old_files.data_dir,
        None if new_files.edition == EDITION_CLASSIC else new_files.data_dir,
        metadata_only=metadata_only,
        include_patterns=patterns,
        extract_dir=extract_root,
        progress=progress,
    )
    loose_extracted = sum(1 for item in loose_results if item.get("extracted"))
    total_extracted_resources += loose_extracted
    total_extracted_files += loose_extracted

    old_exe = old_files.exe_path
    new_exe = new_files.exe_path
    executable_report = _file_status(old_exe, new_exe, metadata_only)
    executable_report["old_path"] = str(old_exe) if old_exe else None
    executable_report["new_path"] = str(new_exe) if new_exe else None

    translation_report_path: str | None = None
    if extract_root is not None and translation_diffs:
        report_file = extract_root / "translation-diff.json"
        report_file.parent.mkdir(parents=True, exist_ok=True)
        report_file.write_text(
            json.dumps(
                {"format": "th06nc-translation-diff-v1", "files": translation_diffs},
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
            newline="\n",
        )
        translation_report_path = str(report_file)

    if old_files.warnings:
        warnings.extend(f"旧版本: {item}" for item in old_files.warnings)
    if new_files.warnings:
        warnings.extend(f"新版本: {item}" for item in new_files.warnings)
    if requested_packages:
        found = {item["package"].casefold() for item in package_reports}
        missing = sorted(requested_packages - found)
        if missing:
            warnings.append("未找到指定资源包: " + ", ".join(missing))

    summary = {
        "packages_added": sum(1 for item in package_reports if item["status"] == "added"),
        "packages_removed": sum(1 for item in package_reports if item["status"] == "removed"),
        "packages_changed": sum(1 for item in package_reports if item["status"] == "changed"),
        "packages_unchanged": sum(1 for item in package_reports if item["status"] == "unchanged"),
        "resources_added": sum(int(item["counts"]["added"]) for item in package_reports),
        "resources_removed": sum(int(item["counts"]["removed"]) for item in package_reports),
        "resources_changed": sum(int(item["counts"]["changed"]) for item in package_reports),
        "resources_same": sum(int(item["counts"]["same"]) for item in package_reports),
        "resources_same_size": sum(int(item["counts"]["same_size"]) for item in package_reports),
        "resource_errors": sum(int(item["counts"]["error"]) for item in package_reports),
        "loose_added": sum(1 for item in loose_results if item["status"] == "added"),
        "loose_removed": sum(1 for item in loose_results if item["status"] == "removed"),
        "loose_changed": sum(1 for item in loose_results if item["status"] == "changed"),
        "loose_same": sum(1 for item in loose_results if item["status"] == "same"),
        "loose_same_size": sum(1 for item in loose_results if item["status"] == "same_size"),
        "executable_status": executable_report["status"],
        "extracted_files": total_extracted_files,
        "extracted_resources": total_extracted_resources,
        "translation_keys_added": sum(int(item["counts"]["keys_added"]) for item in translation_diffs),
        "translation_keys_removed": sum(int(item["counts"]["keys_removed"]) for item in translation_diffs),
        "translation_keys_changed": sum(int(item["counts"]["keys_changed"]) for item in translation_diffs),
        "translation_cells_changed": sum(int(item["counts"]["cells_changed"]) for item in translation_diffs),
    }
    return {
        "format": "th06nc-diff-v1",
        "mode": "metadata" if metadata_only else "content",
        "old": old_files.to_dict(),
        "new": new_files.to_dict(),
        "summary": summary,
        "packages": package_reports,
        "loose_files": loose_results,
        "executable": executable_report,
        "translation_diff": translation_diffs,
        "translation_report": translation_report_path,
        "warnings": warnings,
    }


def _format_size(value: object) -> str:
    if not isinstance(value, int):
        return "-"
    if value < 1024:
        return f"{value} B"
    if value < 1024 * 1024:
        return f"{value / 1024:.1f} KiB"
    return f"{value / (1024 * 1024):.2f} MiB"


def format_diff_summary(report: dict[str, Any], *, limit: int = 30) -> str:
    """Human-readable short summary of a diff report."""
    summary: dict[str, Any] = report["summary"]
    mode = "仅元数据（大小）" if report.get("mode") == "metadata" else "内容 SHA-256"
    old = report.get("old", {})
    new = report.get("new", {})
    lines = [
        f"版本对比（{mode}）",
        f"旧版本：{old.get('game_dir', '')}",
        f"新版本：{new.get('game_dir', '')}",
        "",
        "总览：",
        (
            f"  资源包：新增 {summary['packages_added']}，移除 {summary['packages_removed']}，"
            f"变化 {summary['packages_changed']}，未变 {summary['packages_unchanged']}"
        ),
        f"  资源：新增 {summary['resources_added']}，移除 {summary['resources_removed']}，"
        f"变化 {summary['resources_changed']}，相同 {summary['resources_same']}"
        + (
            f"，仅大小相同 {summary['resources_same_size']}"
            if report.get("mode") == "metadata"
            else ""
        )
        + (f"，错误 {summary['resource_errors']}" if summary["resource_errors"] else ""),
        f"  外部文件：新增 {summary['loose_added']}，移除 {summary['loose_removed']}，"
        f"变化 {summary['loose_changed']}，相同 {summary['loose_same']}"
        + (
            f"，仅大小相同 {summary['loose_same_size']}"
            if report.get("mode") == "metadata"
            else ""
        ),
        f"  可执行文件：{summary['executable_status']}",
    ]
    translation_diffs: list[dict[str, Any]] = report.get("translation_diff", [])
    if translation_diffs:
        lines.append(
            f"  翻译：新增条目 {summary['translation_keys_added']}，"
            f"移除 {summary['translation_keys_removed']}，"
            f"修改 {summary['translation_keys_changed']} 条"
            f"（{summary['translation_cells_changed']} 个语言单元格）"
        )
    if summary.get("extracted_files"):
        lines.append(
            f"  已提取新版本中新增/变化的文件：{summary['extracted_files']} 个"
            f"（{summary['extracted_resources']} 个资源）"
        )
        if report.get("translation_report"):
            lines.append(f"  翻译差异明细：{report['translation_report']}")
    lines.append("")
    lines.append("各资源包：")
    for package in report.get("packages", []):
        counts: dict[str, int] = package["counts"]
        detail = (
            f"  {package['package']}: {package['status']}，"
            f"新增 {counts.get('added', 0)}，移除 {counts.get('removed', 0)}，"
            f"变化 {counts.get('changed', 0)}"
        )
        if counts.get("same"):
            detail += f"，相同 {counts['same']}"
        if counts.get("same_size"):
            detail += f"，仅大小相同 {counts['same_size']}"
        lines.append(detail)

    changes: list[str] = []
    for package in report.get("packages", []):
        for item in package.get("resources", []):
            status = item.get("status")
            if status in {"same", "same_size"}:
                continue
            changes.append(
                f"{package['package']} / {item['name']} [{status}] "
                f"{_format_size(item.get('old_size'))} -> {_format_size(item.get('new_size'))}"
            )
    for item in report.get("loose_files", []):
        if item.get("status") in {"same", "same_size"}:
            continue
        changes.append(
            f"(外部) {item['path']} [{item['status']}] "
            f"{_format_size(item.get('old_size'))} -> {_format_size(item.get('new_size'))}"
        )
    if changes:
        lines.append("")
        lines.append(
            "差异条目：" if len(changes) <= limit else f"差异条目（前 {limit} 个，共 {len(changes)} 个）："
        )
        lines.extend(f"  {item}" for item in changes[:limit])
        if len(changes) > limit:
            lines.append(f"  … 还有 {len(changes) - limit} 个，使用 --json 或 --report 查看全部")

    if translation_diffs:
        lines.append("")
        lines.append("翻译差异：")
        for entry in translation_diffs:
            counts = entry["counts"]
            lines.append(
                f"  {entry['resource']}: 新增 {counts['keys_added']}，"
                f"移除 {counts['keys_removed']}，修改 {counts['keys_changed']} 条"
                f"（{counts['cells_changed']} 个语言单元格）"
            )
            for change in entry["keys_changed"][: min(limit, 8)]:
                language_names = ", ".join(change["languages"])
                lines.append(f"    修改 {change['key']}: {language_names}")
            added_keys: list[str] = entry["keys_added"]
            if added_keys:
                sample = ", ".join(added_keys[:5])
                extra = "" if len(added_keys) <= 5 else f" … 共 {len(added_keys)} 条"
                lines.append(f"    新增条目示例: {sample}{extra}")
    if report.get("warnings"):
        lines.append("")
        for warning in report["warnings"]:
            lines.append(f"提示：{warning}")
    return "\n".join(lines)
