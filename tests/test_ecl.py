from __future__ import annotations

import json
import struct

import pytest

from helpers import make_ecl_bytes
from th06nc_extractor.ecl import (
    TH06_GLOBAL_VAR_NAMES,
    TH06_INSTRUCTION_NAMES,
    TH06_INSTRUCTION_SIGNATURES,
    _format_float,
    build_th06_eclmap,
    bundled_thecl_path,
    difficulty_rank,
    difficulty_text,
    format_ecl,
    parse_ecl,
    resolve_thecl,
    run_thecl,
    write_ecl_outputs,
)


def test_tables_are_consistent():
    assert len(TH06_INSTRUCTION_NAMES) == len(TH06_INSTRUCTION_SIGNATURES)
    assert TH06_INSTRUCTION_NAMES[93] == "spellcard_start"
    assert TH06_INSTRUCTION_SIGNATURES[93] == "ssz"
    assert TH06_GLOBAL_VAR_NAMES[-10001] == "I0"
    assert TH06_GLOBAL_VAR_NAMES[-10025] == "PLAYER_SHOT"


def test_difficulty_mapping():
    assert difficulty_rank(0x0100) == 0xF1
    assert difficulty_text(0x0100) == "E"
    assert difficulty_text(0xFF00) == "*"
    assert difficulty_text(0x0200) == "N"
    assert difficulty_text(0x0700) == "ENH"
    assert difficulty_text(0x0300) == "EN"
    assert difficulty_text(0x0400) == "H"


def test_float_formatting_keeps_single_precision_roundtrip():
    assert _format_float(2.0) == "2.0f"
    assert _format_float(1.5707964) == "1.5707964f"
    assert _format_float(-0.024543693) == "-0.024543693f"
    assert _format_float(0.019634955) == "0.019634955f"


def test_parse_minimal_ecl():
    eclipse = parse_ecl(make_ecl_bytes())
    assert eclipse.sub_count == 1
    assert eclipse.high_word == 0
    assert [sub.name for sub in eclipse.subs] == ["Sub0"]
    assert [tl.name for tl in eclipse.timelines] == ["Timeline0"]
    assert eclipse.instruction_count == 4

    sub = eclipse.subs[0]
    assert sub.offset == 32
    assert sub.terminal is True
    assert sub.labels == [40]
    names = [ins.name for ins in sub.instructions]
    assert names == ["set_int", "jump_lss", "spellcard_start"]

    first = sub.instructions[0]
    assert first.time == 0
    assert [param.display for param in first.params] == ["$I0", "5"]
    assert first.params[0].register == "I0"

    jump = sub.instructions[1]
    assert [param.display for param in jump.params] == ["50", "Sub0_40"]
    assert jump.params[1].target == 40

    spell = sub.instructions[2]
    assert spell.time == 20
    assert [param.display for param in spell.params] == ["1", "-1", '"Hello"']

    timeline = eclipse.timelines[0]
    assert timeline.offset == 20
    assert timeline.terminal is True
    assert [ins.name for ins in timeline.instructions] == ["read_msg"]
    assert timeline.instructions[0].params[0].display == "5"


def test_format_ecl_text():
    eclipse = parse_ecl(make_ecl_bytes())
    text = format_ecl(eclipse, "ecl01.ecl")
    assert "from ecl01.ecl" in text
    assert "sub Sub0()" in text
    assert "timeline Timeline0()" in text
    assert "    set_int($I0, 5);" in text
    assert "!E" in text
    assert "+10: // 10" in text
    assert "    jump_lss(50, Sub0_40);" in text
    assert "Sub0_40:" in text
    assert '    spellcard_start(1, -1, "Hello");' in text
    assert "    read_msg(5);" in text
    data = eclipse.to_dict("ecl01.ecl")
    assert data["stats"] == {"subs": 1, "timelines": 1, "instructions": 4}
    assert data["subs"][0]["labels"] == [{"offset": 40, "name": "Sub0_40"}]
    json.dumps(data, ensure_ascii=False)


def test_nc_extension_opcodes_and_timeline_marker():
    header_size = 20
    timeline = struct.pack("<hhHh", 0, 0, 14, 8) + struct.pack("<hh", -1, 4)
    sub = b""
    # opcode 200: shoot_offset_polar(angle, radius, unused) = three floats
    payload200 = struct.pack("<fff", -10006.0, -10005.0, 0.0)
    sub += struct.pack("<iHHBBH", 0, 200, 12 + len(payload200), 0, 1, 0xFF) + payload200
    # opcode 201: bullet_pattern_mode_134 with the shared 67..75 signature
    payload201 = struct.pack("<hhii", 6, 1, 5, 1) + struct.pack(
        "<ffffi", 6.0, 5.0, -10005.0, -10006.0, 4
    )
    assert len(payload201) == 32
    sub += struct.pack("<iHHBBH", 10, 201, 12 + len(payload201), 0, 1, 0xFF) + payload201
    sub += struct.pack("<iHHBBH", 20, 0xFFFF, 12, 0, 0, 0)
    header = struct.pack("<HHIII", 1, 0, header_size, 0, 0) + struct.pack("<I", header_size + len(timeline))
    eclipse = parse_ecl(header + timeline + sub)

    assert eclipse.warnings == []
    assert eclipse.subs[0].warnings == []
    names = [ins.name for ins in eclipse.subs[0].instructions]
    assert names == ["shoot_offset_polar", "bullet_pattern_mode_134"]
    first, second = eclipse.subs[0].instructions
    assert [p.display for p in first.params] == ["%F1", "%F0", "0.0f"]
    assert len(second.params) == 9
    assert [p.display for p in second.params] == [
        "6", "1", "5", "1", "6.0f", "5.0f", "%F0", "%F1", "4"
    ]
    assert [ins.name for ins in eclipse.timelines[0].instructions] == ["marker14"]
    assert eclipse.timelines[0].instructions[0].params == []
    text = format_ecl(eclipse)
    assert "shoot_offset_polar(%F1, %F0, 0.0f);" in text
    assert "bullet_pattern_mode_134(6, 1, 5, 1, 6.0f, 5.0f, %F0, %F1, 4);" in text
    assert "marker14();" in text


