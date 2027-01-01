"""Locate the game executable and PKGL packages without relying on CWD."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PKGL_MAGIC = b"PKGL"


@dataclass
class GameFiles:
    game_dir: Path
    exe_path: Path | None = None
    data_dir: Path | None = None
    packages: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    input_path: Path | None = None

    @property
    def ok(self) -> bool:
        return self.game_dir.is_dir() and bool(self.packages or self.exe_path)

    @property
    def has_game_assets(self) -> bool:
        return bool(self.packages) or self.exe_path is not None

    def to_dict(self) -> dict[str, Any]:
        return {
            "game_dir": str(self.game_dir),
            "executable": str(self.exe_path) if self.exe_path else None,
            "data_dir": str(self.data_dir) if self.data_dir else None,
            "packages": [package.name for package in self.packages],
            "warnings": list(self.warnings),
            "ok": self.ok,
        }


def normalize_game_dir(path: Path | str, data_subdir: str = "data") -> Path:
    """Accept a game directory, ``th06nc.exe``, a DAT file or the data folder."""
    candidate = Path(path).expanduser()
    if candidate.is_file():
        suffix = candidate.suffix.lower()
        if suffix == ".exe":
            candidate = candidate.parent
        elif suffix == ".dat":
            parent = candidate.parent
            if parent.name.casefold() == Path(data_subdir).name.casefold():
                candidate = parent.parent
            else:
                candidate = parent
    elif candidate.is_dir():
        nested_data = candidate / data_subdir
        looks_like_data_dir = (
            candidate.name.casefold() == Path(data_subdir).name.casefold()
            and not nested_data.exists()
            and any(child.suffix.lower() == ".dat" for child in candidate.iterdir())
        )
        if looks_like_data_dir:
            candidate = candidate.parent
    return candidate.resolve()


def _find_case_insensitive(directory: Path, name: str) -> Path | None:
    target = name.casefold()
    try:
        for child in directory.iterdir():
            if child.is_file() and child.name.casefold() == target:
                return child
    except OSError:
        return None
    return None


def resolve_executable(game_dir: Path, executable: str) -> Path | None:
    configured = Path(executable).expanduser()
    if configured.is_absolute():
        if configured.is_file():
            return configured
        return _find_case_insensitive(configured.parent, configured.name)
    direct = game_dir / configured
    if direct.is_file():
        return direct
    if len(configured.parts) == 1:
        return _find_case_insensitive(game_dir, configured.name)
    return None


def _looks_like_pkgl(path: Path) -> bool:
    try:
        with path.open("rb") as stream:
            return stream.read(4) == PKGL_MAGIC
    except OSError:
        return False


def discover_game(
    path: Path | str,
    *,
    executable: str = "th06nc.exe",
    data_subdir: str = "data",
    package_filter: Iterable[str] = (),
) -> GameFiles:
    """Inspect the selected location and report what can be processed."""
    input_path = Path(path).expanduser()
    if not input_path.exists():
        return GameFiles(
            game_dir=input_path.resolve(),
            input_path=input_path.resolve(),
            warnings=[f"游戏路径不存在: {input_path}"],
        )

    game_dir = normalize_game_dir(input_path, data_subdir)
    files = GameFiles(game_dir=game_dir, input_path=input_path.resolve())
    if not game_dir.is_dir():
        files.warnings.append(f"不是有效的游戏目录: {game_dir}")
        return files

    files.exe_path = resolve_executable(game_dir, executable)
    if files.exe_path is None:
        files.warnings.append(
            f"未在游戏目录中找到 {executable}（可提取 DAT，但无法生成 EXE 资源清单）"
        )

    data_dir = game_dir / data_subdir
    if data_dir.is_dir():
        files.data_dir = data_dir
    else:
        files.warnings.append(f"未找到数据目录: {data_dir}")

    if files.data_dir is not None:
        requested = [
            item.strip()[:-4] if item.strip().lower().endswith(".dat") else item.strip()
            for item in package_filter
            if item.strip()
        ]
        requested_map = {item.casefold(): item for item in requested}
        found: list[Path] = []
        for child in sorted(files.data_dir.iterdir(), key=lambda item: item.name.casefold()):
            if not child.is_file() or child.suffix.lower() != ".dat":
                continue
            if requested_map and child.stem.casefold() not in requested_map:
                continue
            if not _looks_like_pkgl(child):
                files.warnings.append(f"已跳过非 PKGL 文件: {child.name}")
                continue
            found.append(child)
        files.packages = found
        if requested_map:
            found_stems = {item.stem.casefold() for item in found}
            missing = [
                original
                for key, original in requested_map.items()
                if key not in found_stems
            ]
            if missing:
                files.warnings.append(
                    "未找到指定的资源包: " + ", ".join(missing)
                )
        if not found:
            files.warnings.append(f"数据目录中没有可用的 PKGL 资源包: {files.data_dir}")

    return files
