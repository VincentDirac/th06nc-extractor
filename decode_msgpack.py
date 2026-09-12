from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
from typing import Any

import msgpack


def json_value(value: Any) -> Any:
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
    if isinstance(value, msgpack.ExtType):
        return {
            "__type__": "ext",
            "code": value.code,
            "data_base64": base64.b64encode(value.data).decode("ascii"),
        }
    return value


def decode_file(source: Path, destination: Path) -> None:
    unpacker = msgpack.Unpacker(raw=False, strict_map_key=False)
    unpacker.feed(source.read_bytes())
    values = list(unpacker)
    if not values:
        raise ValueError(f"{source} contains no MessagePack objects")
    decoded: Any = values[0] if len(values) == 1 else values
    destination.write_text(
        json.dumps(json_value(decoded), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Decode MessagePack resources to readable JSON")
    parser.add_argument(
        "source",
        type=Path,
        nargs="?",
        default=Path("extracted/th06IN"),
        help="a .msgpack file or directory containing .msgpack files",
    )
    args = parser.parse_args()
    files = [args.source] if args.source.is_file() else sorted(args.source.glob("*.msgpack"))
    if not files:
        raise SystemExit(f"no .msgpack files found in {args.source}")
    for source in files:
        destination = source.with_name(source.name + ".json")
        decode_file(source, destination)
        print(f"{source.name} -> {destination.name}")


if __name__ == "__main__":
    main()