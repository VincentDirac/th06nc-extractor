"""TH06 ECL disassembler and structured parser.

Instruction signatures follow thtk's ``thecl/thecl06.c`` and the mnemonic /
global-register names follow ExpHP/truth's ``map/th06.eclm``.  The binary
layout is the EoSD (TH06) variant of ECL v1:

* header: u16 sub_count, u16 high_word, 3 x u32 timeline offsets,
  sub_count x u32 sub offsets (all offsets relative to file start)
* sub instruction: i32 time, u16 opcode, i16 size, u8 flags, u8 rank,
  u16 param_mask, args (size - 12 bytes); 0xFFFF opcode terminates
* timeline instruction: i16 time, i16 arg0, u16 opcode, i16 size, args
  (size - 8 bytes); (-1, 4) terminates the timeline
"""

from __future__ import annotations

import math
import os
import shutil
import struct
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

TH06_INSTRUCTION_NAMES: tuple[str, ...] = (
    "nop",
    "enemy_delete",
    "jump",
    "jump_dec",
    "set_int",
    "set_float",
    "set_int_rand_bound",
    "set_int_rand_bound_min",
    "set_float_rand_bound",
    "set_float_rand_bound_min",
    "set_var_self_x",
    "set_var_self_y",
    "set_var_self_z",
    "math_int_add",
    "math_int_sub",
    "math_int_mul",
    "math_int_div",
    "math_int_mod",
    "math_inc",
    "math_dec",
    "math_float_add",
    "math_float_sub",
    "math_float_mul",
    "math_float_div",
    "math_float_mod",
    "math_atan2",
    "math_norm_angle",
    "cmp_int",
    "cmp_float",
    "jump_lss",
    "jump_leq",
    "jump_equ",
    "jump_gre",
    "jump_geq",
    "jump_neq",
    "call",
    "ret",
    "call_lss",
    "call_leq",
    "call_equ",
    "call_gre",
    "call_geq",
    "call_neq",
    "move_position",
    "move_axis_velocity",
    "move_velocity",
    "move_angular_velocity",
    "move_speed",
    "move_acceleration",
    "move_rand",
    "move_rand_in_bounds",
    "move_at_player",
    "move_dir_time_decelerate",
    "move_dir_time_decelerate_fast",
    "move_dir_time_accelerate",
    "move_dir_time_accelerate_fast",
    "move_position_time_linear",
    "move_position_time_decelerate",
    "move_position_time_decelerate_fast",
    "move_position_time_accelerate",
    "move_position_time_accelerate_fast",
    "move_time_decelerate",
    "move_time_decelerate_fast",
    "move_time_accelerate",
    "move_time_accelerate_fast",
    "move_bounds_set",
    "move_bounds_disable",
    "bullet_fan_aimed",
    "bullet_fan",
    "bullet_circle_aimed",
    "bullet_circle",
    "bullet_offset_circle_aimed",
    "bullet_offset_circle",
    "bullet_random_angle",
    "bullet_random_speed",
    "bullet_random",
    "shoot_interval",
    "shoot_interval_delayed",
    "shoot_disable",
    "shoot_enable",
    "shoot_now",
    "shoot_offset",
    "bullet_effects",
    "bullet_cancel",
    "bullet_sound",
    "laser_create",
    "laser_create_aimed",
    "laser_index",
    "laser_rotate",
    "laser_rotate_from_player",
    "laser_offset",
    "laser_test",
    "laser_cancel",
    "spellcard_start",
    "spellcard_end",
    "enemy_create",
    "enemy_kill_all",
    "anm_set_main",
    "anm_set_poses",
    "anm_set_slot",
    "anm_death_effects",
    "boss_set",
    "spellcard_effect",
    "enemy_set_hitbox",
    "enemy_flag_collision",
    "enemy_flag_can_take_damage",
    "effect_sound",
    "enemy_flag_death",
    "death_callback_sub",
    "enemy_interrupt_set",
    "enemy_interrupt",
    "enemy_life_set",
    "boss_timer_set",
    "life_callback_threshold",
    "life_callback_sub",
    "timer_callback_threshold",
    "timer_callback_sub",
    "enemy_flag_interactable",
    "effect_particle",
    "drop_items",
    "anm_flag_rotation",
    "ex_ins_call",
    "ex_ins_repeat",
    "time_set",
    "drop_item_id",
    "std_unpause",
    "boss_set_life_count",
    "debug_watch",
    "anm_interrupt_main",
    "anm_interrupt_slot",
    "enemy_flag_disable_call_stack",
    "bullet_rank_influence",
    "enemy_flag_invisible",
    "boss_timer_clear",
    "laser_clear_all",
    "spellcard_flag_timeout",
)

