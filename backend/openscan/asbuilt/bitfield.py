"""Bitmask encoder and decoder for As-Built plain-English parameters."""

from __future__ import annotations


def _mask_shift(mask: int) -> int:
    """Return the number of trailing zero bits in a non-zero byte bitmask."""
    if mask <= 0 or mask > 0xFF:
        raise ValueError(f"Bitmask must be in 0x01..0xFF, got {mask:#x}")
    shift = 0
    temp = mask
    while (temp & 1) == 0:
        temp >>= 1
        shift += 1
    return shift


def decode_parameter(block_data: bytes, byte_index: int, mask: int) -> int:
    """Extract a normalized (right-aligned) bitfield value from block data."""
    if byte_index < 0 or byte_index >= len(block_data):
        raise IndexError(
            f"byte_index {byte_index} out of range for block length {len(block_data)}"
        )
    shift = _mask_shift(mask)
    return (block_data[byte_index] & mask) >> shift


def encode_parameter(block_data: bytes, byte_index: int, mask: int, value: int) -> bytes:
    """Return a new bytes object with only the masked bits updated, preserving all other bits."""
    if byte_index < 0 or byte_index >= len(block_data):
        raise IndexError(
            f"byte_index {byte_index} out of range for block length {len(block_data)}"
        )
    shift = _mask_shift(mask)
    max_val = mask >> shift
    if value < 0 or value > max_val:
        raise ValueError(
            f"Value {value:#x} exceeds maximum {max_val:#x} for mask {mask:#04x}"
        )

    mutable = bytearray(block_data)
    mutable[byte_index] = (mutable[byte_index] & (~mask & 0xFF)) | ((value << shift) & mask)
    return bytes(mutable)
