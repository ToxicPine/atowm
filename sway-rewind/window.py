"""Read V_SWAYREWIND/ZSTD from an MKV using only PyAV and Python 3.14."""

import struct
from collections.abc import Iterator
from pathlib import Path

import av
from compression import zstd


def restore(canvas: bytearray, offset: int, stride: int, data: memoryview) -> None:
    """Undo the Up filter, adding each byte to the one above modulo 256."""
    # Sum a row at a time without NumPy. Two passes over alternating bytes
    # leave a spare byte for each carry so it cannot affect another channel.
    even = int.from_bytes(b"\xff\0" * ((stride + 1) // 2), "little")
    odd = even << 8
    row = 0
    for pos in range(0, len(data), stride):
        delta = int.from_bytes(data[pos:pos + stride], "little")
        low = ((row & even) + (delta & even)) & even
        high = ((row & odd) + (delta & odd)) & odd
        row = low | high
        canvas[offset:offset + stride] = row.to_bytes(stride, "little")
        offset += stride


def frames(path: Path, index: int) -> Iterator[tuple[int, int, int, int, bytes]]:
    """Yield (start_ms, end_ms, width, height, RGB24) for each sparse sample."""
    with av.open(str(path)) as file:
        if file.metadata.get("SWAY_REWIND") != "2":
            raise ValueError("Expected a sway-rewind v2 MKV")
        if not 0 <= index < len(file.streams) or file.streams[index].type != "video":
            raise ValueError(f"No window stream {index}")
        decoder = zstd.ZstdDecompressor(options={zstd.DecompressionParameter.window_log_max: 27})
        canvas = bytearray()
        for packet in file.demux(file.streams[index]):
            if not packet.size:  # PyAV flush packet
                continue
            if packet.pts is None or not packet.duration or decoder.eof:
                raise ValueError("Invalid window packet")
            # One packet carries at most one image plus its row descriptors.
            data = memoryview(decoder.decompress(packet, max_length=(256 << 20) + (1 << 20)))
            if decoder.unused_data or not (decoder.needs_input or decoder.eof):
                raise ValueError("Invalid Zstd window data")
            first = not canvas
            if first:
                width, height = struct.unpack_from(">II", data)
                if not width or not height or max(width, height) > 65535 or width * height * 3 > 256 << 20:
                    raise ValueError("Invalid window dimensions")
                data = data[8:]
            predict, count = struct.unpack_from(">BI", data)
            data = data[5:]
            if predict > 1 or not 1 <= count <= height or (first and count != 1):
                raise ValueError("Invalid window update count")
            end = 0
            for _ in range(count):
                top, rows = struct.unpack_from(">II", data)
                end_row = top + rows
                if not rows or top < end or end_row > height or (first and rows != height):
                    raise ValueError("Invalid window scanlines")
                size = rows * width * 3
                if len(data) < 8 + size:
                    raise ValueError("Truncated RGB data")
                if predict:
                    restore(canvas, top * width * 3, width * 3, data[8:8 + size])
                else:
                    canvas[top * width * 3:end_row * width * 3] = data[8:8 + size]
                data = data[8 + size:]
                end = end_row
            if data:
                raise ValueError("Trailing window data")
            yield packet.pts, packet.pts + packet.duration, width, height, bytes(canvas)
        if not decoder.eof:
            raise ValueError("Incomplete window track")


def ppm(path: Path, index: int, ms: int) -> bytes:
    for start, stop, width, height, rgb in frames(path, index):
        if start <= ms < stop:
            return f"P6\n{width} {height}\n255\n".encode() + rgb
        if ms < start:
            break
    raise ValueError(f"Window stream {index} has no sample at {ms} ms")