# Parameter signatures indexed by opcode (thtk thecl06.c, TH06 format table).
TH06_INSTRUCTION_SIGNATURES: tuple[str, ...] = (
    "",
    "S",
    "to",
    "toS",
    "SS",
    "Sf",
    "SU",
    "SUS",
    "Sf",
    "Sff",
    "S",
    "S",
    "S",
    "SSS",
    "SSS",
    "SSS",
    "SSS",
    "SSS",
    "S",
    "S",
    "Sff",
    "Sff",
    "Sff",
    "Sff",
    "Sff",
    "Sffff",
    "S",
    "SS",
    "ff",
    "to",
    "to",
    "to",
    "to",
    "to",
    "to",
    "NSf",
    "",
    "NSfSS",
    "NSfSS",
    "NSfSS",
    "NSfSS",
    "NSfSS",
    "NSfSS",
    "fff",
    "fff",
    "ff",
    "f",
    "f",
    "f",
    "ff",
    "ff",
    "ff",
    "Sff",
    "Sff",
    "Sff",
    "Sff",
    "Sfff",
    "Sfff",
    "Sfff",
    "Sfff",
    "Sfff",
    "S",
    "S",
    "S",
    "S",
    "ffff",
    "",
    "ssSSffffS",
    "ssSSffffS",
    "ssSSffffS",
    "ssSSffffS",
    "ssSSffffS",
    "ssSSffffS",
    "ssSSffffS",
    "ssSSffffS",
    "ssSSffffS",
    "S",
    "S",
    "",
    "",
    "",
    "fff",
    "SSSSffff",
    "",
    "S",
    "ssffffffSSSSSS",
    "ssffffffSSSSSS",
    "S",
    "Sf",
    "Sf",
    "Sfff",
    "S",
    "S",
    "ssz",
    "",
    "NfffssS",
    "",
    "S",
    "ssssS",
    "SS",
    "S",
    "S",
    "Sffff",
    "fff",
    "S",
    "S",
    "S",
    "S",
    "N",
    "NS",
    "S",
    "S",
    "S",
    "S",
    "N",
    "S",
    "N",
    "S",
    "SUC",
    "S",
    "S",
    "SS",
    "S",
    "S",
    "S",
    "",
    "S",
    "S",
    "S",
    "SS",
    "S",
    "ffSSSS",
    "S",
    "",
    "",
    "S",
)

# TH06NC additions over vanilla TH06.  Names and signatures follow the
# reverse-engineering notes in Renko6626/th06nc-re-data:
#   200 SHOOTOFFSETPOLAR     -> polar form of shoot_offset, fff
#   201 BULLETPATTERNMODE134 -> shares 67..75's handler, same signature
TH06_NC_INSTRUCTION_NAMES: dict[int, str] = {
    200: "shoot_offset_polar",
    201: "bullet_pattern_mode_134",
}
TH06_NC_INSTRUCTION_SIGNATURES: dict[int, str] = {
    200: "fff",
    201: "ssSSffffS",
}

# TH06NC timeline additions: 13 is consumed by the loader as a checkpoint
# marker, 14 is an argument-free no-op marker observed in ecldata7.ecl.
TH06_TIMELINE_NAMES: tuple[str, ...] = (
    "enemy_create",
    "dummy_create",
    "enemy_create_mirror",
    "dummy_create_mirror",
    "enemy_create_random",
    "dummy_create_random",
    "enemy_create_mirror_random",
    "dummy_create_mirror_random",
    "read_msg",
    "wait_msg",
    "boss_interrupt",
    "player_power",
    "boss_wait",
    "checkpoint",
    "marker14",
)

# (signature, inline_first_arg): the first small parameter is stored in arg0.
TH06_TIMELINE_SIGNATURES: dict[int, str] = {
    0: "nfffssS",
    1: "nfff",
    2: "nfffssS",
    3: "nfff",
    4: "nfffssS",
    5: "nfff",
    6: "nfffssS",
    7: "nfff",
    8: "s",
    9: "",
    10: "SS",
    11: "u",
    12: "s",
    13: "",
    14: "",
}

