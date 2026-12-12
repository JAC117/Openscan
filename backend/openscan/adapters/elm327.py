"""ELM327 / STN11xx / STN2120 (OBDLink EX, vLinker FS) serial transport adapter."""

from __future__ import annotations

import re
import threading
import time
from typing import Any, Callable

import serial
from serial.tools import list_ports

from ..protocols.isotp import IsoTpReassembler, segment_isotp
from .base import TransportAdapter

HEX_LINE_RE = re.compile(r"^[0-9A-Fa-f\s]+$")

_OBD_KEYWORDS = ("OBDLINK", "STN", "VLINKER", "ELM", "FTDI", "FT232", "CP210", "CH340", "PL2303", "USB SERIAL")
_OBD_VIDS = ("VID:PID=0403", "VID:PID=10C4", "VID:PID=1A86", "VID:PID=067B", "0403:", "10C4:", "1A86:")


def _serial_port_priority(device: str, description: str, hwid: str) -> tuple[int, str]:
    """Rank serial ports so USB OBD-II adapters (OBDLink EX, vLinker FS, FTDI, CP210x, CH340) come first."""
    haystack = f"{description} {hwid}".upper()
    dev_upper = device.upper()
    if any(tok in haystack for tok in ("OBDLINK", "STN", "VLINKER", "ELM327")):
        return (0, dev_upper)
    if any(tok in haystack for tok in _OBD_VIDS) or any(tok in haystack for tok in _OBD_KEYWORDS):
        return (1, dev_upper)
    if "USB" in haystack or "ACM" in dev_upper or "USB" in dev_upper:
        return (2, dev_upper)
    if "BLUETOOTH" in haystack or "BTHENUM" in haystack:
        return (3, dev_upper)
    return (4, dev_upper)


def list_serial_ports() -> list[dict[str, str]]:
    """Enumerate available USB/Bluetooth serial ports for ELM327/STN adapters, prioritized by OBD likelihood."""
    ports: list[dict[str, str]] = []
    for port in list_ports.comports():
        ports.append(
            {
                "device": port.device,
                "description": port.description or "Serial Port",
                "hwid": port.hwid or "",
            }
        )
    ports.sort(key=lambda p: _serial_port_priority(p["device"], p["description"], p["hwid"]))
    return ports


