"""ISO 14229 3-byte DTC decoder and community Ford DTC dictionary loader."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ..database.loader import default_database_dir

DTC_PREFIXES = ("P", "C", "B", "U")


@dataclass(frozen=True)
class DecodedDtc:
    """Decoded ISO 14229 Diagnostic Trouble Code."""

    module: str
    code: str  # e.g. "B10F1"
    ftb: str  # e.g. "14"
    full_code: str  # e.g. "B10F1-14"
    raw_hex: str  # 6-char hex of 3-byte DTC
    status_byte: int
    status_flags: list[str]
    severity: str  # "active", "pending", "stored"
    title: str
    system: str
    description: str
    ftb_description: str
    recommended_check: str


def decode_dtc_bytes(dtc_bytes: bytes) -> tuple[str, str]:
    """Decode a 3-byte ISO 14229 DTC into (5-char OBD code, 2-char FTB hex)."""
    if len(dtc_bytes) != 3:
        raise ValueError(f"ISO 14229 DTC must be 3 bytes, got {len(dtc_bytes)}")
    b0, b1, b2 = dtc_bytes[0], dtc_bytes[1], dtc_bytes[2]
    prefix = DTC_PREFIXES[(b0 >> 6) & 0x03]
    digit1 = (b0 >> 4) & 0x03
    digit2 = b0 & 0x0F
    digit3 = (b1 >> 4) & 0x0F
    digit4 = b1 & 0x0F
    code = f"{prefix}{digit1}{digit2:X}{digit3:X}{digit4:X}"
    ftb = f"{b2:02X}"
    return code, ftb


def encode_dtc_code(code: str, ftb: str = "00") -> bytes:
    """Encode a 5-char OBD code (e.g. 'B10F1') + 2-char FTB into 3 ISO 14229 bytes."""
    clean = code.strip().upper()
    if len(clean) != 5 or clean[0] not in DTC_PREFIXES:
        raise ValueError(f"Invalid DTC code: {code!r}")
    prefix_idx = DTC_PREFIXES.index(clean[0])
    d1 = int(clean[1], 16)
    d2 = int(clean[2], 16)
    d3 = int(clean[3], 16)
    d4 = int(clean[4], 16)
    b0 = (prefix_idx << 6) | ((d1 & 0x03) << 4) | (d2 & 0x0F)
    b1 = ((d3 & 0x0F) << 4) | (d4 & 0x0F)
    b2 = int(ftb, 16) & 0xFF
    return bytes([b0, b1, b2])


def decode_status_mask(status: int) -> tuple[list[str], str]:
    """Decode ISO 14229 DTC Status Availability Mask bits."""
    flags: list[str] = []
    if status & 0x01:
        flags.append("Test Failed (Active)")
    if status & 0x02:
        flags.append("Test Failed This Cycle")
    if status & 0x04:
        flags.append("Pending")
    if status & 0x08:
        flags.append("Confirmed")
    if status & 0x20:
        flags.append("Test Failed Since Clear")
    if status & 0x80:
        flags.append("MIL / Warning Lamp On")

    if status & 0x01 or status & 0x80:
        severity = "active"
    elif status & 0x04:
        severity = "pending"
    else:
        severity = "stored"
    return flags, severity


class DtcDictionary:
    """Loads community Ford DTC descriptions and decodes raw UDS 0x59 payloads."""

    def __init__(self, database_dir: Path | None = None) -> None:
        db_dir = database_dir or default_database_dir()
        dtc_file = db_dir / "dtc" / "ford_dtcs.yaml"
        raw: dict[str, Any] = yaml.safe_load(dtc_file.read_text(encoding="utf-8"))
        self._dtcs: dict[str, dict[str, str]] = raw.get("dtcs", {})
        self._ftbs: dict[str, str] = raw.get("ftb_codes", {})

    def decode_uds_0x59_02(self, module_acronym: str, payload: bytes) -> list[DecodedDtc]:
        """Decode UDS 0x59 0x02 <availabilityMask> [<DTC1_3B> <Status1_1B> ...] payload."""
        # Caller passes bytes after [0x59, 0x02, availability_mask]
        results: list[DecodedDtc] = []
        for idx in range(0, len(payload) - 3, 4):
            dtc_raw = payload[idx : idx + 3]
            status_byte = payload[idx + 3]
            code, ftb = decode_dtc_bytes(dtc_raw)
            flags, severity = decode_status_mask(status_byte)
            meta = self._dtcs.get(code, {})
            ftb_desc = self._ftbs.get(ftb, f"Sub-Type 0x{ftb}")
            results.append(
                DecodedDtc(
                    module=module_acronym,
                    code=code,
                    ftb=ftb,
                    full_code=f"{code}-{ftb}",
                    raw_hex=dtc_raw.hex().upper(),
                    status_byte=status_byte,
                    status_flags=flags,
                    severity=severity,
                    title=meta.get("title", f"Manufacturer DTC {code}"),
                    system=meta.get("system", "Vehicle Module"),
                    description=meta.get(
                        "description",
                        f"Diagnostic trouble code {code}-{ftb} reported by {module_acronym}.",
                    ),
                    ftb_description=ftb_desc,
                    recommended_check=meta.get(
                        "recommended_check",
                        "Consult Ford workshop service manual for pinpoint diagnostic steps.",
                    ),
                )
            )
        return results
