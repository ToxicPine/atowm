"""Lossless remote icons. Only fixed-size RGBA pixels cross the trust boundary."""

import base64
import re
import zlib

SIZE = 144  # The largest guide icon at 2×.
BATCH = 24
KEY = re.compile("[0-9a-f]{32}")
PIXELS = SIZE * SIZE * 4


def pack(pixels: bytes) -> str:
    if len(pixels) != PIXELS:
        raise ValueError("Unexpected icon dimensions")
    return base64.b64encode(zlib.compress(pixels, 3)).decode("ascii")


def unpack(data: object) -> bytes | None:
    if not isinstance(data, str) or len(data) > 2 * PIXELS:
        return None
    try:
        stream = zlib.decompressobj()
        pixels = stream.decompress(base64.b64decode(data, validate=True), PIXELS + 1)
    except (ValueError, zlib.error):
        return None
    if len(pixels) != PIXELS or not stream.eof or stream.unused_data:
        return None
    return pixels
