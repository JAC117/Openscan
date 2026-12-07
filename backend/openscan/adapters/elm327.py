"""ELM327 / STN11xx / STN2120 (OBDLink EX, vLinker FS) serial transport adapter."""

from __future__ import annotations

import re
import time
from typing import Any

import serial
from serial.tools import list_ports

from ..protocols.isotp import IsoTpReassembler, segment_isotp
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
        self._user1_mscan_configured: bool = False
        self._active_pair: tuple[int, int] | None = None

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
        self._is_stn = False
        self._user1_mscan_configured = False
        self._firmware = self._send_at("ATZ", wait=0.4) or "ELM327"
        for init_cmd in ("ATE0", "ATL0", "ATS0", "ATH1", "ATAL", "ATCAF1", "ATSP6"):
            self._send_at(init_cmd)

        # Probe for STN11xx / STN2120 (OBDLink EX / vLinker FS) for auto MS-CAN & multi-frame TX
        sti_resp = self._send_at("STI")
        if "STN" in sti_resp.upper():
            self._is_stn = True
            self._firmware = f"{self._firmware} ({sti_resp.splitlines()[0].strip()})"
            # Enable automatic ISO-TP multi-frame TX segmentation on STN11xx/STN2120
            self._send_at("STCSEGT1")

        self._connected = True
        self._current_bus = "HS-CAN"
        self._active_pair = None

    def disconnect(self) -> None:
        if self._serial is not None:
            try:
                self._serial.close()
            finally:
                self._serial = None
        self._connected = False
        self._active_pair = None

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
                # Configure User1 CAN (11-bit ID, 125 kbps = SV 81) before selecting ATSPB
                if not self._user1_mscan_configured:
                    self._send_at("ATPP2CSV81")
                    self._send_at("ATPP2CON")
                    self._user1_mscan_configured = True
                self._send_at("ATSPB")
        self._current_bus = bus
        self._active_pair = None

    def _parse_isotp_response(self, raw_resp: str, tx_id: int, rx_id: int) -> bytes:
        if not raw_resp or "NO DATA" in raw_resp.upper() or "CAN ERROR" in raw_resp.upper():
            raise TimeoutError(f"No response from 0x{tx_id:03X}: {raw_resp or 'NO DATA'}")
        if "DATA ERROR" in raw_resp.upper() or raw_resp.strip() == "?":
            raise RuntimeError(f"Adapter rejected frame to 0x{tx_id:03X}: {raw_resp!r}")

        reassembler = IsoTpReassembler()
        expected_hdr = f"{rx_id:03X}"
        last_pending: bytes | None = None

        for line in raw_resp.splitlines():
            clean = line.strip().replace(" ", "").upper()
            if not clean or not HEX_LINE_RE.match(clean):
                continue
            if clean.startswith(expected_hdr):
                frame_bytes = bytes.fromhex(clean[3:])
                completed, _ = reassembler.feed(frame_bytes)
                self._emit_frame(
                    direction="RX",
                    can_id=rx_id,
                    raw_frame=frame_bytes,
                    uds_payload=completed,
                )
                if completed is not None:
                    # If ECU sent NRC 0x78 (ResponsePending), keep scanning subsequent lines
                    if len(completed) >= 3 and completed[0] == 0x7F and completed[2] == 0x78:
                        last_pending = completed
                        continue
                    return completed

        if last_pending is not None:
            return last_pending

        raise RuntimeError(f"Could not parse ISO-TP response from 0x{rx_id:03X}: {raw_resp!r}")

    def _send_multiframe_manual(self, tx_id: int, rx_id: int, payload: bytes) -> str:
        """Manually segment multi-frame ISO-TP TX (>7 bytes) using ATCAF0 for non-STN ELM327."""
        tx_frames = segment_isotp(payload)
        expected_hdr = f"{rx_id:03X}"
        self._send_at("ATCAF0")
        atr_disabled = False
        try:
            # 1. Send First Frame and await ECU Flow Control (0x30 BS STmin)
            ff = tx_frames[0]
            self._emit_frame(direction="TX", can_id=tx_id, raw_frame=ff, uds_payload=payload)
            fc_resp = self._send_at(ff.hex().upper(), wait=0.02)
            if not fc_resp or "NO DATA" in fc_resp.upper() or "ERROR" in fc_resp.upper():
                raise TimeoutError(
                    f"No ISO-TP Flow Control from 0x{rx_id:03X}: {fc_resp or 'NO DATA'}"
                )

            st_min_sec = 0.0
            got_fc = False
            for line in fc_resp.splitlines():
                clean = line.strip().replace(" ", "").upper()
                if clean.startswith(expected_hdr) and HEX_LINE_RE.match(clean):
                    fc_bytes = bytes.fromhex(clean[3:])
                    self._emit_frame(direction="RX", can_id=rx_id, raw_frame=fc_bytes)
                    if fc_bytes and ((fc_bytes[0] >> 4) & 0x0F) == 0x3:
                        flow_status = fc_bytes[0] & 0x0F
                        if flow_status == 0x2:
                            raise RuntimeError(f"ISO-TP Flow Control Overflow from 0x{rx_id:03X}")
                        if len(fc_bytes) >= 3 and 1 <= fc_bytes[2] <= 0x7F:
                            st_min_sec = fc_bytes[2] / 1000.0
                        got_fc = True
                        break
            if not got_fc:
                raise RuntimeError(
                    f"Did not receive valid ISO-TP Flow Control from 0x{rx_id:03X}: {fc_resp!r}"
                )

            # 2. Send intermediate Consecutive Frames without waiting for ECU reply (ATR0)
            if len(tx_frames) > 2:
                self._send_at("ATR0")
                atr_disabled = True
                for cf in tx_frames[1:-1]:
                    if st_min_sec > 0 and "://" not in self.port:
                        time.sleep(st_min_sec)
                    self._emit_frame(direction="TX", can_id=tx_id, raw_frame=cf)
                    self._send_at(cf.hex().upper(), wait=0.005)
                self._send_at("ATR1")
                atr_disabled = False

            # 3. Send final Consecutive Frame with ATR1 to capture the ECU's UDS response
            if st_min_sec > 0 and "://" not in self.port:
                time.sleep(st_min_sec)
            last_cf = tx_frames[-1]
            self._emit_frame(direction="TX", can_id=tx_id, raw_frame=last_cf)
            return self._send_at(last_cf.hex().upper(), wait=0.02)
        finally:
            if atr_disabled:
                self._send_at("ATR1")
            self._send_at("ATCAF1")

    def send_isotp(self, tx_id: int, rx_id: int, payload: bytes, timeout: float = 2.0) -> bytes:
        if not self._connected:
            raise RuntimeError("Adapter not connected")

        if self._active_pair != (tx_id, rx_id):
            self._send_at(f"ATSH{tx_id:03X}")
            self._send_at(f"ATCRA{rx_id:03X}")
            self._active_pair = (tx_id, rx_id)

        if len(payload) > 7 and not self._is_stn:
            raw_resp = self._send_multiframe_manual(tx_id, rx_id, payload)
        else:
            hex_payload = payload.hex().upper()
            self._emit_frame(direction="TX", can_id=tx_id, raw_frame=payload, uds_payload=payload)
            raw_resp = self._send_at(hex_payload, wait=0.02)

        return self._parse_isotp_response(raw_resp, tx_id, rx_id)

    def receive_isotp(self, tx_id: int, rx_id: int, timeout: float = 5.0) -> bytes:
        """Listen for a deferred ISO-TP response (after NRC 0x78) using filtered ATMA."""
        if not self._connected or self._serial is None:
            raise RuntimeError("Adapter not connected")

        old_timeout = getattr(self._serial, "timeout", self.timeout)
        self._serial.timeout = min(max(timeout, 0.2), 5.0)
        try:
            self._serial.write(b"ATMA\r")
            self._serial.flush()
            reassembler = IsoTpReassembler()
            expected_hdr = f"{rx_id:03X}"
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                raw_line = self._serial.read_until(b"\r").decode("ascii", errors="ignore")
                if not raw_line:
                    break
                clean = raw_line.replace("\n", "").replace(">", "").strip().replace(" ", "").upper()
                if not clean or not HEX_LINE_RE.match(clean):
                    continue
                if clean.startswith(expected_hdr):
                    frame_bytes = bytes.fromhex(clean[3:])
                    completed, _ = reassembler.feed(frame_bytes)
                    self._emit_frame(
                        direction="RX",
                        can_id=rx_id,
                        raw_frame=frame_bytes,
                        uds_payload=completed,
                    )
                    if completed is not None:
                        # Any character aborts ATMA monitor mode and returns '>'
                        self._serial.write(b" \r")
                        self._serial.flush()
                        self._serial.read_until(b">")
                        return completed
            # Abort ATMA before raising timeout
            self._serial.write(b" \r")
            self._serial.flush()
            self._serial.read_until(b">")
        finally:
            self._serial.timeout = old_timeout

        raise TimeoutError(f"Timed out waiting for deferred response from 0x{rx_id:03X}")

    def info(self) -> dict[str, str]:
        return {
            "type": self.adapter_type,
            "name": f"ELM327/STN ({self.port})",
            "firmware": self._firmware,
            "auto_mscan": "true" if self._is_stn else "false",
        }
