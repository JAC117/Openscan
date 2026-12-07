"""Unit tests for .abt text and Motorcraft .ab XML parsers, serializers, and diffing."""

from openforscan.asbuilt.checksum import append_checksum
from openforscan.asbuilt.formats import (
    diff_asbuilt,
    parse_ab_xml,
    parse_abt,
    parse_asbuilt_auto,
    serialize_abt,
)


def test_abt_round_trip() -> None:
    blocks = {
        "726-27-01": bytes.fromhex("0101000100"),
        "726-41-02": bytes.fromhex("0001000100"),
    }
    text = serialize_abt(blocks, vin="1FTEW1EG8JFA12345", module_acronym="BCM")
    parsed = parse_abt(text)

    assert parsed.file_format == "abt"
    assert parsed.vin == "1FTEW1EG8JFA12345"
    assert len(parsed.blocks) == 2
    assert all(b.checksum_valid for b in parsed.blocks)
    assert {b.label: b.data for b in parsed.blocks} == blocks


def test_motorcraft_ab_xml_parse() -> None:
    raw_726 = append_checksum("726-27-01", bytes.fromhex("0100000100")).hex().upper()
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <AS_BUILT_DATA>
      <VEHICLE>
        <VIN>1FTEW1EG8JFA12345</VIN>
        <BCE_MODULE>
          <DATA LABEL="726-27-01">
            <CODE>{raw_726[0:4]}</CODE>
            <CODE>{raw_726[4:8]}</CODE>
            <CODE>{raw_726[8:12]}</CODE>
          </DATA>
        </BCE_MODULE>
      </VEHICLE>
    </AS_BUILT_DATA>
    """
    parsed = parse_asbuilt_auto(xml, filename="1FTEW1EG8JFA12345.ab")
    assert parsed.file_format == "ab"
    assert parsed.vin == "1FTEW1EG8JFA12345"
    assert len(parsed.blocks) == 1
    assert parsed.blocks[0].label == "726-27-01"
    assert parsed.blocks[0].data == bytes.fromhex("0100000100")
    assert parsed.blocks[0].checksum_valid is True


def test_diff_asbuilt() -> None:
    cur = {"726-27-01": bytes.fromhex("0101000100"), "726-41-02": bytes.fromhex("0001000100")}
    tgt = {"726-27-01": bytes.fromhex("0100000100"), "726-41-02": bytes.fromhex("0001000100")}
    diffs = diff_asbuilt(cur, tgt)
    assert len(diffs) == 1
    assert diffs[0].label == "726-27-01"
    assert diffs[0].changed_byte_indices == [1]
