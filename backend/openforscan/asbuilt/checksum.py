"""Ford As-Built checksum calculation, verification, and block formatting."""

from __future__ import annotations

from dataclasses import dataclass
import re

BLOCK_LABEL_RE = re.compile(r"^([0-9A-Fa-f]{3})-([0-9A-Fa-f]{2})-([0-9A-Fa-f]{2})$")


@dataclass(frozen=True)
class BlockAddress:
    """Parsed Ford As-Built block address (MMM-BB-LL)."""

    module_id: int
    block: int
    line: int

    @property
    def label(self) -> str:
        return f"{self.module_id:03X}-{self.block:02X}-{self.line:02X}"

    @property
    def compact(self) -> str:
        return f"{self.module_id:03X}{self.block:02X}{self.line:02X}"


@dataclass(frozen=True)
class ChecksumResult:
    """Result of verifying an As-Built block's trailing checksum byte."""

    valid: bool
    expected: int
    actual: int
    data: bytes


def parse_block_label(label: str) -> BlockAddress:
    """Parse a Ford As-Built block label such as '726-27-01'."""
    match = BLOCK_LABEL_RE.match(label.strip())
    if not match:
        raise ValueError(f"Invalid Ford As-Built block label: {label!r}")
    return BlockAddress(
        module_id=int(match.group(1), 16),
        block=int(match.group(2), 16),
        line=int(match.group(3), 16),
    )


def calculate_checksum(module_id: int, block: int, line: int, data: bytes) -> int:
    """Compute the 1-byte Ford As-Built checksum.

    CS = ((module_id >> 8) + (module_id & 0xFF) + block + line + sum(data)) & 0xFF
    """
    total = ((module_id >> 8) & 0xFF) + (module_id & 0xFF) + (block & 0xFF) + (line & 0xFF)
    total += sum(data)
    return total & 0xFF


def calculate_checksum_for_label(label: str, data: bytes) -> int:
    """Compute checksum directly from a 'MMM-BB-LL' block label and payload bytes."""
    addr = parse_block_label(label)
    return calculate_checksum(addr.module_id, addr.block, addr.line, data)


def append_checksum(label: str, data: bytes) -> bytes:
    """Return payload data bytes with the calculated 1-byte Ford checksum appended."""
    cs = calculate_checksum_for_label(label, data)
    return data + bytes([cs])


def verify_block(label: str, raw_with_checksum: bytes) -> ChecksumResult:
    """Verify a raw As-Built byte sequence whose final byte is the checksum."""
    if len(raw_with_checksum) < 2:
        raise ValueError(f"Block {label} must contain at least 1 data byte and 1 checksum byte")
    data = raw_with_checksum[:-1]
    actual = raw_with_checksum[-1]
    expected = calculate_checksum_for_label(label, data)
    return ChecksumResult(
        valid=(actual == expected),
        expected=expected,
        actual=actual,
        data=data,
    )


def format_hex_groups(raw_bytes: bytes) -> list[str]:
    """Split raw bytes into standard FORScan 4-hex-character groups (e.g. ['0101', '0001', '0058'])."""
    hex_str = raw_bytes.hex().upper()
    return [hex_str[i : i + 4] for i in range(0, len(hex_str), 4)]


def parse_hex_string(hex_str: str) -> bytes:
    """Parse a hex string with optional spaces/hyphens into bytes."""
    cleaned = re.sub(r"[\s\-_]+", "", hex_str.strip())
    if len(cleaned) % 2 != 0:
        raise ValueError(f"Hex string must have an even number of characters: {hex_str!r}")
    return bytes.fromhex(cleaned)
