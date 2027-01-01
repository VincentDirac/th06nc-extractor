"""PKGL package decoder used by TH06 New Classic DAT files."""

from __future__ import annotations

import json
import re
import struct
import zlib
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any, NotRequired, TypedDict

import zstandard

from .resources import resource_relative_path, resource_selected

MASK64 = (1 << 64) - 1
SAFE_NAME = re.compile(r"[^A-Za-z0-9_.-]+")
ZSTD_MAGIC = b"\x28\xb5\x2f\xfd"


class PkglRecord(TypedDict):
    """One entry of a PKGL package index (plus extraction annotations)."""

    index_offset: int
    flags: int
    seed: int
    field_06: int
    size: int
    offset: int
    name: str
    selected: NotRequired[bool]
    output: NotRequired[str]
    decoded_size: NotRequired[int]
    error: NotRequired[str]


def mix(value: int) -> int:
    value &= MASK64
    value ^= value >> 30
    value = (value * 0xBF58476D1CE4E5B9) & MASK64
    value ^= value >> 27
    value = (value * 0x94D049BB133111EB) & MASK64
    return (value ^ (value >> 31)) & MASK64


def xor_key(seed: int) -> bytes:
    seed &= 0xFFFFFFFF
    first = (
        (((seed * 0x9E3779B1) + 1) ^ (seed << 32)) + 0x9E3779B97F4A7C15
    ) & MASK64
    second = (first + 0x9E3779B97F4A7C15) & MASK64
    return mix(first).to_bytes(8, "little") + mix(second).to_bytes(8, "little")