TH06_GLOBAL_VAR_NAMES: dict[int, str] = {
    -10001: "I0",
    -10002: "I1",
    -10003: "I2",
    -10004: "I3",
    -10005: "F0",
    -10006: "F1",
    -10007: "F2",
    -10008: "F3",
    -10009: "I4",
    -10010: "I5",
    -10011: "I6",
    -10012: "I7",
    -10013: "DIFFICULTY",
    -10014: "RANK",
    -10015: "SELF_X",
    -10016: "SELF_Y",
    -10017: "SELF_Z",
    -10018: "PLAYER_X",
    -10019: "PLAYER_Y",
    -10020: "PLAYER_Z",
    -10021: "PLAYER_ANGLE",
    -10022: "SELF_TIME",
    -10023: "PLAYER_DISTANCE",
    -10024: "SELF_LIFE",
    -10025: "PLAYER_SHOT",
}

_FIXED_STRUCTS: dict[str, tuple[str, int]] = {
    "b": ("<b", 1),
    "c": ("<b", 1),
    "u": ("<H", 2),
    "s": ("<h", 2),
    "f": ("<f", 4),
    "U": ("<I", 4),
    "S": ("<i", 4),
    "C": ("<I", 4),
    "n": ("<h", 2),
    "N": ("<i", 4),
    "T": ("<i", 4),
    "o": ("<i", 4),
    "t": ("<i", 4),
}


@dataclass
class EclParam:
    type: str
    value: int | float | str
    display: str
    register: str | None = None
    target: int | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if data["register"] is None:
            data.pop("register")
        if data["target"] is None:
            data.pop("target")
        return data


@dataclass
class EclInstruction:
    offset: int
    file_offset: int
    time: int
    opcode: int
    name: str
    size: int
    params: list[EclParam] = field(default_factory=list)
    rank_mask: int | None = None
    param_mask: int | None = None
    before_difficulty: int = 0
    arg0: int | None = None
    raw_args: str = ""
    unknown: bool = False
    truncated: bool = False
    extra_bytes: str = ""
    warnings: list[str] = field(default_factory=list)

    def call_text(self) -> str:
        if self.unknown:
            return f'{self.name}(@blob="{self.raw_args}")'
        args = ", ".join(param.display for param in self.params)
        if self.truncated:
            suffix = " /* 参数数据不完整 */"
        elif self.extra_bytes:
            suffix = f" /* 未解析字节: {self.extra_bytes} */"
        else:
            suffix = ""
        return f"{self.name}({args}){suffix}"

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "offset": self.offset,
            "file_offset": self.file_offset,
            "time": self.time,
            "opcode": self.opcode,
            "name": self.name,
            "size": self.size,
            "param_mask": self.param_mask,
            "raw_args": self.raw_args,
            "params": [param.to_dict() for param in self.params],
        }
        if self.rank_mask is not None:
            data["rank_mask"] = self.rank_mask
            data["difficulty"] = difficulty_text(self.rank_mask)
        if self.arg0 is not None:
            data["arg0"] = self.arg0
        if self.unknown:
            data["unknown"] = True
        if self.truncated:
            data["truncated"] = True
        if self.extra_bytes:
            data["extra_bytes"] = self.extra_bytes
        if self.warnings:
            data["warnings"] = list(self.warnings)
        return data


@dataclass
class EclScript:
    kind: str
    index: int
    name: str
    offset: int
    size: int
    instructions: list[EclInstruction] = field(default_factory=list)
    labels: list[int] = field(default_factory=list)
    terminal: bool = False
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "index": self.index,
            "name": self.name,
            "offset": self.offset,
            "size": self.size,
            "terminal": self.terminal,
            "instruction_count": len(self.instructions),
            "labels": [
                {"offset": offset, "name": f"{self.name}_{offset}"}
                for offset in self.labels
            ],
            "instructions": [instruction.to_dict() for instruction in self.instructions],
            "warnings": list(self.warnings),
        }


