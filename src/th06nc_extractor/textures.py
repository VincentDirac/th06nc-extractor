"""DDS -> PNG conversion with native BC / uncompressed decoders.

BC1-BC7 use the ``texture2ddecoder`` C extension; uncompressed 32-bit and
24-bit RGB(A) formats are converted with Pillow's raw pixel modes.  FFmpeg is
kept only as an optional fallback for exotic formats that neither path covers.
"""

from __future__ import annotations

import io
import os
import shutil
import struct
import subprocess
import sys
import threading
from dataclasses import asdict, dataclass
from pathlib import Path

import texture2ddecoder
from PIL import Image

DDS_MAGIC = b"DDS "
DX10_HEADER_SIZE = 148

DDPF_FOURCC = 0x4
DDPF_RGB = 0x40

# DXGI_FORMAT -> texture2ddecoder function name.
_DXGI_DECODERS: dict[int, str] = {
    71: "bc1",
    72: "bc1",
    77: "bc3",
    78: "bc3",
    80: "bc4",
    81: "bc4",
    83: "bc5",
    84: "bc5",
    95: "bc6",
    96: "bc6",
    98: "bc7",
    99: "bc7",
}

# DXGI_FORMAT -> Pillow raw pixel mode for uncompressed formats.
_DXGI_RAW_MODES: dict[int, str] = {
    28: "RGBA",  # R8G8B8A8_UNORM
    29: "RGBA",  # R8G8B8A8_UNORM_SRGB
    87: "BGRA",  # B8G8R8A8_UNORM
    91: "BGRA",  # B8G8R8A8_UNORM_SRGB
    88: "BGRX",  # B8G8R8X8_UNORM
    93: "BGRX",  # B8G8R8X8_UNORM_SRGB
}

# Legacy DDS fourCC -> texture2ddecoder function name.
_FOURCC_DECODERS: dict[bytes, str] = {
    b"DXT1": "bc1",
    b"DXT5": "bc3",
    b"ATI1": "bc4",
    b"BC4U": "bc4",
    b"ATI2": "bc5",
    b"BC5U": "bc5",
}

_NATIVE_FUNCTIONS = {
    "bc1": texture2ddecoder.decode_bc1,
    "bc3": texture2ddecoder.decode_bc3,
    "bc4": texture2ddecoder.decode_bc4,
    "bc5": texture2ddecoder.decode_bc5,
    "bc6": texture2ddecoder.decode_bc6,
    "bc7": texture2ddecoder.decode_bc7,
}


class UnsupportedDdsFormat(ValueError):
    """The DDS is structurally valid but its pixel format is not native."""


@dataclass(frozen=True)
class DdsLayout:
    height: int
    width: int
    codec: str
    data_offset: int
    pixel_bytes: int = 0  # 0 for block-compressed formats


@dataclass
class TextureResult:
    source: str
    output: str
    ok: bool
    decoder: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def resolve_ffmpeg(configured: str | Path | None = None) -> Path | None:
    """Resolve FFmpeg from config, ``FFMPEG_BINARY``, PATH, or common folders."""
    if configured and str(configured).strip():
        candidate = Path(str(configured).strip()).expanduser()
        if candidate.is_file():
            return candidate
        found = shutil.which(str(configured).strip())
        return Path(found) if found else None
    env_value = os.environ.get("FFMPEG_BINARY", "").strip()
    if env_value:
        candidate = Path(env_value).expanduser()
        if candidate.is_file():
            return candidate
    found = shutil.which("ffmpeg")
    if found:
        return Path(found)
    if sys.platform == "win32":
        # Last-resort convenience for common manually installed locations.
        for candidate in (
            Path("C:/ffmpeg/bin/ffmpeg.exe"),
            Path("D:/ffmpeg/bin/ffmpeg.exe"),
        ):
            if candidate.is_file():
                return candidate
    return None


def _raw_mode_from_masks(
    bits: int, red: int, green: int, blue: int, alpha: int
) -> str | None:
    """Map common DDPF_RGB channel masks to a Pillow raw mode."""
    if bits == 32:
        if (red, green, blue, alpha) == (
            0x00FF0000,
            0x0000FF00,
            0x000000FF,
            0xFF000000,
        ):
            return "BGRA"
        if (red, green, blue, alpha) == (
            0x000000FF,
            0x0000FF00,
            0x00FF0000,
            0xFF000000,
        ):
            return "RGBA"
        if alpha == 0 and (red, green, blue) == (0x00FF0000, 0x0000FF00, 0x000000FF):
            return "BGRX"
        if alpha == 0 and (red, green, blue) == (0x000000FF, 0x0000FF00, 0x00FF0000):
            return "RGBX"
    elif bits == 24:
        if (red, green, blue) == (0x00FF0000, 0x0000FF00, 0x000000FF):
            return "BGR"
        if (red, green, blue) == (0x000000FF, 0x0000FF00, 0x00FF0000):
            return "RGB"
    return None


