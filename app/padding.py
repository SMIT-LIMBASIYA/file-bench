"""Make a finished file larger without changing how it looks, using the spare space each format allows."""
import re
import struct
import zlib


def pad(data: bytes, fmt: str, size: int) -> bytes:
    """Return the file at exactly `size` bytes, or unchanged if it is already that big or can't be padded."""
    n = size - len(data)
    if n <= 0:
        return data
    return {"jpg": _jpg, "png": _png, "webp": _webp, "gif": _gif, "bmp": _bmp, "avif": _boxes, "heic": _boxes,
            "pdf": _pdf}.get(fmt, _tail)(data, n)


def _tail(data, n):
    # TIFF and ICO find everything by position, so bytes after the end are never read
    return data + bytes(n)


def _jpg(data, n):
    at = 2
    while data[at] == 0xFF and 0xE0 <= data[at + 1] <= 0xEF:  # stay behind the header blocks
        at += 2 + struct.unpack(">H", data[at + 2:at + 4])[0]
    extra = b""
    while n >= 4:  # comment blocks
        body = min(n - 4, 65533)
        extra += b"\xff\xfe" + struct.pack(">H", body + 2) + b" " * body
        n -= body + 4
    return data[:at] + extra + b"\xff" * n + data[at:]  # a marker may start with any number of FF bytes


def _png(data, n):
    if n < 12:
        return _tail(data, n)
    kind, body = b"paDd", bytes(n - 12)  # lower case first letter: readers may ignore it
    chunk = struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
    return data[:-12] + chunk + data[-12:]


def _webp(data, n):
    odd, n = n % 2, n - n % 2
    if n >= 8:
        data += b"PADD" + struct.pack("<I", n - 8) + bytes(n - 8)
        data = data[:4] + struct.pack("<I", len(data) - 8) + data[8:]
        n = 0
    return data + bytes(n + odd)


def _gif(data, n):
    if n < 5 or data[-1:] != b";":
        return _tail(data, n)
    extra, left = b"\x21\xfe", n - 3  # one comment, in blocks of up to 255
    while left:
        take = min(left, 256)
        if left - take == 1:
            take -= 1
        extra += bytes([take - 1]) + b" " * (take - 1)
        left -= take
    return data[:-1] + extra + b"\x00;"


def _bmp(data, n):
    data = _tail(data, n)
    return data[:2] + struct.pack("<I", len(data)) + data[6:]


def _boxes(data, n):
    # A "free" box is the format's own filler. It needs 8 bytes, and loose bytes would break the file.
    return data if n < 8 else data + struct.pack(">I", n) + b"free" + bytes(n - 8)


def _pdf(data, n):
    starts = re.findall(rb"startxref\s+(\d+)", data)
    end = b"\nstartxref\n" + starts[-1] + b"\n%%EOF\n" if starts else b""
    if not starts or n < len(end) + 2:
        return data + b"\n" * n
    # Comment lines, then the file's own ending again so readers still find it
    room = n - len(end)
    return data + (b"\n%" + b"0" * 98) * (room // 100) + (b"\n%" + b"0" * 98)[:room % 100] + end
