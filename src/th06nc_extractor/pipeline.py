"""One-shot extraction, conversion and audit pipeline."""

from __future__ import annotations

import json
import os
import shutil
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from threading import Event
from typing import Any

from . import __version__
from .audio import decode_bgm_file, read_pos_file
from .audit import run_audit
from .config import AppConfig
from .discovery import EDITION_CLASSIC, GameFiles, discover_game
from .ecl import build_th06_eclmap, resolve_thecl, run_thecl, write_ecl_outputs
from .errors import ConfigError, DiscoveryError, PipelineCancelled
from .exe_resources import build_exe_report, write_exe_report
from .handoff import (
    CONFLICTS_DIR,
    export_handoff,
    resolve_handoff_dir,
    validate_handoff_destination,
)
from .localization import process_localization
from .msgpack_codec import decode_file
from .pkgl import extract_package
from .resources import resource_selected
from .textures import (
    TextureMemoryBudget,
    TextureResult,
    convert_dds,
    estimate_texture_memory,
    resolve_ffmpeg,
    resolve_texture_workers,
)

OUTPUT_MARKER = ".th06nc-output"
STAGE_WEIGHTS: dict[str, int] = {
    "packages": 35,
    "handoff": 3,
    "exe": 5,
    "msgpack": 8,
    "localization": 4,
    "ecl": 10,
    "audio": 10,
    "textures": 35,
    "audit": 5,
}
STAGE_LABELS: dict[str, str] = {
    "packages": "解包 DAT 资源包",
    "handoff": "导出 thunpack 兼容 handoff 目录",
    "exe": "提取 EXE 资源清单",
    "msgpack": "解码 MessagePack 资源",
    "localization": "生成本地化分语言文件与 ja / zh-CN 对照表",
    "ecl": "解析 ECL 脚本为反汇编与 JSON",
    "audio": "解密 BGM（bgm / bgm2 的 .opus 转为可播放 .ogg）",
    "textures": "转换 DDS 贴图为 PNG",
    "audit": "校验输出完整性",
}


@dataclass
class ProgressEvent:
    stage: str
    message: str
    fraction: float
    log: bool = True


ProgressCallback = Callable[[ProgressEvent], None]


class _ProgressReporter:
    def __init__(
        self, plan: list[str], callback: ProgressCallback | None
    ) -> None:
        self.callback = callback
        total_weight = sum(STAGE_WEIGHTS[stage] for stage in plan) or 1
        self.ranges: dict[str, tuple[float, float]] = {}
        cursor = 0
        for stage in plan:
            start = cursor / total_weight
            cursor += STAGE_WEIGHTS[stage]
            self.ranges[stage] = (start, cursor / total_weight)
        self.plan = plan
        self.plan_index = {stage: index + 1 for index, stage in enumerate(plan)}

    def stage_start(self, stage: str, detail: str = "") -> None:
        start = self.ranges.get(stage, (0.0, 0.0))[0]
        label = STAGE_LABELS.get(stage, stage)
        prefix = f"[{self.plan_index.get(stage, 0)}/{len(self.plan)}] {label}"
        message = f"{prefix}：{detail}" if detail else prefix
        self.emit(stage, message, start, log=True)

    def stage_progress(
        self, stage: str, current: int, total: int, detail: str, *, log: bool = False
    ) -> None:
        start, end = self.ranges.get(stage, (0.0, 1.0))
        ratio = 1.0 if total <= 0 else min(1.0, max(0.0, current / total))
        self.emit(stage, detail, start + (end - start) * ratio, log=log)

    def stage_done(self, stage: str, detail: str) -> None:
        end = self.ranges.get(stage, (0.0, 1.0))[1]
        self.emit(stage, detail, end, log=True)

    def emit(self, stage: str, message: str, fraction: float, *, log: bool) -> None:
        if self.callback is None:
            return
        self.callback(
            ProgressEvent(
                stage=stage,
                message=message,
                fraction=min(1.0, max(0.0, fraction)),
                log=log,
            )
        )


def resolve_output_dir(config: AppConfig, game_dir: Path) -> Path:
    raw = config.output_dir.strip()
    if raw:
        expanded = os.path.expandvars(raw)
        return Path(expanded).expanduser().resolve()
    return (game_dir.parent / f"{game_dir.name}-extracted").resolve()


