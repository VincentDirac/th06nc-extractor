from __future__ import annotations

import tomllib

import pytest

from th06nc_extractor.config import (
    AppConfig,
    default_config_path,
    load_config,
    parse_config_value,
    save_config,
    update_config_values,
)
from th06nc_extractor.errors import ConfigError


def test_config_roundtrip(tmp_path):
    config = AppConfig(
        game_dir=str(tmp_path / "game"),
        output_dir=str(tmp_path / "out"),
        handoff_dir=str(tmp_path / "handoff"),
        packages=["th06CM.dat", "th06ST"],
        include_patterns=["*.ecl", " !*.dds ", ""],
        layout="package",
        extract_packages=False,
        parse_ecl=False,
        use_thecl=False,
        convert_bgm=False,
        bgm_dirs=["bgm", "bgm2", "bgm", "extra\\sub"],
        embed_bgm_loop_points=True,
        texture_workers=3,
        category_overrides={"bin": "other", ".wav": "audio/voice"},
        thecl_path="D:/tools/thecl.exe",
    ).validate()
    assert config.packages == ["th06CM", "th06ST"]
    assert config.include_patterns == ["*.ecl", "!*.dds"]
    assert config.bgm_dirs == ["bgm", "bgm2", "extra/sub"]
    assert config.category_overrides == {".bin": "other", ".wav": "audio/voice"}

    path = tmp_path / "config.toml"
    save_config(config, path)
    loaded = load_config(path)
    assert loaded.to_dict() == config.to_dict()
    parsed = tomllib.loads(path.read_text(encoding="utf-8"))
    assert parsed["handoff_dir"] == str(tmp_path / "handoff")
    assert parsed["packages"] == ["th06CM", "th06ST"]
    assert parsed["bgm_dirs"] == ["bgm", "bgm2", "extra/sub"]
    assert parsed["embed_bgm_loop_points"] is True
    assert parsed["texture_workers"] == 3
    assert parsed["category_overrides"][".bin"] == "other"


def test_missing_config_returns_defaults(tmp_path):
    config = load_config(tmp_path / "does-not-exist.toml")
    assert config.game_dir == ""
    assert config.layout == "category"
    assert config.parse_ecl is True
    assert config.use_thecl is True
    assert config.convert_bgm is True
    assert config.bgm_dirs == ["bgm", "bgm2"]
    assert config.embed_bgm_loop_points is False
    assert config.texture_workers == 0


def test_config_env_override(tmp_path, monkeypatch):
    target = tmp_path / "custom.toml"
    monkeypatch.setenv("TH06NC_CONFIG", str(target))
    assert default_config_path() == target
    save_config(AppConfig(game_dir="G:/TH06"), target)
    assert load_config().game_dir == "G:/TH06"


@pytest.mark.parametrize(
    ("content", "message"),
    [
        ("unknown_key = 1\n", "未知配置项"),
        ('layout = "flat"\n', "layout"),
        ("parse_ecl = 1\n", "布尔值"),
        ('texture_workers = "four"\n', "整数"),
        ("texture_workers = true\n", "整数"),
        ("texture_workers = 17\n", "0 到 16"),
        ("texture_workers = -1\n", "0 到 16"),
        ("packages = [1, 2]\n", "字符串列表"),
        ('data_dir = "C:/absolute"\n', "data_dir"),
        ('data_dir = "../data"\n', "data_dir"),
        ('executable = "../evil.exe"\n', "executable"),
        ('packages = ["../escape"]\n', "无效的资源包名称"),
        ('bgm_dirs = ["../outside"]\n', "bgm_dirs"),
        ('bgm_dirs = ["C:/absolute"]\n', "bgm_dirs"),
        ('bgm_dirs = ["/root"]\n', "bgm_dirs"),
    ],
)
def test_config_validation_errors(tmp_path, content, message):
    path = tmp_path / "bad.toml"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ConfigError, match=message):
        load_config(path)


def test_config_invalid_toml(tmp_path):
    path = tmp_path / "broken.toml"
    path.write_text("layout = [", encoding="utf-8")
    with pytest.raises(ConfigError, match="解析失败"):
        load_config(path)


def test_parse_config_value():
    assert parse_config_value("parse_ecl", "no") is False
    assert parse_config_value("parse_ecl", "on") is True
    assert parse_config_value("packages", " a , b.dat ,") == ["a", "b.dat"]
    assert parse_config_value("bgm_dirs", "bgm, bgm2") == ["bgm", "bgm2"]
    assert parse_config_value("embed_bgm_loop_points", "true") is True
    assert parse_config_value("texture_workers", " 4 ") == 4
    assert parse_config_value("category_overrides", '{"log":"text"}') == {"log": "text"}
    with pytest.raises(ConfigError):
        parse_config_value("parse_ecl", "maybe")
    with pytest.raises(ConfigError):
        parse_config_value("texture_workers", "four")
    with pytest.raises(ConfigError):
        parse_config_value("nope", "1")


def test_update_config_values(tmp_path):
    base = AppConfig()
    updated = update_config_values(
        base,
        [
            ("game_dir", str(tmp_path)),
            ("packages", "th06CM, th06ST.dat"),
            ("include_patterns", "*.ecl,!*.dds"),
            ("parse_ecl", "false"),
        ],
    )
    assert updated.game_dir == str(tmp_path)
    assert updated.packages == ["th06CM", "th06ST"]
    assert updated.include_patterns == ["*.ecl", "!*.dds"]
    assert updated.parse_ecl is False
    assert base.game_dir == ""  # original untouched
