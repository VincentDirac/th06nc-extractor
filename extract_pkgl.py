from __future__ import annotations

import argparse
import json
import re
import struct
import zstandard
import zlib
from pathlib import Path

MASK64 = (1 << 64) - 1
SAFE_NAME = re.compile(r"[^A-Za-z0-9_.-]+")


def mix(value: int) -> int:
    value &= MASK64
    value ^= value >> 30
    value = (value * 0xBF58476D1CE4E5B9) & MASK64
    value ^= value >> 27
    value = (value * 0x94D049BB133111EB) & MASK64
    return (value ^ (value >> 31)) & MASK64


def xor_key(seed: int) -> bytes:
    seed &= 0xFFFFFFFF
    first = ((((seed * 0x9E3779B1) + 1) ^ (seed << 32)) + 0x9E3779B97F4A7C15) & MASK64
    second = (first + 0x9E3779B97F4A7C15) & MASK64
    return mix(first).to_bytes(8, "little") + mix(second).to_bytes(8, "little")


def xor_decode(data: bytes, seed: int) -> bytes:
    key = xor_key(seed)
    return bytes(value ^ key[index & 15] for index, value in enumerate(data))


def unpack_resource(data: bytes, expected_size: int) -> bytes:
    if data[:4] != b"\x28\xb5\x2f\xfd":
        return data
    decoded = zstandard.ZstdDecompressor().decompress(
        data, max_output_size=expected_size
    )
    if len(decoded) != expected_size:
        raise ValueError(
            f"Zstd size mismatch: expected {expected_size}, got {len(decoded)}"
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


def parse_index(index: bytes) -> list[dict[str, object]]:
    records: list[dict[str, object]] = []
    cursor = 0
    while cursor + 0x20 <= len(index):
        record = index[cursor : cursor + 0x20]
        name_length = struct.unpack_from("<H", record, 0x1E)[0]
        end = cursor + 0x20 + name_length
        if end > len(index):
            raise ValueError(f"truncated resource name at index offset 0x{cursor:X}")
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
        raise ValueError(f"unparsed index tail: {len(index) - cursor} bytes")
    return records


def safe_name(name: str, fallback: str) -> Path:
    normalized = name.replace("\\", "/").lstrip("/")
    parts = [
        SAFE_NAME.sub("_", part)
        for part in normalized.split("/")
        if part not in ("", ".", "..")
    ]
    return Path(*parts) if parts else Path(fallback)


def extract(dat: Path, output: Path) -> dict[str, object]:
    raw = dat.read_bytes()
    if raw[:4] != b"PKGL":
        raise ValueError(f"{dat} is not a PKGL file")
    index_size = struct.unpack_from("<I", raw, 4)[0]
    package_seed = zlib.crc32(dat.stem.encode("ascii")) & 0xFFFFFFFF
    encrypted_index = raw[8 : 8 + index_size]
    if len(encrypted_index) != index_size:
        raise ValueError("index extends past end of file")
    records = parse_index(xor_decode(encrypted_index, package_seed))
    output.mkdir(parents=True, exist_ok=True)
    manifest: list[dict[str, object]] = []
    for number, record in enumerate(records):
        offset = int(record["offset"])
        size = int(record["size"])
        end = offset + size
        if offset < 0 or size < 0 or end > len(raw):
            record["error"] = "payload outside package"
            manifest.append(record)
            continue
        decoded = xor_decode(raw[offset:end], int(record["seed"]))
        decoded = unpack_resource(decoded, int(record["field_06"]))
        relative = safe_name(str(record["name"]), f"unnamed_{number:05d}.bin")
        destination = output / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(decoded)
        record["output"] = str(destination.relative_to(output))
        record["decoded_size"] = len(decoded)
        manifest.append(record)
    report = {
        "package": dat.name,
        "package_seed": package_seed,
        "index_size": index_size,
        "record_count": len(records),
        "resources": manifest,
    }
    (output / "manifest.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return report


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Extract PKGL resources from th06 New Classic DAT files"
    )
    parser.add_argument("dat", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = extract(args.dat, args.output)
    print(f"{report['package']}: {report['record_count']} resources -> {args.output}")


if __name__ == "__main__":
    main()
