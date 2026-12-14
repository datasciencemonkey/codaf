"""Minimal audited CBOR encoder/decoder for WebAuthn attestationObject & COSE keys (#38)."""

from __future__ import annotations

import struct
from typing import Any

MAX_CBOR_DEPTH = 16
MAX_CBOR_ITEMS = 256


class CborError(ValueError):
    """Raised when a CBOR payload is malformed, truncated, or exceeds safety bounds."""


def _encode_head(major: int, val: int) -> bytes:
    mt = major << 5
    if val < 24:
        return bytes([mt | val])
    if val < 0x100:
        return bytes([mt | 24, val])
    if val < 0x10000:
        return struct.pack(">BH", mt | 25, val)
    if val < 0x100000000:
        return struct.pack(">BI", mt | 26, val)
    return struct.pack(">BQ", mt | 27, val)


def cbor_encode(obj: Any) -> bytes:
    """Encode basic Python primitives (int, bytes, str, list, dict, bool, None) to CBOR."""
    if obj is None:
        return b"\xf6"
    if isinstance(obj, bool):
        return b"\xf5" if obj else b"\xf4"
    if isinstance(obj, int):
        if obj >= 0:
            return _encode_head(0, obj)
        return _encode_head(1, -1 - obj)
    if isinstance(obj, bytes | bytearray):
        b = bytes(obj)
        return _encode_head(2, len(b)) + b
    if isinstance(obj, str):
        b = obj.encode("utf-8")
        return _encode_head(3, len(b)) + b
    if isinstance(obj, list | tuple):
        return _encode_head(4, len(obj)) + b"".join(cbor_encode(item) for item in obj)
    if isinstance(obj, dict):
        parts = [_encode_head(5, len(obj))]
        for k, v in obj.items():
            parts.append(cbor_encode(k))
            parts.append(cbor_encode(v))
        return b"".join(parts)
    raise CborError(f"Unsupported CBOR type: {type(obj).__name__}")


def _decode_at(buf: bytes, offset: int, depth: int) -> tuple[Any, int]:
    if depth > MAX_CBOR_DEPTH:
        raise CborError("CBOR nesting depth exceeded")
    if offset >= len(buf):
        raise CborError("Unexpected end of CBOR buffer")
    initial = buf[offset]
    offset += 1
    major = initial >> 5
    ai = initial & 0x1F

    if major == 7:
        if ai == 20:
            return False, offset
        if ai == 21:
            return True, offset
        if ai in (22, 23):
            return None, offset
        raise CborError(f"Unsupported CBOR simple/float additional info: {ai}")

    if ai < 24:
        val = ai
    elif ai == 24:
        if offset + 1 > len(buf):
            raise CborError("Truncated 1-byte CBOR integer")
        val = buf[offset]
        offset += 1
    elif ai == 25:
        if offset + 2 > len(buf):
            raise CborError("Truncated 2-byte CBOR integer")
        val = struct.unpack(">H", buf[offset : offset + 2])[0]
        offset += 2
    elif ai == 26:
        if offset + 4 > len(buf):
            raise CborError("Truncated 4-byte CBOR integer")
        val = struct.unpack(">I", buf[offset : offset + 4])[0]
        offset += 4
    elif ai == 27:
        if offset + 8 > len(buf):
            raise CborError("Truncated 8-byte CBOR integer")
        val = struct.unpack(">Q", buf[offset : offset + 8])[0]
        offset += 8
    else:
        raise CborError(f"Indefinite or invalid CBOR additional info: {ai}")

    if major == 0:
        return val, offset
    if major == 1:
        return -1 - val, offset
    if major == 2:
        end = offset + val
        if end > len(buf):
            raise CborError("Truncated CBOR byte string")
        return buf[offset:end], end
    if major == 3:
        end = offset + val
        if end > len(buf):
            raise CborError("Truncated CBOR text string")
        try:
            return buf[offset:end].decode("utf-8"), end
        except UnicodeDecodeError as exc:
            raise CborError("Invalid UTF-8 in CBOR text string") from exc
    if major == 4:
        if val > MAX_CBOR_ITEMS:
            raise CborError("CBOR array too large")
        items: list[Any] = []
        for _ in range(val):
            item, offset = _decode_at(buf, offset, depth + 1)
            items.append(item)
        return items, offset
    if major == 5:
        if val > MAX_CBOR_ITEMS:
            raise CborError("CBOR map too large")
        mapping: dict[Any, Any] = {}
        for _ in range(val):
            k, offset = _decode_at(buf, offset, depth + 1)
            v, offset = _decode_at(buf, offset, depth + 1)
            if not isinstance(k, int | str | bytes):
                raise CborError("Unsupported CBOR map key type")
            if k in mapping:
                raise CborError("Duplicate CBOR map key")
            mapping[k] = v
        return mapping, offset
    raise CborError(f"Unsupported CBOR major type: {major}")


def cbor_decode(buf: bytes) -> Any:
    """Decode a single definite-length CBOR object, rejecting trailing garbage."""
    val, end = _decode_at(buf, 0, 0)
    if end != len(buf):
        raise CborError("Trailing bytes after CBOR object")
    return val


def cbor_decode_prefix(buf: bytes, offset: int = 0) -> tuple[Any, int]:
    """Decode a CBOR object starting at offset and return (value, next_offset)."""
    return _decode_at(buf, offset, 0)
