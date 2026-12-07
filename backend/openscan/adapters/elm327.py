"""ELM327 / STN11xx / STN2120 (OBDLink EX, vLinker FS) serial transport adapter."""

from __future__ import annotations

import re
import time
from typing import Any

import serial
from serial.tools import list_ports

from ..protocols.isotp import IsoTpReassembler
from .base import TransportAdapter

HEX_LINE_RE = re.compile(r"^[0-9A-Fa-f\s]+$")


def list_serial_ports() -> list[dict[str, str]]:
    """Enumerate available USB/Bluetooth serial ports for ELM327/STN adapters."""
    ports: list[dict[str, str]] = []
    for port in list_ports.comports():
        ports.append(
            {
                "device": port.device,
                "description": port.description or "Serial Port",
                "hwid": port.hwid or "",
            }
        )
    return ports


class Elm327StnAdapter(TransportAdapter):
    """Serial ELM327 / STN11xx / STN2120 adapter with automatic STN HS/MS-CAN switching."""

    adapter_type = "elm327"

    def __init__(self, port: str, baudrate: int = 115200, timeout: float = 2.0) -> None:
        super().__init__()
        self.port = port
        self.baudrate = baudrate
        self.timeout = timeout
        self._serial: Any = None
        self._firmware: str = "Unknown"
        self._is_stn: bool = False
        self._active_tx_id: int | None = None

    def _send_at(self, cmd: str, wait: float = 0.05) -> str:
        if self._serial is None:
            raise RuntimeError("Serial port not open")
        self._serial.reset_input_buffer()
        self._serial.write((cmd + "\r").encode("ascii"))
        self._serial.flush()
        if wait > 0 and "://" not in self.port:
            time.sleep(wait)
        raw = self._serial.read_until(b">").decode("ascii", errors="ignore")
        return raw.replace("\r", "\n").replace(">", "").strip()

    def connect(self) -> None:
        if "://" in self.port:
            self._serial = serial.serial_for_url(
                self.port,
                baudrate=self.baudrate,
                timeout=self.timeout,
            )
        else:
            self._serial = serial.Serial(
                port=self.port,
                baudrate=self.baudrate,
                timeout=self.timeout,
            )
        self._firmware = self._send_at("ATZ", wait=0.4) or "ELM327"
        for init_cmd in ("ATE0", "ATL0", "ATS0", "ATH1", "ATAL", "ATCAF1", "ATSP6"):
            self._send_at(init_cmd)

        # Probe for STN11xx / STN2120 (OBDLink EX / vLinker FS) for auto MS-CAN switching
        sti_resp = self._send_at("STI")
        if "STN" in sti_resp.upper():
            self._is_stn = True
            self._firmware = f"{self._firmware} ({sti_resp.splitlines()[0].strip()})"

        self._connected = True
        self._current_bus = "HS-CAN"
        self._active_tx_id = None

    def disconnect(self) -> None:
        if self._serial is not None:
            try:
                self._serial.close()
            finally:
                self._serial = None
        self._connected = False
        self._active_tx_id = None

    def set_bus(self, bus: str) -> None:
        if not self._connected:
            raise RuntimeError("Adapter not connected")
        if bus not in ("HS-CAN", "MS-CAN"):
            raise ValueError(f"Unsupported CAN bus: {bus}")
        if bus == self._current_bus:
            return

        if self._is_stn:
            # STN protocol 33 = ISO 15765 HS-CAN 500k 11-bit; 53 = MS-CAN 125k 11-bit
            self._send_at("STP33" if bus == "HS-CAN" else "STP53")
        else:
            # Standard ELM327 fallback (assumes manual HS/MS toggle switch on cable)
            if bus == "HS-CAN":
                self._send_at("ATSP6")
            else:
                # User1 CAN 11-bit 125kbps: AT PP 2C SV 81 + ATSPB (standard ELM327 MS-CAN)
                self._send_at("ATSPB")
        self._current_bus = bus
        self._active_tx_id = None

    def send_isotp(self, tx_id: int, rx_id: int, payload: bytes, timeout: float = 2.0) -> bytes:
        if not self._connected:
            raise RuntimeError("Adapter not connected")

        if self._active_tx_id != tx_id:
            self._send_at(f"ATSH{tx_id:03X}")
            self._send_at(f"ATCRA{rx_id:03X}")
            self._active_tx_id = tx_id

        hex_payload = payload.hex().upper()
        self._emit_frame(direction="TX", can_id=tx_id, raw_frame=payload, uds_payload=payload)

        raw_resp = self._send_at(hex_payload, wait=0.02)
        if not raw_resp or "NO DATA" in raw_resp.upper() or "CAN ERROR" in raw_resp.upper():
            raise TimeoutError(f"No response from 0x{tx_id:03X}: {raw_resp or 'NO DATA'}")

        # Parse ELM327 ATH1 response lines (e.g. "72E 06 62 DE 1A ...")
        reassembler = IsoTpReassembler()
        expected_hdr = f"{rx_id:03X}"
        for line in raw_resp.splitlines():
            clean = line.strip().replace(" ", "").upper()
            if not clean or not HEX_LINE_RE.match(clean):
                continue
            if clean.startswith(expected_hdr):
                frame_bytes = bytes.fromhex(clean[3:])
                self._emit_frame(direction="RX", can_id=rx_id, raw_frame=frame_bytes)
                completed, _ = reassembler.feed(frame_bytes)
                if completed is not None:
                    return completed

        raise RuntimeError(f"Could not parse ISO-TP response from 0x{rx_id:03X}: {raw_resp!r}")

    def info(self) -> dict[str, str]:
        return {
            "type": self.adapter_type,
            "name": f"ELM327/STN ({self.port})",
            "firmware": self._firmware,
            "auto_mscan": "true" if self._is_stn else "false",
        }
