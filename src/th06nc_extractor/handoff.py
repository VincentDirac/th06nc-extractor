"""Flat raw handoff directory compatible with thunpack's loose TH06 mode."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from . import __version__
from .discovery import EDITION_CLASSIC, GameFiles, edition_label
from .errors import ConfigError

HANDOFF_FORMAT = "th06nc-handoff-v1"
HANDOFF_MARKER = "handoff.json"
CONFLICTS_DIR = "_conflicts"
RESERVED_OUTPUT_DIRS = frozenset(
    {"resources", "manifests", "decoded", "textures-png", "audio-ogg", "reports"}
)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _place_file(source: Path, destination: Path) -> None:
    """Hard-link the raw resource into the handoff tree, copying if needed."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination)


def resolve_handoff_dir(
    raw: str | Path, *, output_dir: Path, game_dir: Path
) -> Path:
    """Resolve and validate the handoff directory without touching disk."""
    expanded = Path(raw).expanduser()
    if expanded.is_absolute():
        path = expanded.resolve()
    else:
        path = (Path.cwd() / expanded).resolve()
    if len(path.parts) <= 1:
        raise ConfigError("handoff 目录过于宽泛，已拒绝")
    if (
        path == game_dir
        or path.is_relative_to(game_dir)
        or game_dir.is_relative_to(path)
    ):
        raise ConfigError("handoff 目录不能是游戏目录，也不能与游戏目录互相包含")
    if path == output_dir or output_dir.is_relative_to(path):
        raise ConfigError("handoff 目录不能是输出目录，也不能是输出目录的上级")
    if path.is_relative_to(output_dir):
        relative = path.relative_to(output_dir)
        if relative.parts and relative.parts[0] in RESERVED_OUTPUT_DIRS:
            raise ConfigError(
                "handoff 目录不能放在输出目录的生成子目录中："
                + ", ".join(sorted(RESERVED_OUTPUT_DIRS))
            )
    return path


def validate_handoff_destination(path: Path) -> None:
    """Only allow a new/empty directory or a previous handoff export."""
    if not path.exists():
        return
    if not path.is_dir():
        raise ConfigError(f"handoff 路径已存在但不是目录：{path}")
    try:
        entries = list(path.iterdir())
    except OSError as error:
        raise ConfigError(f"无法读取 handoff 目录：{path}（{error}）") from error
    if not entries:
        return
    marker = path / HANDOFF_MARKER
    if not marker.is_file():
        raise ConfigError(
            "handoff 目录非空且不是本工具生成的交接目录（缺少 handoff.json）："
            f"{path}。请换一个空目录，或手动清理"
        )
    try:
        marker_data = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ConfigError(
            f"无法读取 handoff 标记文件：{marker}（{error}）"
        ) from error
    if (
        not isinstance(marker_data, dict)
        or marker_data.get("format") != HANDOFF_FORMAT
    ):
        raise ConfigError(f"handoff 标记文件格式不匹配：{marker}")


def _prepare_handoff_dir(path: Path) -> None:
    validate_handoff_destination(path)
    if path.is_dir():
        entries = list(path.iterdir())
        if entries:
            shutil.rmtree(path)
    path.mkdir(parents=True, exist_ok=True)