@dataclass
class EclFile:
    size: int
    sub_count: int
    high_word: int
    timeline_offsets: list[int]
    sub_offsets: list[int]
    subs: list[EclScript] = field(default_factory=list)
    timelines: list[EclScript] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def instruction_count(self) -> int:
        return sum(len(script.instructions) for script in self.subs + self.timelines)

    def to_dict(self, source: str = "") -> dict[str, Any]:
        return {
            "format": "th06-ecl",
            "source": source,
            "size": self.size,
            "header": {
                "sub_count": self.sub_count,
                "high_word": self.high_word,
                "timeline_offsets": list(self.timeline_offsets),
                "sub_offsets": list(self.sub_offsets),
            },
            "stats": {
                "subs": len(self.subs),
                "timelines": len(self.timelines),
                "instructions": self.instruction_count,
            },
            "subs": [sub.to_dict() for sub in self.subs],
            "timelines": [timeline.to_dict() for timeline in self.timelines],
            "warnings": list(self.warnings),
        }


def difficulty_rank(rank_mask: int) -> int:
    """TH06 display rank: high byte OR 0xF0 (thtk behaviour)."""
    return ((rank_mask >> 8) & 0xFF) | 0xF0


def difficulty_text(rank_mask: int) -> str:
    rank = difficulty_rank(rank_mask)
    if rank == 0xFF:
        return "*"
    parts = []
    for bit, letter in ((0x01, "E"), (0x02, "N"), (0x04, "H"), (0x08, "L")):
        if rank & bit:
            parts.append(letter)
    for bit, digit in ((0x10, "4"), (0x20, "5"), (0x40, "6"), (0x80, "7")):
        if not rank & bit:
            parts.append(digit)
    return "".join(parts) or "-"


def _format_float(value: float) -> str:
    if not math.isfinite(value):
        return str(value)
    if value == int(value) and abs(value) < 1e16:
        return f"{value:.1f}f"
    return f"{value:.8g}f"