def _validate_output_path(output_dir: Path, game_dir: Path) -> None:
    if output_dir == game_dir or game_dir.is_relative_to(output_dir):
        raise ConfigError(
            f"输出目录不能是游戏目录或其上级目录：{output_dir}"
        )
    if len(output_dir.parts) <= 1:
        raise ConfigError(f"输出目录过于宽泛，已拒绝：{output_dir}")
    if output_dir.exists() and not output_dir.is_dir():
        raise ConfigError(f"输出路径已存在但不是目录：{output_dir}")


def _prepare_output(output_dir: Path, clean: bool) -> None:
    if clean and output_dir.exists():
        has_marker = (output_dir / OUTPUT_MARKER).is_file()
        has_report = (output_dir / "reports" / "run.json").is_file()
        non_empty = any(output_dir.iterdir())
        if non_empty and not (has_marker or has_report):
            raise ConfigError(
                "为安全起见，只清理由本工具创建的非空输出目录；"
                f"请更换输出目录或手动处理：{output_dir}"
            )
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    marker = output_dir / OUTPUT_MARKER
    if not marker.exists():
        marker.write_text(
            f"th06nc-extractor {__version__}\n", encoding="utf-8"
        )


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _check_cancel(cancel_event: Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise PipelineCancelled("操作已取消")


def iter_package_resources(
    resources_dir: Path, layout: str, suffix: str
) -> list[tuple[str, Path, Path]]:
    """Return ``(package, package_relative, relative_to_resources)`` triples."""
    if not resources_dir.is_dir():
        return []
    wanted = suffix.lower()
    results: list[tuple[str, Path, Path]] = []
    for path in sorted(resources_dir.rglob("*")):
        if not path.is_file() or path.suffix.lower() != wanted:
            continue
        relative = path.relative_to(resources_dir)
        parts = relative.parts
        if layout == "category":
            if len(parts) < 3:
                continue
            package = parts[1]
            package_relative = Path(*parts[2:])
        else:
            if len(parts) < 2:
                continue
            package = parts[0]
            package_relative = Path(*parts[1:])
        results.append((package, package_relative, relative))
    return results


def build_plan(config: AppConfig) -> list[str]:
    plan: list[str] = []
    if config.extract_packages:
        plan.append("packages")
    if config.handoff_dir.strip():
        plan.append("handoff")
    if config.collect_exe_resources:
        plan.append("exe")
    if config.decode_msgpack:
        plan.append("msgpack")
    if config.localization_tables:
        plan.append("localization")
    if config.parse_ecl:
        plan.append("ecl")
    if config.convert_bgm:
        plan.append("audio")
    if config.convert_textures:
        plan.append("textures")
    plan.append("audit")
    return plan


def _resolve_game(config: AppConfig) -> tuple[GameFiles, Path, Path]:
    if not config.game_dir.strip():
        raise DiscoveryError(
            "尚未选择游戏目录，请先指定包含 th06nc.exe 与 data 文件夹的新典目录，"
            "或包含 th06c.exe 与根目录 PKGL 资源包的原典目录"
        )
    files = discover_game(
        config.game_dir,
        executable=config.executable,
        data_subdir=config.data_dir,
        package_filter=config.packages,
    )
    if not files.game_dir.is_dir():
        raise DiscoveryError(f"游戏目录不存在或不是文件夹：{files.game_dir}")
    if config.extract_packages and not files.packages:
        detail = "；".join(files.warnings) or "未找到 PKGL 资源包"
        raise DiscoveryError(f"没有可解包的 DAT：{detail}")
    if config.collect_exe_resources and files.exe_path is None:
        expected = "th06c.exe" if files.edition == EDITION_CLASSIC else config.executable
        raise DiscoveryError(
            f"未在游戏目录中找到 {expected}；"
            "请检查 executable 配置，或关闭“提取 EXE 资源清单”"
        )
    output_dir = resolve_output_dir(config, files.game_dir)
    _validate_output_path(output_dir, files.game_dir)
    return files, output_dir, output_dir


def run_pipeline(
    config: AppConfig,
    *,
    progress: ProgressCallback | None = None,
    cancel_event: Event | None = None,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Run the configured steps and return a JSON-serialisable summary."""
    started = time.monotonic()
    config.validate()
    files, output_dir, _ = _resolve_game(config)
    plan = build_plan(config)
    reporter = _ProgressReporter(plan, progress)
    handoff_dir: Path | None = None
    if config.handoff_dir.strip():
        if not config.extract_packages:
            raise ConfigError("启用 handoff 导出时需要同时启用解包（extract_packages）")
        handoff_dir = resolve_handoff_dir(
            config.handoff_dir, output_dir=output_dir, game_dir=files.game_dir
        )
        validate_handoff_destination(handoff_dir)

    if dry_run:
        if reporter.callback is not None:
            reporter.callback(
                ProgressEvent(
                    stage="dry-run",
                    message="预演模式：仅检查路径与步骤，不写入任何文件",
                    fraction=1.0,
                    log=True,
                )
            )
        return {
            "status": "dry-run",
            "version": __version__,
            "game": files.to_dict(),
            "output_dir": str(output_dir),
            "handoff_dir": str(handoff_dir) if handoff_dir else None,
            "steps": plan,
            "config": config.to_dict(),
        }

    _prepare_output(output_dir, config.clean_output)
    resources_dir = output_dir / "resources"
    manifests_dir = output_dir / "manifests"
    decoded_dir = output_dir / "decoded"
    textures_dir = output_dir / "textures-png"
    reports_dir = output_dir / "reports"
    for directory in (resources_dir, manifests_dir, decoded_dir, reports_dir):
        directory.mkdir(parents=True, exist_ok=True)

    warnings = list(files.warnings)
    issues: list[str] = []
    package_summaries: list[dict[str, Any]] = []
    exe_summary: dict[str, Any] = {"collected": False}
    exe_manifest_path: Path | None = None
    msgpack_summary: dict[str, Any] = {
        "total": 0,
        "decoded": 0,
        "failed": 0,
        "results": [],
    }
    decoded_sources: list[tuple[Path, str]] = []
    localization_summary: dict[str, Any] = {
        "sources": 0,
        "languages": {},
        "table_rows": 0,
        "missing_ja": 0,
        "missing_zh_cn": 0,
        "failed": 0,
        "files": [],
    }
    ecl_summary: dict[str, Any] = {
        "total": 0,
        "parsed": 0,
        "failed": 0,
        "thecl_used": 0,
        "thecl_failed": 0,
        "thecl_path": None,
    }
    audio_summary: dict[str, Any] = {
        "total": 0,
        "converted": 0,
        "skipped": 0,
        "failed": 0,
        "folders": [],
    }
    texture_summary: dict[str, Any] = {
        "total": 0,
        "converted": 0,
        "skipped": 0,
        "succeeded": 0,
        "failed": 0,
        "ffmpeg": None,
    }
    handoff_summary: dict[str, Any] = {"enabled": False}

    if "packages" in plan:
        scope_detail = f"共 {len(files.packages)} 个资源包"
        if config.include_patterns:
            scope_detail += f"，筛选: {', '.join(config.include_patterns)}"
        reporter.stage_start("packages", scope_detail)
        package_count = len(files.packages)
        for index, dat in enumerate(files.packages, start=1):
            _check_cancel(cancel_event)
            manifest_path = manifests_dir / f"{dat.stem}.json"
            try:
                report = extract_package(
                    dat,
                    resources_dir,
                    layout=config.layout,
                    category_overrides=config.category_overrides,
                    include_patterns=config.include_patterns,
                    manifest_path=manifest_path,
                )
                summary = {
                    "package": dat.stem,
                    "source": dat.name,
                    "record_count": report["record_count"],
                    "selected_count": report["selected_count"],
                    "written": report["written"],
                    "failed": report["failed"],
                    "skipped_by_filter": report["skipped_by_filter"],
                }
                if report["failed"]:
                    issues.append(
                        f"资源包 {dat.stem} 有 {report['failed']} 个资源解码失败"
                    )
                skipped_text = (
                    f"，筛选跳过 {report['skipped_by_filter']}"
                    if report["skipped_by_filter"]
                    else ""
                )
                detail = (
                    f"{dat.stem}: 写入 {report['written']}/{report['selected_count']}"
                    f"{skipped_text}，失败 {report['failed']}"
                )
            except Exception as error:  # noqa: BLE001 - reported as a package failure
                summary: dict[str, Any] = {
                    "package": dat.stem,
                    "source": dat.name,
                    "record_count": 0,
                    "selected_count": 0,
                    "written": 0,
                    "failed": 0,
                    "skipped_by_filter": 0,
                    "error": f"{type(error).__name__}: {error}",
                }
                issues.append(f"资源包 {dat.stem} 读取失败: {error}")
                detail = f"{dat.stem}: 读取失败 - {error}"
            package_summaries.append(summary)
            reporter.stage_progress(
                "packages", index, package_count, detail, log=True
            )
        total_written = sum(int(item["written"]) for item in package_summaries)
        total_selected = sum(int(item["selected_count"]) for item in package_summaries)
        if config.include_patterns and total_selected == 0:
            issues.append(
                "资源筛选条件未匹配任何资源："
                + ", ".join(config.include_patterns)
            )
        reporter.stage_done(
            "packages",
            f"资源包处理完成，共写入 {total_written} / 选中 {total_selected} 个资源",
        )

    if "handoff" in plan and handoff_dir is not None:
        reporter.stage_start("handoff", str(handoff_dir))
        _check_cancel(cancel_event)
        handoff_summary = export_handoff(
            handoff_dir,
            resources_dir=resources_dir,
            layout=config.layout,
            game=files,
            include_patterns=config.include_patterns,
        )
        if handoff_summary["conflicts"]:
            issues.append(
                f"handoff 有 {handoff_summary['conflicts']} 个同名异内容冲突，"
                f"已写入 {CONFLICTS_DIR} 子目录"
            )
        for note in handoff_summary["notes"]:
            if note not in warnings:
                warnings.append(f"handoff: {note}")
        detail = (
            f"handoff 已导出 {handoff_summary['unique_files']} 个唯一文件"
            f" → {handoff_dir}"
        )
        if handoff_summary["duplicate_identical"]:
            detail += f"；跳过 {handoff_summary['duplicate_identical']} 个相同重复项"
        if handoff_summary["thunpack_ready"]:
            detail += f"；含 {handoff_summary['executable']}，thunpack 可直接读取"
        else:
            detail += "；未附带 th06c.exe，需 thunpack 目录模式"
        reporter.stage_done("handoff", detail)

    if "exe" in plan:
        if files.exe_path is None:
            raise DiscoveryError("未找到可执行文件，无法提取 EXE 资源清单")
        reporter.stage_start("exe", files.exe_path.name)
        _check_cancel(cancel_event)
        exe_report = build_exe_report(files.exe_path)
        exe_manifest_path = reports_dir / "exe-resources.json"
        write_exe_report(exe_report, exe_manifest_path)
        exe_summary = {
            "collected": True,
            "executable": exe_report["executable"],
            "resource_count": exe_report["resource_count"],
            "package_count": len(exe_report["packages"]),
            "report": str(exe_manifest_path),
        }
        reporter.stage_done(
            "exe",
            f"发现 {exe_report['resource_count']} 条资源路径，"
            f"{len(exe_report['packages'])} 个资源包",
        )

    if "msgpack" in plan:
        source_entries = iter_package_resources(
            resources_dir, config.layout, ".msgpack"
        )
        reporter.stage_start("msgpack", f"共 {len(source_entries)} 个文件")
        msgpack_results: list[dict[str, object]] = []
        decoded_count = 0
        for index, (package, package_relative, _relative) in enumerate(
            source_entries, start=1
        ):
            _check_cancel(cancel_event)
            source_path = resources_dir / _relative
            destination = (
                decoded_dir
                / package
                / package_relative.parent
                / f"{package_relative.name}.json"
            )
            try:
                decode_file(source_path, destination)
                msgpack_results.append(
                    {
                        "source": _relative.as_posix(),
                        "output": destination.relative_to(output_dir).as_posix(),
                        "ok": True,
                    }
                )
                decoded_sources.append((destination, package_relative.name))
                decoded_count += 1
            except Exception as error:  # noqa: BLE001 - reported per item
                msgpack_results.append(
                    {
                        "source": _relative.as_posix(),
                        "output": destination.relative_to(output_dir).as_posix(),
                        "ok": False,
                        "error": f"{type(error).__name__}: {error}",
                    }
                )
                issues.append(f"MessagePack 解码失败 {_relative.as_posix()}: {error}")
            reporter.stage_progress(
                "msgpack",
                index,
                len(source_entries),
                f"解码 {package}/{package_relative.as_posix()}",
            )
        failed_count = len(source_entries) - decoded_count
        msgpack_summary = {
            "total": len(source_entries),
            "decoded": decoded_count,
            "failed": failed_count,
            "results": msgpack_results,
        }
        _write_json(reports_dir / "msgpack.json", msgpack_summary)
        reporter.stage_done(
            "msgpack",
            f"MessagePack 解码完成：成功 {decoded_count}，失败 {failed_count}",
        )

    if "localization" in plan:
        if "msgpack" in plan:
            candidates = [
                path
                for path, source_name in decoded_sources
                if source_name.lower().startswith("localization.")
            ]
        else:
            candidates = sorted(
                path
                for path in decoded_dir.rglob("localization.msgpack.json")
                if path.is_file()
            )
        reporter.stage_start("localization", f"共 {len(candidates)} 个本地化文件")
        localization_files: list[dict[str, object]] = []
        language_totals: dict[str, int] = {}
        table_rows = 0
        missing_ja = 0
        missing_zh_cn = 0
        loc_failed = 0
        for index, source_path in enumerate(candidates, start=1):
            _check_cancel(cancel_event)
            try:
                loc_result = process_localization(source_path)
                item = loc_result.to_dict()
                localization_files.append(item)
                table_rows += loc_result.table_rows
                missing_ja += loc_result.missing_ja
                missing_zh_cn += loc_result.missing_zh_cn
                for language, count in loc_result.languages.items():
                    language_totals[language] = (
                        language_totals.get(language, 0) + count
                    )
            except Exception as error:  # noqa: BLE001 - reported per item
                loc_failed += 1
                issues.append(f"本地化处理失败 {source_path.name}: {error}")
            reporter.stage_progress(
                "localization",
                index,
                len(candidates),
                f"处理 {source_path.relative_to(output_dir).as_posix()}",
                log=True,
            )
        localization_summary = {
            "sources": len(candidates),
            "languages": dict(sorted(language_totals.items())),
            "table_rows": table_rows,
            "missing_ja": missing_ja,
            "missing_zh_cn": missing_zh_cn,
            "failed": loc_failed,
            "files": localization_files,
        }
        _write_json(reports_dir / "localization.json", localization_summary)
        if candidates:
            detail = (
                f"本地化处理完成：{len(language_totals)} 种语言，"
                f"对照表 {table_rows} 行，失败 {loc_failed}"
            )
        else:
            detail = "未发现 localization.msgpack，已跳过本地化对照表"
        reporter.stage_done("localization", detail)

    if "ecl" in plan:
        ecl_entries = iter_package_resources(
            resources_dir, config.layout, ".ecl"
        )
        reporter.stage_start("ecl", f"共 {len(ecl_entries)} 个 ECL 脚本")
        thecl: Path | None = None
        thecl_map: Path | None = None
        if ecl_entries and config.use_thecl:
            thecl = resolve_thecl(config.thecl_path)
            if thecl is None:
                message = (
                    f"未找到配置的 thecl 可执行文件: {config.thecl_path}"
                    if config.thecl_path.strip()
                    else "未检测到 thecl.exe（PATH / THECL_PATH），仅使用内置 ECL 解析器"
                )
                if config.thecl_path.strip():
                    issues.append(message)
                else:
                    warnings.append(message)
                reporter.stage_progress(
                    "ecl", 0, max(1, len(ecl_entries)), message, log=True
                )
            else:
                if config.thecl_map_path.strip():
                    custom_map = Path(config.thecl_map_path).expanduser()
                    if custom_map.is_file():
                        thecl_map = custom_map
                    else:
                        message = f"指定的 thecl eclmap 不存在，改用内置 TH06 名称表: {custom_map}"
                        warnings.append(message)
                        reporter.stage_progress(
                            "ecl", 0, max(1, len(ecl_entries)), message, log=True
                        )
                if thecl_map is None:
                    thecl_map = reports_dir / "th06.eclm"
                    thecl_map.write_text(
                        build_th06_eclmap(), encoding="utf-8", newline="\n"
                    )
                reporter.stage_progress(
                    "ecl",
                    0,
                    max(1, len(ecl_entries)),
                    f"将同时调用外部 thecl.exe：{thecl}",
                    log=True,
                )
        ecl_results: list[dict[str, object]] = []
        ecl_parsed = 0
        ecl_failed = 0
        thecl_used = 0
        thecl_failed = 0
        for index, (package, package_relative, relative) in enumerate(
            ecl_entries, start=1
        ):
            _check_cancel(cancel_event)
            source_path = resources_dir / relative
            output_stem = decoded_dir / "ecl" / package / package_relative
            asm_path = output_stem.with_name(output_stem.name + ".asm")
            json_path = output_stem.with_name(output_stem.name + ".json")
            item: dict[str, object] = {
                "source": relative.as_posix(),
                "asm": asm_path.relative_to(output_dir).as_posix(),
                "json": json_path.relative_to(output_dir).as_posix(),
                "ok": False,
                "thecl_asm": None,
                "thecl_error": None,
                "subs": 0,
                "timelines": 0,
                "instructions": 0,
                "warnings": 0,
            }
            try:
                details = write_ecl_outputs(source_path, asm_path, json_path)
                item.update(details)
                item["ok"] = True
                ecl_parsed += 1
                if thecl is not None:
                    thecl_asm = output_stem.with_name(
                        output_stem.name + ".thecl.asm"
                    )
                    ok, note = run_thecl(
                        thecl, source_path, thecl_asm, thecl_map
                    )
                    if ok:
                        thecl_used += 1
                        item["thecl_asm"] = thecl_asm.relative_to(output_dir).as_posix()
                        if note:
                            item["thecl_note"] = note
                    else:
                        thecl_failed += 1
                        item["thecl_error"] = note
                        if thecl_failed <= 5:
                            warnings.append(
                                f"thecl 外部反汇编失败 {relative.as_posix()}: {note}"
                            )
                detail = (
                    f"解析 {package}/{package_relative.as_posix()}: "
                    f"{item['subs']} 个 sub，{item['timelines']} 条时间线，"
                    f"{item['instructions']} 条指令"
                )
            except Exception as error:  # noqa: BLE001 - reported per item
                ecl_failed += 1
                item["error"] = f"{type(error).__name__}: {error}"
                issues.append(f"ECL 解析失败 {relative.as_posix()}: {error}")
                detail = f"解析失败 {package}/{package_relative.as_posix()}: {error}"
            ecl_results.append(item)
            reporter.stage_progress("ecl", index, len(ecl_entries), detail)
        ecl_summary = {
            "total": len(ecl_entries),
            "parsed": ecl_parsed,
            "failed": ecl_failed,
            "thecl_used": thecl_used,
            "thecl_failed": thecl_failed,
            "thecl_path": str(thecl) if thecl else None,
            "thecl_map": str(thecl_map) if thecl_map else None,
        }
        _write_json(
            reports_dir / "ecl.json",
            {**ecl_summary, "results": ecl_results},
        )
        if ecl_entries:
            detail = f"ECL 解析完成：成功 {ecl_parsed}，失败 {ecl_failed}"
            if thecl is not None:
                detail += f"；外部 thecl.exe 输出 {thecl_used}，失败 {thecl_failed}"
            else:
                detail += "（未使用外部 thecl）"
        else:
            detail = "未发现 .ecl 脚本，已跳过 ECL 解析"
        reporter.stage_done("ecl", detail)

    if "audio" in plan:
        audio_entries: list[tuple[str, Path]] = []
        if files.data_dir is not None:
            for folder in config.bgm_dirs:
                directory = files.data_dir / folder
                if not directory.is_dir():
                    continue
                for source_path in sorted(directory.glob("*.opus")):
                    if not source_path.is_file():
                        continue
                    relative_name = f"{folder}/{source_path.name}"
                    if config.include_patterns and not resource_selected(
                        relative_name, config.include_patterns
                    ):
                        continue
                    audio_entries.append((folder, source_path))
        loop_enabled = bool(config.embed_bgm_loop_points)
        pos_index: dict[str, Path] = {}
        if loop_enabled:
            for _package, _package_relative, relative in iter_package_resources(
                resources_dir, config.layout, ".pos"
            ):
                pos_path = resources_dir / relative
                pos_index.setdefault(pos_path.name.casefold(), pos_path)
        reporter.stage_start("audio", f"共 {len(audio_entries)} 个 .opus 音频文件")
        audio_results: list[dict[str, object]] = []
        audio_converted = 0
        audio_skipped = 0
        audio_failed = 0
        loop_embedded = 0
        loop_missing = 0
        audio_folders: list[str] = []
        for index, (folder, source_path) in enumerate(audio_entries, start=1):
            _check_cancel(cancel_event)
            if folder not in audio_folders:
                audio_folders.append(folder)
            destination = (
                output_dir / "audio-ogg" / folder / f"{source_path.stem}.ogg"
            )
            loop_points: tuple[int, int] | None = None
            if loop_enabled:
                stem = source_path.stem.casefold()
                candidates = (
                    (f"{stem}o.pos", f"{stem}.pos")
                    if folder.casefold() == "bgm2"
                    else (f"{stem}.pos",)
                )
                pos_path = next(
                    (pos_index[name] for name in candidates if name in pos_index),
                    None,
                )
                if pos_path is None:
                    loop_missing += 1
                else:
                    try:
                        loop_points = read_pos_file(pos_path)
                    except (OSError, ValueError) as error:
                        warnings.append(
                            f"读取 BGM 循环点失败 {pos_path.name}: {error}"
                        )
            audio_result = decode_bgm_file(
                source_path, destination, loop_points=loop_points
            )
            result_dict = audio_result.to_dict()
            result_dict["source"] = f"{folder}/{source_path.name}"
            result_dict["output"] = destination.relative_to(output_dir).as_posix()
            label = f"{folder}/{source_path.name}"
            if audio_result.ok:
                if audio_result.decoder == "ogg-passthrough":
                    audio_skipped += 1
                else:
                    audio_converted += 1
                when = (
                    f"（{audio_result.packets} 包，{audio_result.duration_seconds:.1f} 秒）"
                )
                if audio_result.loop_start is not None and audio_result.loop_end is not None:
                    loop_embedded += 1
                    when += (
                        f"，循环点 {audio_result.loop_start}–{audio_result.loop_end}"
                    )
                detail = (
                    f"解密 {label} -> "
                    f"{destination.relative_to(output_dir).as_posix()}"
                    f"{when}"
                )
            else:
                audio_failed += 1
                detail = f"解密失败 {label}: {audio_result.error}"
            audio_results.append(result_dict)
            reporter.stage_progress(
                "audio", index, len(audio_entries), detail, log=False
            )
        if loop_enabled and loop_missing:
            warnings.append(
                f"BGM 循环点：{loop_missing} 个 .opus 未找到匹配的 .pos"
                "（需解包 th06MD.dat 且包含 *.pos 资源）"
            )
        if audio_failed:
            issues.append(f"{audio_failed} 个 BGM .opus 音频解密失败")
            for item in audio_results:
                if not item.get("ok"):
                    reporter.stage_progress(
                        "audio",
                        len(audio_entries),
                        len(audio_entries),
                        f"  失败：{item.get('source')}: {item.get('error')}",
                        log=True,
                    )
        audio_summary = {
            "total": len(audio_entries),
            "converted": audio_converted,
            "skipped": audio_skipped,
            "failed": audio_failed,
            "folders": audio_folders,
            "loop_points_enabled": loop_enabled,
            "loop_points_embedded": loop_embedded,
            "loop_points_missing": loop_missing,
        }
        audio_report = dict(audio_summary)
        audio_report.update(
            {
                "destination": str(output_dir / "audio-ogg"),
                "results": audio_results,
            }
        )
        _write_json(reports_dir / "audio.json", audio_report)
        reporter.stage_done(
            "audio",
            f"BGM 解密完成：成功 {audio_converted}，"
            f"跳过 {audio_skipped}，失败 {audio_failed}",
        )

    if "textures" in plan:
        texture_entries = iter_package_resources(
            resources_dir, config.layout, ".dds"
        )
        total_textures = len(texture_entries)
        reporter.stage_start("textures", f"共 {total_textures} 个 DDS")
        ffmpeg = resolve_ffmpeg(config.ffmpeg_path)
        workers = resolve_texture_workers(config.texture_workers)
        results: list[dict[str, object]] = [{} for _ in range(total_textures)]
        labels: list[str] = [""] * total_textures
        pending: list[tuple[int, Path, Path]] = []
        converted = 0
        skipped = 0
        failed = 0
        done = 0
        failure_examples: list[str] = []
        for index, (package, package_relative, relative) in enumerate(texture_entries):
            labels[index] = f"{package}/{package_relative.as_posix()}"
            destination = (
                textures_dir / package / package_relative.with_suffix(".png")
            )
            if (
                config.skip_existing_textures
                and destination.is_file()
                and destination.stat().st_size > 0
            ):
                skipped += 1
                done += 1
                results[index] = {
                    "source": relative.as_posix(),
                    "output": destination.relative_to(output_dir).as_posix(),
                    "ok": True,
                    "decoder": "skipped",
                    "error": "",
                }
            else:
                pending.append((index, relative, destination))

        def convert_one(
            task: tuple[int, Path, Path],
            budget: TextureMemoryBudget | None = None,
        ) -> tuple[int, dict[str, object]]:
            index, relative, destination = task
            source_path = resources_dir / relative
            result: TextureResult
            if budget is None:
                result = convert_dds(
                    source_path,
                    destination,
                    ffmpeg,
                    ffmpeg_configured=config.ffmpeg_path,
                )
            else:
                reserved = budget.acquire(estimate_texture_memory(source_path))
                try:
                    result = convert_dds(
                        source_path,
                        destination,
                        ffmpeg,
                        ffmpeg_configured=config.ffmpeg_path,
                    )
                finally:
                    budget.release(reserved)
            payload = result.to_dict()
            payload["source"] = relative.as_posix()
            payload["output"] = destination.relative_to(output_dir).as_posix()
            return index, payload

        def record(index: int, payload: dict[str, object]) -> None:
            nonlocal converted, failed, done
            results[index] = payload
            done += 1
            if payload.get("ok"):
                converted += 1
            else:
                failed += 1
                if len(failure_examples) < 5:
                    failure_examples.append(
                        f"{payload['source']}: {payload.get('error', '')}"
                    )
            reporter.stage_progress(
                "textures",
                done,
                total_textures,
                f"转换贴图 {done}/{total_textures}：{labels[index]}",
            )

        effective_workers = min(workers, len(pending)) if pending else 1
        if effective_workers > 1:
            budget = TextureMemoryBudget()
            with ThreadPoolExecutor(
                max_workers=effective_workers, thread_name_prefix="th06nc-png"
            ) as executor:
                futures = [
                    executor.submit(convert_one, task, budget) for task in pending
                ]
                try:
                    for future in as_completed(futures):
                        _check_cancel(cancel_event)
                        index, payload = future.result()
                        record(index, payload)
                except BaseException:
                    for future in futures:
                        future.cancel()
                    raise
        else:
            for task in pending:
                _check_cancel(cancel_event)
                index, payload = convert_one(task)
                record(index, payload)

        succeeded = converted + skipped
        texture_summary = {
            "total": total_textures,
            "converted": converted,
            "skipped": skipped,
            "succeeded": succeeded,
            "failed": failed,
            "workers": workers,
            "ffmpeg": str(ffmpeg) if ffmpeg else None,
        }
        if failed:
            issues.append(f"{failed} 个 DDS 贴图转换失败")
        texture_report = dict(texture_summary)
        texture_report.update(
            {
                "resources_dir": str(resources_dir),
                "destination": str(textures_dir),
                "results": results,
            }
        )
        _write_json(reports_dir / "textures.json", texture_report)
        reporter.stage_done(
            "textures",
            f"PNG 转换完成：成功 {converted}，跳过 {skipped}，失败 {failed}",
        )
        for example in failure_examples:
            reporter.stage_progress(
                "textures",
                total_textures,
                total_textures,
                f"  失败示例：{example}",
                log=True,
            )

    reporter.stage_start("audit", "对照清单、文件与 EXE 资源")
    _check_cancel(cancel_event)
    audit_result = run_audit(
        resources_dir,
        manifests_dir,
        files.game_dir,
        exe_manifest=exe_manifest_path,
    )
    _write_json(reports_dir / "audit.json", audit_result)
    if audit_result["status"] != "ok":
        issues.append("完整性校验发现问题，请查看 reports/audit.json")
    reporter.stage_done(
        "audit",
        "完整性校验通过" if audit_result["status"] == "ok" else "完整性校验发现问题",
    )

    status = "ok" if not issues else "issues"
    summary: dict[str, Any] = {
        "status": status,
        "version": __version__,
        "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "duration_seconds": round(time.monotonic() - started, 3),
        "game": files.to_dict(),
        "output_dir": str(output_dir),
        "config": config.to_dict(),
        "steps": {
            "packages": package_summaries,
            "handoff": handoff_summary,
            "exe": exe_summary,
            "msgpack": {k: v for k, v in msgpack_summary.items() if k != "results"},
            "localization": {
                k: v for k, v in localization_summary.items() if k != "files"
            },
            "ecl": {
                k: v
                for k, v in ecl_summary.items()
                if k not in {"results", "thecl_map"}
            },
            "audio": audio_summary,
            "textures": texture_summary,
            "audit": audit_result,
        },
        "warnings": warnings,
        "issues": issues,
        "reports": {
            "run": str(reports_dir / "run.json"),
            "audit": str(reports_dir / "audit.json"),
            "textures": str(reports_dir / "textures.json"),
            "ecl": str(reports_dir / "ecl.json"),
            "audio": str(reports_dir / "audio.json"),
            "handoff": (
                str(handoff_summary["manifest"])
                if handoff_summary.get("enabled")
                else None
            ),
            "exe": str(exe_manifest_path) if exe_manifest_path else None,
        },
    }
    _write_json(reports_dir / "run.json", summary)
    reporter.emit(
        "done",
        (
            f"全部完成，输出目录：{output_dir}"
            if status == "ok"
            else f"处理完成，但有 {len(issues)} 个问题，请查看 {reports_dir / 'audit.json'}"
        ),
        1.0,
        log=True,
    )
    return summary
