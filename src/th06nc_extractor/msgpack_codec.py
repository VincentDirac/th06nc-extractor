"""MessagePack -> JSON conversion with readable binary fallbacks."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import msgpack


def json_value(value: Any) -> Any:
    if isinstance(value, msgpack.ExtType):
        return {
            "__type__": "ext",
            "code": value.code,
            "data_base64": base64.b64encode(value.data).decode("ascii"),
        }
    if isinstance(value, bytes):
        try:
            return value.decode("utf-8")
        except UnicodeDecodeError:
            return {
                "__type__": "bytes",
                "base64": base64.b64encode(value).decode("ascii"),
            }
    if isinstance(value, dict):
        return {str(json_value(key)): json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_value(item) for item in value]
    return value


def decode_bytes(data: bytes, source_name: str = "<memory>") -> Any:
    unpacker = msgpack.Unpacker(raw=False, strict_map_key=False)
    unpacker.feed(data)
    values = list(unpacker)
    if not values:
        raise ValueError(f"{source_name} 中没有 MessagePack 对象")
    decoded: Any = values[0] if len(values) == 1 else values
    return json_value(decoded)


def decode_file(source: Path, destination: Path) -> Any:
    """Write a readable JSON copy of *source* and return the decoded object."""
    decoded = decode_bytes(source.read_bytes(), source.name)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps(decoded, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return decoded