def _dds_info(data: bytes) -> DdsLayout:
    """Inspect a DDS header and return its decoding layout.

    Raises :class:`UnsupportedDdsFormat` when the file is a DDS but uses a
    format the native decoders do not cover (so FFmpeg may be tried), and a
    plain ``ValueError`` when the file is not a valid DDS at all.
    """
    if len(data) < 128 or data[:4] != DDS_MAGIC:
        raise ValueError("不是有效的 DDS 文件")
    height, width = struct.unpack_from("<II", data, 12)
    if width <= 0 or height <= 0:
        raise ValueError(f"DDS 尺寸无效: {width}x{height}")
    pixel_flags = struct.unpack_from("<I", data, 80)[0]
    four_cc = data[84:88]

    if four_cc == b"DX10":
        if len(data) < DX10_HEADER_SIZE:
            raise ValueError("DX10 DDS 头部不完整")
        dxgi_format = struct.unpack_from("<I", data, 128)[0]
        codec = _DXGI_DECODERS.get(dxgi_format)
        if codec is not None:
            return DdsLayout(height, width, codec, DX10_HEADER_SIZE)
        raw_mode = _DXGI_RAW_MODES.get(dxgi_format)
        if raw_mode is not None:
            return DdsLayout(
                height, width, raw_mode, DX10_HEADER_SIZE, pixel_bytes=4
            )
        raise UnsupportedDdsFormat(f"不支持的 DXGI 格式 {dxgi_format}")

    codec = _FOURCC_DECODERS.get(four_cc)
    if codec is not None:
        return DdsLayout(height, width, codec, 128)

    if pixel_flags & DDPF_RGB:
        bits = struct.unpack_from("<I", data, 88)[0]
        red, green, blue, alpha = struct.unpack_from("<4I", data, 92)
        mode = _raw_mode_from_masks(bits, red, green, blue, alpha)
        if mode is not None:
            return DdsLayout(height, width, mode, 128, pixel_bytes=bits // 8)
        raise UnsupportedDdsFormat(
            f"不支持的未压缩 DDS 像素格式: {bits} 位, "
            f"R=0x{red:08X} G=0x{green:08X} B=0x{blue:08X} A=0x{alpha:08X}"
        )

    raise UnsupportedDdsFormat(
        f"不支持的 DDS 像素格式 (fourCC={four_cc!r}, flags=0x{pixel_flags:X})"
    )


def _decode_native_image(
    data: bytes, layout: DdsLayout | None = None
) -> tuple[Image.Image, str]:
    layout = layout or _dds_info(data)
    payload = data[layout.data_offset:]

    if layout.pixel_bytes:
        row_size = layout.width * layout.pixel_bytes
        needed = row_size * layout.height
        if len(payload) < needed:
            raise ValueError(
                f"DDS 像素数据不足: 需要 {needed} 字节，实际 {len(payload)} 字节"
            )
        pixels = payload[:needed]
        if layout.codec in {"BGRA", "RGBA"}:
            image = Image.frombytes(
                "RGBA", (layout.width, layout.height), pixels, "raw", layout.codec
            )
        else:
            image = Image.frombytes(
                "RGB", (layout.width, layout.height), pixels, "raw", layout.codec
            ).convert("RGBA")
        return image, f"native-{layout.codec.lower()}"

    bgra = _NATIVE_FUNCTIONS[layout.codec](
        payload, layout.width, layout.height
    )
    expected = layout.width * layout.height * 4
    if len(bgra) != expected:
        raise ValueError(
            f"{layout.codec.upper()} 解码器返回 {len(bgra)} 字节，"
            f"期望 {expected} 字节"
        )
    rgba = bytearray(bgra)
    rgba[0::4] = bgra[2::4]
    rgba[2::4] = bgra[0::4]
    return (
        Image.frombytes("RGBA", (layout.width, layout.height), bytes(rgba)),
        f"native-{layout.codec}",
    )


def decode_image_bytes(data: bytes, suffix: str = "") -> Image.Image:
    """Decode DDS (native BC/uncompressed) or common image bytes to RGBA."""
    if data[:4] == DDS_MAGIC:
        layout = _dds_info(data)
        image, _decoder = _decode_native_image(data, layout)
        return image
    with Image.open(io.BytesIO(data)) as image:
        image.load()
        return image.convert("RGBA")


def _save_png_atomic(image: Image.Image, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    try:
        image.save(temporary, "PNG")
        temporary.replace(destination)
    finally:
        if temporary.exists():
            temporary.unlink(missing_ok=True)


AUTO_TEXTURE_WORKERS_MAX = 3
TEXTURE_MEMORY_BUDGET = 1024 * 1024 * 1024  # 1 GiB of estimated decode memory
TEXTURE_BYTES_PER_PIXEL = 12


def resolve_texture_workers(configured: int) -> int:
    """Resolve the texture worker count from the ``texture_workers`` option.

    ``0`` chooses a conservative CPU-based value capped at 3, ``1`` forces
    serial conversion, and any larger value is used as-is.
    """
    if configured >= 2:
        return configured
    if configured == 1:
        return 1
    cpus = os.cpu_count() or 1
    return max(1, min(AUTO_TEXTURE_WORKERS_MAX, cpus // 2))


def estimate_texture_memory(source: Path) -> int:
    """Estimate peak memory needed to decode *source* from its DDS header.

    Only the 148-byte DDS header is read. Unreadable or unsupported files are
    treated as worst case so they never share the budget with other decodes.
    """
    try:
        with source.open("rb") as stream:
            header = stream.read(DX10_HEADER_SIZE)
        layout = _dds_info(header)
    except (OSError, ValueError, UnsupportedDdsFormat):
        return TEXTURE_MEMORY_BUDGET
    return max(1, layout.width * layout.height * TEXTURE_BYTES_PER_PIXEL)


class TextureMemoryBudget:
    """Limit concurrent decodes by an estimated memory budget.

    BC7 decode plus RGBA conversion keeps several full-size buffers alive; one
    8192x8192 texture alone needs several hundred MiB. Workers reserve their
    estimate before converting and release it afterwards, so large textures do
    not all run at once while smaller ones can still share the budget.
    """

    def __init__(self, budget: int = TEXTURE_MEMORY_BUDGET) -> None:
        self._budget = max(1, budget)
        self._available = self._budget
        self._condition = threading.Condition()

    def acquire(self, amount: int) -> int:
        amount = max(1, min(amount, self._budget))
        with self._condition:
            while self._available < amount:
                self._condition.wait()
            self._available -= amount
        return amount

    def release(self, amount: int) -> None:
        with self._condition:
            self._available = min(self._budget, self._available + amount)
            self._condition.notify_all()


def _run_ffmpeg(
    source: Path, destination: Path, ffmpeg: Path | None, configured: str
) -> tuple[bool, str]:
    if ffmpeg is None:
        if configured.strip():
            return False, f"未找到配置的 FFmpeg: {configured}"
        return False, "非原生支持的 DDS 格式需要 FFmpeg，但未找到 ffmpeg（请配置路径或加入 PATH）"
    destination.parent.mkdir(parents=True, exist_ok=True)
    command = [
        str(ffmpeg),
        "-y",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(source),
        "-frames:v",
        "1",
        "-f",
        "image2",
        "-vcodec",
        "png",
        str(destination),
    ]
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=creation_flags,
            check=False,
        )
    except OSError as error:
        return False, f"无法启动 FFmpeg: {error}"
    if completed.returncode != 0:
        message = completed.stderr.strip() or f"FFmpeg 退出码 {completed.returncode}"
        return False, message
    if not destination.is_file() or destination.stat().st_size == 0:
        return False, "FFmpeg 未生成有效的 PNG 文件"
    return True, "ffmpeg"


def convert_dds(
    source: Path,
    destination: Path,
    ffmpeg: Path | None = None,
    *,
    ffmpeg_configured: str = "",
) -> TextureResult:
    """Convert one DDS file. BC and uncompressed formats work without FFmpeg."""
    source_text = str(source)
    output_text = str(destination)
    try:
        data = source.read_bytes()
    except OSError as error:
        return TextureResult(source_text, output_text, False, error=f"读取失败: {error}")
    if not data:
        return TextureResult(source_text, output_text, False, error="DDS 文件为空")
    if data[:4] != DDS_MAGIC:
        return TextureResult(
            source_text,
            output_text,
            False,
            error=f"DDS 文件头无效: {data[:4].hex(' ')}",
        )

    layout: DdsLayout | None
    try:
        layout = _dds_info(data)
    except UnsupportedDdsFormat:
        layout = None
    except ValueError as error:
        return TextureResult(
            source_text, output_text, False, error=f"原生解码失败: {error}"
        )

    if layout is not None:
        try:
            image, decoder = _decode_native_image(data, layout)
            _save_png_atomic(image, destination)
            return TextureResult(source_text, output_text, True, decoder=decoder)
        except Exception as error:  # noqa: BLE001 - surfaced as a per-file decode failure
            return TextureResult(
                source_text,
                output_text,
                False,
                error=f"原生解码失败: {type(error).__name__}: {error}",
            )

    ok, detail = _run_ffmpeg(source, destination, ffmpeg, ffmpeg_configured)
    if ok:
        return TextureResult(source_text, output_text, True, decoder=detail)
    return TextureResult(source_text, output_text, False, error=detail)
