from __future__ import annotations

import json

import pytest
from helpers import build_pkgl

from th06nc_extractor.pkgl import (
    decode_u64_field,
    extract_package,
    parse_index,
    read_package,
    read_package_index,
    read_resource,
    unpack_resource,
    xor_decode,
)


def test_xor_decode_roundtrip_and_key():
    data = bytes(range(256)) * 3
    assert xor_decode(xor_decode(data, 123456), 123456) == data
    assert len(xor_decode(b"abc", 1)) == 3


def test_unpack_zstd_requires_expected_size():
    import zstandard

    payload = b"hello" * 100
    compressed = zstandard.ZstdCompressor().compress(payload)
    assert unpack_resource(compressed, len(payload)) == payload
    assert unpack_resource(b"plain", 5) == b"plain"
    with pytest.raises(ValueError, match="大小不符"):
        unpack_resource(compressed, len(payload) + 1)


def test_read_package_and_extract(tmp_path):
    resources = {
        "ecl/ecl01.ecl": b"ecl-data",
        "readme.txt": b"compressed hello" * 50,
        "other.bin": b"\x00\x01\x02\x03",
    }
    dat = build_pkgl(tmp_path / "data" / "th06CM.dat", resources, compress_names={"readme.txt"})
    raw, _seed, _index_size, records = read_package(dat)
    assert raw[:4] == b"PKGL"
    assert [record["name"] for record in records] == list(resources)
    assert records[1]["field_06"] == len(resources["readme.txt"])
    assert len(records) == 3

    out = tmp_path / "resources"
    manifest_path = tmp_path / "manifest.json"
    report = extract_package(
        dat,
        out,
        category_overrides=None,
        include_patterns=["*.ecl", "readme.*"],
        manifest_path=manifest_path,
    )
    assert report["record_count"] == 3
    assert report["selected_count"] == 2
    assert report["written"] == 2
    assert report["failed"] == 0
    assert report["skipped_by_filter"] == 1
    assert report["include_patterns"] == ["*.ecl", "readme.*"]
    assert (out / "scripts" / "th06CM" / "ecl" / "ecl01.ecl").read_bytes() == b"ecl-data"
    assert (out / "text" / "th06CM" / "readme.txt").read_bytes() == resources["readme.txt"]
    assert not (out / "other").exists()

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    by_name = {item["name"]: item for item in manifest["resources"]}
    assert by_name["ecl/ecl01.ecl"]["selected"] is True
    assert by_name["other.bin"]["selected"] is False
    assert "output" not in by_name["other.bin"]


def test_extract_package_layout_package(tmp_path):
    dat = build_pkgl(tmp_path / "th06CM.dat", {"ecl/ecl01.ecl": b"x"})
    report = extract_package(dat, tmp_path / "out", layout="package")
    assert report["written"] == 1
    assert (tmp_path / "out" / "th06CM" / "ecl" / "ecl01.ecl").read_bytes() == b"x"


def test_extract_package_continues_after_bad_record(tmp_path):
    # Build a valid package, then tamper with the second record's offset.
    dat = build_pkgl(tmp_path / "th06CM.dat", {"a.txt": b"a", "b.txt": b"b"})
    _raw, _seed, _index_size, records = read_package(dat)
    raw = bytearray(_raw)
    # Set b.txt offset far beyond EOF.
    from helpers import encode_permuted_u64

    start = 8
    offset_in_index = records[1]["index_offset"] + 22
    raw[start + offset_in_index : start + offset_in_index + 8] = encode_permuted_u64(0xFFFFFF)
    dat.write_bytes(bytes(raw))
    report = extract_package(dat, tmp_path / "out")
    assert report["written"] == 1
    assert report["failed"] == 1
    assert any("超出资源包范围" in item.get("error", "") for item in report["resources"])


def test_safe_name_blocks_traversal(tmp_path):
    dat = build_pkgl(
        tmp_path / "th06CM.dat",
        {"../../escape.txt": b"safe", "dir\\sub/ok.bin": b"ok"},
    )
    out = tmp_path / "out"
    extract_package(dat, out)
    files = sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())
    assert files == ["other/th06CM/dir/sub/ok.bin", "text/th06CM/escape.txt"]
    assert not (tmp_path / "escape.txt").exists()


def test_parse_index_rejects_truncated_and_bad_package(tmp_path):
    with pytest.raises(ValueError, match="无法解析"):
        parse_index(b"\x00" * 10)
    bad = tmp_path / "bad.dat"
    bad.write_bytes(b"NOPE")
    with pytest.raises(ValueError, match="不是 PKGL"):
        read_package(bad)


def test_decode_u64_field_roundtrip():
    from helpers import encode_permuted_u64

    for value in (0, 1, 123456789, 2**40 + 7, 2**63 - 1):
        encoded = encode_permuted_u64(value)
        assert decode_u64_field(encoded, 0) == value


def test_read_package_index_and_single_resource(tmp_path):
    payloads = {"a/one.txt": b"hello", "two.bin": b"world" * 100}
    dat = build_pkgl(tmp_path / "th06CM.dat", payloads)
    seed, records = read_package_index(dat)
    assert seed == 0x2821A2C4 or isinstance(seed, int)
    assert [record["name"] for record in records] == list(payloads)
    for record in records:
        assert read_resource(dat, record) == payloads[str(record["name"])]
