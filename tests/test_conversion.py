from __future__ import annotations

import json

import msgpack
import pytest
from helpers import pack_msgpack
from PIL import Image

from th06nc_extractor.localization import (
    load_table_entries,
    process_localization,
    split_languages,
)
from th06nc_extractor.msgpack_codec import decode_bytes, decode_file, json_value
from th06nc_extractor.textures import convert_dds


def test_json_value_bytes_and_ext():
    assert json_value(b"ok") == "ok"
    encoded = json_value(b"\xff\x00")
    assert encoded["__type__"] == "bytes"
    ext = json_value(msgpack.ExtType(7, b"\x01\x02"))
    assert ext == {"__type__": "ext", "code": 7, "data_base64": "AQI="}
    assert json_value({1: b"a", "k": [msgpack.ExtType(1, b"")]}) == {
        "1": "a",
        "k": [{"__type__": "ext", "code": 1, "data_base64": ""}],
    }


def test_decode_bytes_and_file(tmp_path):
    packed = pack_msgpack({"a": 1, "b": b"\xfe"})
    assert decode_bytes(packed) == {"a": 1, "b": {"__type__": "bytes", "base64": "/g=="}}
    destination = tmp_path / "decoded" / "sample.json"
    source = tmp_path / "source.msgpack"
    source.write_bytes(packed)
    result = decode_file(source, destination)
    assert result["a"] == 1
    assert json.loads(destination.read_text(encoding="utf-8"))["a"] == 1
    with pytest.raises(ValueError, match="没有 MessagePack"):
        decode_bytes(b"")


def test_split_languages_and_tables():
    data = {
        "greeting": {"ja": "こんにちは", "zh-CN": "你好", "en": "Hello"},
        "only_ja": {"ja": "テスト"},
        "empty": {"zh-CN": ""},
        "not_a_dict": 5,
    }
    split = split_languages(data)
    assert split == {
        "en": {"greeting": "Hello"},
        "ja": {"greeting": "こんにちは", "only_ja": "テスト"},
        "zh-CN": {"greeting": "你好", "empty": ""},
    }
    rows, missing_ja, missing_zh = load_table_entries(data)
    assert rows == [{"key": "greeting", "ja": "こんにちは", "zh-CN": "你好"}]
    assert missing_ja == 1  # empty
    assert missing_zh == 2  # only_ja, empty


def test_process_localization(tmp_path):
    source = tmp_path / "localization.msgpack.json"
    payload = {
        "greeting": {"ja": "こんにちは", "zh-CN": "你好"},
        "line|break": {"ja": "一行目\n二行目", "zh-CN": "第一行|第二行"},
        "only_ja": {"ja": "テスト"},
    }
    source.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    result = process_localization(source)
    assert result.languages == {"ja": 3, "zh-CN": 2}
    assert result.table_rows == 2
    assert result.missing_ja == 0
    assert result.missing_zh_cn == 1
    assert (tmp_path / "localization_ja.json").is_file()
    assert (tmp_path / "localization_zh-CN.json").is_file()
    rows = json.loads((tmp_path / "localization_ja.json").read_text(encoding="utf-8"))
    assert rows["only_ja"] == "テスト"
    csv_text = (tmp_path / "localization_ja_zh-CN.csv").read_text(encoding="utf-8-sig")
    assert "greeting,こんにちは,你好" in csv_text
    markdown = (tmp_path / "localization_ja_zh-CN.md").read_text(encoding="utf-8")
    assert "line\\|break" in markdown
    assert "第一行\\|第二行" in markdown
    assert "<br>" in markdown


def test_process_localization_rejects_non_multilingual(tmp_path):
    source = tmp_path / "localization.msgpack.json"
    source.write_text('{"plain": "value"}', encoding="utf-8")
    with pytest.raises(ValueError, match="不是多语言"):
        process_localization(source)


def test_convert_dds_native_bc1(tmp_path):
    from helpers import make_dds_bc1

    source = tmp_path / "test.dds"
    source.write_bytes(make_dds_bc1())
    destination = tmp_path / "out" / "test.png"
    result = convert_dds(source, destination)
    assert result.ok, result.error
    assert result.decoder == "native-bc1"
    with Image.open(destination) as image:
        assert image.size == (4, 4)
        assert image.mode == "RGBA"
        assert image.getpixel((0, 0)) == (255, 0, 0, 255)


