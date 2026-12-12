"""Standalone Virtual Ford ECU Simulator supporting HS-CAN, HS2-CAN, MS-CAN, ISO-TP, UDS, OBD-II, DTCs, Live Data, and Routines."""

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

SESSION_PROGRAMMING = 0x02
SID_SECURITY_ACCESS = 0x27

# Additional standard Ford UDS Identification DIDs queried by FORScan
DID_ECU_CAL_CONFIG = 0xF10A
DID_ONLINE_DIAG_DB = 0xF110
DID_CORE_ASSEMBLY = 0xF111
DID_CALIBRATION_ID = 0xF124
DID_SW_DOWNLOAD_SPEC = 0xF162
DID_DIAG_SPEC = 0xF163
DID_ECU_SERIAL = 0xF18C
DID_ACTIVE_SESSION = 0xD100

_READ_ONLY_DIDS = frozenset(
    {
        DID_VIN,
        DID_PART_NUMBER,
        DID_STRATEGY,
        DID_ECU_CAL_CONFIG,
        DID_ONLINE_DIAG_DB,
        DID_CORE_ASSEMBLY,
        DID_CALIBRATION_ID,
        DID_SW_DOWNLOAD_SPEC,
        DID_DIAG_SPEC,
        DID_ECU_SERIAL,
        DID_ACTIVE_SESSION,
    }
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

# Supported OBD-II Mode 01 PIDs for PCM / functional 0x7DF queries
_OBD_MODE01_PIDS = frozenset({0x01, 0x05, 0x0C, 0x0D, 0x0F, 0x11, 0x1C, 0x20, 0x42})
_OBD_MODE09_PIDS = frozenset({0x02, 0x04, 0x0A})


def _pid_support_bitmask(supported: frozenset[int], base: int) -> bytes:
    """Build an ISO 15031-5 4-byte supported-PID bitmask for PIDs (base+1)..(base+0x20)."""
    mask = 0
    for pid in range(base + 1, base + 0x21):
        if pid in supported:
            bit_pos = 32 - (pid - base)
            mask |= 1 << bit_pos
    # Also advertise the next range bit (base + 0x20) if any higher PID is supported
    if any(p > base + 0x20 for p in supported):
        mask |= 1
    return mask.to_bytes(4, "big")


@dataclass
class _SimulatedEcu:
    definition: ModuleDefinition
    vin: str
    session: int = SESSION_DEFAULT
    security_unlocked: bool = False
    _pending_seed_level: int | None = None
    dids: dict[int, bytes] = field(default_factory=dict)
    dtcs: list[tuple[bytes, int]] = field(default_factory=list)
    bms_age_days: int = 412
    _start_time: float = field(default_factory=time.monotonic)

    def __post_init__(self) -> None:
        self.dids[DID_VIN] = self.vin.encode("ascii", errors="ignore")
        self.dids[DID_PART_NUMBER] = self.definition.part_number.encode("ascii", errors="ignore")
        self.dids[DID_STRATEGY] = self.definition.strategy.encode("ascii", errors="ignore")
        self.dids[DID_ECU_CAL_CONFIG] = self.definition.part_number.encode("ascii", errors="ignore")
        self.dids[DID_ONLINE_DIAG_DB] = f"DS-{self.definition.part_number}".encode("ascii", errors="ignore")
        self.dids[DID_CORE_ASSEMBLY] = self.definition.part_number.encode("ascii", errors="ignore")
        self.dids[DID_CALIBRATION_ID] = self.definition.strategy.encode("ascii", errors="ignore")
        self.dids[DID_SW_DOWNLOAD_SPEC] = bytes([0x04])
        self.dids[DID_DIAG_SPEC] = bytes([0x03])
        self.dids[DID_ECU_SERIAL] = f"SN{self.definition.tx_id:03X}00000001".encode("ascii")

        for blk in self.definition.asbuilt_blocks:
            if blk.did in self.dids:
                self.dids[blk.did] += blk.default_bytes
            else:
                self.dids[blk.did] = blk.default_bytes
        for code, ftb, status in _INITIAL_MODULE_DTCS.get(self.definition.acronym, []):
            self.dtcs.append((encode_dtc_code(code, ftb), status))

    def _dynamic_live_did(self, did: int) -> bytes | None:
        """Synthesize realistic time-varying Mode 22 / OBD-II sensor data for live telemetry."""
        t = time.monotonic() - self._start_time
        acronym = self.definition.acronym

        if did == DID_ACTIVE_SESSION:
            return bytes([self.session])
        if did in (0x0200, 0x0202):
            # Ford PCM/ECU continuous & on-demand DTC count (FORScan primary vehicle-awake probe!)
            return bytes([min(255, len(self.dtcs))])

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

        if acronym in ("IPC", "PCM"):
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
            if did == 0xF40F:
                temp_c = 28.0 + 1.5 * math.sin(t * 0.14)
                return bytes([max(0, min(255, int(round(temp_c + 40.0))))])
            if did == 0xF411:
                throttle = int(round((18.0 + 12.0 * max(0.0, math.sin(t * 0.35))) * 255.0 / 100.0))
                return bytes([max(0, min(255, throttle))])
            if did == 0xF41C:
                return bytes([0x07])  # EOBD and OBD-II
            if did == 0xF442:
                mv = int(round((14.2 + 0.1 * math.sin(t * 0.6)) * 1000))
                return mv.to_bytes(2, "big")

        if acronym == "APIM" and did == 0xDE80:
            temp_c = 44.0 + 1.5 * math.sin(t * 0.2)
            return bytes([max(0, min(255, int(round(temp_c + 40.0))))])

        if acronym == "ACM" and did == 0xD111:
            val = int(round((14.18 + 0.08 * math.cos(t * 0.6)) / 0.01))
            return val.to_bytes(2, "big")

        return None

    def _obd_mode01_pid(self, pid: int) -> bytes | None:
        if pid == 0x00:
            return _pid_support_bitmask(_OBD_MODE01_PIDS, 0x00)
        if pid == 0x20:
            return _pid_support_bitmask(_OBD_MODE01_PIDS, 0x20)
        if pid == 0x40:
            return _pid_support_bitmask(_OBD_MODE01_PIDS, 0x40)
        if pid == 0x01:
            dtc_count = min(127, len(self.dtcs))
            mil = 0x80 if any(status & 0x80 for _, status in self.dtcs) else 0x00
            return bytes([mil | dtc_count, 0x07, 0x65, 0x00])
        did = 0xF400 | pid
        if did in self.dids:
            return self.dids[did]
        return self._dynamic_live_did(did)

    def _handle_obd_mode09(self, payload: bytes) -> bytes:
        if len(payload) != 2:
            return bytes([SID_NEGATIVE_RESPONSE, 0x09, 0x13])
        info_type = payload[1]
        if info_type == 0x00:
            return bytes([0x49, 0x00]) + _pid_support_bitmask(_OBD_MODE09_PIDS, 0x00)
        if info_type == 0x02:
            vin_ascii = self.vin.encode("ascii", errors="ignore")[:17].ljust(17, b"0")
            return bytes([0x49, 0x02, 0x01]) + vin_ascii
        if info_type == 0x04:
            cal = self.definition.strategy.encode("ascii", errors="ignore")[:16].ljust(16, b"\x00")
            return bytes([0x49, 0x04, 0x01]) + cal
        if info_type == 0x0A:
            name = f"{self.definition.acronym}-{self.definition.name}".encode("ascii", errors="ignore")[:20].ljust(20, b"\x00")
            return bytes([0x49, 0x0A, 0x01]) + name
        return bytes([SID_NEGATIVE_RESPONSE, 0x09, 0x12])

    def handle_uds(self, payload: bytes) -> bytes:
        if not payload:
            return bytes([SID_NEGATIVE_RESPONSE, 0x00, 0x13])

        sid = payload[0]

        # --- OBD-II Mode 01 (Show Current Data) ---
        if sid == 0x01:
            if len(payload) < 2:
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x13])
            out = bytearray([0x41])
            found_any = False
            for pid in payload[1:]:
                val = self._obd_mode01_pid(pid)
                if val is not None:
                    out.append(pid)
                    out.extend(val)
                    found_any = True
            if found_any:
                return bytes(out)
            return bytes([SID_NEGATIVE_RESPONSE, sid, 0x31])

        # --- OBD-II Modes 03 / 07 / 0A (Stored / Pending / Permanent Emission DTCs) ---
        if sid in (0x03, 0x07, 0x0A):
            mask = 0x08 if sid == 0x03 else (0x04 if sid == 0x07 else 0x08)
            matching = [dtc_bytes[:2] for dtc_bytes, status in self.dtcs if (status & mask) != 0]
            out = bytearray([sid + 0x40, len(matching)])
            for dtc2 in matching:
                out.extend(dtc2)
            return bytes(out)

        # --- OBD-II Mode 04 (Clear Emission DTCs) ---
        if sid == 0x04:
            self.dtcs.clear()
            return bytes([0x44])

        # --- OBD-II Mode 09 (Request Vehicle Information: VIN, Cal ID, ECU Name) ---
        if sid == 0x09:
            return self._handle_obd_mode09(payload)

        # --- UDS 0x10 DiagnosticSessionControl ---
        if sid == SID_DIAGNOSTIC_SESSION_CONTROL:
            if len(payload) != 2:
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x13])
            suppress = bool(payload[1] & 0x80)
            sub = payload[1] & 0x7F
            if sub not in (SESSION_DEFAULT, SESSION_PROGRAMMING, SESSION_EXTENDED):
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x12])
            self.session = sub
            if sub == SESSION_DEFAULT:
                self.security_unlocked = False
                self._pending_seed_level = None
            if suppress:
                return b""
            return bytes([sid + 0x40, sub, 0x00, 0x32, 0x01, 0xF4])

        # --- UDS 0x11 ECUReset ---
        if sid == SID_ECU_RESET:
            if len(payload) != 2:
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x13])
            suppress = bool(payload[1] & 0x80)
            sub = payload[1] & 0x7F
            if sub not in (0x01, 0x02, 0x03):
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x12])
            self.session = SESSION_DEFAULT
            self.security_unlocked = False
            self._pending_seed_level = None
            if suppress:
                return b""
            return bytes([sid + 0x40, sub])

        # --- UDS 0x3E TesterPresent ---
        if sid == SID_TESTER_PRESENT:
            raw_sub = payload[1] if len(payload) > 1 else 0x00
            if raw_sub & 0x80:
                return b""
            return bytes([sid + 0x40, raw_sub & 0x7F])

        # --- UDS 0x27 SecurityAccess ---
        if sid == SID_SECURITY_ACCESS:
            if len(payload) < 2:
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x13])
            sub = payload[1] & 0x7F
            if sub == 0x00:
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x12])
            if sub % 2 == 1:
                # Request seed
                self._pending_seed_level = sub
                if self.security_unlocked:
                    return bytes([sid + 0x40, sub, 0x00, 0x00, 0x00])
                seed = bytes([(self.definition.tx_id >> 4) & 0xFF, self.definition.tx_id & 0xFF, 0x5A])
                return bytes([sid + 0x40, sub]) + seed
            else:
                # Send key
                if len(payload) < 3:
                    return bytes([SID_NEGATIVE_RESPONSE, sid, 0x13])
                if self._pending_seed_level != sub - 1:
                    return bytes([SID_NEGATIVE_RESPONSE, sid, 0x24])  # requestSequenceError
                self.security_unlocked = True
                self._pending_seed_level = None
                return bytes([sid + 0x40, sub])

        # --- UDS 0x19 ReadDTCInformation ---
        if sid == SID_READ_DTC_INFORMATION:
            if len(payload) < 2:
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x13])
            sub = payload[1]
            if sub == 0x01 and len(payload) >= 3:
                # reportNumberOfDTCByStatusMask
                status_mask = payload[2]
                count = sum(1 for _, status in self.dtcs if (status & status_mask) != 0)
                return bytes([sid + 0x40, 0x01, 0xFF, 0x01, (count >> 8) & 0xFF, count & 0xFF])
            if sub == 0x02 and len(payload) >= 3:
                # reportDTCByStatusMask
                status_mask = payload[2]
                out = bytearray([sid + 0x40, 0x02, 0xFF])
                for dtc_bytes, status in self.dtcs:
                    if (status & status_mask) != 0:
                        out.extend(dtc_bytes)
                        out.append(status)
                return bytes(out)
            if sub == 0x04 and len(payload) >= 6:
                # reportDTCSnapshotRecordByDTCNumber
                target = payload[2:5]
                rec_num = payload[5]
                if rec_num not in (0x01, 0x10, 0xFF):
                    return bytes([SID_NEGATIVE_RESPONSE, sid, 0x31])
                out_rec = 0x10 if rec_num == 0xFF else rec_num
                for dtc_bytes, status in self.dtcs:
                    if dtc_bytes == target:
                        return (
                            bytes([sid + 0x40, 0x04])
                            + dtc_bytes
                            + bytes([status, out_rec, 0x01, 0xF4, 0x0C, 0x0C, 0x80])
                        )
                return bytes([sid + 0x40, 0x04]) + target + bytes([0x00])
            if sub == 0x06 and len(payload) >= 6:
                # reportDTCExtDataRecordByDTCNumber
                target = payload[2:5]
                for dtc_bytes, status in self.dtcs:
                    if dtc_bytes == target:
                        return bytes([sid + 0x40, 0x06]) + dtc_bytes + bytes([status, 0x01, 0x01, 0x00, 0x01])
                return bytes([sid + 0x40, 0x06]) + target + bytes([0x00])
            if sub == 0x0A:
                # reportSupportedDTC
                out = bytearray([sid + 0x40, 0x0A, 0xFF])
                for dtc_bytes, status in self.dtcs:
                    out.extend(dtc_bytes)
                    out.append(status)
                return bytes(out)
            return bytes([SID_NEGATIVE_RESPONSE, sid, 0x12])

        # --- UDS 0x14 ClearDiagnosticInformation ---
        if sid == SID_CLEAR_DIAGNOSTIC_INFORMATION:
            if len(payload) != 4:
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x13])
            self.dtcs.clear()
            return bytes([sid + 0x40])

        # --- UDS 0x31 RoutineControl ---
        if sid == SID_ROUTINE_CONTROL:
            if len(payload) < 4:
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x13])
            sub = payload[1]
            rid = (payload[2] << 8) | payload[3]
            if sub == 0x03:
                # requestRoutineResults
                return bytes([sid + 0x40, sub, payload[2], payload[3], 0x00])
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

        # --- UDS 0x22 ReadDataByIdentifier (supports single and multi-DID) ---
        if sid == SID_READ_DATA_BY_IDENTIFIER:
            if len(payload) < 3 or (len(payload) - 1) % 2 != 0:
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x13])
            out = bytearray([sid + 0x40])
            found_any = False
            for idx in range(1, len(payload), 2):
                hi, lo = payload[idx], payload[idx + 1]
                did = (hi << 8) | lo
                val = self.dids.get(did)
                if val is None:
                    val = self._dynamic_live_did(did)
                if val is not None:
                    out.append(hi)
                    out.append(lo)
                    out.extend(val)
                    found_any = True
            if found_any:
                return bytes(out)
            return bytes([SID_NEGATIVE_RESPONSE, sid, 0x31])

        # --- UDS 0x2E WriteDataByIdentifier ---
        if sid == SID_WRITE_DATA_BY_IDENTIFIER:
            if len(payload) < 4:
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x13])
            if self.session not in (SESSION_EXTENDED, SESSION_PROGRAMMING):
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x7F])
            did = (payload[1] << 8) | payload[2]
            if did not in self.dids or did in _READ_ONLY_DIDS:
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x31])
            new_data = payload[3:]
            if len(new_data) != len(self.dids[did]):
                return bytes([SID_NEGATIVE_RESPONSE, sid, 0x13])
            self.dids[did] = bytes(new_data)
            return bytes([sid + 0x40, payload[1], payload[2]])

        return bytes([SID_NEGATIVE_RESPONSE, sid, 0x11])


