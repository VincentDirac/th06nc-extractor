"""Application configuration persisted as a small TOML file."""

from __future__ import annotations

import copy
import json
import os
import sys
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from .errors import ConfigError

APP_NAME = "th06nc-extractor"
CONFIG_ENV = "TH06NC_CONFIG"
VALID_LAYOUTS = ("category", "package")


@dataclass
class AppConfig:
    """User-configurable options.

    An empty ``output_dir`` means "use ``<game_dir>-extracted`` next to the game
    directory". Steps are independent switches so the pipeline can be as small
    or as complete as the user wants.
    """

    game_dir: str = ""
    output_dir: str = ""
    handoff_dir: str = ""
    executable: str = "th06nc.exe"
    data_dir: str = "data"
    packages: list[str] = field(default_factory=list)
    include_patterns: list[str] = field(default_factory=list)
    layout: str = "category"
    extract_packages: bool = True
    collect_exe_resources: bool = True
    decode_msgpack: bool = True
    localization_tables: bool = True
    parse_ecl: bool = True
    use_thecl: bool = True
    convert_bgm: bool = True
    bgm_dirs: list[str] = field(default_factory=lambda: ["bgm", "bgm2"])
    embed_bgm_loop_points: bool = False
    convert_textures: bool = True
    skip_existing_textures: bool = True
    texture_workers: int = 0
    ffmpeg_path: str = ""
    thecl_path: str = ""
    thecl_map_path: str = ""
    clean_output: bool = False
    category_overrides: dict[str, str] = field(default_factory=dict)

    @classmethod
    def field_names(cls) -> tuple[str, ...]:
        return tuple(item.name for item in fields(cls))

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AppConfig:
        if not isinstance(data, dict):
            raise ConfigError("配置文件顶层必须是 TOML 表")
        known = set(cls.field_names())
        unknown = sorted(set(data) - known)
        if unknown:
            raise ConfigError(f"配置文件包含未知配置项: {', '.join(unknown)}")
        config = cls()
        for key, value in data.items():
            current = getattr(config, key)
            if isinstance(current, bool):
                if not isinstance(value, bool):
                    raise ConfigError(f"配置项 {key} 必须是布尔值")
            elif isinstance(current, int):
                if isinstance(value, bool) or not isinstance(value, int):
                    raise ConfigError(f"配置项 {key} 必须是整数")
            elif isinstance(current, str):
                if not isinstance(value, str):
                    raise ConfigError(f"配置项 {key} 必须是字符串")
            elif key in {"packages", "include_patterns", "bgm_dirs"}:
                if not isinstance(value, list) or not all(
                    isinstance(item, str) for item in value
                ):
                    raise ConfigError(f"配置项 {key} 必须是字符串列表")
                value = [item.strip() for item in value if item.strip()]
            elif key == "category_overrides" and (
                not isinstance(value, dict)
                or not all(
                    isinstance(k, str) and isinstance(v, str)
                    for k, v in value.items()
                )
            ):
                raise ConfigError("配置项 category_overrides 必须是字符串映射表")
            setattr(config, key, value)
        return config.validate()

    def to_dict(self) -> dict[str, Any]:
        return {name: copy.deepcopy(getattr(self, name)) for name in self.field_names()}

    def validate(self) -> AppConfig:
        self.handoff_dir = self.handoff_dir.strip()
        if self.layout not in VALID_LAYOUTS:
            raise ConfigError(
                f"layout 必须是 {' 或 '.join(VALID_LAYOUTS)}，当前为 {self.layout!r}"
            )
        if isinstance(self.texture_workers, bool) or not isinstance(
            self.texture_workers, int
        ):
            raise ConfigError("texture_workers 必须是整数")
        if not 0 <= self.texture_workers <= 16:
            raise ConfigError(
                "texture_workers 必须在 0 到 16 之间（0=自动，1=关闭多线程）"
            )
        if not self.executable.strip():
            raise ConfigError("executable 不能为空")
        data_dir = Path(self.data_dir)
        if not self.data_dir.strip() or data_dir.is_absolute() or ".." in data_dir.parts:
            raise ConfigError("data_dir 必须是游戏目录内的相对目录名")
        if ".." in Path(self.executable).parts:
            raise ConfigError("executable 不能包含 '..'")
        seen: set[str] = set()
        normalized_packages: list[str] = []
        for raw in self.packages:
            name = raw.strip()
            if name.lower().endswith(".dat"):
                name = name[:-4]
            if not name or "/" in name or "\\" in name or ".." in name:
                raise ConfigError(f"无效的资源包名称: {raw!r}")
            folded = name.casefold()
            if folded not in seen:
                seen.add(folded)
                normalized_packages.append(name)
        self.packages = normalized_packages
        self.include_patterns = [
            pattern.strip()
            for pattern in self.include_patterns
            if pattern.strip()
        ]
        normalized_bgm_dirs: list[str] = []
        seen_bgm_dirs: set[str] = set()
        for raw in self.bgm_dirs:
            item = raw.strip().replace("\\", "/")
            if not item:
                continue
            if (
                item.startswith("/")
                or (len(item) >= 2 and item[1] == ":")
                or ".." in Path(item).parts
            ):
                raise ConfigError("bgm_dirs 必须是游戏 data 目录内的相对目录名")
            folded = item.casefold()
            if folded not in seen_bgm_dirs:
                seen_bgm_dirs.add(folded)
                normalized_bgm_dirs.append(item)
        self.bgm_dirs = normalized_bgm_dirs
        normalized_overrides: dict[str, str] = {}
        for suffix, category in self.category_overrides.items():
            key = suffix.strip().lower()
            if not key:
                continue
            if not key.startswith("."):
                key = "." + key
            value = category.strip()
            if not value:
                raise ConfigError(f"扩展名 {key} 的分类名不能为空")
            normalized_overrides[key] = value
        self.category_overrides = normalized_overrides
        return self

    def to_toml(self) -> str:
        lines = [
            "# th06nc-extractor 配置文件",
            "# 留空 output_dir 时，默认输出到游戏目录旁的 <游戏目录名>-extracted",
            "",
        ]
        for item in fields(self):
            if item.name == "category_overrides":
                continue
            lines.append(f"{item.name} = {_toml_value(getattr(self, item.name))}")
        if self.category_overrides:
            lines.extend(["", "[category_overrides]"])
            for suffix, category in sorted(self.category_overrides.items()):
                lines.append(f"{_toml_value(suffix)} = {_toml_value(category)}")
        return "\n".join(lines) + "\n"


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_toml_value(item) for item in value) + "]"
    raise ConfigError(f"无法写入配置值: {value!r}")


