"""Parsers, serializers, and diff engine for FORScan (.abt) and Motorcraft (.ab) files."""

from __future__ import annotations

from dataclasses import dataclass
import xml.etree.ElementTree as ET

from .checksum import (
    append_checksum,
    calculate_checksum_for_label,
    format_hex_groups,
    parse_block_label,
    parse_hex_string,
    verify_block,
)


@dataclass(frozen=True)
class AsBuiltBlockRecord:
    """A single parsed As-Built line with checksum verification metadata."""

    label: str
    data: bytes
    checksum: int
    expected_checksum: int
    checksum_valid: bool

    @property
    def raw_with_checksum(self) -> bytes:
        return self.data + bytes([self.checksum])

    @property
    def groups(self) -> list[str]:
        return format_hex_groups(self.raw_with_checksum)


@dataclass(frozen=True)
class ParsedAsBuiltFile:
    """Structured representation of an imported .abt or .ab file."""

    file_format: str  # "abt" or "ab"
    vin: str | None
    blocks: list[AsBuiltBlockRecord]


@dataclass(frozen=True)
class BlockDiff:
    """Difference between current live As-Built block and target block."""

    label: str
    current_hex: str
    target_hex: str
    current_checksum: str
    target_checksum: str
    changed_byte_indices: list[int]


def parse_abt(content: str) -> ParsedAsBuiltFile:
    """Parse a FORScan native .abt text backup file.

    Lines look like:
        ;Block 1
        726010100000000002F
    or hyphenated:
        726-01-01 0000 0000 002F
    """
    blocks: list[AsBuiltBlockRecord] = []
    vin: str | None = None

    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith(";"):
            comment = line[1:].strip()
            if comment.upper().startswith("VIN:"):
                vin = comment.split(":", 1)[1].strip()
            continue

        # Handle hyphenated format: 726-27-01 0101 0001 0058
        if len(line) >= 9 and line[3] == "-" and line[6] == "-":
            label = line[:9].upper()
            payload_str = line[9:].lstrip(": ")
            raw_with_cs = parse_hex_string(payload_str)
        else:
            compact = line.replace(" ", "").upper()
            if len(compact) < 11:
                raise ValueError(f"Invalid .abt line (too short): {raw_line!r}")
            label = f"{compact[0:3]}-{compact[3:5]}-{compact[5:7]}"
            raw_with_cs = bytes.fromhex(compact[7:])

        # Validate label format & verify checksum
        parse_block_label(label)
        check = verify_block(label, raw_with_cs)
        blocks.append(
            AsBuiltBlockRecord(
                label=label,
                data=check.data,
                checksum=check.actual,
                expected_checksum=check.expected,
                checksum_valid=check.valid,
            )
        )

    return ParsedAsBuiltFile(file_format="abt", vin=vin, blocks=blocks)


def serialize_abt(
    blocks: dict[str, bytes],
    *,
    vin: str | None = None,
    module_acronym: str | None = None,
) -> str:
    """Serialize module As-Built data (without checksums) to FORScan .abt format."""
    lines: list[str] = [";OpenFORScan As-Built Backup"]
    if vin:
        lines.append(f";VIN: {vin}")
    if module_acronym:
        lines.append(f";Module: {module_acronym}")

    for idx, label in enumerate(sorted(blocks.keys()), start=1):
        addr = parse_block_label(label)
        raw_with_cs = append_checksum(label, blocks[label])
        lines.append(f";Block {idx}")
        lines.append(f"{addr.compact}{raw_with_cs.hex().upper()}")

    return "\n".join(lines) + "\n"


def parse_ab_xml(content: str) -> ParsedAsBuiltFile:
    """Parse an official Ford Motorcraft .ab XML As-Built file."""
    try:
        root = ET.fromstring(content)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid Motorcraft .ab XML: {exc}") from exc

    vin_el = root.find(".//VIN")
    vin = vin_el.text.strip() if vin_el is not None and vin_el.text else None

    blocks: list[AsBuiltBlockRecord] = []
    for data_el in root.findall(".//BCE_MODULE/DATA"):
        label = (data_el.attrib.get("LABEL") or "").strip().upper()
        if not label:
            continue
        try:
            parse_block_label(label)
        except ValueError:
            continue

        codes = [
            (code_el.text or "").strip()
            for code_el in data_el.findall("CODE")
            if (code_el.text or "").strip()
        ]
        if not codes:
            continue

        raw_with_cs = parse_hex_string("".join(codes))
        check = verify_block(label, raw_with_cs)
        blocks.append(
            AsBuiltBlockRecord(
                label=label,
                data=check.data,
                checksum=check.actual,
                expected_checksum=check.expected,
                checksum_valid=check.valid,
            )
        )

    return ParsedAsBuiltFile(file_format="ab", vin=vin, blocks=blocks)


def parse_asbuilt_auto(content: str, filename: str | None = None) -> ParsedAsBuiltFile:
    """Auto-detect and parse either Motorcraft .ab XML or FORScan .abt text."""
    stripped = content.lstrip()
    if stripped.startswith("<") or (filename and filename.lower().endswith(".ab")):
        return parse_ab_xml(content)
    return parse_abt(content)


def diff_asbuilt(current: dict[str, bytes], target: dict[str, bytes]) -> list[BlockDiff]:
    """Compare two maps of block_label -> raw_data_bytes (excluding checksum)."""
    diffs: list[BlockDiff] = []
    for label in sorted(set(current.keys()) & set(target.keys())):
        cur_bytes = current[label]
        tgt_bytes = target[label]
        if cur_bytes == tgt_bytes:
            continue
        max_len = max(len(cur_bytes), len(tgt_bytes))
        changed = [
            i
            for i in range(max_len)
            if (cur_bytes[i] if i < len(cur_bytes) else None)
            != (tgt_bytes[i] if i < len(tgt_bytes) else None)
        ]
        cur_cs = calculate_checksum_for_label(label, cur_bytes)
        tgt_cs = calculate_checksum_for_label(label, tgt_bytes)
        diffs.append(
            BlockDiff(
                label=label,
                current_hex=" ".join(format_hex_groups(cur_bytes + bytes([cur_cs]))),
                target_hex=" ".join(format_hex_groups(tgt_bytes + bytes([tgt_cs]))),
                current_checksum=f"{cur_cs:02X}",
                target_checksum=f"{tgt_cs:02X}",
                changed_byte_indices=changed,
            )
        )
    return diffs
