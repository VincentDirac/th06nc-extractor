"""Decode TH06 New Classic's private BGM ``.opus`` containers to Ogg Opus.

The files under ``data/bgm`` and ``data/bgm2`` are not ordinary Ogg files.
Each file is a 40-byte header followed by fixed 488-byte records; every record
holds a 4-byte length prefix, 4 bytes of engine metadata, and one raw Opus
packet of up to 480 bytes.  Wrapping those packets in standard Ogg Opus pages
produces files that ordinary players (foobar2000, ffmpeg, VLC, ...) can open.
"""

from __future__ import annotations

import binascii
import struct
from dataclasses import asdict, dataclass
from pathlib import Path

BGM_HEADER_SIZE = 40
BGM_RECORD_SIZE = 488
BGM_PACKET_OFFSET = 8
BGM_MAX_PACKET = 480

SAMPLE_RATE = 48000
CHANNELS = 2
PRE_SKIP = 312
# `.pos` files store loop points as 44.1 kHz frame indices (matching the
# original TH06 WAV BGM); Ogg Opus granule positions use 48 kHz samples.
POS_SAMPLE_RATE = 44100
POS_SIZE = 8


@dataclass
class AudioResult:
    source: str
    output: str
    ok: bool
    decoder: str = ""
    packets: int = 0
    duration_seconds: float = 0.0
    error: str = ""
    loop_start: int | None = None
    loop_end: int | None = None

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def parse_pos_bytes(data: bytes) -> tuple[int, int]:
    """Parse a 8-byte TH06 ``.pos`` file into ``(loop_start, loop_end)``."""
    if len(data) != POS_SIZE:
        raise ValueError(f".pos 文件长度应为 {POS_SIZE} 字节，实际为 {len(data)} 字节")
    start, end = struct.unpack("<II", data)
    if start >= end:
        raise ValueError(f".pos 循环点无效：起点 {start} >= 终点 {end}")
    return start, end


def read_pos_file(path: Path) -> tuple[int, int]:
    return parse_pos_bytes(path.read_bytes())


def pos_to_opus_samples(value: int) -> int:
    """Convert a 44.1 kHz `.pos` frame index to a 48 kHz Opus sample index."""
    return round(value * SAMPLE_RATE / POS_SAMPLE_RATE)


def _scaled_loop_points(
    loop_points: tuple[int, int] | None, total_samples: int
) -> tuple[int, int] | None:
    if loop_points is None:
        return None
    start = min(max(pos_to_opus_samples(loop_points[0]), 0), total_samples)
    end = min(max(pos_to_opus_samples(loop_points[1]), 0), total_samples)
    if start >= end:
        return None
    return start, end


def build_opus_tags(
    loop_start: int | None = None, loop_end: int | None = None
) -> bytes:
    """Build an OpusTags header, optionally embedding LOOPSTART/LOOPEND."""
    vendor = b"th06nc-extractor"
    comments: list[bytes] = []
    if loop_start is not None and loop_end is not None and loop_start < loop_end:
        comments = [
            f"LOOPSTART={loop_start}".encode("ascii"),
            f"LOOPEND={loop_end}".encode("ascii"),
        ]
    payload = bytearray(b"OpusTags")
    payload.extend(struct.pack("<I", len(vendor)))
    payload.extend(vendor)
    payload.extend(struct.pack("<I", len(comments)))
    for comment in comments:
        payload.extend(struct.pack("<I", len(comment)))
        payload.extend(comment)
    return bytes(payload)


def _make_crc_table() -> tuple[int, ...]:
    table: list[int] = []
    for index in range(256):
        value = index << 24
        for _ in range(8):
            if value & 0x80000000:
                value = ((value << 1) ^ 0x04C11DB7) & 0xFFFFFFFF
            else:
                value = (value << 1) & 0xFFFFFFFF
        table.append(value)
    return tuple(table)


_OGG_CRC_TABLE = _make_crc_table()


