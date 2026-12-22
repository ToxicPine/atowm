"""Small Matroska writer for the private window codec, SubRip and Opus.

FFmpeg can demux an unknown CodecID but its muxer only accepts known codecs.
Use millisecond ticks, no lacing and one cluster per short clip (unless a
long stall exceeds the signed 16-bit relative timestamp range). Element IDs
and block layouts follow RFC 9559, sections 5 and 10.
"""

import struct
from dataclasses import dataclass
from typing import BinaryIO


def uint(n: int) -> bytes:
    return n.to_bytes(max(1, (n.bit_length() + 7) // 8))


def vint(n: int) -> bytes:
    # Reserve an all-ones value for the unknown-length marker.
    width = ((n + 1).bit_length() + 6) // 7
    return (n | 1 << (7 * width)).to_bytes(width)


def element(tag: int, value: int | str | bytes) -> bytes:
    if isinstance(value, int):
        value = uint(value)
    elif isinstance(value, str):
        value = value.encode()
    return uint(tag) + vint(len(value)) + value


def tag(name: str, value: str) -> bytes:
    return element(0x67C8, element(0x45A3, name) + element(0x4487, value))


@dataclass(slots=True)
class Packet:
    stream: int
    pts: int
    data: bytes
    duration: int = 0
    reference: int | None = None
    padding_ns: int = 0

    def block(self, base: int) -> bytes:
        header = vint(self.stream + 1) + struct.pack(">h", self.pts - base)
        if not self.duration and not self.padding_ns:
            return element(0xA3, header + b"\x80" + self.data)  # SimpleBlock, independent audio
        extra = element(0x9B, self.duration) if self.duration else b""
        if self.reference is not None:
            extra += element(0xFB, struct.pack(">i", self.reference - self.pts))
        if self.padding_ns:
            extra += element(0x75A2, struct.pack(">q", self.padding_ns))
        return element(0xA0, element(0xA1, header + b"\0" + self.data) + extra)


class Muxer:
    def __init__(self, file: BinaryIO, start: str) -> None:
        self.file = file
        self.start = start
        self.tracks: list[bytes] = []
        self.packets: list[Packet] = []

    def track(self, kind: int, codec: str, name: str, settings: bytes = b"") -> int:
        number = len(self.tracks) + 1
        self.tracks.append(element(0xAE, (
            element(0xD7, number) + element(0x73C5, number) + element(0x83, kind)
            + element(0x9C, 0) + element(0x88, int(kind == 2))
            + element(0x86, codec) + element(0x536E, name) + settings
        )))
        return number - 1

    def window(self, title: str, width: int, height: int) -> int:
        video = element(0xE0, element(0xB0, width) + element(0xBA, height))
        return self.track(1, "V_SWAYREWIND/ZSTD", title, video)

    def opus(self, head: bytes, delay_ns: int) -> int:
        audio = element(0xE1, element(0xB5, struct.pack(">f", 48000)) + element(0x9F, 2))
        return self.track(2, "A_OPUS", "System playback", (
            element(0x63A2, head) + element(0x56AA, delay_ns) + element(0x56BB, 80_000_000) + audio
        ))

    def finish(self, duration: int) -> None:
        file = self.file
        file.write(element(0x1A45DFA3, (
            element(0x4282, "matroska") + element(0x4287, 4) + element(0x4285, 2)
        )))
        # Reserve fixed-width sizes so packets can go straight to disk without
        # assembling a second copy of the entire segment in memory.
        def begin(ident: int) -> int:
            file.write(uint(ident) + bytes(8))
            return file.tell()

        def end(start: int) -> None:
            pos = file.tell()
            file.seek(start - 8)
            file.write(((1 << 56) | (pos - start)).to_bytes(8))
            file.seek(pos)

        segment = begin(0x18538067)
        info = element(0x1549A966, (
            element(0x4D80, "sway-rewind") + element(0x5741, "sway-rewind")
            + element(0x2AD7B1, 1_000_000) + element(0x4489, struct.pack(">d", duration))
        ))
        tracks = element(0x1654AE6B, b"".join(self.tracks))
        tags = element(0x1254C367, element(0x7373, (
            element(0x63C0, b"") + tag("START_UTC", self.start) + tag("SWAY_REWIND", "2")
        )))
        file.write(info + tracks + tags)
        cluster = None
        base = 0
        for packet in sorted(self.packets, key=lambda p: p.pts):
            if cluster is None or packet.pts - base > 32767:
                if cluster is not None:
                    end(cluster)
                cluster = begin(0x1F43B675)
                base = packet.pts
                file.write(element(0xE7, base))
            file.write(packet.block(base))
        if cluster is not None:
            end(cluster)
        end(segment)
