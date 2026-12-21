"""Lossless remote icons. Only fixed-size RGBA pixels cross the trust boundary."""

import base64
import re
import zlib
from typing import NamedTuple

SIZE = 144  # The largest guide icon at 2×.
BATCH = 24
KEY = re.compile("[0-9a-f]{32}")
PIXELS = SIZE * SIZE * 4


def pack(pixels: bytes) -> str:
    if len(pixels) != PIXELS:
        raise ValueError("Unexpected icon dimensions")
    return base64.b64encode(zlib.compress(pixels, 3)).decode("ascii")


class Decoded(NamedTuple):
    """Validated wire bytes and their pixels, together only during batch processing."""

    compressed: bytes
    pixels: bytes


def unpack(data: object) -> Decoded | None:
    if not isinstance(data, str) or len(data) > 2 * PIXELS:
        return None
    try:
        stream = zlib.decompressobj()
        compressed = base64.b64decode(data, validate=True)
        pixels = stream.decompress(compressed, PIXELS + 1)
    except (ValueError, zlib.error):
        return None
    if len(pixels) != PIXELS or not stream.eof or stream.unused_data:
        return None
    return Decoded(compressed, pixels)
