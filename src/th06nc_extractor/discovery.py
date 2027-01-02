"""Locate the game executable and PKGL packages without relying on CWD."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

PKGL_MAGIC = b"PKGL"

EDITION_NEW_CLASSIC = "new_classic"
EDITION_CLASSIC = "classic"
EDITION_STANDARD = "standard"
EDITION_LABELS: dict[str, str] = {
    EDITION_NEW_CLASSIC: "新典（TH06NC）",
    EDITION_CLASSIC: "原典（TH06C）",
    EDITION_STANDARD: "原版 / 汉化版（标准 TH06 DAT）",
}

# Known Steam builds of 东方红魔乡:新典 (app 4659620), keyed by the SHA-256 of
# th06nc.exe. EXE hashes were collected from public documentation and local
# installs; build IDs come from the SteamDB depot 4659621 manifest history /
# patches table (public build 27438036); notice_date is the official notice
# date from the Steam news feed (Japan date).
#
# Note on version numbers: the game itself still shows "ver 1.03" (title
# screen of TH06C / TH06NC, and readme.txt in the game directory, identical
# in 1.0.6 and 1.0.8, with changelog entry "26/09/10 ver 1.03 -
# Classic/NewClassic").  That continues the original TH06 series numbering
# (last original release 1.02f) for both Classic and New Classic.  The 1.0.x
# numbers are the official release version numbers from the store update
# notices.  Build 25160848 is the only public Steam build before 1.0.6
# (2026-09-09).
KNOWN_NEW_CLASSIC_BUILDS: dict[str, dict[str, str]] = {
    "48630a42a2eb6762d0db2a7e0d151203efbe67220fef7d2f9d0d51857928ac82": {
        "build": "25306795",
        "version": "1.0.6",
        "notice_date": "2026-09-24",
    },
    "ef36252b990b9b4a402f7e1730758b3af0e924b7ed21f14c2df726987534c90d": {
        "build": "27253772",
        "version": "1.0.8",
        "notice_date": "2026-12-10",
    },
    "aaaf4bb974a4e652cd5a7a573af6c28104d5d413d7594df9115358c053f23b55": {
        "build": "27438036",
        "version": "1.0.8 之后的小更新",
        "notice_date": "2026-12-17",
    },
    "07850c8c6e469c0e82c13423e6d0d096a88d693455bdacacbb44c0aa3bcce473": {
        "build": "25160848",
        "version": "首发版本",
        "notice_date": "2026-09-09",
    },
}


def sha256_file(path: Path | str) -> str:
    """Return the SHA-256 hex digest of a file, read in 1 MiB chunks."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def edition_label(edition: str) -> str:
    """Human-readable label for a detected game edition."""
    return EDITION_LABELS.get(edition, edition)


@dataclass
class GameFiles:
    game_dir: Path
    exe_path: Path | None = None
    data_dir: Path | None = None
    packages: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    input_path: Path | None = None
    edition: str = EDITION_NEW_CLASSIC

    @property
    def ok(self) -> bool:
        return (
            self.edition != EDITION_STANDARD
            and self.game_dir.is_dir()
            and bool(self.packages or self.exe_path)
        )

    @property
    def has_game_assets(self) -> bool:
        return (
            self.edition != EDITION_STANDARD
            and (bool(self.packages) or self.exe_path is not None)
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "game_dir": str(self.game_dir),
            "edition": self.edition,
            "edition_label": edition_label(self.edition),
            "executable": str(self.exe_path) if self.exe_path else None,
            "data_dir": str(self.data_dir) if self.data_dir else None,
            "packages": [package.name for package in self.packages],
            "warnings": list(self.warnings),
            "ok": self.ok,
        }


def normalize_game_dir(path: Path | str, data_subdir: str = "data") -> Path:
    """Accept a game directory, EXE, DAT file or the data folder."""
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


def _looks_like_standard_th06(game_dir: Path) -> bool:
    """True for 2002 original / localized TH06 folders using standard DATs."""
    try:
        children = sorted(game_dir.iterdir(), key=lambda item: item.name.casefold())
    except OSError:
        return False
    for child in children:
        if not child.is_file() or child.suffix.lower() != ".dat":
            continue
        if child.name.casefold().startswith("th06") and not _looks_like_pkgl(child):
            return True
    return False


def _requested_package_map(package_filter: Iterable[str]) -> dict[str, str]:
    requested = [
        item.strip()[:-4] if item.strip().lower().endswith(".dat") else item.strip()
        for item in package_filter
        if item.strip()
    ]
    return {item.casefold(): item for item in requested}


def _scan_pkgl_directory(
    directory: Path | None,
    requested_map: dict[str, str],
    *,
    warn_non_pkgl: bool,
) -> tuple[list[Path], list[str]]:
    if directory is None or not directory.is_dir():
        return [], []
    try:
        children = sorted(directory.iterdir(), key=lambda item: item.name.casefold())
    except OSError as error:
        return [], [f"无法读取目录 {directory}: {error}"]

    found: list[Path] = []
    warnings: list[str] = []
    for child in children:
        if not child.is_file() or child.suffix.lower() != ".dat":
            continue
        if requested_map and child.stem.casefold() not in requested_map:
            continue
        if not _looks_like_pkgl(child):
            if warn_non_pkgl:
                warnings.append(f"已跳过非 PKGL 文件: {child.name}")
            continue
        found.append(child)
    return found, warnings


