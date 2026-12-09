"""Unit tests for .abt text and Motorcraft .ab XML parsers, serializers, and diffing."""

from openscan.asbuilt.checksum import append_checksum
from openscan.asbuilt.formats import (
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


def test_forscan_g_prefix_real_world_abt() -> None:
    """Verify FORScan 2.3.x+ G-prefix high-nibble encoding, BCD checksums, CRLF, and BOM."""
    sample = (
        "\ufeff;Block 1\r\n"
        "726G1G1010101000133\r\n"
        ";Block 3\r\n"
        "726G3G10132\r\n"
        ";Block 10\r\n"
        "726GAG1020100002364\r\n"
        ";Block 16\r\n"
        "726H0G1C110411060C6\r\n"
        ";Block 96\r\n"
        "726M0G100C4\r\n"
    )
    parsed = parse_asbuilt_auto(sample, filename="MNARXXMAWR00_BdyCM_20260608_194322.abt")
    assert parsed.file_format == "abt"
    assert parsed.vin == "MNARXXMAWR00"
    assert [b.label for b in parsed.blocks] == [
        "726-01-01",
        "726-03-01",
        "726-10-01",
        "726-16-01",
        "726-96-01",
    ]
    assert all(b.checksum_valid for b in parsed.blocks)
    assert parsed.blocks[1].data == bytes.fromhex("01")
    assert parsed.blocks[4].data == bytes.fromhex("00")


def test_three_digit_blocks_and_lines_checksums() -> None:
    """Verify 3-digit block numbers (AWD 703-162-01, TCM 7E1-165-52), 3-digit lines (IPMA 706-29-201), and BCMC 6F0."""
    sample = (
        ";AWD Block 162 & 163\r\n"
        "703Q2G1000000000050\r\n"
        "703Q3G1310000000073\r\n"
        "703Q3G30000000404C0\r\n"
        ";TCM 1-byte line\r\n"
        "7E1Q5J4397F\r\n"
        ";IPMA 3-digit line 201 (4-byte)\r\n"
        "706HDS9000000D376\r\n"
        ";BCMC 0x6F0\r\n"
        "6F0G1G10000000000F8\r\n"
    )
    parsed = parse_asbuilt_auto(sample, filename="MNARXXMAWR0000001_AWD_20260604_160705.abt")
    assert [b.label for b in parsed.blocks] == [
        "703-162-01",
        "703-163-01",
        "703-163-03",
        "7E1-165-52",
        "706-29-201",
        "6F0-01-01",
    ]
    assert all(b.checksum_valid for b in parsed.blocks)


def test_three_digit_abt_serialize_round_trip(tmp_path) -> None:
    """Verify serialize_abt -> parse_abt round-trip for 3-digit block/line IDs and path traversal checks."""
    from pathlib import Path
    import pytest
    from openscan.asbuilt.backup import BackupManager

    blocks = {
        "703-162-01": bytes.fromhex("0000000000"),
        "706-29-201": bytes.fromhex("000000D3"),
        "7E1-165-52": bytes.fromhex("39"),
        "6F0-01-01": bytes.fromhex("0000000000"),
        "703-300-01": bytes.fromhex("112233"),
    }
    serialized = serialize_abt(blocks, vin="1FTEW1EG8JFA12345", module_acronym="AWD")
    reparsed = parse_abt(serialized)
    assert reparsed.vin == "1FTEW1EG8JFA12345"
    assert all(b.checksum_valid for b in reparsed.blocks)
    assert {b.label: b.data for b in reparsed.blocks} == blocks

    # Verify sibling-prefix path traversal is rejected by BackupManager
    root = Path(tmp_path) / "backups"
    sibling = Path(tmp_path) / "backups_other"
    root.mkdir()
    sibling.mkdir()
    (sibling / "leak.abt").write_text(serialized, encoding="utf-8")

    mgr = BackupManager(root_dir=root)
    with pytest.raises(ValueError, match="Invalid backup path"):
        mgr.load_backup("../backups_other/leak.abt")
    with pytest.raises(ValueError, match="Invalid master backup path"):
        mgr.get_master_backup_zip("../backups_other")