def xor_decode(data: bytes, seed: int) -> bytes:
    key = xor_key(seed)
    # Repeating the 16-byte key first makes the hot loop a C-level XOR.
    stream = key * (len(data) // len(key)) + key[: len(data) % len(key)]
    return (int.from_bytes(data, "big") ^ int.from_bytes(stream, "big")).to_bytes(
        len(data), "big"
    )


def unpack_resource(data: bytes, expected_size: int) -> bytes:
    if data[:4] != ZSTD_MAGIC:
        return data
    decoded = zstandard.ZstdDecompressor().decompress(
        data, max_output_size=expected_size
    )
    if len(decoded) != expected_size:
        raise ValueError(
            f"Zstd 解压后大小不符: 期望 {expected_size}, 实际 {len(decoded)}"
        )
    return decoded


def decode_u64_field(data: bytes, offset: int) -> int:
    order = (
        offset + 6,
        offset + 7,
        offset + 5,
        offset + 4,
        offset + 3,
        offset + 2,
        offset + 1,
        offset,
    )
    return int.from_bytes(bytes(data[index] for index in order), "big")


def parse_index(index: bytes) -> list[PkglRecord]:
    records: list[PkglRecord] = []
    cursor = 0
    while cursor + 0x20 <= len(index):
        record = index[cursor : cursor + 0x20]
        name_length = struct.unpack_from("<H", record, 0x1E)[0]
        end = cursor + 0x20 + name_length
        if end > len(index):
            raise ValueError(f"索引 0x{cursor:X} 处的资源名被截断")
        name = index[cursor + 0x20 : end].decode("utf-8", errors="replace")
        records.append(
            {
                "index_offset": cursor,
                "flags": record[0],
                "seed": struct.unpack_from("<I", record, 2)[0],
                "field_06": decode_u64_field(record, 6),
                "size": decode_u64_field(record, 14),
                "offset": decode_u64_field(record, 22),
                "name": name,
            }
        )
        cursor = end
    if cursor != len(index):
        raise ValueError(f"索引末尾有 {len(index) - cursor} 字节无法解析")
    return records


def safe_name(name: str, fallback: str) -> Path:
    """Turn a package resource name into a traversal-safe relative path."""
    normalized = name.replace("\\", "/").lstrip("/")
    parts = [
        SAFE_NAME.sub("_", part)
        for part in normalized.split("/")
        if part not in ("", ".", "..")
    ]
    return Path(*parts) if parts else Path(fallback)


def read_package(dat: Path) -> tuple[bytes, int, int, list[PkglRecord]]:
    raw = dat.read_bytes()
    if raw[:4] != b"PKGL":
        raise ValueError(f"{dat} 不是 PKGL 文件")
    if len(raw) < 8:
        raise ValueError(f"{dat} 文件头不完整")
    index_size = struct.unpack_from("<I", raw, 4)[0]
    try:
        package_seed = zlib.crc32(dat.stem.encode("ascii")) & 0xFFFFFFFF
    except UnicodeEncodeError as error:
        raise ValueError(f"资源包文件名必须为 ASCII: {dat.name}") from error
    encrypted_index = raw[8 : 8 + index_size]
    if len(encrypted_index) != index_size:
        raise ValueError(f"{dat.name} 的索引超出文件末尾")
    records = parse_index(xor_decode(encrypted_index, package_seed))
    return raw, package_seed, index_size, records


def read_package_index(dat: Path) -> tuple[int, list[PkglRecord]]:
    """Read only the PKGL header and index, without loading payload data.

    Used when only one resource is needed (for example the GUI diff viewer
    inspecting a single file inside a multi-hundred-megabyte DAT).
    """
    with dat.open("rb") as stream:
        header = stream.read(8)
        if len(header) < 8:
            raise ValueError(f"{dat} 文件头不完整")
        if header[:4] != b"PKGL":
            raise ValueError(f"{dat} 不是 PKGL 文件")
        index_size = struct.unpack_from("<I", header, 4)[0]
        try:
            package_seed = zlib.crc32(dat.stem.encode("ascii")) & 0xFFFFFFFF
        except UnicodeEncodeError as error:
            raise ValueError(f"资源包文件名必须为 ASCII: {dat.name}") from error
        encrypted_index = stream.read(index_size)
    if len(encrypted_index) != index_size:
        raise ValueError(f"{dat.name} 的索引超出文件末尾")
    records = parse_index(xor_decode(encrypted_index, package_seed))
    return package_seed, records


def read_resource(
    dat: Path, record: PkglRecord, *, file_size: int | None = None
) -> bytes:
    """Decode one resource by reading only its own bytes from *dat*."""
    offset = int(record["offset"])
    size = int(record["size"])
    end = offset + size
    if offset < 0 or size < 0:
        raise ValueError(f"资源 {record['name']} 的偏移或大小无效")
    if file_size is None:
        file_size = dat.stat().st_size
    if end > file_size:
        raise ValueError(f"资源 {record['name']} 超出资源包范围")
    with dat.open("rb") as stream:
        stream.seek(offset)
        blob = stream.read(size)
    if len(blob) != size:
        raise ValueError(f"资源 {record['name']} 数据不完整")
    decoded = xor_decode(blob, int(record["seed"]))
    return unpack_resource(decoded, int(record["field_06"]))


def extract_package(
    dat: Path,
    resources_dir: Path,
    *,
    package: str | None = None,
    layout: str = "category",
    category_overrides: Mapping[str, str] | None = None,
    include_patterns: Iterable[str] = (),
    manifest_path: Path | None = None,
) -> dict[str, Any]:
    """Decode one DAT package directly into its final (category) location.

    ``include_patterns`` selects a subset of resources; unselected records are
    still listed in the manifest (``selected: false``) so the EXE audit keeps a
    complete catalog while extraction and the audit cover only selected files.
    """
    package_name = package or dat.stem
    patterns = [pattern.strip() for pattern in include_patterns if pattern.strip()]
    raw, package_seed, index_size, records = read_package(dat)
    resources_dir.mkdir(parents=True, exist_ok=True)
    manifest: list[PkglRecord] = []
    written = 0
    selected_count = 0
    skipped_by_filter = 0

    for number, record in enumerate(records):
        resource_name = str(record["name"])
        if not resource_selected(resource_name, patterns):
            record["selected"] = False
            manifest.append(record)
            skipped_by_filter += 1
            continue
        record["selected"] = True
        selected_count += 1
        offset = int(record["offset"])
        size = int(record["size"])
        end = offset + size
        if offset < 0 or size < 0 or end > len(raw):
            record["error"] = "数据超出资源包范围"
            manifest.append(record)
            continue
        try:
            decoded = xor_decode(raw[offset:end], int(record["seed"]))
            decoded = unpack_resource(decoded, int(record["field_06"]))
            resource_path = safe_name(resource_name, f"unnamed_{number:05d}.bin")
            relative_output = resource_relative_path(
                package_name, resource_path, layout, category_overrides
            )
            destination = resources_dir / relative_output
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(decoded)
        except Exception as error:  # noqa: BLE001 - keep going so one bad record does not lose a package
            record["error"] = f"{type(error).__name__}: {error}"
            manifest.append(record)
            continue
        record["output"] = relative_output.as_posix()
        record["decoded_size"] = len(decoded)
        manifest.append(record)
        written += 1

    report: dict[str, Any] = {
        "package": package_name,
        "source": dat.name,
        "package_seed": package_seed,
        "layout": layout,
        "include_patterns": patterns,
        "index_size": index_size,
        "record_count": len(records),
        "selected_count": selected_count,
        "written": written,
        "failed": selected_count - written,
        "skipped_by_filter": skipped_by_filter,
        "resources": manifest,
    }
    if manifest_path is not None:
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
            newline="\n",
        )
    return report