def _missing_package_warnings(
    found: list[Path], requested_map: dict[str, str]
) -> list[str]:
    if not requested_map:
        return []
    found_stems = {item.stem.casefold() for item in found}
    missing = [
        original
        for key, original in requested_map.items()
        if key not in found_stems
    ]
    if not missing:
        return []
    return ["未找到指定的资源包: " + ", ".join(missing)]


def discover_game(
    path: Path | str,
    *,
    executable: str = "th06nc.exe",
    data_subdir: str = "data",
    package_filter: Iterable[str] = (),
) -> GameFiles:
    """Inspect the selected location and report what can be processed.

    Three layouts are recognised automatically:

    * 新典（TH06NC）：``th06nc.exe`` + ``data/`` 下的 PKGL 资源包；
    * 原典（TH06C）：``th06c.exe`` + 游戏根目录下的 ``th06*.dat`` PKGL 资源包；
    * 原版 / 汉化版 TH06：标准 TH06 DAT（非 PKGL），会被明确标记为不支持，
      提示改用 ``thunpack``（https://github.com/VincentDirac/thunpack）/ ``thtk``，不会误认成原典。
    """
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

    requested_map = _requested_package_map(package_filter)
    nested_data = game_dir / data_subdir
    new_data_dir = nested_data if nested_data.is_dir() else None
    new_packages, new_package_warnings = _scan_pkgl_directory(
        new_data_dir, requested_map, warn_non_pkgl=True
    )
    # 原典把 PKGL 直接放在游戏根目录；根目录同时存在 msg*.dat 等普通文件，
    # 因此这里静默忽略非 PKGL 的 DAT，避免产生大量无关提示。
    classic_packages, _classic_ignored = _scan_pkgl_directory(
        game_dir, requested_map, warn_non_pkgl=False
    )
    # Layout detection must not depend on the package filter: asking for a
    # missing package should still report the directory as 原典 / 新典.
    new_has_pkgl = bool(
        _scan_pkgl_directory(new_data_dir, {}, warn_non_pkgl=False)[0]
    )
    classic_has_pkgl = bool(
        _scan_pkgl_directory(game_dir, {}, warn_non_pkgl=False)[0]
    )

    requested_name = Path(executable).name.casefold()
    new_exe = _find_case_insensitive(game_dir, "th06nc.exe")
    classic_exe = _find_case_insensitive(game_dir, "th06c.exe")
    configured_exe = resolve_executable(game_dir, executable)

    if requested_name == "th06c.exe" and classic_has_pkgl:
        edition = EDITION_CLASSIC
    elif new_has_pkgl:
        edition = EDITION_NEW_CLASSIC
    elif classic_has_pkgl:
        edition = EDITION_CLASSIC
    elif _looks_like_standard_th06(game_dir):
        edition = EDITION_STANDARD
    else:
        edition = EDITION_NEW_CLASSIC
    files.edition = edition

    if edition == EDITION_STANDARD:
        files.data_dir = None
        files.packages = []
        files.exe_path = (
            _find_case_insensitive(game_dir, "th06.exe") or classic_exe
        )
        files.warnings.append(
            "检测到标准 TH06 DAT（原版 / 汉化版），不是原典 PKGL；"
            "请使用 thunpack（https://github.com/VincentDirac/thunpack）或 thtk/thdat 解包"
        )
        files.warnings.append(
            "本工具直接处理原典（th06c.exe + 根目录 PKGL 资源包）"
            "和新典（th06nc.exe + data/PKGL 资源包）"
        )
        return files

    preferred_exe = classic_exe if edition == EDITION_CLASSIC else new_exe
    if requested_name in {"th06nc.exe", "th06c.exe"}:
        files.exe_path = preferred_exe or configured_exe
    else:
        files.exe_path = configured_exe or preferred_exe

    if edition == EDITION_CLASSIC:
        files.data_dir = game_dir
        files.packages = classic_packages
        if files.exe_path is None:
            files.warnings.append(
                "未在游戏目录中找到 th06c.exe"
                "（可提取 DAT，但无法生成 EXE 资源清单）"
            )
        files.warnings.extend(
            _missing_package_warnings(classic_packages, requested_map)
        )
        if not classic_packages:
            files.warnings.append(
                f"原典游戏目录中没有可用的 PKGL 资源包: {game_dir}"
            )
        return files

    files.data_dir = new_data_dir
    files.packages = new_packages
    if files.exe_path is None:
        files.warnings.append(
            f"未在游戏目录中找到 {executable}"
            "（可提取 DAT，但无法生成 EXE 资源清单）"
        )
    if new_data_dir is None:
        files.warnings.append(f"未找到数据目录: {nested_data}")
    else:
        files.warnings.extend(new_package_warnings)
        files.warnings.extend(
            _missing_package_warnings(new_packages, requested_map)
        )
        if not new_packages:
            files.warnings.append(
                f"数据目录中没有可用的 PKGL 资源包: {files.data_dir}"
            )
    return files