def test_unknown_opcode_is_still_reported():
    sub = struct.pack("<iHHBBH", 0, 150, 16, 0, 1, 0xFF) + b"\x01\x02\x03\x04"
    sub += struct.pack("<iHHBBH", 10, 0xFFFF, 12, 0, 0, 0)
    header = struct.pack("<HHIII", 1, 0, 0, 0, 0) + struct.pack("<I", 20)
    eclipse = parse_ecl(header + sub)
    ins = eclipse.subs[0].instructions[0]
    assert ins.unknown is True and ins.name == "ins_150"
    assert any("未知 opcode 150" in item for item in eclipse.warnings)


def test_write_ecl_outputs(tmp_path):
    source = tmp_path / "ecl01.ecl"
    source.write_bytes(make_ecl_bytes())
    asm = tmp_path / "decoded" / "ecl" / "pkg" / "ecl01.ecl.asm"
    js = tmp_path / "decoded" / "ecl" / "pkg" / "ecl01.ecl.json"
    details = write_ecl_outputs(source, asm, js)
    assert details == {"subs": 1, "timelines": 1, "instructions": 4, "warnings": 0}
    assert "sub Sub0()" in asm.read_text(encoding="utf-8")
    payload = json.loads(js.read_text(encoding="utf-8"))
    assert payload["format"] == "th06-ecl"
    assert payload["stats"]["instructions"] == 4


def test_parse_ecl_invalid_headers():
    with pytest.raises(ValueError, match="过短"):
        parse_ecl(b"\x00" * 10)
    # Sub offset beyond EOF.
    data = struct.pack("<HHIII", 1, 0, 0, 0, 0) + struct.pack("<I", 9999)
    with pytest.raises(ValueError, match="偏移超出"):
        parse_ecl(data)
    # Header claims more subs than present.
    data = struct.pack("<HHIII", 5, 0, 0, 0, 0)
    with pytest.raises(ValueError, match="文件头不完整"):
        parse_ecl(data)
    # Non-zero high word produces a warning instead of an error.
    valid = make_ecl_bytes()
    patched = struct.pack("<HH", 1, 0x1234) + valid[4:]
    eclipse = parse_ecl(patched)
    assert any("高字" in item for item in eclipse.warnings)


def test_parse_truncated_instruction_params():
    # One sub containing set_int with a single 4-byte argument (needs 8).
    sub = struct.pack("<iHHBBH", 0, 4, 16, 0, 1, 0xFF) + struct.pack("<i", -10001)
    sub += struct.pack("<iHHBBH", 10, 0xFFFF, 12, 0, 0, 0)
    header = struct.pack("<HHIII", 1, 0, 0, 0, 0) + struct.pack("<I", 20)
    eclipse = parse_ecl(header + sub)
    ins = eclipse.subs[0].instructions[0]
    assert ins.truncated is True
    assert any("参数数据不足" in item for item in eclipse.warnings)
    assert "参数数据不完整" in format_ecl(eclipse)


def test_build_th06_eclmap():
    text = build_th06_eclmap()
    assert text.startswith("!eclmap\n")
    assert "93 spellcard_start" in text
    assert "200 shoot_offset_polar" in text
    assert "201 bullet_pattern_mode_134" in text
    assert "-10001 I0" in text
    assert "!ins_signatures" in text and "200 fff" in text and "201 ssSSffffS" in text
    assert "!timeline_ins_names" in text and "13 checkpoint" in text and "14 marker14" in text
    assert "!timeline_ins_signatures" in text
    assert "8 read_msg" in text
    assert "!gvar_names" in text


def test_resolve_thecl_configured_missing():
    assert resolve_thecl("definitely-not-a-real-thecl-binary-xyz") is None


def test_bundled_thecl_is_selected(monkeypatch):
    import sys

    if sys.platform != "win32":
        pytest.skip("随包 thecl 仅适用于 Windows")
    bundled = bundled_thecl_path()
    assert bundled is not None and bundled.is_file()
    for sibling in ("thtk.dll", "vcomp140.dll", "COPYING.txt"):
        assert (bundled.parent / sibling).is_file()
    monkeypatch.delenv("THECL_PATH", raising=False)
    assert resolve_thecl() == bundled


def test_run_thecl_if_available(tmp_path):
    thecl = resolve_thecl()
    if thecl is None:
        pytest.skip("thecl.exe 不在 PATH / THECL_PATH 中")
    source = tmp_path / "ecl01.ecl"
    source.write_bytes(make_ecl_bytes())
    map_path = tmp_path / "th06.eclm"
    map_path.write_text(build_th06_eclmap(), encoding="utf-8", newline="\n")
    destination = tmp_path / "ecl01.thecl.asm"
    ok, note = run_thecl(thecl, source, destination, map_path)
    assert ok, note
    assert destination.is_file() and destination.stat().st_size > 0
    text = destination.read_text(encoding="utf-8", errors="replace")
    assert "spellcard_start" in text
    assert "Sub0" in text
