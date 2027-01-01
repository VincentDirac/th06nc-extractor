from __future__ import annotations

import struct
from typing import Any

import pytest
from helpers import make_bgm_container

from th06nc_extractor.audio import (
    build_ogg_opus,
    decode_bgm_file,
    decode_bgm_opus,
    extract_bgm_packets,
    looks_like_bgm_container,
    ogg_crc32,
    opus_packet_samples,
)


def _parse_pages(data: bytes) -> list[dict[str, Any]]:
    pages: list[dict[str, Any]] = []
    cursor = 0
    while cursor < len(data):
        assert data[cursor : cursor + 4] == b"OggS"
        assert data[cursor + 4] == 0  # stream structure version
        header_type = data[cursor + 5]
        granule, serial, sequence, checksum = struct.unpack_from("<qIII", data, cursor + 6)
        segment_count = data[cursor + 26]
        lacing = data[cursor + 27 : cursor + 27 + segment_count]
        payload_size = sum(lacing)
        end = cursor + 27 + segment_count + payload_size
        page = bytearray(data[cursor:end])
        page[22:26] = b"\x00\x00\x00\x00"
        assert ogg_crc32(bytes(page)) == checksum
        pages.append(
            {
                "header_type": header_type,
                "granule": granule,
                "serial": serial,
                "sequence": sequence,
                "lacing": list(lacing),
                "payload": bytes(data[cursor + 27 + segment_count : end]),
            }
        )
        cursor = end
    return pages


def test_bgm_container_detection_and_packets():
    data = make_bgm_container(3)
    assert looks_like_bgm_container(data) is True
    packets = extract_bgm_packets(data)
    assert len(packets) == 3
    assert all(len(packet) == 480 and packet[0] == 0xFC for packet in packets)

    assert not looks_like_bgm_container(b"OggS" + b"\x00" * 1000)
    assert not looks_like_bgm_container(b"too short")
    assert not looks_like_bgm_container(data[:-1])
    with pytest.raises(ValueError, match="不是 TH06NC"):
        extract_bgm_packets(b"nope" * 200)


def test_opus_packet_samples():
    assert opus_packet_samples(b"\xfc") == 960  # CELT FB 20 ms, 1 frame
    assert opus_packet_samples(b"\xfd") == 1920  # CELT FB 20 ms, 2 frames
    assert opus_packet_samples(b"\x00") == 480  # SILK NB 10 ms
    assert opus_packet_samples(b"\x60") == 480  # Hybrid 10 ms? config 12 -> 10 ms
    assert opus_packet_samples(b"\x80") == 120  # CELT 2.5 ms
    # Code 3 (TOC low bits 11): frame count in second byte (low 6 bits).
    assert opus_packet_samples(bytes([0xFF, 3])) == 2880
    with pytest.raises(ValueError):
        opus_packet_samples(b"")
    with pytest.raises(ValueError):
        opus_packet_samples(b"\xff")


def test_build_ogg_opus_structure():
    packets = extract_bgm_packets(make_bgm_container(2))
    ogg, samples, duration = build_ogg_opus(packets, serial=1234)
    assert samples == 1920
    assert pytest.approx(duration, abs=1e-9) == 0.04

    pages = _parse_pages(ogg)
    assert len(pages) == 4
    assert [page["header_type"] for page in pages] == [0x02, 0, 0, 0x04]
    assert [page["granule"] for page in pages] == [0, 0, 960, 1920]
    assert [page["sequence"] for page in pages] == [0, 1, 2, 3]
    assert {page["serial"] for page in pages} == {1234}
    assert pages[0]["payload"].startswith(b"OpusHead")
    assert pages[1]["payload"].startswith(b"OpusTags")
    assert pages[2]["payload"] == packets[0]
    assert pages[3]["payload"] == packets[1]

    ogg_again, _, _ = decode_bgm_opus(make_bgm_container(2), serial=1234)
    assert ogg_again == ogg


def test_decode_bgm_file_and_errors(tmp_path):
    source = tmp_path / "th06_01.opus"
    source.write_bytes(make_bgm_container(2))
    destination = tmp_path / "audio-ogg" / "bgm" / "th06_01.ogg"
    result = decode_bgm_file(source, destination)
    assert result.ok, result.error
    assert result.decoder == "th06nc-bgm"
    assert result.packets == 2
    assert result.duration_seconds == 0.04
    assert destination.read_bytes()[:4] == b"OggS"
    assert not destination.with_name(destination.name + ".tmp").exists()

    # Already standard Ogg Opus: copied unchanged.
    passthrough = tmp_path / "already.opus"
    passthrough.write_bytes(b"OggS" + b"standard")
    target = tmp_path / "already.ogg"
    result = decode_bgm_file(passthrough, target)
    assert result.ok and result.decoder == "ogg-passthrough"
    assert target.read_bytes() == b"OggSstandard"

    bad = tmp_path / "bad.opus"
    bad.write_bytes(b"not a bgm file")
    failed = decode_bgm_file(bad, tmp_path / "bad.ogg")
    assert not failed.ok and "不是 TH06NC" in failed.error

    missing = decode_bgm_file(tmp_path / "missing.opus", tmp_path / "x.ogg")
    assert not missing.ok and "读取失败" in missing.error