def ogg_crc32(data: bytes | bytearray, crc: int = 0) -> int:
    """Ogg's CRC32 (poly 0x04C11DB7, MSB-first, no reflection/final xor)."""
    table = _OGG_CRC_TABLE
    for byte in data:
        crc = ((crc << 8) & 0xFFFFFFFF) ^ table[((crc >> 24) ^ byte) & 0xFF]
    return crc


def _make_ogg_page(
    sequence: int,
    granule_position: int,
    serial: int,
    packets: list[bytes],
    *,
    bos: bool = False,
    eos: bool = False,
) -> bytes:
    header_type = (0x02 if bos else 0) | (0x04 if eos else 0)
    lacing = bytearray()
    payload = bytearray()
    for packet in packets:
        offset = 0
        remaining = len(packet)
        # A packet whose length is a multiple of 255 needs a trailing 0 lacing
        # value; the loop condition handles that naturally.
        while remaining >= 255:
            lacing.append(255)
            payload.extend(packet[offset : offset + 255])
            offset += 255
            remaining -= 255
        lacing.append(remaining)
        payload.extend(packet[offset:])

    header = bytearray(b"OggS\x00")
    header.append(header_type)
    header.extend(struct.pack("<qI", granule_position, serial & 0xFFFFFFFF))
    header.extend(struct.pack("<II", sequence, 0))
    header.append(len(lacing))
    header.extend(lacing)
    page = header + payload
    page[22:26] = struct.pack("<I", ogg_crc32(page))
    return bytes(page)


def opus_packet_samples(packet: bytes) -> int:
    """Return the number of 48 kHz samples decoded from one Opus packet."""
    if not packet:
        raise ValueError("空的 Opus 数据包")
    toc = packet[0]
    config = toc >> 3
    if config < 12:
        samples_per_frame = (480, 960, 1920, 2880)[config % 4]
    elif config < 16:
        samples_per_frame = (480, 960)[config % 2]
    else:
        samples_per_frame = (120, 240, 480, 960)[config % 4]
    code = toc & 0x03
    if code == 0:
        frames = 1
    elif code in (1, 2):
        frames = 2
    else:
        if len(packet) < 2:
            raise ValueError("Opus 数据包的帧数字节缺失")
        frames = packet[1] & 0x3F
        if frames == 0:
            raise ValueError("Opus 数据包帧数无效")
    return samples_per_frame * frames


def looks_like_bgm_container(data: bytes) -> bool:
    """True when *data* appears to use the TH06NC fixed-record BGM wrapper."""
    if data[:4] == b"OggS":
        return False
    if len(data) < BGM_HEADER_SIZE + BGM_RECORD_SIZE:
        return False
    if (len(data) - BGM_HEADER_SIZE) % BGM_RECORD_SIZE != 0:
        return False
    first_record = data[BGM_HEADER_SIZE : BGM_HEADER_SIZE + BGM_RECORD_SIZE]
    length = struct.unpack_from(">I", first_record, 0)[0]
    if not 1 <= length <= BGM_MAX_PACKET:
        length = struct.unpack_from("<I", first_record, 0)[0]
    return 1 <= length <= BGM_MAX_PACKET


def extract_bgm_packets(data: bytes) -> list[bytes]:
    """Split the fixed-record wrapper into raw Opus packets."""
    if not looks_like_bgm_container(data):
        raise ValueError("不是 TH06NC 的 .opus 音频封装格式")
    body = data[BGM_HEADER_SIZE:]
    packets: list[bytes] = []
    for start in range(0, len(body), BGM_RECORD_SIZE):
        record = body[start : start + BGM_RECORD_SIZE]
        if len(record) < BGM_RECORD_SIZE:
            continue
        length = struct.unpack_from(">I", record, 0)[0]
        if not 1 <= length <= BGM_MAX_PACKET:
            length = struct.unpack_from("<I", record, 0)[0]
        if not 1 <= length <= BGM_MAX_PACKET:
            length = BGM_MAX_PACKET
        packet = record[BGM_PACKET_OFFSET : BGM_PACKET_OFFSET + length]
        if packet:
            packets.append(bytes(packet))
    if not packets:
        raise ValueError("没有找到任何 Opus 音频包")
    return packets


