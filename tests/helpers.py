"""Builders for synthetic game data used by the test-suite."""

from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from pathlib import Path

import msgpack
import zstandard

from th06nc_extractor.pkgl import xor_decode


def encode_permuted_u64(value: int) -> bytes:
    """Inverse of ``pkgl.decode_u64_field``."""
    raw = value.to_bytes(8, "big")
    return bytes([raw[7], raw[6], raw[5], raw[4], raw[3], raw[2], raw[0], raw[1]])


def build_pkgl(
    path: Path,
    resources: dict[str, bytes],
    *,
    seed_base: int = 1,
    compress_names: set[str] | frozenset[str] = frozenset(),
    package_seed: int | None = None,
) -> Path:
    """Write a valid PKGL package containing *resources*."""
    path.parent.mkdir(parents=True, exist_ok=True)
    seed = (
        package_seed
        if package_seed is not None
        else zlib.crc32(path.stem.encode("ascii")) & 0xFFFFFFFF
    )
    prepared: list[tuple[str, bytes, bytes, int]] = []
    for index, (name, payload) in enumerate(resources.items()):
        stored = (
            zstandard.ZstdCompressor().compress(payload)
            if name in compress_names
            else payload
        )
        prepared.append((name, payload, stored, seed_base + index))

    index_size = sum(0x20 + len(name.encode("utf-8")) for name, *_ in prepared)
    cursor = 8 + index_size
    plain_index = bytearray()
    blobs = bytearray()
    for name, payload, stored, record_seed in prepared:
        record = bytearray(0x20)
        record[0] = 0
        struct.pack_into("<I", record, 2, record_seed)
        record[6:14] = encode_permuted_u64(len(payload))
        record[14:22] = encode_permuted_u64(len(stored))
        record[22:30] = encode_permuted_u64(cursor)
        name_bytes = name.encode("utf-8")
        struct.pack_into("<H", record, 30, len(name_bytes))
        plain_index += record
        plain_index += name_bytes
        blobs += xor_decode(stored, record_seed)
        cursor += len(stored)

    encrypted_index = xor_decode(bytes(plain_index), seed)
    assert len(encrypted_index) == index_size
    path.write_bytes(
        b"PKGL"
        + struct.pack("<I", len(encrypted_index))
        + encrypted_index
        + bytes(blobs)
    )
    return path


def _sub_instruction(
    time: int,
    opcode: int,
    payload: bytes = b"",
    *,
    rank: int = 0x01,
    flags: int = 0,
    param_mask: int = 0x00FF,
) -> bytes:
    size = 12 + len(payload)
    return struct.pack("<iHHBBH", time, opcode, size, flags, rank, param_mask) + payload


def make_ecl_bytes() -> bytes:
    """A minimal but valid TH06 ECL with one sub and one timeline."""
    # Timeline at offset 20: read_msg(5); then the (-1, 4) terminal marker.
    timeline = struct.pack("<hhHh", 0, 5, 8, 8) + struct.pack("<hh", -1, 4)

    set_int = _sub_instruction(0, 4, struct.pack("<ii", -10001, 5))
    # jump_lss(50, Sub0_40); target offset 40 is relative to the sub start.
    jump_lss = _sub_instruction(10, 29, struct.pack("<ii", 50, 20))
    spellcard = _sub_instruction(
        20, 93, struct.pack("<hh", 1, -1) + "Hello".encode("cp932") + b"\x00"
    )
    terminal = struct.pack("<iHHBBH", 30, 0xFFFF, 12, 0, 0, 0)
    sub = set_int + jump_lss + spellcard + terminal
    assert len(set_int) == 20 and len(jump_lss) == 20 and len(spellcard) == 22

    header_size = 20
    timeline_offset = header_size
    sub_offset = timeline_offset + len(timeline)
    assert sub_offset == 32
    header = struct.pack("<HHIII", 1, 0, timeline_offset, 0, 0)
    header += struct.pack("<I", sub_offset)
    return header + timeline + sub


def make_dds_bc1() -> bytes:
    """A 4x4 DXT1 DDS whose single block decodes to opaque red."""
    header = bytearray(128)
    header[0:4] = b"DDS "
    struct.pack_into("<I", header, 4, 124)
    struct.pack_into("<I", header, 8, 0x1 | 0x2 | 0x4 | 0x1000 | 0x80000)
    struct.pack_into("<II", header, 12, 4, 4)
    struct.pack_into("<I", header, 20, 8)
    struct.pack_into("<I", header, 28, 1)
    struct.pack_into("<I", header, 76, 32)
    struct.pack_into("<I", header, 80, 4)
    header[84:88] = b"DXT1"
    struct.pack_into("<I", header, 108, 0x1000)
    return bytes(header) + struct.pack("<HHI", 0xF800, 0x001F, 0)