def default_config_path() -> Path:
    override = os.environ.get(CONFIG_ENV)
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Roaming"
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        base = os.environ.get("XDG_CONFIG_HOME")
        root = Path(base) if base else Path.home() / ".config"
    return root / APP_NAME / "config.toml"


def load_config(path: Path | str | None = None) -> AppConfig:
    """Load config from *path* (or the default location). Missing file -> defaults."""
    config_path = Path(path).expanduser() if path is not None else default_config_path()
    if not config_path.exists():
        return AppConfig().validate()
    if not config_path.is_file():
        raise ConfigError(f"配置路径不是文件: {config_path}")
    try:
        with config_path.open("rb") as stream:
            data = tomllib.load(stream)
    except tomllib.TOMLDecodeError as error:
        raise ConfigError(f"配置文件解析失败 ({config_path}): {error}") from error
    except OSError as error:
        raise ConfigError(f"无法读取配置文件 ({config_path}): {error}") from error
    return AppConfig.from_dict(data)


def save_config(config: AppConfig, path: Path | str | None = None) -> Path:
    """Validate and atomically write *config*, returning the written path."""
    config.validate()
    config_path = Path(path).expanduser() if path is not None else default_config_path()
    config_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = config_path.with_name(config_path.name + ".tmp")
    try:
        temporary.write_text(config.to_toml(), encoding="utf-8", newline="\n")
        temporary.replace(config_path)
    except OSError as error:
        raise ConfigError(f"无法写入配置文件 ({config_path}): {error}") from error
    return config_path


def parse_config_value(key: str, raw: str) -> Any:
    """Parse a CLI ``config set`` value according to the target field type."""
    if key not in AppConfig.field_names():
        raise ConfigError(f"未知配置项: {key}")
    default = getattr(AppConfig(), key)
    if isinstance(default, bool):
        lowered = raw.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off"}:
            return False
        raise ConfigError(f"配置项 {key} 需要布尔值 (true/false)，收到 {raw!r}")
    if isinstance(default, int):
        try:
            return int(raw.strip())
        except ValueError as error:
            raise ConfigError(f"配置项 {key} 需要整数，收到 {raw!r}") from error
    if key in {"packages", "include_patterns", "bgm_dirs"}:
        return [item.strip() for item in raw.split(",") if item.strip()]
    if key == "category_overrides":
        try:
            value = json.loads(raw)
        except json.JSONDecodeError as error:
            raise ConfigError("category_overrides 需要 JSON 对象，例如 {\".bin\":\"other\"}") from error
        if not isinstance(value, dict):
            raise ConfigError("category_overrides 需要 JSON 对象")
        return value
    return raw


def update_config_values(config: AppConfig, pairs: list[tuple[str, str]]) -> AppConfig:
    """Return a validated copy with ``key/value`` overrides applied."""
    updated = copy.deepcopy(config)
    for key, raw in pairs:
        setattr(updated, key, parse_config_value(key, raw))
    return updated.validate()
