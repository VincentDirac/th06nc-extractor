from __future__ import annotations

import argparse
import json
import struct
import subprocess
from pathlib import Path

from PIL import Image
from texture2ddecoder import decode_bc7


def decode_bc7_dds(source: Path, destination: Path) -> None:
    data = source.read_bytes()
    if data[:4] != b"DDS " or len(data) < 148:
        raise ValueError("not a DX10 DDS file")
    height, width = struct.unpack_from("<II", data, 12)
    if data[84:88] != b"DX10":
        raise ValueError("DDS does not use a DX10 header")
    dxgi_format = struct.unpack_from("<I", data, 128)[0]
    if dxgi_format not in (98, 99):
        raise ValueError(f"unsupported DXGI format {dxgi_format}")
    bgra = decode_bc7(data[148:], width, height)
    if len(bgra) != width * height * 4:
        raise ValueError(f"BC7 decoder returned {len(bgra)} bytes, expected {width * height * 4}")
    rgba = bytearray(bgra)
    for index in range(0, len(rgba), 4):
        rgba[index], rgba[index + 2] = rgba[index + 2], rgba[index]
    image = Image.frombytes("RGBA", (width, height), bytes(rgba))
    destination.parent.mkdir(parents=True, exist_ok=True)
    image.save(destination, "PNG")

def convert(source: Path, destination: Path, ffmpeg: Path) -> dict[str, object]:
    header = source.read_bytes()[:132]
    if source.stat().st_size == 0:
        return {"source": str(source), "output": str(destination), "ok": False, "error": "source DDS is empty"}
    if header[:4] != b"DDS ":
        return {
            "source": str(source),
            "output": str(destination),
            "ok": False,
            "error": f"invalid DDS magic: {header[:4].hex(' ')}",
        }
    if len(header) >= 132 and header[:4] == b"DDS " and header[84:88] == b"DX10":
        dxgi_format = struct.unpack_from("<I", header, 128)[0]
        if dxgi_format in (98, 99):
            try:
                decode_bc7_dds(source, destination)
                return {
                    "source": str(source),
                    "output": str(destination),
                    "ok": True,
                    "decoder": "bc7-bgra-to-rgba",
                }
            except Exception as error:
                return {
                    "source": str(source),
                    "output": str(destination),
                    "ok": False,
                    "error": f"BC7 decoder failed: {error}",
                }
    destination.parent.mkdir(parents=True, exist_ok=True)
    command = [
        str(ffmpeg),
        "-y",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(source),
        str(destination),
    ]
    completed = subprocess.run(command, capture_output=True, text=True)
    result: dict[str, object] = {
        "source": str(source),
        "output": str(destination),
        "ok": completed.returncode == 0 and destination.is_file() and destination.stat().st_size > 0,
    }
    if completed.returncode != 0:
        result["error"] = completed.stderr.strip() or f"ffmpeg exit code {completed.returncode}"
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Convert organized DDS textures to PNG")
    parser.add_argument("source", type=Path, nargs="?", default=Path("extracted-organized/textures"))
    parser.add_argument("destination", type=Path, nargs="?", default=Path("extracted-organized/textures-png"))
    parser.add_argument("--ffmpeg", type=Path, default=Path("D:/ffmpeg/bin/ffmpeg.exe"))
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--clean", action="store_true", help="remove the destination before conversion")
    args = parser.parse_args()
    if args.clean and args.destination.exists():
        for path in sorted(args.destination.rglob("*"), reverse=True):
            if path.is_file() or path.is_symlink():
                path.unlink()
            elif path.is_dir():
                path.rmdir()
        args.destination.rmdir()
    files = sorted(args.source.rglob("*.dds"))
    if args.limit > 0:
        files = files[: args.limit]
    if not files:
        raise SystemExit(f"no DDS files found in {args.source}")
    results = []
    for source in files:
        relative = source.relative_to(args.source).with_suffix(".png")
        results.append(convert(source, args.destination / relative, args.ffmpeg))
    succeeded = sum(bool(result["ok"]) for result in results)
    failed = len(results) - succeeded
    report = {
        "source": str(args.source),
        "destination": str(args.destination),
        "total": len(results),
        "succeeded": succeeded,
        "failed": failed,
        "results": results,
    }
    args.destination.mkdir(parents=True, exist_ok=True)
    (args.destination / "manifest.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"total={len(results)} succeeded={succeeded} failed={failed}")
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()