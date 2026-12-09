"""Standalone Virtual Ford ECU Simulator supporting HS-CAN, MS-CAN, ISO-TP, UDS, DTCs, Live Data, and Routines."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
import time

from openscan.adapters.base import TransportAdapter
from openscan.database.loader import ModuleDefinition, VehicleProfile
from openscan.diagnostics.dtc import encode_dtc_code
from openscan.protocols.isotp import FlowControlFrame, IsoTpReassembler, segment_isotp
from openscan.protocols.uds import (
    DID_PART_NUMBER,
    DID_STRATEGY,
    DID_VIN,
    SESSION_DEFAULT,
    SESSION_EXTENDED,
    SID_CLEAR_DIAGNOSTIC_INFORMATION,
    SID_DIAGNOSTIC_SESSION_CONTROL,
    SID_ECU_RESET,
    SID_NEGATIVE_RESPONSE,
    SID_READ_DATA_BY_IDENTIFIER,
    SID_READ_DTC_INFORMATION,
    SID_ROUTINE_CONTROL,
    SID_TESTER_PRESENT,
    SID_WRITE_DATA_BY_IDENTIFIER,
)

# Initial realistic DTCs seeded per module acronym: (code, ftb, status_byte)
_INITIAL_MODULE_DTCS: dict[str, list[tuple[str, str, int]]] = {
    "BCM": [
        ("B10F1", "14", 0x28),  # Confirmed + TestFailedSinceClear (stored)
        ("B1D00", "15", 0x0C),  # Pending + Confirmed
    ],
    "IPC": [
        ("U0140", "00", 0x28),  # Lost Comm with BCM (stored after past reset)
    ],
    "DDM": [
        ("B11E5", "13", 0x2F),  # Active + Pending + Confirmed
    ],
    "ACM": [
        ("B1A01", "13", 0x28),  # Front-left speaker impedance stored
    ],
}


@dataclass
class _SimulatedEcu:
    definition: ModuleDefinition
    vin: str
    session: int = SESSION_DEFAULT
    dids: dict[int, bytes] = field(default_factory=dict)
    dtcs: list[tuple[bytes, int]] = field(default_factory=list)
    bms_age_days: int = 412
    _start_time: float = field(default_factory=time.monotonic)

    def __post_init__(self) -> None:
        self.dids[DID_VIN] = self.vin.encode("ascii")
        self.dids[DID_PART_NUMBER] = self.definition.part_number.encode("ascii")
        self.dids[DID_STRATEGY] = self.definition.strategy.encode("ascii")
        for blk in self.definition.asbuilt_blocks:
            if blk.did in self.dids:
                self.dids[blk.did] += blk.default_bytes
            else:
                self.dids[blk.did] = blk.default_bytes
        for code, ftb, status in _INITIAL_MODULE_DTCS.get(self.definition.acronym, []):
            self.dtcs.append((encode_dtc_code(code, ftb), status))

    def _dynamic_live_did(self, did: int) -> bytes | None:
        """Synthesize realistic time-varying Mode 22 sensor data for live telemetry."""
        t = time.monotonic() - self._start_time
        acronym = self.definition.acronym

        if acronym == "BCM":
            if did == 0x4028:
                val = int(round((14.25 + 0.12 * math.sin(t * 0.7)) / 0.01))
                return val.to_bytes(2, "big")
            if did == 0x4005:
                temp_c = 21.5 + 0.5 * math.sin(t * 0.15)
                val = int(round((temp_c + 40.0) / 0.5))
                return bytes([max(0, min(255, val))])
            if did == 0x4029:
                soc = 96 if self.bms_age_days == 0 else int(round(82 + 2 * math.sin(t * 0.2)))
                return bytes([max(0, min(100, soc))])

        if acronym == "IPC":
            if did == 0xF40C:
                rpm = 780.0 + 180.0 * math.sin(t * 0.9) + 520.0 * max(0.0, math.sin(t * 0.35)) ** 3
                val = int(round(rpm / 0.25))
                return val.to_bytes(2, "big")
            if did == 0xF40D:
                spd = int(round(48.0 + 28.0 * math.sin(t * 0.25)))
                return bytes([max(0, min(255, spd))])
            if did == 0xF405:
                temp_c = 89.0 + 2.5 * math.sin(t * 0.18)
                return bytes([max(0, min(255, int(round(temp_c + 40.0))))])
            if did == 0x1E1C:
                temp_c = 78.0 + 3.0 * math.sin(t * 0.12)
                return bytes([max(0, min(255, int(round((temp_c + 40.0) / 0.5))))])

        if acronym == "APIM" and did == 0xDE80:
            temp_c = 44.0 + 1.5 * math.sin(t * 0.2)
            return bytes([max(0, min(255, int(round(temp_c + 40.0))))])

        if acronym == "ACM" and did == 0xD111:
            val = int(round((14.18 + 0.08 * math.cos(t * 0.6)) / 0.01))
            return val.to_bytes(2, "big")

        return None

    def handle_uds(self, payload: bytes) -> bytes:
        if not payload:
            return bytes([SID_NEGATIVE_RESPONSE, 0x00, 0x13])

        sid = payload[0]

        if sid == SID_DIAGNOSTIC_SESSION_CONTROL:
            if len(payload) != 2:
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x13])
            sub = payload[1]
            if sub not in (SESSION_DEFAULT, SESSION_EXTENDED):
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x12])
            self.session = sub
            return bytes([sid + 0x40, sub, 0x00, 0x32, 0x01, 0xF4])

        if sid == SID_ECU_RESET:
            if len(payload) != 2:
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x13])
            sub = payload[1]
            if sub not in (0x01, 0x02, 0x03):
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x12])
            self.session = SESSION_DEFAULT
            return bytes([sid + 0x40, sub])

        if sid == SID_TESTER_PRESENT:
            sub = payload[1] if len(payload) > 1 else 0x00
            return bytes([sid + 0x40, sub & 0x7F])

        if sid == SID_READ_DTC_INFORMATION:
            if len(payload) < 3 or payload[1] != 0x02:
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x12])
            status_mask = payload[2]
            out = bytearray([sid + 0x40, 0x02, 0xFF])
            for dtc_bytes, status in self.dtcs:
                if (status & status_mask) != 0:
                    out.extend(dtc_bytes)
                    out.append(status)
            return bytes(out)

        if sid == SID_CLEAR_DIAGNOSTIC_INFORMATION:
            if len(payload) != 4:
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x13])
            self.dtcs.clear()
            return bytes([sid + 0x40])

        if sid == SID_ROUTINE_CONTROL:
            if len(payload) < 4:
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x13])
            sub = payload[1]
            rid = (payload[2] << 8) | payload[3]
            if sub != 0x01:
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x12])
            if rid == 0x0202:
                status = 0x01 if self.dtcs else 0x00
                return bytes([sid + 0x40, sub, payload[2], payload[3], status, len(self.dtcs)])
            if rid == 0x2005 and self.definition.acronym == "BCM":
                if self.session != SESSION_EXTENDED:
                    return bytes([SID_NEGATIVE_RESPONSE, sid, 0x7F])
                self.bms_age_days = 0
                return bytes([sid + 0x40, sub, payload[2], payload[3], 0x00])
            return bytes([SID_NEGATIVE_RESPONSE, sid, 0x31])

        if sid == 0x01:
            if len(payload) != 2:
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x13])
            did = 0xF400 | payload[1]
            if did in self.dids:
                return bytes([sid + 0x40, payload[1]]) + self.dids[did]
            live_val = self._dynamic_live_did(did)
            if live_val is not None:
                return bytes([sid + 0x40, payload[1]]) + live_val
            return bytes([SID_NEGATIVE_RESPONSE, sid, 0x31])

        if sid == SID_READ_DATA_BY_IDENTIFIER:
            if len(payload) != 3:
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x13])
            did = (payload[1] << 8) | payload[2]
            if did in self.dids:
                return bytes([sid + 0x40, payload[1], payload[2]]) + self.dids[did]
            live_val = self._dynamic_live_did(did)
            if live_val is not None:
                return bytes([sid + 0x40, payload[1], payload[2]]) + live_val
            return bytes([SID_NEGATIVE_RESPONSE, sid, 0x31])

        if sid == SID_WRITE_DATA_BY_IDENTIFIER:
            if len(payload) < 4:
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x13])
            if self.session != SESSION_EXTENDED:
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x7F])
            did = (payload[1] << 8) | payload[2]
            if did not in self.dids or did in (DID_VIN, DID_PART_NUMBER, DID_STRATEGY):
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x31])
            new_data = payload[3:]
            if len(new_data) != len(self.dids[did]):
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x13])
            self.dids[did] = bytes(new_data)
            return bytes([sid + 0x40, payload[1], payload[2]])

        return bytes([SID_NEGATIVE_RESPONSE, sid, 0x11])


class VirtualFordAdapter(TransportAdapter):
    """Simulates a complete Ford vehicle on HS-CAN & MS-CAN over real ISO-TP framing."""

    adapter_type = "virtual"

    def __init__(self, profile: VehicleProfile) -> None:
        super().__init__()
        self.profile = profile
        self._ecus_by_bus: dict[str, dict[int, _SimulatedEcu]] = {
            "HS-CAN": {},
            "HS2-CAN": {},
            "MS-CAN": {},
        }
        for mod in profile.modules:
            self._ecus_by_bus[mod.bus][mod.tx_id] = _SimulatedEcu(
                definition=mod, vin=profile.sample_vin
            )

    def connect(self) -> None:
        self._connected = True
        self._current_bus = "HS-CAN"

    def disconnect(self) -> None:
        self._connected = False

    def set_bus(self, bus: str) -> None:
        if bus not in ("HS-CAN", "HS2-CAN", "MS-CAN"):
            raise ValueError(f"Unsupported CAN bus: {bus}")
        self._current_bus = bus

    def send_isotp(self, tx_id: int, rx_id: int, payload: bytes, timeout: float = 2.0) -> bytes:
        if not self._connected:
            raise RuntimeError("VirtualFordAdapter is not connected")

        tx_frames = segment_isotp(payload)
        ecu_reassembler = IsoTpReassembler()
        assembled_req: bytes | None = None

        for idx, frame in enumerate(tx_frames):
            self._emit_frame(
                direction="TX",
                can_id=tx_id,
                raw_frame=frame,
                uds_payload=payload if idx == 0 else None,
            )
            assembled_req, needs_fc = ecu_reassembler.feed(frame)
            if needs_fc:
                fc = FlowControlFrame().to_bytes()
                self._emit_frame(direction="RX", can_id=rx_id, raw_frame=fc)

        ecu = self._ecus_by_bus[self._current_bus].get(tx_id)
        if ecu is None or assembled_req is None:
            raise TimeoutError(
                f"No ECU responded at 0x{tx_id:03X} on {self._current_bus}"
            )

        response_payload = ecu.handle_uds(assembled_req)

        rx_frames = segment_isotp(response_payload)
        client_reassembler = IsoTpReassembler()
        assembled_resp: bytes | None = None
        for idx, frame in enumerate(rx_frames):
            self._emit_frame(
                direction="RX",
                can_id=rx_id,
                raw_frame=frame,
                uds_payload=response_payload if idx == 0 else None,
            )
            assembled_resp, needs_fc = client_reassembler.feed(frame)
            if needs_fc:
                fc = FlowControlFrame().to_bytes()
                self._emit_frame(direction="TX", can_id=tx_id, raw_frame=fc)

        if assembled_resp is None:
            raise RuntimeError("ISO-TP reassembly failed in VirtualFordAdapter")
        return assembled_resp

    def info(self) -> dict[str, str]:
        return {
            "type": self.adapter_type,
            "name": f"Virtual {self.profile.display_name} Simulator",
            "firmware": "Openscan Virtual CAN v2.0 (HS/MS-CAN + DTC/PID/Routine)",
            "profile_id": self.profile.id,
        }