def detect_elm327_port(
    *,
    baudrates: tuple[int, ...] = (115200, 38400, 500000, 9600, 230400, 57600),
    probe_timeout: float = 0.45,
    progress_cb: Callable[[str, int, int], None] | None = None,
) -> dict[str, Any]:
    """Probe all available system COM/tty ports and return the first responding ELM327/STN adapter."""
    ports = list_serial_ports()
    total = len(ports)
    if total == 0:
        return {
            "found": False,
            "port": None,
            "baudrate": None,
            "firmware": None,
            "is_stn": False,
            "description": "No serial COM ports detected on this computer.",
        }

    for idx, port_info in enumerate(ports, start=1):
        device = port_info["device"]
        desc = port_info["description"]
        if progress_cb is not None:
            progress_cb(f"Probing {device} ({desc})...", idx, total)

        for baud in baudrates:
            ser: Any = None
            try:
                ser = serial.Serial(
                    port=device,
                    baudrate=baud,
                    timeout=probe_timeout,
                    write_timeout=0.5,
                )
                ser.reset_input_buffer()
                ser.reset_output_buffer()
                ser.write(b"\r")
                ser.flush()
                time.sleep(0.06)
                ser.read_until(b">")

                ser.reset_input_buffer()
                ser.write(b"ATI\r")
                ser.flush()
                raw = ser.read_until(b">").decode("ascii", errors="ignore")
                upper = raw.upper()
                if any(tok in upper for tok in ("ELM", "STN", "OBDLINK", "VLINKER")):
                    firmware = raw.replace("\r", "\n").replace(">", "").strip().splitlines()
                    fw_str = next((line.strip() for line in firmware if line.strip() and line.strip().upper() != "ATI"), "ELM327")
                    # Check if STN11xx / STN2120 (OBDLink EX / vLinker FS)
                    ser.reset_input_buffer()
                    ser.write(b"STI\r")
                    ser.flush()
                    sti_raw = ser.read_until(b">").decode("ascii", errors="ignore")
                    is_stn = "STN" in sti_raw.upper()
                    if is_stn:
                        sti_lines = [l.strip() for l in sti_raw.replace("\r", "\n").replace(">", "").splitlines() if l.strip() and l.strip().upper() != "STI"]
                        if sti_lines:
                            fw_str = f"{fw_str} ({sti_lines[0]})"
                    ser.close()
                    return {
                        "found": True,
                        "port": device,
                        "baudrate": baud,
                        "firmware": fw_str,
                        "is_stn": is_stn,
                        "description": desc,
                    }
                ser.close()
            except Exception as exc:
                if ser is not None:
                    try:
                        ser.close()
                    except Exception:
                        pass
                # If port cannot be opened (e.g. busy/permission denied), skip remaining baudrates on this port
                if isinstance(exc, (serial.SerialException, OSError)):
                    break

    return {
        "found": False,
        "port": None,
        "baudrate": None,
        "firmware": None,
        "is_stn": False,
        "description": (
            f"Scanned {total} COM port(s) ({', '.join(p['device'] for p in ports)}) "
            "but no ELM327 / STN adapter responded. Make sure the adapter is plugged in "
            "and no other OBD app (like FORScan) is open."
        ),
    }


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
        self._io_lock = threading.RLock()

    def _send_at(self, cmd: str, wait: float = 0.05, max_total_wait: float | None = None) -> str:
        if self._serial is None:
            raise RuntimeError("Serial port not open")
        self._serial.reset_input_buffer()
        self._serial.write((cmd + "\r").encode("ascii"))
        self._serial.flush()
        if wait > 0 and "://" not in self.port:
            time.sleep(wait)

        # Read until '>' prompt. For large multi-frame ISO-TP responses (e.g. IPMA ~1 KB / 145 frames),
        # keep reading as long as new bytes continue to arrive rather than truncating at one read timeout.
        limit = max_total_wait if max_total_wait is not None else max(self.timeout * 5.0, 10.0)
        deadline = time.monotonic() + limit
        chunks: list[bytes] = []
        while True:
            chunk = self._serial.read_until(b">")
            if chunk:
                chunks.append(chunk)
                if chunk.endswith(b">"):
                    break
            else:
                break
            if time.monotonic() >= deadline:
                break

        raw_bytes = b"".join(chunks)
        if not raw_bytes.endswith(b">"):
            raise TimeoutError(
                f"Adapter did not return a '>' prompt for {cmd!r} (got {raw_bytes!r})"
            )
        raw = raw_bytes.decode("ascii", errors="ignore")
        return raw.replace("\r", "\n").replace(">", "").strip()

    def _probe_serial_baudrate(self) -> tuple[Any, int, str]:
        """Try common ELM327 / STN / OBDLink / vLinker baud rates on a real COM/tty port."""
        candidates: list[int] = []
        for b in (self.baudrate, 115200, 38400, 500000, 9600, 230400, 57600):
            if b not in candidates:
                candidates.append(b)

        last_err: Exception | None = None
        for baud in candidates:
            ser: Any = None
            try:
                ser = serial.Serial(
                    port=self.port,
                    baudrate=baud,
                    timeout=0.7,
                    write_timeout=1.0,
                )
                # Wake adapter & probe non-destructively with ATI
                ser.reset_input_buffer()
                ser.reset_output_buffer()
                ser.write(b"\r")
                ser.flush()
                time.sleep(0.1)
                ser.read_until(b">")

                ser.reset_input_buffer()
                ser.write(b"ATI\r")
                ser.flush()
                raw = ser.read_until(b">").decode("ascii", errors="ignore")
                upper = raw.upper()
                if any(tok in upper for tok in ("ELM", "STN", "OBDLINK", "VLINKER", "OK", ">")):
                    ser.timeout = self.timeout
                    return ser, baud, raw.replace("\r", "\n").replace(">", "").strip()
                ser.close()
            except Exception as exc:
                last_err = exc
                if ser is not None:
                    try:
                        ser.close()
                    except Exception:
                        pass
                # If the OS refused to open the port (e.g. Access Denied / port in use), fail fast
                if isinstance(exc, serial.SerialException) and (
                    "access is denied" in str(exc).lower()
                    or "permission" in str(exc).lower()
                    or "could not open port" in str(exc).lower()
                ):
                    raise RuntimeError(
                        f"Could not open {self.port}: {exc}. "
                        "Make sure FORScan or any other OBD app is closed."
                    ) from exc

        detail = f" ({last_err})" if last_err else ""
        raise RuntimeError(
            f"No ELM327 / STN adapter responded on {self.port} at baud rates "
            f"{candidates}{detail}. Verify the adapter is plugged into the vehicle (key ON) "
            "and no other app is using the COM port."
        )

    def connect(self) -> None:
        with self._io_lock:
            self._connect_unlocked()

    def _connect_unlocked(self) -> None:
        try:
            if "://" in self.port:
                self._serial = serial.serial_for_url(
                    self.port,
                    baudrate=self.baudrate,
                    timeout=self.timeout,
                )
                self._firmware = self._send_at("ATZ", wait=0.4) or "ELM327"
            else:
                ser, detected_baud, ati_resp = self._probe_serial_baudrate()
                self._serial = ser
                self.baudrate = detected_baud
                # Full reset with generous wait for real hardware reboot
                atz_resp = self._send_at("ATZ", wait=0.9)
                self._firmware = (atz_resp or ati_resp or "ELM327").splitlines()[0].strip()

            self._is_stn = False
            self._user1_mscan_configured = False
            for init_cmd in ("ATE0", "ATL0", "ATS0", "ATH1", "ATAL", "ATCAF1", "ATSP6"):
                self._send_at(init_cmd)

            # Probe for STN11xx / STN2120 (OBDLink EX / vLinker FS) for auto MS-CAN & multi-frame TX
            self._use_stpx = False
            sti_resp = self._send_at("STI")
            if "STN" in sti_resp.upper():
                self._is_stn = True
                self._firmware = f"{self._firmware} ({sti_resp.splitlines()[0].strip()})"
                # Enable automatic ISO-TP multi-frame TX segmentation on STN11xx/STN2120
                self._send_at("STCSEGT1")
                # Enable STPX fast-path for short read/diagnostic requests on STN21xx / modern STN firmware
                self._use_stpx = True
        except BaseException:
            self.disconnect()
            raise

        self._connected = True
        self._current_bus = "HS-CAN"
        self._active_pair = None

    def disconnect(self) -> None:
        with self._io_lock:
            self._disconnect_unlocked()

    def _disconnect_unlocked(self) -> None:
        if self._serial is not None:
            try:
                self._serial.close()
            finally:
                self._serial = None
        self._connected = False
        self._active_pair = None

    def set_bus(self, bus: str) -> None:
        with self._io_lock:
            self._set_bus_unlocked(bus)

    def _set_bus_unlocked(self, bus: str) -> None:
        if not self._connected:
            raise RuntimeError("Adapter not connected")
        if bus not in ("HS-CAN", "HS2-CAN", "MS-CAN"):
            raise ValueError(f"Unsupported CAN bus: {bus}")
        if bus == self._current_bus:
            return

        # Reset receive filters before switching buses so stale ATCRA filters never leak
        self._send_at("ATAR")
        if self._is_stn:
            # STN protocol 33 = HS-CAN (pins 6/14, 500 kbps, 11-bit)
            # STN protocol 53 = pins 3/11 (default 125 kbps MS-CAN); STPBR 500000 switches pins 3/11 to 500 kbps HS2-CAN
            if bus == "HS-CAN":
                self._send_at("STP33")
            elif bus == "HS2-CAN":
                self._send_at("STP53")
                self._send_at("STPBR 500000")
            else:
                self._send_at("STP53")
                self._send_at("STPBR 125000")
        else:
            # Standard ELM327 fallback (assumes manual HS/MS toggle switch on cable)
            if bus in ("HS-CAN", "HS2-CAN"):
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
                payload_hex = clean[3:]
                if len(payload_hex) < 2 or len(payload_hex) % 2 != 0:
                    continue
                frame_bytes = bytes.fromhex(payload_hex)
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

    @staticmethod
    def _decode_st_min(st_min_byte: int) -> float:
        """Decode ISO 15765-2 STmin byte into seconds (0x00..0x7F ms, 0xF1..0xF9 100..900 us)."""
        if 0x01 <= st_min_byte <= 0x7F:
            return st_min_byte / 1000.0
        if 0xF1 <= st_min_byte <= 0xF9:
            return (st_min_byte - 0xF0) * 0.0001
        return 0.0

    def _parse_flow_control(self, fc_resp: str, rx_id: int) -> tuple[int, int, float]:
        """Parse an ISO-TP Flow Control (0x3x BS STmin) response line from ELM327."""
        if not fc_resp or "NO DATA" in fc_resp.upper() or "ERROR" in fc_resp.upper():
            raise TimeoutError(
                f"No ISO-TP Flow Control from 0x{rx_id:03X}: {fc_resp or 'NO DATA'}"
            )
        expected_hdr = f"{rx_id:03X}"
        for line in fc_resp.splitlines():
            clean = line.strip().replace(" ", "").upper()
            if clean.startswith(expected_hdr) and HEX_LINE_RE.match(clean):
                payload_hex = clean[3:]
                if len(payload_hex) < 2 or len(payload_hex) % 2 != 0:
                    continue
                fc_bytes = bytes.fromhex(payload_hex)
                self._emit_frame(direction="RX", can_id=rx_id, raw_frame=fc_bytes)
                if fc_bytes and ((fc_bytes[0] >> 4) & 0x0F) == 0x3:
                    flow_status = fc_bytes[0] & 0x0F
                    block_size = fc_bytes[1] if len(fc_bytes) >= 2 else 0
                    st_min_sec = self._decode_st_min(fc_bytes[2]) if len(fc_bytes) >= 3 else 0.0
                    return flow_status, block_size, st_min_sec
        raise RuntimeError(
            f"Did not receive valid ISO-TP Flow Control from 0x{rx_id:03X}: {fc_resp!r}"
        )

    def _listen_flow_control_atma(self, rx_id: int, timeout: float = 1.0) -> str:
        """Listen via filtered ATMA for a follow-up Flow Control frame and always abort back to '>'."""
        if self._serial is None:
            raise TimeoutError(
                f"Cannot wait for ISO-TP Flow Control from 0x{rx_id:03X}: serial transport not open"
            )
        old_timeout = getattr(self._serial, "timeout", self.timeout)
        self._serial.timeout = min(max(timeout, 0.1), 1.0)
        expected_hdr = f"{rx_id:03X}"
        found_line: str | None = None
        in_atma = False
        try:
            self._serial.write(b"ATMA\r")
            self._serial.flush()
            in_atma = True
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                raw_line = self._serial.read_until(b"\r").decode("ascii", errors="ignore")
                if not raw_line:
                    break
                clean = raw_line.replace("\n", "").replace(">", "").strip().replace(" ", "").upper()
                if not clean or not HEX_LINE_RE.match(clean):
                    continue
                if clean.startswith(expected_hdr):
                    payload_hex = clean[3:]
                    if len(payload_hex) >= 2 and len(payload_hex) % 2 == 0:
                        pci_type = (int(payload_hex[:2], 16) >> 4) & 0x0F
                        if pci_type == 0x3:
                            found_line = clean
                            break
        finally:
            if in_atma:
                # Any character aborts ATMA monitor mode and returns the '>' prompt
                self._serial.write(b" \r")
                self._serial.flush()
                self._serial.read_until(b">")
            self._serial.timeout = old_timeout

        if found_line is None:
            raise TimeoutError(
                f"Timed out waiting for ISO-TP Flow Control after Wait from 0x{rx_id:03X}"
            )
        return found_line

    def _await_flow_control_cts(self, initial_resp: str, rx_id: int, max_wait: int = 10) -> tuple[int, float]:
        """Handle ISO-TP Flow Control CTS (0x0), Wait (0x1), and Overflow (0x2)."""
        resp = initial_resp
        for _ in range(max_wait + 1):
            flow_status, block_size, st_min_sec = self._parse_flow_control(resp, rx_id)
            if flow_status == 0x0:
                return block_size, st_min_sec
            if flow_status == 0x2:
                raise RuntimeError(f"ISO-TP Flow Control Overflow from 0x{rx_id:03X}")
            if flow_status == 0x1:
                # ECU requested Wait: listen on filtered ATMA and abort cleanly back to '>'
                resp = self._listen_flow_control_atma(rx_id, timeout=1.0)
                continue
            raise RuntimeError(f"Unknown ISO-TP Flow Control status 0x{flow_status:X} from 0x{rx_id:03X}")
        raise TimeoutError(f"Exceeded {max_wait} ISO-TP Flow Control Wait frames from 0x{rx_id:03X}")

    def _send_multiframe_manual(self, tx_id: int, rx_id: int, payload: bytes) -> str:
        """Manually segment multi-frame ISO-TP TX (>7 bytes) using ATCAF0 for non-STN ELM327."""
        tx_frames = segment_isotp(payload)
        self._send_at("ATCAF0")
        atr_disabled = False
        try:
            # 1. Send First Frame and await ECU Flow Control (0x30 BS STmin)
            ff = tx_frames[0]
            self._emit_frame(direction="TX", can_id=tx_id, raw_frame=ff, uds_payload=payload)
            fc_resp = self._send_at(ff.hex().upper(), wait=0.02)
            block_size, st_min_sec = self._await_flow_control_cts(fc_resp, rx_id)

            # 2. Send Consecutive Frames honoring Block Size (BS) and STmin
            cfs = tx_frames[1:]
            sent_in_block = 0
            for idx, cf in enumerate(cfs):
                is_last_overall = idx == len(cfs) - 1
                is_last_in_block = block_size > 0 and (sent_in_block + 1) >= block_size and not is_last_overall

                if st_min_sec > 0 and "://" not in self.port:
                    time.sleep(st_min_sec)

                if is_last_overall or is_last_in_block:
                    if atr_disabled:
                        self._send_at("ATR1")
                        atr_disabled = False
                    self._emit_frame(direction="TX", can_id=tx_id, raw_frame=cf)
                    resp = self._send_at(cf.hex().upper(), wait=0.02)
                    if is_last_overall:
                        return resp
                    # End of BS block: wait for next Flow Control CTS before continuing
                    block_size, st_min_sec = self._await_flow_control_cts(resp, rx_id)
                    sent_in_block = 0
                else:
                    if not atr_disabled:
                        self._send_at("ATR0")
                        atr_disabled = True
                    self._emit_frame(direction="TX", can_id=tx_id, raw_frame=cf)
                    self._send_at(cf.hex().upper(), wait=0.005)
                    sent_in_block += 1

            raise RuntimeError("ISO-TP multi-frame TX produced no Consecutive Frames")
        finally:
            if atr_disabled:
                self._send_at("ATR1")
            self._send_at("ATCAF1")

    def send_isotp(self, tx_id: int, rx_id: int, payload: bytes, timeout: float = 2.0) -> bytes:
        with self._io_lock:
            return self._send_isotp_unlocked(tx_id, rx_id, payload, timeout=timeout)

    def _send_isotp_unlocked(self, tx_id: int, rx_id: int, payload: bytes, timeout: float = 2.0) -> bytes:
        if not self._connected:
            raise RuntimeError("Adapter not connected")

        old_timeout = getattr(self._serial, "timeout", self.timeout) if self._serial is not None else self.timeout
        if self._serial is not None and timeout > 0:
            self._serial.timeout = timeout
        try:
            if self._active_pair != (tx_id, rx_id):
                self._send_at(f"ATSH{tx_id:03X}")
                self._send_at(f"ATCRA{rx_id:03X}")
                if self._is_stn:
                    self._send_at("STCCFCP")
                    self._send_at(f"STCAFCP{tx_id:03X},{rx_id:03X}")
                self._active_pair = (tx_id, rx_id)

            if len(payload) > 7 and not self._is_stn:
                raw_resp = self._send_multiframe_manual(tx_id, rx_id, payload)
            else:
                hex_payload = payload.hex().upper()
                self._emit_frame(direction="TX", can_id=tx_id, raw_frame=payload, uds_payload=payload)
                can_use_stpx = (
                    self._is_stn
                    and getattr(self, "_use_stpx", False)
                    and len(payload) <= 60
                    and (not payload or payload[0] not in (0x11, 0x14, 0x2E, 0x31))
                )
                if can_use_stpx:
                    # Omit r:1 so ATH1 + STCSEGR0 multi-frame ISO-TP replies and NRC 0x78 waits are never cut short
                    raw_resp = self._send_at(f"STPXd:{hex_payload}", wait=0.02)
                    if raw_resp.strip() == "?":
                        # Older STN11xx firmware without STPX: permanently fall back to raw hex TX
                        self._use_stpx = False
                        raw_resp = self._send_at(hex_payload, wait=0.02)
                else:
                    raw_resp = self._send_at(hex_payload, wait=0.02)

            return self._parse_isotp_response(raw_resp, tx_id, rx_id)
        finally:
            if self._serial is not None:
                self._serial.timeout = old_timeout

    def receive_isotp(self, tx_id: int, rx_id: int, timeout: float = 5.0) -> bytes:
        with self._io_lock:
            return self._receive_isotp_unlocked(tx_id, rx_id, timeout=timeout)

    def _receive_isotp_unlocked(self, tx_id: int, rx_id: int, timeout: float = 5.0) -> bytes:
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

    @staticmethod
    def _parse_voltage_response(resp: str) -> float | None:
        """Parse an ELM327 ATRV / STN STVR voltage line (e.g. '12.64V' -> 12.64)."""
        for line in resp.splitlines():
            match = re.match(r"^\s*(\d+(?:\.\d+)?)\s*V\s*$", line, re.IGNORECASE)
            if not match:
                continue
            try:
                val = float(match.group(1))
            except ValueError:
                continue
            # Ignore 0.0V / sub-5V readings from budget ELM327 clones without an OBD pin-16 ADC
            if 5.0 <= val <= 36.0:
                return val
            return None
        return None

    def read_voltage(self) -> float | None:
        """Read vehicle battery voltage via STN STVR (preferred) or ELM327 ATRV."""
        with self._io_lock:
            if not self._connected or self._serial is None:
                return None
            cmds = ("STVR", "ATRV") if self._is_stn else ("ATRV",)
            for cmd in cmds:
                try:
                    resp = self._send_at(cmd, wait=0.05)
                except Exception:
                    continue
                if resp.strip() == "?":
                    continue
                val = self._parse_voltage_response(resp)
                if val is not None:
                    return val
                # If adapter returned an explicit out-of-range voltage (e.g. 0.0V), don't loop unless STVR failed
                if cmd == "ATRV":
                    return None
            return None

    def info(self) -> dict[str, str]:
        return {
            "type": self.adapter_type,
            "name": f"ELM327/STN ({self.port})",
            "firmware": self._firmware,
            "auto_mscan": "true" if self._is_stn else "false",
        }
