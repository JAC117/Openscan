"""Unit tests for Ford As-Built checksum calculation and verification."""

import pytest

from openforscan.asbuilt.checksum import (
    append_checksum,
    calculate_checksum,
    calculate_checksum_for_label,
    format_hex_groups,
    parse_block_label,
    verify_block,
)


def test_known_ford_checksums() -> None:
    # Real-world verified Ford BCM & APIM As-Built checksums
    # 726-01-01 0000 0000 002F -> 0x07 + 0x26 + 0x01 + 0x01 = 0x2F
    assert calculate_checksum(0x726, 0x01, 0x01, bytes.fromhex("0000000000")) == 0x2F

    # 7D0-01-01 2A2A 0406 0037 -> (7 + 208 + 1 + 1 + 42 + 42 + 4 + 6) & 0xFF = 0x37
    assert calculate_checksum_for_label("7D0-01-01", bytes.fromhex("2A2A040600")) == 0x37


def test_verify_block_valid_and_invalid() -> None:
    raw = append_checksum("726-27-01", bytes.fromhex("0101000100"))
    res = verify_block("726-27-01", raw)
    assert res.valid is True
    assert res.data == bytes.fromhex("0101000100")

    corrupted = raw[:-1] + bytes([(raw[-1] ^ 0xFF)])
    bad_res = verify_block("726-27-01", corrupted)
    assert bad_res.valid is False
    assert bad_res.expected == raw[-1]


def test_format_hex_groups_and_parse_label() -> None:
    addr = parse_block_label("7D0-02-01")
    assert addr.module_id == 0x7D0
    assert addr.block == 0x02
    assert addr.line == 0x01
    assert addr.compact == "7D00201"

    groups = format_hex_groups(bytes.fromhex("2A2A04060037"))
    assert groups == ["2A2A", "0406", "0037"]

    with pytest.raises(ValueError):
        parse_block_label("INVALID")