def _iter_extracted_resources(
    resources_dir: Path, layout: str
) -> Iterator[tuple[str, Path, Path]]:
    if not resources_dir.is_dir():
        return
    for path in sorted(resources_dir.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(resources_dir)
        parts = relative.parts
        if layout == "category":
            if len(parts) < 3:
                continue
            package = parts[1]
            raw_relative = Path(*parts[2:])
        elif layout == "package":
            if len(parts) < 2:
                continue
            package = parts[0]
            raw_relative = Path(*parts[1:])
        else:
            continue
        yield package, raw_relative, path


def export_handoff(
    handoff_dir: Path,
    *,
    resources_dir: Path,
    layout: str,
    game: GameFiles,
    include_patterns: Iterable[str] = (),
) -> dict[str, Any]:
    """Write all extracted raw resources into a flat thunpack-ready directory."""
    patterns = [item for item in include_patterns if item]
    _prepare_handoff_dir(handoff_dir)

    seen: dict[str, tuple[str, Path]] = {}
    duplicate_files: set[str] = set()
    conflicts: list[dict[str, str]] = []
    duplicates_identical = 0
    source_files = 0
    unique_files = 0

    for package, raw_relative, source in _iter_extracted_resources(
        resources_dir, layout
    ):
        source_files += 1
        relative = raw_relative.as_posix()
        key = relative.casefold()
        if key == HANDOFF_MARKER.casefold():
            conflicts.append(
                {
                    "name": relative,
                    "package": package,
                    "reason": "与 handoff 标记文件重名",
                }
            )
            _place_file(source, handoff_dir / CONFLICTS_DIR / package / raw_relative)
            continue
        if key in seen:
            first_package, first_target = seen[key]
            if _sha256_file(source) == _sha256_file(first_target):
                duplicates_identical += 1
                duplicate_files.add(relative)
                continue
            conflicts.append(
                {
                    "name": relative,
                    "package": package,
                    "first_package": first_package,
                    "reason": "同名资源内容不同，已移到 _conflicts",
                }
            )
            _place_file(source, handoff_dir / CONFLICTS_DIR / package / raw_relative)
            continue
        target = handoff_dir / raw_relative
        _place_file(source, target)
        seen[key] = (package, target)
        unique_files += 1

    executable_name: str | None = None
    executable_copied = False
    notes: list[str] = []
    if game.exe_path is not None and game.exe_path.is_file():
        executable_name = game.exe_path.name
        target = handoff_dir / executable_name
        if target.exists():
            notes.append(f"{executable_name} 与原始资源重名，未自动附带")
        else:
            _place_file(game.exe_path, target)
            executable_copied = True
    else:
        expected = "th06c.exe" if game.edition == EDITION_CLASSIC else "th06nc.exe"
        notes.append(
            f"未找到 {expected}，thunpack 无法自动识别该 handoff 目录"
        )
    if game.edition != EDITION_CLASSIC:
        notes.append(
            "新典 handoff 需要 thunpack 0.4.1+（识别 th06nc.exe）；"
            "MSG / ECL / 对话可处理，ANM 仅生成 anm/anm.txt 元数据清单"
            "（hasData=0，贴图由本工具从 DDS 解码）"
        )
    if patterns:
        notes.append("handoff 仅包含本次筛选出的资源，不是完整归档目录")
    if unique_files == 0:
        notes.append("没有可导出的资源")
    thunpack_ready = executable_copied and unique_files > 0

    manifest: dict[str, Any] = {
        "format": HANDOFF_FORMAT,
        "generated_by": f"th06nc-extractor {__version__}",
        "edition": game.edition,
        "edition_label": edition_label(game.edition),
        "game_dir": str(game.game_dir),
        "source_executable": executable_name,
        "executable_copied": executable_copied,
        "thunpack_ready": thunpack_ready,
        "packages": [package.name for package in game.packages],
        "layout": layout,
        "filtered": bool(patterns),
        "include_patterns": patterns,
        "source_files": source_files,
        "unique_files": unique_files,
        "duplicate_identical": duplicates_identical,
        "duplicate_files": sorted(duplicate_files),
        "conflicts": conflicts,
        "notes": notes,
    }
    if thunpack_ready:
        manifest["thunpack_usage"] = (
            "thunpack.exe unpack <此目录> --out <输出目录> --no-clean"
        )
    marker_path = handoff_dir / HANDOFF_MARKER
    marker_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return {
        "enabled": True,
        "directory": str(handoff_dir),
        "manifest": str(marker_path),
        "format": HANDOFF_FORMAT,
        "source_files": source_files,
        "unique_files": unique_files,
        "duplicate_identical": duplicates_identical,
        "duplicate_files": sorted(duplicate_files),
        "conflicts": len(conflicts),
        "executable": executable_name if executable_copied else None,
        "executable_copied": executable_copied,
        "thunpack_ready": thunpack_ready,
        "filtered": bool(patterns),
        "notes": notes,
    }
