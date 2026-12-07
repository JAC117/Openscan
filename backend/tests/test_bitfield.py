"""Unit tests for bitfield encoding and decoding."""

import pytest

from openforscan.asbuilt.bitfield import decode_parameter, encode_parameter


def test_low_and_high_nibble_preservation() -> None:
    # Byte 0 = 0xA5 (high nibble 0xA, low nibble 0x5)
    data = bytes([0xA5, 0x00])
    assert decode_parameter(data, 0, 0x0F) == 0x5
    assert decode_parameter(data, 0, 0xF0) == 0xA

    # Change only high nibble to 0xC -> should preserve low nibble 0x5
    updated = encode_parameter(data, 0, 0xF0, 0xC)
    assert updated == bytes([0xC5, 0x00])
    assert decode_parameter(updated, 0, 0xF0) == 0xC
    assert decode_parameter(updated, 0, 0x0F) == 0x5


def test_single_bit_mask_and_bounds() -> None:
    data = bytes([0x04, 0x10])
    updated = encode_parameter(data, 0, 0x01, 1)
    assert updated == bytes([0x05, 0x10])

    with pytest.raises(ValueError):
        encode_parameter(data, 0, 0x01, 2)  # Exceeds 1-bit mask

    with pytest.raises(IndexError):
        decode_parameter(data, 5, 0xFF)