def _quote_string(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", "\\r")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _decode_register(type_char: str, value: float) -> tuple[str, str | None, str]:
    numeric = math.floor(value) if isinstance(value, float) else value
    name = TH06_GLOBAL_VAR_NAMES.get(numeric)
    if name is None:
        if isinstance(value, float):
            return _format_float(value), None, ""
        return str(value), None, ""
    sigil = "%" if type_char == "f" else "$"
    return sigil + name, name, sigil


def _decode_string(raw: bytes) -> str:
    raw = raw.split(b"\x00", 1)[0]
    try:
        return raw.decode("cp932")
    except UnicodeDecodeError:
        return raw.decode("utf-8", errors="replace")


def _decode_payload(
    signature: str,
    payload: bytes,
    *,
    script_name: str,
    base_offset: int,
    allow_registers: bool,
    warnings: list[str],
    opcode: int,
    label_targets: set[int],
) -> tuple[list[EclParam], bool, bytes]:
    params: list[EclParam] = []
    cursor = 0
    truncated = False
    for type_char in signature:
        if type_char == "z":
            text = _decode_string(payload[cursor:])
            params.append(EclParam("z", text, _quote_string(text)))
            cursor = len(payload)
            continue
        if type_char == "m":
            raw = payload[cursor:]
            params.append(EclParam("m", raw.hex(), f'"{raw.hex()}"'))
            cursor = len(payload)
            continue
        layout = _FIXED_STRUCTS.get(type_char)
        if layout is None:
            warnings.append(
                f"{script_name} @0x{base_offset:X}: 未知签名类型 {type_char!r} (opcode {opcode})"
            )
            truncated = True
            break
        fmt, width = layout
        if cursor + width > len(payload):
            truncated = True
            warnings.append(
                f"{script_name} @0x{base_offset:X}: opcode {opcode} 参数数据不足，"
                f"需要 {width} 字节，仅剩 {len(payload) - cursor}"
            )
            break
        (value,) = struct.unpack_from(fmt, payload, cursor)
        cursor += width
        if type_char == "f":
            display, register, _ = _decode_register("f", value) if allow_registers else (
                _format_float(value),
                None,
                "",
            )
            params.append(EclParam("f", float(value), display, register))
        elif type_char in {"S", "s", "u", "b", "c", "U", "C"}:
            if type_char == "C":
                display = f"#{value:08x}"
                register = None
            else:
                display, register, _ = (
                    _decode_register(type_char, value)
                    if allow_registers
                    else (str(value), None, "")
                )
            params.append(EclParam(type_char, int(value), display, register))
        elif type_char == "n":
            display = f'"Sub{value}"' if value >= 0 else str(value)
            params.append(EclParam("n", int(value), display))
        elif type_char == "N":
            display = f'"Sub{value}"' if value >= 0 else str(value)
            params.append(EclParam("N", int(value), display))
        elif type_char == "T":
            display = f'"Timeline{value}"' if value >= 0 else str(value)
            params.append(EclParam("T", int(value), display))
        elif type_char in {"o", "t"}:
            target = base_offset + value if type_char == "o" else None
            display = str(value)
            if target is not None:
                label_targets.add(target)
                display = f"{script_name}_{target}"
            params.append(
                EclParam(type_char, int(value), display, target=target)
            )
    return params, truncated, payload[cursor:]


def _parse_sub(
    data: bytes, sub_index: int, offset: int, warnings: list[str]
) -> EclScript:
    script_name = f"Sub{sub_index}"
    script = EclScript("sub", sub_index, script_name, offset, 0)
    cursor = offset
    label_targets: set[int] = set()
    terminal = False
    length = len(data)
    while cursor + 12 <= length:
        time, opcode, size, before_diff, rank_byte, param_mask = struct.unpack_from(
            "<iHHBBH", data, cursor
        )
        relative = cursor - offset
        if opcode == 0xFFFF:
            terminal = True
            script.size = relative + 12
            cursor += 12
            break
        if size < 12:
            warnings.append(
                f"{script_name} @0x{cursor:X}: 指令大小无效 {size} (< 12)，停止解析"
            )
            break
        if cursor + size > length:
            warnings.append(
                f"{script_name} @0x{cursor:X}: 指令超出文件末尾 "
                f"(size={size}, remaining={length - cursor})，停止解析"
            )
            break
        args_blob = data[cursor + 12 : cursor + size]
        rank_mask = before_diff | (rank_byte << 8)
        known = 0 <= opcode < len(TH06_INSTRUCTION_SIGNATURES)
        nc_known = opcode in TH06_NC_INSTRUCTION_SIGNATURES
        if known:
            signature = TH06_INSTRUCTION_SIGNATURES[opcode]
            name = TH06_INSTRUCTION_NAMES[opcode] if opcode < len(TH06_INSTRUCTION_NAMES) else f"ins_{opcode}"
            params, truncated, extra = _decode_payload(
                signature,
                args_blob,
                script_name=script_name,
                base_offset=relative,
                allow_registers=True,
                warnings=warnings,
                opcode=opcode,
                label_targets=label_targets,
            )
            unknown = False
        elif nc_known:
            signature = TH06_NC_INSTRUCTION_SIGNATURES[opcode]
            name = TH06_NC_INSTRUCTION_NAMES[opcode]
            params, truncated, extra = _decode_payload(
                signature,
                args_blob,
                script_name=script_name,
                base_offset=relative,
                allow_registers=True,
                warnings=warnings,
                opcode=opcode,
                label_targets=label_targets,
            )
            unknown = False
        else:
            name = f"ins_{opcode}"
            params, truncated, extra = [], False, args_blob
            unknown = True
            warnings.append(f"{script_name} @0x{cursor:X}: 未知 opcode {opcode}")
        instruction = EclInstruction(
            offset=relative,
            file_offset=cursor,
            time=time,
            opcode=opcode,
            name=name,
            size=size,
            params=params,
            rank_mask=rank_mask,
            param_mask=param_mask,
            before_difficulty=before_diff,
            raw_args=args_blob.hex(" "),
            unknown=unknown,
            truncated=truncated,
            extra_bytes=extra.hex(" "),
        )
        if before_diff != 0:
            instruction.warnings.append(f"指令头保留字节非零: 0x{before_diff:02x}")
        if param_mask != 0xFF:
            instruction.warnings.append(f"TH06 的 param_mask 通常为 0xFF，实际为 0x{param_mask:04X}")
        script.instructions.append(instruction)
        cursor += size

    if not terminal:
        warnings.append(f"{script_name} 未找到 0xFFFF 终止指令")
        script.size = cursor - offset
    if cursor < length and terminal:
        # Trailing bytes after terminal are normal padding / next script data;
        # only warn when they are non-zero and not covered by another offset.
        pass
    script.terminal = terminal
    script.labels = sorted(label_targets)
    return script


def _parse_timeline(
    data: bytes, timeline_index: int, offset: int, warnings: list[str]
) -> EclScript:
    script_name = f"Timeline{timeline_index}"
    script = EclScript("timeline", timeline_index, script_name, offset, 0)
    cursor = offset
    length = len(data)
    terminal = False
    label_targets: set[int] = set()
    while cursor + 4 <= length:
        time_v1, arg0 = struct.unpack_from("<hh", data, cursor)
        relative = cursor - offset
        if time_v1 == -1 and arg0 == 4:
            terminal = True
            script.size = relative + 4
            cursor += 4
            break
        if cursor + 8 > length:
            warnings.append(f"{script_name} @0x{cursor:X}: 时间线指令头被截断，停止解析")
            break
        opcode, size = struct.unpack_from("<HH", data, cursor + 4)
        if size < 8:
            warnings.append(
                f"{script_name} @0x{cursor:X}: 时间线指令大小无效 {size} (< 8)，停止解析"
            )
            break
        if cursor + size > length:
            warnings.append(
                f"{script_name} @0x{cursor:X}: 时间线指令超出文件末尾，停止解析"
            )
            break
        args_blob = data[cursor + 8 : cursor + size]
        signature = TH06_TIMELINE_SIGNATURES.get(opcode)
        if signature is None:
            name = f"ins_{opcode}"
            params: list[EclParam] = []
            truncated = False
            extra = args_blob
            unknown = True
            warnings.append(f"{script_name} @0x{cursor:X}: 未知时间线 opcode {opcode}")
        else:
            known = 0 <= opcode < len(TH06_TIMELINE_NAMES)
            name = TH06_TIMELINE_NAMES[opcode] if known else f"ins_{opcode}"
            params = []
            rest_signature = signature
            if rest_signature and rest_signature[0] in "nsubc":
                first = rest_signature[0]
                if first == "n":
                    display = f'"Sub{arg0}"' if arg0 >= 0 else str(arg0)
                    params.append(EclParam("n", int(arg0), display))
                elif first == "s":
                    params.append(EclParam("s", int(arg0), str(arg0)))
                elif first == "u":
                    unsigned = arg0 & 0xFFFF
                    params.append(EclParam("u", unsigned, str(unsigned)))
                elif first == "b":
                    byte_val = arg0 & 0xFF
                    signed = byte_val - 256 if byte_val >= 128 else byte_val
                    params.append(EclParam("b", signed, hex(byte_val)))
                else:  # 'c'
                    params.append(EclParam("c", arg0 & 0xFF, str(arg0 & 0xFF)))
                rest_signature = rest_signature[1:]
            decoded, truncated, extra = _decode_payload(
                rest_signature,
                args_blob,
                script_name=script_name,
                base_offset=relative,
                allow_registers=False,
                warnings=warnings,
                opcode=opcode,
                label_targets=label_targets,
            )
            params.extend(decoded)
            unknown = False
        instruction = EclInstruction(
            offset=relative,
            file_offset=cursor,
            time=time_v1,
            opcode=opcode,
            name=name,
            size=size,
            params=params,
            arg0=arg0,
            raw_args=args_blob.hex(" "),
            unknown=unknown,
            truncated=truncated,
            extra_bytes=extra.hex(" "),
        )
        script.instructions.append(instruction)
        cursor += size
    if not terminal:
        warnings.append(f"{script_name} 未找到 (-1, 4) 终止标记")
        script.size = cursor - offset
    script.terminal = terminal
    return script


def parse_ecl(data: bytes) -> EclFile:
    """Parse a TH06 ECL binary. Raises ``ValueError`` on an invalid header."""
    warnings: list[str] = []
    if len(data) < 16:
        raise ValueError("ECL 文件过短，缺少文件头")
    sub_count, high_word = struct.unpack_from("<HH", data, 0)
    if sub_count > 65535:
        raise ValueError(f"子程序数量异常: {sub_count}")
    header_size = 16 + sub_count * 4
    if header_size > len(data):
        raise ValueError(
            f"ECL 文件头不完整: 需要 {header_size} 字节，实际 {len(data)} 字节"
        )
    timeline_offsets = list(struct.unpack_from("<III", data, 4))
    sub_offsets = list(struct.unpack_from(f"<{sub_count}I", data, 16))
    if high_word != 0:
        warnings.append(f"TH06 文件头高字通常为 0，实际为 0x{high_word:04X}")
    if any(offset < header_size or offset >= len(data) for offset in sub_offsets):
        raise ValueError("子程序偏移超出文件范围")

    zero_index = next(
        (index for index, offset in enumerate(timeline_offsets) if offset == 0), None
    )
    active_timeline_offsets = (
        timeline_offsets if zero_index is None else timeline_offsets[:zero_index]
    )
    tail = (
        timeline_offsets[len(active_timeline_offsets):]
        if zero_index is not None
        else []
    )
    if any(offset != 0 for offset in tail):
        warnings.append("时间线偏移表中出现 0 之后仍有非零项")
    if len(active_timeline_offsets) != 1:
        warnings.append(
            f"TH06 通常只有 1 条有效时间线，实际发现 {len(active_timeline_offsets)} 条"
        )

    eclipse = EclFile(
        size=len(data),
        sub_count=sub_count,
        high_word=high_word,
        timeline_offsets=timeline_offsets,
        sub_offsets=sub_offsets,
        warnings=warnings,
    )
    for index, offset in enumerate(sub_offsets):
        eclipse.subs.append(_parse_sub(data, index, offset, warnings))
    for index, offset in enumerate(active_timeline_offsets):
        if offset < header_size or offset >= len(data):
            warnings.append(f"时间线 {index} 偏移超出文件范围: 0x{offset:X}，已跳过")
            continue
        eclipse.timelines.append(_parse_timeline(data, index, offset, warnings))
    return eclipse


def format_ecl(eclipse: EclFile, source_name: str = "") -> str:
    """Format a parsed ECL as readable assembly-like text (thecl style)."""
    lines: list[str] = []
    header_title = "; th06 ECL disassembly generated by th06nc-extractor"
    if source_name:
        header_title += f" from {source_name}"
    lines.append(header_title)
    lines.append(
        f"; subs={len(eclipse.subs)} timelines={len(eclipse.timelines)} "
        f"instructions={eclipse.instruction_count}"
    )
    for warning in eclipse.warnings:
        lines.append(f"; warning: {warning}")
    lines.append("")

    for script in eclipse.subs:
        lines.append(f"sub {script.name}()")
        lines.append("{")
        last_time = 0
        last_rank = 0xFF00
        remaining_labels = sorted(script.labels)
        for instruction in script.instructions:
            for label in list(remaining_labels):
                if label == instruction.offset:
                    lines.append(f"{script.name}_{label}:")
                    remaining_labels.remove(label)
            if instruction.time != last_time:
                lines.append(
                    f"    +{instruction.time - last_time}: // {instruction.time}"
                )
                last_time = instruction.time
            if instruction.rank_mask is not None and instruction.rank_mask != last_rank:
                lines.append(f"    !{difficulty_text(instruction.rank_mask)}")
                last_rank = instruction.rank_mask
            lines.append(f"    {instruction.call_text()};")
            for warning in instruction.warnings:
                lines.append(f"    ; warning: {warning}")
        for label in remaining_labels:
            lines.append(f"{script.name}_{label}:")
        lines.append("}")
        lines.append("")
        for warning in script.warnings:
            lines.append(f"; warning: {warning}")
        if script.warnings:
            lines.append("")

    for script in eclipse.timelines:
        lines.append(f"timeline {script.name}()")
        lines.append("{")
        last_time = 0
        for instruction in script.instructions:
            if instruction.time != last_time:
                if instruction.time == -1:
                    lines.append("    -1: // -1")
                else:
                    lines.append(
                        f"    +{instruction.time - last_time}: // {instruction.time}"
                    )
                last_time = instruction.time
            lines.append(f"    {instruction.call_text()};")
        lines.append("}")
        lines.append("")
        for warning in script.warnings:
            lines.append(f"; warning: {warning}")
        if script.warnings:
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def disassemble_file(source: Path) -> tuple[EclFile, str]:
    data = source.read_bytes()
    eclipse = parse_ecl(data)
    return eclipse, format_ecl(eclipse, source.name)


def write_ecl_outputs(
    source: Path,
    asm_destination: Path,
    json_destination: Path,
) -> dict[str, Any]:
    """Parse *source*, write ``.asm`` + ``.json`` and return a summary dict."""
    import json

    eclipse, text = disassemble_file(source)
    asm_destination.parent.mkdir(parents=True, exist_ok=True)
    json_destination.parent.mkdir(parents=True, exist_ok=True)
    asm_destination.write_text(text, encoding="utf-8", newline="\n")
    json_destination.write_text(
        json.dumps(eclipse.to_dict(source.name), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return {
        "subs": len(eclipse.subs),
        "timelines": len(eclipse.timelines),
        "instructions": eclipse.instruction_count,
        "warnings": len(eclipse.warnings),
    }


def build_th06_eclmap() -> str:
    """Build an ECLMAP compatible with both thtk and truth for TH06NC.

    It starts from the vanilla TH06 names and adds the TH06NC opcodes with
    their signatures, so recent thtk builds no longer report missing ids and
    keep these instructions in the reference disassembly.
    """
    lines = ["!eclmap", "", "!ins_names"]
    lines.extend(
        f"{opcode} {name}" for opcode, name in enumerate(TH06_INSTRUCTION_NAMES)
    )
    lines.extend(
        f"{opcode} {name}" for opcode, name in sorted(TH06_NC_INSTRUCTION_NAMES.items())
    )
    lines.extend(["", "!ins_signatures"])
    lines.extend(
        f"{opcode} {signature}"
        for opcode, signature in sorted(TH06_NC_INSTRUCTION_SIGNATURES.items())
    )
    lines.extend(["", "!timeline_ins_names"])
    lines.extend(
        f"{opcode} {name}" for opcode, name in enumerate(TH06_TIMELINE_NAMES)
    )
    lines.extend(["", "!timeline_ins_signatures"])
    lines.extend(["13 ", "14 "])
    lines.extend(["", "!gvar_names"])
    lines.extend(
        f"{key} {name}" for key, name in TH06_GLOBAL_VAR_NAMES.items()
    )
    lines.append("")
    return "\n".join(lines)


def bundled_thecl_path() -> Path | None:
    """Return the compatible ``thecl.exe`` shipped inside this package."""
    if sys.platform != "win32":
        return None
    candidate = Path(__file__).resolve().parent / "vendor" / "thtk" / "thecl.exe"
    return candidate if candidate.is_file() else None


def resolve_thecl(configured: str | Path | None = None) -> Path | None:
    """Locate ``thecl`` from config, ``THECL_PATH``, bundled vendor copy or PATH.

    The bundled copy is a newer thtk build than the old official release 12
    binaries, so it understands ``-x``, ``-j`` and eclmap files.  An explicitly
    configured path that does not exist is reported as missing (``None``)
    instead of silently falling back.
    """
    if configured and str(configured).strip():
        candidate = Path(str(configured).strip()).expanduser()
        if candidate.is_file():
            return candidate
        found = shutil.which(str(configured).strip())
        return Path(found) if found else None
    env_value = os.environ.get("THECL_PATH", "").strip()
    if env_value:
        candidate = Path(env_value).expanduser()
        if candidate.is_file():
            return candidate
    bundled = bundled_thecl_path()
    if bundled is not None:
        return bundled
    for name in ("thecl", "thecl.exe"):
        found = shutil.which(name)
        if found:
            return Path(found)
    return None


def _invoke_thecl(
    thecl: Path, source: Path, destination: Path, map_path: Path | None
) -> tuple[bool, str]:
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.unlink(missing_ok=True)
    command = [str(thecl), "-d6", "-x", "-j"]
    if map_path is not None:
        command.extend(["-m", str(map_path)])
    command.extend([str(source), str(destination)])
    creation_flags = (
        getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    )
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
            creationflags=creation_flags,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return False, str(error)
    # Recent thtk prints this once for every eclmap using !ins_signatures;
    # the signatures are still applied, so hide the harmless notice.
    stderr = "\n".join(
        line
        for line in completed.stderr.splitlines()
        if "signature validation is not yet implemented" not in line
    ).strip()
    if completed.returncode != 0:
        return False, stderr or f"thecl 退出码 {completed.returncode}"
    if not destination.is_file() or destination.stat().st_size == 0:
        return False, stderr or "thecl 未生成输出文件"
    return True, stderr


def run_thecl(
    thecl: Path,
    source: Path,
    destination: Path,
    map_path: Path | None = None,
) -> tuple[bool, str]:
    """Run external ``thecl -d6``; retry without the map if the map is rejected."""
    ok, first_message = _invoke_thecl(thecl, source, destination, map_path)
    if ok:
        return True, first_message
    if map_path is not None:
        ok_without_map, second_message = _invoke_thecl(thecl, source, destination, None)
        if ok_without_map:
            return True, f"thecl 未接受 eclmap，已回退为无地图模式: {first_message}"
        return False, second_message or first_message
    return False, first_message