def build_ogg_opus(
    packets: list[bytes],
    serial: int = 1,
    *,
    loop_points: tuple[int, int] | None = None,
) -> tuple[bytes, int, float]:
    """Wrap Opus packets into a standard Ogg Opus stream.

    Returns ``(ogg_bytes, total_samples, duration_seconds)``.  When
    *loop_points* (44.1 kHz frame indices from a ``.pos`` file) are given they
    are converted to 48 kHz samples and embedded as LOOPSTART / LOOPEND comments.
    """
    if not packets:
        raise ValueError("没有可写入的 Opus 数据包")
    total_samples = sum(opus_packet_samples(packet) for packet in packets)
    loop = _scaled_loop_points(loop_points, total_samples)
    if loop is None:
        opus_tags = build_opus_tags()
    else:
        opus_tags = build_opus_tags(loop[0], loop[1])
    opus_head = b"OpusHead" + struct.pack(
        "<BBHIhB", 1, CHANNELS, PRE_SKIP, SAMPLE_RATE, 0, 0
    )

    stream = bytearray()
    stream.extend(
        _make_ogg_page(0, 0, serial, [opus_head], bos=True)
    )
    stream.extend(_make_ogg_page(1, 0, serial, [opus_tags]))
    sequence = 2
    granule = 0
    for index, packet in enumerate(packets):
        granule += opus_packet_samples(packet)
        stream.extend(
            _make_ogg_page(
                sequence,
                granule,
                serial,
                [packet],
                eos=index == len(packets) - 1,
            )
        )
        sequence += 1
    return bytes(stream), total_samples, total_samples / SAMPLE_RATE


def decode_bgm_opus(
    data: bytes,
    serial: int = 1,
    *,
    loop_points: tuple[int, int] | None = None,
) -> tuple[bytes, int, float]:
    """Convert TH06NC BGM container bytes to an Ogg Opus byte string."""
    return build_ogg_opus(
        extract_bgm_packets(data), serial=serial, loop_points=loop_points
    )


def decode_bgm_file(
    source: Path,
    destination: Path,
    *,
    loop_points: tuple[int, int] | None = None,
) -> AudioResult:
    """Decode one BGM file; existing standard Ogg Opus files are copied as-is."""
    source_text = str(source)
    output_text = str(destination)
    try:
        data = source.read_bytes()
    except OSError as error:
        return AudioResult(source_text, output_text, False, error=f"读取失败: {error}")
    if not data:
        return AudioResult(source_text, output_text, False, error="音频文件为空")
    embedded_loop: tuple[int, int] | None = None
    try:
        if data[:4] == b"OggS":
            ogg = data
            decoder = "ogg-passthrough"
            packets = 0
            duration = 0.0
        else:
            serial = binascii.crc32(source.stem.encode("utf-8")) & 0xFFFFFFFF
            if serial == 0:
                serial = 1
            packets_list = extract_bgm_packets(data)
            ogg, samples, duration = build_ogg_opus(
                packets_list, serial=serial, loop_points=loop_points
            )
            embedded_loop = _scaled_loop_points(loop_points, samples)
            decoder = "th06nc-bgm"
            packets = len(packets_list)
        destination.parent.mkdir(parents=True, exist_ok=True)
        temporary = destination.with_name(destination.name + ".tmp")
        try:
            temporary.write_bytes(ogg)
            temporary.replace(destination)
        finally:
            if temporary.exists():
                temporary.unlink(missing_ok=True)
    except Exception as error:  # noqa: BLE001 - surfaced as a per-file failure
        return AudioResult(
            source_text, output_text, False, error=f"{type(error).__name__}: {error}"
        )
    return AudioResult(
        source_text,
        output_text,
        True,
        decoder=decoder,
        packets=packets,
        duration_seconds=round(duration, 3),
        loop_start=embedded_loop[0] if embedded_loop else None,
        loop_end=embedded_loop[1] if embedded_loop else None,
    )