def make_dds_bgra(width: int = 2, height: int = 2) -> bytes:
    """A 32-bit uncompressed BGRA DDS (DDPF_RGB), like the game's UI art."""
    header = bytearray(128)
    header[0:4] = b"DDS "
    struct.pack_into("<I", header, 4, 124)
    struct.pack_into("<I", header, 8, 0x1 | 0x2 | 0x4 | 0x1000 | 0x80000)
    struct.pack_into("<II", header, 12, height, width)
    struct.pack_into("<I", header, 20, width * 4)
    struct.pack_into("<I", header, 28, 1)
    struct.pack_into("<I", header, 76, 32)
    struct.pack_into("<I", header, 80, 0x41)  # DDPF_ALPHAPIXELS | DDPF_RGB
    struct.pack_into("<IIII", header, 88, 32, 0x00FF0000, 0x0000FF00, 0x000000FF)
    struct.pack_into("<I", header, 104, 0xFF000000)
    struct.pack_into("<I", header, 108, 0x1000)
    # Pixel order: (0,0) red, (1,0) green, (0,1) blue, (1,1) half alpha.
    pixels = bytes(
        [
            0, 0, 255, 255,
            0, 255, 0, 128,
            255, 0, 0, 0,
            10, 20, 30, 40,
        ]
    )
    if width * height != 4:
        pixels = (pixels * ((width * height + 3) // 4))[: width * height * 4]
    return bytes(header) + pixels


def pack_msgpack(value: object) -> bytes:
    """msgpack.packb is typed as bytes | None; these fixtures always encode."""
    packed = msgpack.packb(value, use_bin_type=True)
    assert isinstance(packed, bytes)
    return packed


def make_localization_msgpack() -> bytes:
    packed = msgpack.packb(
        {
            "greeting": {"ja": "こんにちは", "zh-CN": "你好"},
            "only_ja": {"ja": "テスト"},
        },
        use_bin_type=True,
    )
    assert isinstance(packed, bytes)
    return packed


def make_bgm_container(packet_count: int = 2) -> bytes:
    """Build a minimal TH06NC private BGM container with fake Opus packets."""
    header = bytes.fromhex(
        "01 00 00 80 18 00 00 00 00 02 e8 01 80 bb 00 00 "
        "20 00 00 00 00 00 00 00 00 00 00 00 78 00 00 00 "
        "04 00 00 80 f8 b0 30 00"
    )
    assert len(header) == 40
    packet = b"\xfc" + b"\x00" * 479  # TOC 0xfc = CELT FB 20 ms stereo
    record_prefix = struct.pack(">I", len(packet)) + b"\x00" * 4
    return header + (record_prefix + packet) * packet_count


RESOURCE_CONTENTS: dict[str, bytes] = {
    "ecl/ecl01.ecl": make_ecl_bytes(),
    "localization.msgpack": make_localization_msgpack(),
    "textures/test.dds": make_dds_bc1(),
    "readme.txt": b"hello from th06nc\n",
    "other.bin": bytes(range(16)),
}

EXE_RESOURCE_PATHS: tuple[str, ...] = (
    "data/th06CM.dat",
    "data/ecl/ecl01.ecl",
    "data/localization.msgpack",
    "data/textures/test.dds",
    "data/readme.txt",
    "data/other.bin",
)


@dataclass
class SyntheticGame:
    root: Path
    game_dir: Path
    data_dir: Path
    exe_path: Path
    package_path: Path

    @property
    def package_name(self) -> str:
        return self.package_path.stem


def create_synthetic_game(root: Path) -> SyntheticGame:
    game_dir = root / "game"
    data_dir = game_dir / "data"
    game_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    package_path = build_pkgl(
        data_dir / "th06CM.dat",
        RESOURCE_CONTENTS,
        compress_names={"readme.txt"},
    )
    for folder in ("bgm", "bgm2"):
        music_dir = data_dir / folder
        music_dir.mkdir(parents=True, exist_ok=True)
        (music_dir / "th06_01.opus").write_bytes(make_bgm_container())
    exe_path = game_dir / "th06nc.exe"
    blob = b"MZ\x90\x00" + b"\x00".join(
        item.encode("ascii") for item in EXE_RESOURCE_PATHS
    )
    exe_path.write_bytes(blob + b"\x00")
    return SyntheticGame(
        root=root,
        game_dir=game_dir,
        data_dir=data_dir,
        exe_path=exe_path,
        package_path=package_path,
    )