def test_convert_dds_uncompressed_bgra(tmp_path):
    from helpers import make_dds_bgra

    source = tmp_path / "ui.dds"
    source.write_bytes(make_dds_bgra())
    destination = tmp_path / "out" / "ui.png"
    result = convert_dds(source, destination)
    assert result.ok, result.error
    assert result.decoder == "native-bgra"
    with Image.open(destination) as image:
        assert image.size == (2, 2)
        assert image.mode == "RGBA"
        assert image.getpixel((0, 0)) == (255, 0, 0, 255)
        assert image.getpixel((1, 0)) == (0, 255, 0, 128)
        assert image.getpixel((0, 1)) == (0, 0, 255, 0)
        assert image.getpixel((1, 1)) == (30, 20, 10, 40)


def test_convert_dds_uncompressed_truncated(tmp_path):
    from helpers import make_dds_bgra

    source = tmp_path / "short.dds"
    data = make_dds_bgra()
    source.write_bytes(data[:-8])
    result = convert_dds(source, tmp_path / "short.png")
    assert not result.ok
    assert "像素数据不足" in result.error


def test_convert_dds_invalid_inputs(tmp_path):
    missing = convert_dds(tmp_path / "missing.dds", tmp_path / "x.png")
    assert not missing.ok and "读取失败" in missing.error

    empty = tmp_path / "empty.dds"
    empty.write_bytes(b"")
    assert "为空" in convert_dds(empty, tmp_path / "x.png").error

    bad = tmp_path / "bad.dds"
    bad.write_bytes(b"not a dds")
    assert "文件头无效" in convert_dds(bad, tmp_path / "x.png").error

    # Valid header but unsupported format and no FFmpeg available -> graceful failure.
    unsupported = tmp_path / "unsupported.dds"
    header = bytearray(128)
    header[:4] = b"DDS "
    header[84:88] = b"ZZZZ"
    unsupported.write_bytes(bytes(header) + b"\x00" * 16)
    result = convert_dds(unsupported, tmp_path / "x.png", ffmpeg=None)
    assert not result.ok


def test_decode_image_bytes_dds_and_png(tmp_path):
    import io

    from helpers import make_dds_bc1, make_dds_bgra

    from th06nc_extractor.textures import decode_image_bytes

    bc1 = decode_image_bytes(make_dds_bc1())
    assert bc1.size == (4, 4)
    assert bc1.getpixel((0, 0)) == (255, 0, 0, 255)

    bgra = decode_image_bytes(make_dds_bgra())
    assert bgra.size == (2, 2)
    assert bgra.getpixel((0, 0)) == (255, 0, 0, 255)

    buffer = io.BytesIO()
    Image.new("RGB", (3, 2), (0, 255, 0)).save(buffer, "PNG")
    png = decode_image_bytes(buffer.getvalue(), ".png")
    assert png.size == (3, 2)
    assert png.getpixel((1, 1)) == (0, 255, 0, 255)


def test_resolve_texture_workers(monkeypatch):
    from th06nc_extractor import textures

    assert textures.resolve_texture_workers(1) == 1
    assert textures.resolve_texture_workers(4) == 4
    monkeypatch.setattr(textures.os, "cpu_count", lambda: 16)
    assert textures.resolve_texture_workers(0) == 3
    monkeypatch.setattr(textures.os, "cpu_count", lambda: 4)
    assert textures.resolve_texture_workers(0) == 2
    monkeypatch.setattr(textures.os, "cpu_count", lambda: 2)
    assert textures.resolve_texture_workers(0) == 1
    monkeypatch.setattr(textures.os, "cpu_count", lambda: 1)
    assert textures.resolve_texture_workers(0) == 1


def test_texture_memory_estimate_and_budget(tmp_path):
    from helpers import make_dds_bgra

    from th06nc_extractor.textures import (
        TEXTURE_BYTES_PER_PIXEL,
        TEXTURE_MEMORY_BUDGET,
        TextureMemoryBudget,
        estimate_texture_memory,
    )

    source = tmp_path / "ui.dds"
    source.write_bytes(make_dds_bgra(6, 5))
    assert estimate_texture_memory(source) == 6 * 5 * TEXTURE_BYTES_PER_PIXEL
    assert estimate_texture_memory(tmp_path / "missing.dds") == TEXTURE_MEMORY_BUDGET
    (tmp_path / "garbage.dds").write_bytes(b"not a dds")
    assert estimate_texture_memory(tmp_path / "garbage.dds") == TEXTURE_MEMORY_BUDGET

    budget = TextureMemoryBudget(budget=10)
    reserved = budget.acquire(6)
    assert reserved == 6
    budget.release(reserved)
    # Requests larger than the whole budget are clamped so one huge texture
    # can still run alone without deadlocking the pool.
    reserved = budget.acquire(999)
    assert reserved == 10
    budget.release(reserved)