class VirtualFordAdapter(TransportAdapter):
    """Simulates a complete Ford vehicle on HS-CAN, HS2-CAN & MS-CAN over real ISO-TP framing."""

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
        # Fallback virtual PCM responder used ONLY for functional 0x7DF OBD-II queries
        # when the active profile does not explicitly define a PCM (0x7E0) module.
        self._fallback_pcm = _SimulatedEcu(
            definition=ModuleDefinition(
                acronym="PCM",
                name="Powertrain Control Module",
                bus="HS-CAN",
                tx_id=0x7E0,
                rx_id=0x7E8,
                part_number="SIM-PCM-OBD2",
                strategy="SIM-PCM-CAL01",
                asbuilt_blocks=[],
                parameters=[],
            ),
            vin=profile.sample_vin,
        )

    def sync_vin(self, vin: str) -> None:
        """Update VIN across all simulated ECUs including the functional OBD-II PCM responder."""
        vin_bytes = vin.encode("ascii", errors="ignore")
        for bus_map in self._ecus_by_bus.values():
            for ecu in bus_map.values():
                ecu.vin = vin
                ecu.dids[DID_VIN] = vin_bytes
        self._fallback_pcm.vin = vin
        self._fallback_pcm.dids[DID_VIN] = vin_bytes

    def get_ecu_acronym(self, tx_id: int) -> str | None:
        if tx_id == 0x7DF:
            return "BROADCAST"
        ecu = self._ecus_by_bus[self._current_bus].get(tx_id)
        if ecu is not None:
            return ecu.definition.acronym
        if tx_id == 0x7E0 and self._current_bus == "HS-CAN" and self.profile.id != "blank_vehicle":
            return self._fallback_pcm.definition.acronym
        return None

    def connect(self) -> None:
        self._connected = True
        self._current_bus = "HS-CAN"

    def disconnect(self) -> None:
        self._connected = False

    def set_bus(self, bus: str) -> None:
        if bus not in ("HS-CAN", "HS2-CAN", "MS-CAN"):
            raise ValueError(f"Unsupported CAN bus: {bus}")
        self._current_bus = bus

    def send_functional(self, payload: bytes) -> list[tuple[int, str, bytes]]:
        """Handle ISO 15765-4 functional broadcast (0x7DF) across ECUs on the current bus."""
        if not self._connected:
            raise RuntimeError("VirtualFordAdapter is not connected")
        if not payload:
            return []

        sid = payload[0]
        responses: list[tuple[int, str, bytes]] = []

        # Standard OBD-II functional services (Modes 01, 03, 04, 07, 09, 0A) on HS-CAN
        if sid in (0x01, 0x03, 0x04, 0x07, 0x09, 0x0A):
            if self._current_bus != "HS-CAN":
                return []
            pcm = self._ecus_by_bus["HS-CAN"].get(0x7E0, self._fallback_pcm)
            resp = pcm.handle_uds(payload)
            if resp and resp[0] != SID_NEGATIVE_RESPONSE:
                responses.append((pcm.definition.rx_id, pcm.definition.acronym, resp))
            return responses

        # UDS functional broadcast (e.g. 0x3E 0x80 TesterPresent, 0x10 0x03, 0x19, 0x22)
        for ecu in self._ecus_by_bus[self._current_bus].values():
            resp = ecu.handle_uds(payload)
            if resp and resp[0] != SID_NEGATIVE_RESPONSE:
                responses.append((ecu.definition.rx_id, ecu.definition.acronym, resp))
        return responses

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
        if (
            ecu is None
            and tx_id == 0x7E0
            and self._current_bus == "HS-CAN"
            and self.profile.id != "blank_vehicle"
            and assembled_req is not None
            and (
                assembled_req[0] in (0x01, 0x03, 0x04, 0x07, 0x09, 0x0A, 0x10, 0x3E)
                or assembled_req in (
                    bytes([0x22, 0xF1, 0x90]),
                    bytes([0x22, 0xF1, 0x0A]),
                    bytes([0x22, 0xF1, 0x24]),
                    bytes([0x22, 0xF1, 0x88]),
                    bytes([0x22, 0x02, 0x00]),
                    bytes([0x22, 0x02, 0x02]),
                )
            )
        ):
            ecu = self._fallback_pcm
        if ecu is None or assembled_req is None:
            raise TimeoutError(
                f"No ECU responded at 0x{tx_id:03X} on {self._current_bus}"
            )

        response_payload = ecu.handle_uds(assembled_req)
        if not response_payload:
            return b""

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
            "firmware": "Openscan Virtual CAN v2.1 (HS/HS2/MS-CAN + OBD-II/UDS/FORScan)",
            "profile_id": self.profile.id,
        }
