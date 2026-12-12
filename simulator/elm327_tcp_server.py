"""Standalone TCP ELM327 / STN2120 Emulator wrapping VirtualFordAdapter with FORScan support & live communications capture."""

from __future__ import annotations

from collections import deque
import csv
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import socket
import threading
import time
from typing import Any, Callable
import zipfile

from openscan.asbuilt.checksum import parse_block_label
from openscan.asbuilt.formats import parse_asbuilt_auto
from openscan.database.ford_modules import DID_ASBUILT_MANIFEST, STANDARD_FORD_MODULES
from openscan.database.loader import (
    AsBuiltBlockDefinition,
    ModuleDefinition,
    VehicleDatabase,
    VehicleProfile,
)
from openscan.protocols.isotp import FlowControlFrame, IsoTpReassembler, segment_isotp
from openscan.protocols.uds import DID_VIN
from simulator.virtual_ford import VirtualFordAdapter, _SimulatedEcu

BLANK_PROFILE_ID = "blank_vehicle"

_NRC_NAMES: dict[int, str] = {
    0x10: "GeneralReject",
    0x11: "ServiceNotSupported",
    0x12: "SubFunctionNotSupported",
    0x13: "IncorrectMessageLength",
    0x22: "ConditionsNotCorrect",
    0x24: "RequestSequenceError",
    0x31: "RequestOutOfRange",
    0x33: "SecurityAccessDenied",
    0x35: "InvalidKey",
    0x78: "ResponsePending",
    0x7E: "SubFunctionNotSupportedInActiveSession",
    0x7F: "ServiceNotSupportedInActiveSession",
}

_AT_DESCRIPTIONS: dict[str, str] = {
    "ATZ": "Reset ELM327 adapter",
    "ATWS": "Warm start adapter",
    "ATD": "Set defaults",
    "ATI": "Identify adapter firmware",
    "AT@1": "Device description",
    "AT@2": "Device identifier",
    "ATRV": "Read battery voltage",
    "ATIGN": "Read ignition monitor (Key ON)",
    "ATCS": "Read CAN error counters",
    "ATMA": "Monitor all CAN traffic",
    "STIX": "STN extended firmware ID",
    "STMA": "STN monitor all CAN traffic",
    "ATE0": "Echo OFF",
    "ATE1": "Echo ON",
    "ATL0": "Linefeeds OFF",
    "ATL1": "Linefeeds ON",
    "ATS0": "Spaces OFF",
    "ATS1": "Spaces ON",
    "ATH0": "CAN Headers OFF",
    "ATH1": "CAN Headers ON",
    "ATD0": "DLC display OFF",
    "ATD1": "DLC display ON",
    "ATCAF0": "CAN Auto-Formatting OFF",
    "ATCAF1": "CAN Auto-Formatting ON",
    "ATR0": "Responses OFF",
    "ATR1": "Responses ON",
    "ATAL": "Allow long messages",
    "ATDP": "Describe current protocol",
    "ATDPN": "Describe protocol number",
    "ATSP0": "Auto-detect protocol (HS-CAN)",
    "ATSP6": "Select ISO 15765-4 HS-CAN (500 kbps)",
    "ATSPB": "Select User1 MS-CAN (125 kbps)",
    "STI": "STN firmware ID",
    "STDI": "STN device ID",
    "STSN": "STN serial number",
    "STMFR": "STN manufacturer",
    "STPR": "STN current protocol number",
    "STPRS": "STN current protocol string",
    "STPBRR": "STN report actual baud rate",
    "STVR": "STN read voltage",
    "STP33": "STN select HS-CAN (pins 6/14, 500 kbps)",
    "STP53": "STN select MS/HS2-CAN (pins 3/11)",
    "STCSEGT1": "STN ISO-TP TX segmentation ON",
    "STCSEGT0": "STN ISO-TP TX segmentation OFF",
    "STCSEGR1": "STN ISO-TP RX segmentation ON",
    "STCSEGR0": "STN ISO-TP RX segmentation OFF",
}


def _describe_at_st(cmd: str) -> str:
    norm = cmd.replace(" ", "")
    if norm in _AT_DESCRIPTIONS:
        return _AT_DESCRIPTIONS[norm]
    if norm.startswith("ATSH") and len(norm) >= 7:
        hdr = norm[4:]
        try:
            v = int(hdr, 16)
            disp = f"0x{v & 0x7FF:03X}" if (len(hdr) in (3, 6) and v <= 0x7FF) else f"0x{v:X}"
        except ValueError:
            disp = hdr
        return f"Set CAN TX header {disp}"
    if norm == "ATCRA":
        return "Clear CAN RX filter"
    if norm.startswith("ATCRA") and len(norm) >= 8:
        return f"Set CAN RX filter 0x{norm[5:8]}"
    if norm.startswith("STPBR"):
        return f"Set STN CAN baud rate {norm[5:].strip()} bps"
    if norm.startswith("ATFCSH"):
        return f"Set Flow Control header 0x{norm[6:]}"
    if norm.startswith("ATFCSD"):
        return f"Set Flow Control data {norm[6:]}"
    if norm.startswith("ATFCSM"):
        return f"Set Flow Control mode {norm[6:]}"
    if norm.startswith("AT"):
        return f"ELM327 command {cmd}"
    if norm.startswith("ST"):
        return f"STN command {cmd}"
    return cmd


def _describe_uds_request(payload: bytes) -> tuple[str, str]:
    """Return (kind, human_summary) for a decoded OBD-II / UDS request payload."""
    if not payload:
        return ("ERROR", "Empty payload")
    sid = payload[0]
    if sid == 0x01:
        pids = ", ".join(f"0x{b:02X}" for b in payload[1:])
        return ("OBD2", f"Mode 01 Current Data (PID {pids})")
    if sid == 0x03:
        return ("OBD2", "Mode 03 Read Stored Emission DTCs")
    if sid == 0x04:
        return ("OBD2", "Mode 04 Clear Emission DTCs")
    if sid == 0x07:
        return ("OBD2", "Mode 07 Read Pending Emission DTCs")
    if sid == 0x0A:
        return ("OBD2", "Mode 0A Read Permanent Emission DTCs")
    if sid == 0x09:
        sub = payload[1] if len(payload) > 1 else 0
        labels = {0x00: "Supported PIDs", 0x02: "VIN", 0x04: "Calibration ID", 0x0A: "ECU Name"}
        return ("OBD2", f"Mode 09 Vehicle Info (0x{sub:02X} {labels.get(sub, '')})".strip())
    if sid == 0x10 and len(payload) >= 2:
        sub = payload[1] & 0x7F
        names = {0x01: "Default", 0x02: "Programming", 0x03: "Extended"}
        spr = " [no-reply]" if payload[1] & 0x80 else ""
        return ("UDS", f"DiagnosticSessionControl -> {names.get(sub, f'0x{sub:02X}')}{spr}")
    if sid == 0x11 and len(payload) >= 2:
        return ("UDS", f"ECUReset (sub=0x{payload[1]:02X})")
    if sid == 0x14:
        return ("UDS", "ClearDiagnosticInformation")
    if sid == 0x19 and len(payload) >= 2:
        sub = payload[1]
        subs = {0x01: "CountByMask", 0x02: "ByStatusMask", 0x04: "Snapshot", 0x06: "ExtData", 0x0A: "Supported"}
        extra = f" mask=0x{payload[2]:02X}" if sub in (0x01, 0x02) and len(payload) >= 3 else ""
        return ("UDS", f"ReadDTCInformation ({subs.get(sub, f'0x{sub:02X}')}{extra})")
    if sid == 0x22 and len(payload) >= 3:
        dids = [f"0x{(payload[i] << 8) | payload[i + 1]:04X}" for i in range(1, len(payload) - 1, 2)]
        return ("UDS", f"ReadDataByIdentifier ({', '.join(dids)})")
    if sid == 0x27 and len(payload) >= 2:
        sub = payload[1]
        phase = "RequestSeed" if sub % 2 == 1 else "SendKey"
        return ("UDS", f"SecurityAccess ({phase} level 0x{sub:02X})")
    if sid == 0x2E and len(payload) >= 3:
        did = (payload[1] << 8) | payload[2]
        return ("UDS", f"WriteDataByIdentifier (0x{did:04X}, {len(payload) - 3}B)")
    if sid == 0x31 and len(payload) >= 4:
        rid = (payload[2] << 8) | payload[3]
        return ("UDS", f"RoutineControl (sub=0x{payload[1]:02X}, RID=0x{rid:04X})")
    if sid == 0x3E:
        spr = " [no-reply]" if len(payload) > 1 and (payload[1] & 0x80) else ""
        return ("UDS", f"TesterPresent{spr}")
    return ("UDS", f"Service 0x{sid:02X} ({payload.hex().upper()})")


def _describe_uds_response(payload: bytes) -> tuple[str, bool]:
    """Return (human_summary, is_negative_or_error) for a UDS/OBD-II response payload."""
    if not payload:
        return ("(suppressed / no response)", False)
    sid = payload[0]
    if sid == 0x7F and len(payload) >= 3:
        req_sid, nrc = payload[1], payload[2]
        nrc_name = _NRC_NAMES.get(nrc, f"0x{nrc:02X}")
        return (f"NRC 0x{nrc:02X} ({nrc_name}) on SID 0x{req_sid:02X}", True)
    if sid == 0x41:
        return (f"OBD-II Mode 01 OK ({len(payload) - 1}B)", False)
    if sid == 0x49 and len(payload) >= 3:
        if payload[1] == 0x02:
            vin = payload[3:].decode("ascii", errors="replace").strip("\x00")
            return (f"VIN: {vin}", False)
        return (f"OBD-II Mode 09 PID 0x{payload[1]:02X} OK ({len(payload) - 2}B)", False)
    if sid == 0x50 and len(payload) >= 2:
        return (f"Session 0x{payload[1]:02X} active", False)
    if sid == 0x59 and len(payload) >= 2:
        sub = payload[1]
        if sub == 0x02:
            dtc_count = max(0, (len(payload) - 3) // 4)
            return (f"{dtc_count} DTC(s) returned", False)
        return (f"ReadDTC 0x{sub:02X} OK ({len(payload)}B)", False)
    if sid == 0x62 and len(payload) >= 3:
        did = (payload[1] << 8) | payload[2]
        if did == DID_VIN and len(payload) >= 20:
            return (f"DID 0xF190 VIN={payload[3:20].decode('ascii', errors='replace')}", False)
        return (f"ReadDID OK ({len(payload) - 1}B)", False)
    if sid == 0x67 and len(payload) >= 2:
        return (f"SecurityAccess 0x{payload[1]:02X} OK", False)
    if sid == 0x6E and len(payload) >= 3:
        did = (payload[1] << 8) | payload[2]
        return (f"WriteDID 0x{did:04X} OK", False)
    if sid == 0x71 and len(payload) >= 4:
        rid = (payload[2] << 8) | payload[3]
        return (f"Routine 0x{rid:04X} OK", False)
    if sid == 0x7E:
        return ("TesterPresent OK", False)
    return (f"Positive 0x{sid:02X} ({len(payload)}B)", False)


def _make_blank_profile() -> VehicleProfile:
    return VehicleProfile(
        id=BLANK_PROFILE_ID,
        make="Custom",
        model="Blank Vehicle (Upload Only)",
        years=[2026],
        platform="Custom",
        sample_vin="00000000000000000",
        description="Empty vehicle with 0 starter modules — upload .abt / .ab / Master_Backup.zip files to populate.",
        modules=[],
    )


class _ClientState:
    def __init__(self) -> None:
        self.bus: str = "HS-CAN"
        self.tx_id: int = 0x7DF
        self.rx_id: int = 0x7E8
        self.rx_filter: int | None = None
        self.caf_enabled: bool = True
        self.responses_enabled: bool = True
        self.headers_enabled: bool = False
        self.spaces_enabled: bool = True
        self.echo_enabled: bool = True
        self.linefeeds_enabled: bool = False
        self.dlc_enabled: bool = False
        self.stn_seg_tx: bool = False
        self.stn_seg_rx: bool = False
        self.protocol_code: str = "6"
        self.auto_protocol: bool = True
        self.baud_rate: int = 500000
        self.fc_header: int | None = None
        self.fc_data: bytes = b"\x30\x00\x00"
        self.fc_mode: int = 0
        self.fc_pairs: dict[int, int] = {}
        self.reassembler = IsoTpReassembler()
        # Transient telemetry fields populated during _process_command for live logging
        self._last_log_meta: dict[str, Any] = {}

    def reset_defaults(self, *, reset_echo: bool = True) -> None:
        self.bus = "HS-CAN"
        self.tx_id = 0x7DF
        self.rx_id = 0x7E8
        self.rx_filter = None
        self.caf_enabled = True
        self.responses_enabled = True
        self.headers_enabled = False
        self.spaces_enabled = True
        if reset_echo:
            self.echo_enabled = True
        self.linefeeds_enabled = False
        self.dlc_enabled = False
        self.stn_seg_tx = False
        self.stn_seg_rx = False
        self.protocol_code = "6"
        self.auto_protocol = True
        self.baud_rate = 500000
        self.fc_header = None
        self.fc_data = b"\x30\x00\x00"
        self.fc_mode = 0
        self.fc_pairs.clear()
        self.reassembler.reset()


class Elm327TcpSimulatorServer:
    """TCP server emulating an STN2120 / OBDLink EX (or ELM327 v2.3) adapter connected to a virtual Ford vehicle."""

    def __init__(
        self,
        *,
        profile_id: str = "ford_f150_2015_2020",
        host: str = "127.0.0.1",
        port: int = 35000,
        emulate_stn: bool = True,
        battery_voltage: float = 12.6,
        log_file: str | Path | None = None,
        max_log_entries: int = 5000,
    ) -> None:
        self.db = VehicleDatabase()
        self._lock = threading.RLock()
        self.profile = self._resolve_profile(profile_id)
        self.virtual = VirtualFordAdapter(self.profile)
        self.virtual.connect()
        self.custom_vin: str | None = None
        self.uploaded_files: list[dict[str, Any]] = []
        self.battery_voltage: float = battery_voltage

        self.host = host
        self.requested_port = port
        self.emulate_stn = emulate_stn
        self._sock: socket.socket | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.actual_port: int = port

        # Communications capture & live subscriber hooks
        self._log_lock = threading.Lock()
        self._comm_logs: deque[dict[str, Any]] = deque(maxlen=max_log_entries)
        self._log_seq: int = 0
        self._log_listeners: list[Callable[[dict[str, Any]], None]] = []
        self._log_file_path: Path | None = Path(log_file) if log_file else None
        self._connected_clients: set[str] = set()

    def _resolve_profile(self, profile_id: str) -> VehicleProfile:
        if profile_id == BLANK_PROFILE_ID:
            return _make_blank_profile()
        return self.db.get_profile(profile_id)

    @property
    def url(self) -> str:
        return f"socket://{self.host}:{self.actual_port}"

    @property
    def active_vin(self) -> str:
        return self.custom_vin or self.profile.sample_vin

    def add_log_listener(self, callback: Callable[[dict[str, Any]], None]) -> None:
        with self._log_lock:
            self._log_listeners.append(callback)

    def remove_log_listener(self, callback: Callable[[dict[str, Any]], None]) -> None:
        with self._log_lock:
            try:
                self._log_listeners.remove(callback)
            except ValueError:
                pass

    def _record_comm_log(self, entry: dict[str, Any]) -> None:
        with self._log_lock:
            self._log_seq += 1
            entry["seq"] = self._log_seq
            self._comm_logs.append(entry)
            listeners = list(self._log_listeners)
            log_path = self._log_file_path

        if log_path is not None:
            try:
                log_path.parent.mkdir(parents=True, exist_ok=True)
                with log_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            except OSError:
                pass

        for cb in listeners:
            try:
                cb(entry)
            except Exception:
                pass

    def get_logs(
        self,
        *,
        since: int = 0,
        kind: str | None = None,
        search: str | None = None,
        only_unknown: bool = False,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        with self._log_lock:
            items = list(self._comm_logs)
        if since > 0:
            items = [e for e in items if e["seq"] > since]
        if kind and kind.upper() != "ALL":
            k_up = kind.upper()
            items = [e for e in items if e["kind"] == k_up]
        if only_unknown:
            items = [e for e in items if e.get("unknown")]
        if search:
            needle = search.lower()
            items = [
                e
                for e in items
                if needle in e.get("raw_tx", "").lower()
                or needle in e.get("raw_rx", "").lower()
                or needle in e.get("tx_summary", "").lower()
                or needle in e.get("rx_summary", "").lower()
                or needle in (e.get("module") or "").lower()
                or needle in (e.get("tx_id") or "").lower()
            ]
        if limit > 0 and len(items) > limit:
            items = items[-limit:]
        return items

    def clear_logs(self) -> None:
        with self._log_lock:
            self._comm_logs.clear()

    def export_logs(self, fmt: str = "txt") -> tuple[str, str, str]:
        """Return (content, media_type, filename) for all captured communications."""
        logs = self.get_logs(limit=0)
        fmt_low = fmt.lower()
        if fmt_low == "json":
            return (
                json.dumps(logs, indent=2),
                "application/json",
                f"forscan_sim_comm_{self.active_vin}.json",
            )
        if fmt_low == "csv":
            buf = io.StringIO()
            fieldnames = [
                "seq",
                "timestamp",
                "client",
                "kind",
                "bus",
                "module",
                "tx_id",
                "rx_id",
                "raw_tx",
                "raw_rx",
                "tx_summary",
                "rx_summary",
                "duration_ms",
                "unknown",
            ]
            writer = csv.DictWriter(buf, fieldnames=fieldnames)
            writer.writeheader()
            for row in logs:
                writer.writerow({k: row.get(k, "") for k in fieldnames})
            return (
                buf.getvalue(),
                "text/csv",
                f"forscan_sim_comm_{self.active_vin}.csv",
            )

        lines = [
            "# Openscan / FORScan Simulator Communications Log",
            f"# Vehicle: {self.profile.display_name} | VIN: {self.active_vin} | Entries: {len(logs)}",
            "",
        ]
        for e in logs:
            mod = e.get("module") or "-"
            tx_id = e.get("tx_id") or "-"
            rx_id = e.get("rx_id") or "-"
            flag = " [UNHANDLED/NRC]" if e.get("unknown") else ""
            raw_rx_flat = (e.get("raw_rx") or "").replace("\r", " | ").replace("\n", " | ")
            lines.append(
                f"#{e['seq']:05d} [{e['timestamp']}] [{e['kind']:5s}] [{e['bus']:7s}] "
                f"{mod} ({tx_id}->{rx_id}) ({e['duration_ms']:.2f}ms){flag}"
            )
            lines.append(f"  TX: {e['raw_tx']}    // {e['tx_summary']}")
            lines.append(f"  RX: {raw_rx_flat}    // {e['rx_summary']}")
        return (
            "\n".join(lines) + "\n",
            "text/plain",
            f"forscan_sim_comm_{self.active_vin}.log",
        )

    def status(self) -> dict[str, Any]:
        with self._lock:
            modules: list[dict[str, Any]] = []
            for bus in ("HS-CAN", "HS2-CAN", "MS-CAN"):
                for tx_id, ecu in self.virtual._ecus_by_bus[bus].items():
                    modules.append(
                        {
                            "acronym": ecu.definition.acronym,
                            "name": ecu.definition.name,
                            "bus": bus,
                            "tx_id": f"0x{tx_id:03X}",
                            "asbuilt_blocks": len(ecu.definition.asbuilt_blocks),
                            "dtc_count": len(ecu.dtcs),
                        }
                    )
            available_profiles = [
                {
                    "id": BLANK_PROFILE_ID,
                    "display_name": "Blank Vehicle (Upload Only)",
                    "sample_vin": "00000000000000000",
                    "module_count": 0,
                },
                *[
                    {
                        "id": p.id,
                        "display_name": p.display_name,
                        "sample_vin": p.sample_vin,
                        "module_count": len(p.modules),
                    }
                    for p in self.db.list_profiles()
                ],
            ]
            with self._log_lock:
                log_count = len(self._comm_logs)
                clients = sorted(self._connected_clients)
            return {
                "endpoint": self.url,
                "tcp_host": self.host,
                "tcp_port": self.actual_port,
                "battery_voltage": self.battery_voltage,
                "emulate_stn": self.emulate_stn,
                "connected_clients": clients,
                "log_count": log_count,
                "profile_id": self.profile.id,
                "vehicle_name": (
                    "Blank Vehicle (Upload Only)"
                    if self.profile.id == BLANK_PROFILE_ID
                    else self.profile.display_name
                ),
                "vin": self.active_vin,
                "available_profiles": available_profiles,
                "modules": modules,
                "uploaded_files": list(self.uploaded_files),
            }

    def switch_profile(self, profile_id: str, custom_vin: str | None = None) -> dict[str, Any]:
        with self._lock:
            new_profile = self._resolve_profile(profile_id)
            new_virtual = VirtualFordAdapter(new_profile)
            new_virtual.connect()

            clean_vin = (custom_vin or "").strip().upper() or None
            if clean_vin:
                self._apply_vin_to_ecus(new_virtual, clean_vin)

            self.profile = new_profile
            self.virtual = new_virtual
            self.custom_vin = clean_vin
            self.uploaded_files.clear()
            return self.status()

    def reset_vehicle(self) -> dict[str, Any]:
        with self._lock:
            return self.switch_profile(self.profile.id, custom_vin=None)

    @staticmethod
    def _apply_vin_to_ecus(virtual: VirtualFordAdapter, vin: str) -> None:
        virtual.sync_vin(vin)

    def _apply_parsed_file(self, filename: str, text: str) -> dict[str, Any]:
        parsed = parse_asbuilt_auto(text, filename=filename)
        valid_cs = sum(1 for b in parsed.blocks if b.checksum_valid)

        by_mod_id: dict[int, list[Any]] = {}
        for rec in parsed.blocks:
            addr = parse_block_label(rec.label)
            by_mod_id.setdefault(addr.module_id, []).append(rec)

        applied_blocks = 0
        for tx_id, records in by_mod_id.items():
            ecu: _SimulatedEcu | None = None
            for bus_name in ("HS-CAN", "HS2-CAN", "MS-CAN"):
                if tx_id in self.virtual._ecus_by_bus[bus_name]:
                    ecu = self.virtual._ecus_by_bus[bus_name][tx_id]
                    break

            if ecu is None:
                acronym, full_name, bus_name = STANDARD_FORD_MODULES.get(
                    tx_id, (f"M{tx_id:03X}", f"Module 0x{tx_id:03X}", "HS-CAN")
                )
                mod_def = ModuleDefinition(
                    acronym=acronym,
                    name=full_name,
                    bus=bus_name,
                    tx_id=tx_id,
                    rx_id=tx_id + 0x08,
                    part_number=f"SIM-{acronym}-UPLOADED",
                    strategy="UPLOADED-ABT",
                    asbuilt_blocks=[],
                    parameters=[],
                )
                ecu = _SimulatedEcu(definition=mod_def, vin=self.active_vin)
                self.virtual._ecus_by_bus[bus_name][tx_id] = ecu

            existing_did_by_label = {
                b.block.upper(): b.did for b in ecu.definition.asbuilt_blocks
            }
            next_dyn_did = 0xDF00
            new_block_defs: list[AsBuiltBlockDefinition] = []
            manifest_entries: list[str] = []

            for rec in records:
                upper_lbl = rec.label.upper()
                did = existing_did_by_label.get(upper_lbl)
                if did is None:
                    while did is None or did in ecu.dids:
                        did = next_dyn_did
                        next_dyn_did += 1
                ecu.dids[did] = rec.data
                new_block_defs.append(
                    AsBuiltBlockDefinition(
                        block=upper_lbl,
                        did=did,
                        data_length=len(rec.data),
                        default_bytes=rec.data,
                        description=f"Loaded from {filename}",
                    )
                )
                manifest_entries.append(f"{upper_lbl}:{did:04X}")
                applied_blocks += 1

            ecu.definition = ModuleDefinition(
                acronym=ecu.definition.acronym,
                name=ecu.definition.name,
                bus=ecu.definition.bus,
                tx_id=ecu.definition.tx_id,
                rx_id=ecu.definition.rx_id,
                part_number=ecu.definition.part_number,
                strategy=ecu.definition.strategy,
                asbuilt_blocks=new_block_defs,
                parameters=ecu.definition.parameters,
            )
            for p in range(16):
                ecu.dids.pop(DID_ASBUILT_MANIFEST + p, None)
            page_size = 180
            for page_idx in range(0, len(manifest_entries), page_size):
                chunk = manifest_entries[page_idx : page_idx + page_size]
                ecu.dids[DID_ASBUILT_MANIFEST + (page_idx // page_size)] = ",".join(chunk).encode("ascii")

        if parsed.vin and len(parsed.vin) >= 11:
            self.custom_vin = parsed.vin
            self._apply_vin_to_ecus(self.virtual, parsed.vin)

        summary = {
            "filename": filename,
            "format": parsed.file_format,
            "vin": parsed.vin,
            "total_blocks": len(parsed.blocks),
            "valid_checksums": valid_cs,
            "applied_blocks": applied_blocks,
        }
        self.uploaded_files.insert(0, summary)
        self.uploaded_files = self.uploaded_files[:50]
        return summary

    def load_uploaded_file(self, filename: str, raw_bytes: bytes) -> dict[str, Any]:
        """Load an uploaded .abt, .ab XML, or Master_Backup .zip archive into the simulator."""
        with self._lock:
            lower = filename.lower()
            summaries: list[dict[str, Any]] = []

            if lower.endswith(".zip"):
                with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                    for member in sorted(zf.namelist()):
                        if member.endswith("/"):
                            continue
                        member_name = Path(member).name
                        if member_name.lower().endswith((".abt", ".ab")):
                            text = zf.read(member).decode("utf-8", errors="replace")
                            summaries.append(self._apply_parsed_file(member_name, text))
                if not summaries:
                    raise ValueError("ZIP archive contains no .abt or .ab files")
            else:
                text = raw_bytes.decode("utf-8", errors="replace")
                summaries.append(self._apply_parsed_file(filename, text))

            return {
                "loaded_count": len(summaries),
                "total_blocks": sum(s["total_blocks"] for s in summaries),
                "valid_checksums": sum(s["valid_checksums"] for s in summaries),
                "applied_blocks": sum(s["applied_blocks"] for s in summaries),
                "files": summaries,
                "status": self.status(),
            }

    def start(self) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.host, self.requested_port))
        self.actual_port = self._sock.getsockname()[1]
        self._sock.listen(10)
        self._sock.settimeout(0.5)
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        with self._lock:
            self.virtual.disconnect()

    def _accept_loop(self) -> None:
        assert self._sock is not None
        while not self._stop_event.is_set():
            try:
                conn, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            peer = f"{addr[0]}:{addr[1]}"
            threading.Thread(
                target=self._handle_client, args=(conn, peer), daemon=True
            ).start()

    def _handle_client(self, conn: socket.socket, peer: str = "unknown") -> None:
        state = _ClientState()
        buf = b""
        with self._log_lock:
            self._connected_clients.add(peer)
        try:
            with conn:
                conn.settimeout(1.0)
                while not self._stop_event.is_set():
                    try:
                        chunk = conn.recv(4096)
                        if not chunk:
                            break
                        buf += chunk
                    except socket.timeout:
                        continue
                    except OSError:
                        break

                    while b"\r" in buf or b"\n" in buf:
                        cr_idx = buf.find(b"\r")
                        lf_idx = buf.find(b"\n")
                        if cr_idx != -1 and (lf_idx == -1 or cr_idx < lf_idx):
                            raw_cmd, buf = buf[:cr_idx], buf[cr_idx + 1 :]
                            if buf.startswith(b"\n"):
                                buf = buf[1:]
                        else:
                            raw_cmd, buf = buf[:lf_idx], buf[lf_idx + 1 :]

                        raw_text = raw_cmd.decode("ascii", errors="ignore").strip()
                        cmd = raw_text.upper()
                        eol = "\r\n" if state.linefeeds_enabled else "\r"
                        if not cmd:
                            # Bare CR wakeup probe: return prompt so clients syncing with '\r' don't stall
                            conn.sendall(f"{eol}>".encode("ascii"))
                            continue

                        echo_before = state.echo_enabled
                        state._last_log_meta = {}
                        t0 = time.perf_counter()
                        resp = self._process_command(cmd, state)
                        duration_ms = round((time.perf_counter() - t0) * 1000.0, 2)

                        eol = "\r\n" if state.linefeeds_enabled else "\r"
                        wire_body = resp.replace("\r", eol)
                        at_norm = cmd.replace(" ", "")
                        if echo_before and at_norm not in ("ATZ", "ATWS"):
                            wire_out = f"{raw_text}{eol}{wire_body}{eol}>"
                        else:
                            wire_out = f"{wire_body}{eol}>"

                        meta = state._last_log_meta
                        kind = meta.get("kind") or (
                            "AT" if at_norm.startswith("AT") else "ST" if at_norm.startswith("ST") else "UDS"
                        )
                        tx_summary = meta.get("tx_summary") or _describe_at_st(cmd)
                        rx_summary = meta.get("rx_summary") or (resp.splitlines()[0] if resp else "(empty)")
                        unknown = bool(meta.get("unknown", False) or resp.strip() in ("?", "DATA ERROR"))
                        self._record_comm_log(
                            {
                                "timestamp": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
                                "client": peer,
                                "kind": kind,
                                "bus": meta.get("bus", state.bus),
                                "tx_id": meta.get("tx_id"),
                                "rx_id": meta.get("rx_id"),
                                "module": meta.get("module"),
                                "raw_tx": raw_text,
                                "raw_rx": resp,
                                "tx_summary": tx_summary,
                                "rx_summary": rx_summary,
                                "duration_ms": duration_ms,
                                "unknown": unknown,
                            }
                        )
                        conn.sendall(wire_out.encode("ascii", errors="ignore"))
        finally:
            with self._log_lock:
                self._connected_clients.discard(peer)

    @staticmethod
    def _fmt_bytes(data: bytes, spaces: bool) -> str:
        if spaces:
            return " ".join(f"{b:02X}" for b in data)
        return data.hex().upper()

    def _format_can_response(self, rx_id: int, uds_resp: bytes, state: _ClientState) -> str:
        """Format a UDS/OBD-II response according to active ATH, ATS, ATD, and ATCAF flags."""
        if not uds_resp:
            return ""
        spaces = state.spaces_enabled
        sep = " " if spaces else ""

        if state.headers_enabled:
            frames = segment_isotp(uds_resp)
            lines: list[str] = []
            for frame in frames:
                prefix = f"{rx_id:03X}"
                if state.dlc_enabled:
                    prefix = f"{prefix}{sep}{len(frame):X}"
                lines.append(f"{prefix}{sep}{self._fmt_bytes(frame, spaces)}")
            return "\r".join(lines)

        # Headers OFF (ATH0)
        if state.caf_enabled:
            if len(uds_resp) <= 7 or (self.emulate_stn and state.stn_seg_rx):
                return self._fmt_bytes(uds_resp, spaces)
            # Standard ELM327 multi-frame formatted output (length line + 0:, 1:, 2: ...)
            lines = [f"{len(uds_resp):03X}"]
            first = uds_resp[:6]
            lines.append(f"0:{sep}{self._fmt_bytes(first, spaces)}")
            pos = 6
            seq = 1
            while pos < len(uds_resp):
                chunk = uds_resp[pos : pos + 7]
                lines.append(f"{seq & 0xF:X}:{sep}{self._fmt_bytes(chunk, spaces)}")
                pos += 7
                seq += 1
            return "\r".join(lines)

        # ATH0 + ATCAF0: raw ISO-TP frames without CAN ID
        frames = segment_isotp(uds_resp)
        return "\r".join(self._fmt_bytes(frame, spaces) for frame in frames)

    def _process_command(self, cmd: str, state: _ClientState) -> str:
        at_cmd = cmd.replace(" ", "")
        with self._lock:
            # --- ELM327 Reset / Identification / Voltage ---
            if at_cmd in ("ATZ", "ATWS"):
                state.reset_defaults(reset_echo=True)
                self.virtual.set_bus(state.bus)
                return "ELM327 v2.3"
            if at_cmd == "ATD":
                state.reset_defaults(reset_echo=False)
                self.virtual.set_bus(state.bus)
                return "OK"
            if at_cmd == "ATI":
                return "ELM327 v2.3"
            if at_cmd == "AT@1":
                return "OBDII to RS232 Interpreter"
            if at_cmd == "AT@2":
                return "?"
            if at_cmd == "ATRV":
                return f"{self.battery_voltage:.1f}V"
            if at_cmd == "ATIGN":
                return "ON"
            if at_cmd == "ATCS":
                return "T:00 R:00"
            if at_cmd in ("ATMA", "STMA"):
                if at_cmd == "STMA" and not self.emulate_stn:
                    return "?"
                # Emit brief ignition-ON CAN heartbeat frames then STOPPED so FORScan sees an awake bus without hanging
                sep = " " if state.spaces_enabled else ""
                frames_raw = [
                    (0x201, bytes.fromhex("0C80000000000000")),
                    (0x420, bytes.fromhex("8100000000000000")),
                    (0x430, bytes.fromhex("0100000000000000")),
                ]
                out_lines = []
                for cid, data in frames_raw:
                    body = self._fmt_bytes(data, state.spaces_enabled)
                    out_lines.append(f"{cid:03X}{sep}{body}" if state.headers_enabled else body)
                out_lines.append("STOPPED")
                return "\r".join(out_lines)

            # --- ELM327 Formatting & Protocol Controls ---
            if at_cmd == "ATE0":
                state.echo_enabled = False
                return "OK"
            if at_cmd == "ATE1":
                state.echo_enabled = True
                return "OK"
            if at_cmd == "ATL0":
                state.linefeeds_enabled = False
                return "OK"
            if at_cmd == "ATL1":
                state.linefeeds_enabled = True
                return "OK"
            if at_cmd == "ATS0":
                state.spaces_enabled = False
                return "OK"
            if at_cmd == "ATS1":
                state.spaces_enabled = True
                return "OK"
            if at_cmd == "ATH0":
                state.headers_enabled = False
                return "OK"
            if at_cmd == "ATH1":
                state.headers_enabled = True
                return "OK"
            if at_cmd == "ATD0":
                state.dlc_enabled = False
                return "OK"
            if at_cmd == "ATD1":
                state.dlc_enabled = True
                return "OK"
            if at_cmd == "ATCAF0":
                state.caf_enabled = False
                state.reassembler.reset()
                return "OK"
            if at_cmd == "ATCAF1":
                state.caf_enabled = True
                state.reassembler.reset()
                return "OK"
            if at_cmd == "ATR0":
                state.responses_enabled = False
                return "OK"
            if at_cmd == "ATR1":
                state.responses_enabled = True
                return "OK"
            if at_cmd == "ATDP":
                if state.bus == "MS-CAN":
                    return "USER1 (CAN 11/125)"
                return "ISO 15765-4 (CAN 11/500)"
            if at_cmd == "ATDPN":
                prefix = "A" if state.auto_protocol else ""
                if state.bus == "MS-CAN":
                    return f"{prefix}B"
                return f"{prefix}6"
            if at_cmd == "ATRD":
                return "FF"
            if at_cmd in ("ATSP0", "ATSP00", "ATTP0", "ATTP00"):
                state.bus = "HS-CAN"
                state.protocol_code = "6"
                state.auto_protocol = True
                state.baud_rate = 500000
                return "OK"
            if at_cmd in ("STP33", "ATSP6", "ATSP06", "ATTP6", "ATTP06"):
                if at_cmd == "STP33" and not self.emulate_stn:
                    return "?"
                state.bus = "HS-CAN"
                state.protocol_code = "6"
                state.auto_protocol = False
                state.baud_rate = 500000
                return "OK"
            if at_cmd in ("STP53", "ATSPB", "ATSPC", "ATTPB", "ATTPC"):
                if at_cmd == "STP53" and not self.emulate_stn:
                    return "?"
                state.bus = "MS-CAN"
                state.protocol_code = "B"
                state.auto_protocol = False
                state.baud_rate = 125000
                return "OK"
            if (at_cmd.startswith("ATTP") or at_cmd.startswith("ATSP")) and len(at_cmd) in (5, 6):
                code = at_cmd[4:].lstrip("0") or "0"
                state.protocol_code = code
                state.auto_protocol = False
                return "OK"

            # --- STN2120 / OBDLink EX Specific Commands ---
            if at_cmd == "STI":
                if not self.emulate_stn:
                    return "?"
                return f"STN2120 v5.6.5 (Openscan Standalone Sim: {self.profile.id})"
            if at_cmd == "STIX":
                if not self.emulate_stn:
                    return "?"
                return "STN2120 v5.6.5 [2024.02.01]"
            if at_cmd == "STDI":
                return "OBDLink EX r1.0" if self.emulate_stn else "?"
            if at_cmd == "STSN":
                return "113010987654" if self.emulate_stn else "?"
            if at_cmd == "STMFR":
                return "ScanTool.net" if self.emulate_stn else "?"
            if at_cmd in ("STVR", "STV"):
                return f"{self.battery_voltage:.2f}V" if self.emulate_stn else "?"
            if at_cmd == "STPR":
                if not self.emulate_stn:
                    return "?"
                return "33" if state.bus == "HS-CAN" else "53"
            if at_cmd == "STPRS":
                if not self.emulate_stn:
                    return "?"
                if state.bus == "MS-CAN":
                    return "ISO 15765-4 CAN (11 bit ID, 125 kbaud)"
                return "ISO 15765-4 CAN (11 bit ID, 500 kbaud)"
            if at_cmd == "STPBRR":
                return str(state.baud_rate) if self.emulate_stn else "?"
            if at_cmd.startswith("STPBR"):
                if not self.emulate_stn:
                    return "?"
                baud_str = at_cmd[5:]
                if baud_str.isdigit():
                    state.baud_rate = int(baud_str)
                if state.bus in ("MS-CAN", "HS2-CAN"):
                    if baud_str == "500000":
                        state.bus = "HS2-CAN"
                    elif baud_str == "125000":
                        state.bus = "MS-CAN"
                return "OK"
            if at_cmd == "STCSEGT1":
                if not self.emulate_stn:
                    return "?"
                state.stn_seg_tx = True
                return "OK"
            if at_cmd == "STCSEGT0":
                if not self.emulate_stn:
                    return "?"
                state.stn_seg_tx = False
                return "OK"
            if at_cmd == "STCSEGR1":
                if not self.emulate_stn:
                    return "?"
                state.stn_seg_rx = True
                return "OK"
            if at_cmd == "STCSEGR0":
                if not self.emulate_stn:
                    return "?"
                state.stn_seg_rx = False
                return "OK"

            # --- CAN Addressing & Flow Control ---
            if at_cmd == "STCCFCP":
                if not self.emulate_stn:
                    return "?"
                state.fc_pairs.clear()
                return "OK"
            if at_cmd.startswith("STCAFCP"):
                if not self.emulate_stn:
                    return "?"
                pair = at_cmd[7:]
                if "," in pair:
                    tx_s, rx_s = pair.split(",", 1)
                    try:
                        tx_v = int(tx_s, 16)
                        rx_v = int(rx_s, 16)
                        state.fc_pairs[tx_v] = rx_v
                        if tx_v == state.tx_id and state.rx_filter is None:
                            state.rx_id = rx_v
                    except ValueError:
                        return "?"
                return "OK"
            if at_cmd.startswith("ATSH") and len(at_cmd) >= 7:
                hex_hdr = at_cmd[4:]
                try:
                    hdr_val = int(hex_hdr, 16)
                except ValueError:
                    return "?"
                # Support both 3-digit (ATSH7E0) and 6-digit zero-padded (ATSH0007E0) 11-bit CAN headers
                if len(hex_hdr) in (3, 6) and hdr_val <= 0x7FF:
                    state.tx_id = hdr_val
                else:
                    state.tx_id = hdr_val
                # Real ELM327 does NOT clear ATCRA on ATSH; default rx_id only when no explicit filter is set
                if state.rx_filter is None:
                    if state.tx_id in state.fc_pairs:
                        state.rx_id = state.fc_pairs[state.tx_id]
                    else:
                        state.rx_id = 0x7E8 if state.tx_id == 0x7DF else state.tx_id + 0x08
                state.reassembler.reset()
                return "OK"
            if at_cmd in ("ATCRA", "ATAR"):
                # Both bare ATCRA and ATAR (Automatically Receive) clear manual CAN RX filters
                state.rx_filter = None
                state.rx_id = state.fc_pairs.get(
                    state.tx_id, 0x7E8 if state.tx_id == 0x7DF else state.tx_id + 0x08
                )
                return "OK"
            if at_cmd == "ATPC":
                state.rx_filter = None
                state.reassembler.reset()
                return "OK"
            if at_cmd.startswith("ATCRA") and len(at_cmd) >= 8:
                try:
                    state.rx_id = int(at_cmd[5:8], 16)
                    state.rx_filter = state.rx_id
                except ValueError:
                    return "?"
                return "OK"
            if at_cmd.startswith("ATFCSH") and len(at_cmd) >= 9:
                try:
                    state.fc_header = int(at_cmd[6:9], 16)
                except ValueError:
                    return "?"
                return "OK"
            if at_cmd.startswith("ATFCSD") and len(at_cmd) >= 8:
                try:
                    state.fc_data = bytes.fromhex(at_cmd[6:])
                except ValueError:
                    return "?"
                return "OK"
            if at_cmd.startswith("ATFCSM") and len(at_cmd) >= 7:
                try:
                    state.fc_mode = int(at_cmd[6:7], 16)
                except ValueError:
                    return "?"
                return "OK"

            # --- STN2120 STPX (Protocol Transmit: h:<hdr>,d:<hex>,r:<cnt>,t:<ms>,x:<rx>) ---
            if at_cmd.startswith("STPX"):
                if not self.emulate_stn:
                    return "?"
                return self._handle_stpx(at_cmd[4:], cmd, state)

            if at_cmd.startswith("AT"):
                return "OK"
            if at_cmd.startswith("ST"):
                return "OK" if self.emulate_stn else "?"

            # --- Sync this client's CAN bus to the virtual vehicle under lock ---
            self.virtual.set_bus(state.bus)

            # --- OBD-II / UDS Hex Payload ---
            hex_str = at_cmd
            # ELM327 allows a trailing single hex digit for expected response count (e.g. "031", "01001", "09021")
            if state.caf_enabled and len(hex_str) >= 3 and len(hex_str) % 2 == 1:
                hex_str = hex_str[:-1]
            try:
                payload = bytes.fromhex(hex_str)
            except ValueError:
                state._last_log_meta = {
                    "kind": "ERROR",
                    "bus": state.bus,
                    "tx_summary": f"Invalid hex command: {cmd}",
                    "rx_summary": "Syntax error (?)",
                    "unknown": True,
                }
                return "?"

            if not state.caf_enabled:
                try:
                    completed, needs_fc = state.reassembler.feed(payload)
                except ValueError as exc:
                    state.reassembler.reset()
                    state._last_log_meta = {
                        "kind": "ERROR",
                        "bus": state.bus,
                        "tx_id": f"0x{state.tx_id:03X}",
                        "rx_id": f"0x{state.rx_id:03X}",
                        "module": self.virtual.get_ecu_acronym(state.tx_id),
                        "tx_summary": f"Malformed ISO-TP frame: {exc}",
                        "rx_summary": "DATA ERROR",
                        "unknown": True,
                    }
                    return "DATA ERROR"
                if needs_fc:
                    fc = FlowControlFrame().to_bytes()
                    sep = " " if state.spaces_enabled else ""
                    fc_line = (
                        f"{state.rx_id:03X}{sep}{self._fmt_bytes(fc, state.spaces_enabled)}"
                        if state.headers_enabled
                        else self._fmt_bytes(fc, state.spaces_enabled)
                    )
                    state._last_log_meta = {
                        "kind": "ISOTP",
                        "bus": state.bus,
                        "tx_id": f"0x{state.tx_id:03X}",
                        "rx_id": f"0x{state.rx_id:03X}",
                        "module": self.virtual.get_ecu_acronym(state.tx_id),
                        "tx_summary": f"ISO-TP FirstFrame ({len(payload)}B)",
                        "rx_summary": "ISO-TP FlowControl (CTS)",
                    }
                    return fc_line
                if completed is None:
                    state._last_log_meta = {
                        "kind": "ISOTP",
                        "bus": state.bus,
                        "tx_id": f"0x{state.tx_id:03X}",
                        "rx_id": f"0x{state.rx_id:03X}",
                        "module": self.virtual.get_ecu_acronym(state.tx_id),
                        "tx_summary": f"ISO-TP ConsecutiveFrame ({len(payload)}B)",
                        "rx_summary": "(assembling...)",
                    }
                    return "" if not state.responses_enabled else "NO DATA"
                uds_req = completed
            else:
                if len(payload) > 7 and not (self.emulate_stn and state.stn_seg_tx):
                    state._last_log_meta = {
                        "kind": "ERROR",
                        "bus": state.bus,
                        "tx_id": f"0x{state.tx_id:03X}",
                        "rx_id": f"0x{state.rx_id:03X}",
                        "module": self.virtual.get_ecu_acronym(state.tx_id),
                        "tx_summary": f"Oversized frame ({len(payload)}B) without STCSEGT1",
                        "rx_summary": "DATA ERROR",
                        "unknown": True,
                    }
                    return "DATA ERROR"
                uds_req = payload

            return self._dispatch_uds_request(uds_req, state)

    def _handle_stpx(self, args_str: str, raw_cmd: str, state: _ClientState) -> str:
        """Execute STN2120 STPX (Protocol Transmit) with optional temporary h:, d:, r:, t:, x: params."""
        if not args_str:
            return "?"
        params: dict[str, str] = {}
        for part in args_str.split(","):
            if not part:
                continue
            if ":" not in part:
                return "?"
            k, v = part.split(":", 1)
            params[k.upper()] = v.upper()

        data_hex = params.get("D")
        if not data_hex:
            return "?"
        try:
            uds_req = bytes.fromhex(data_hex)
        except ValueError:
            state._last_log_meta = {
                "kind": "ERROR",
                "bus": state.bus,
                "tx_summary": f"Invalid STPX data: {raw_cmd}",
                "rx_summary": "Syntax error (?)",
                "unknown": True,
            }
            return "?"

        resp_limit: int | None = None
        if "R" in params:
            try:
                resp_limit = int(params["R"], 10)
            except ValueError:
                return "?"

        orig_tx_id = state.tx_id
        orig_rx_id = state.rx_id
        orig_rx_filter = state.rx_filter
        try:
            if "H" in params:
                try:
                    hdr_val = int(params["H"], 16)
                except ValueError:
                    return "?"
                state.tx_id = hdr_val
                if state.rx_filter is None:
                    state.rx_id = state.fc_pairs.get(
                        hdr_val, 0x7E8 if hdr_val == 0x7DF else hdr_val + 0x08
                    )
            if "X" in params:
                try:
                    x_val = int(params["X"], 16)
                except ValueError:
                    return "?"
                state.rx_id = x_val
                state.rx_filter = x_val

            self.virtual.set_bus(state.bus)
            return self._dispatch_uds_request(uds_req, state, resp_limit=resp_limit)
        finally:
            state.tx_id = orig_tx_id
            state.rx_id = orig_rx_id
            state.rx_filter = orig_rx_filter

    def _dispatch_uds_request(
        self, uds_req: bytes, state: _ClientState, *, resp_limit: int | None = None
    ) -> str:
        req_kind, req_summary = _describe_uds_request(uds_req)

        # --- Functional Broadcast 0x7DF ---
        if state.tx_id == 0x7DF:
            func_resps = self.virtual.send_functional(uds_req)
            if state.rx_filter is not None:
                func_resps = [r for r in func_resps if r[0] == state.rx_filter]
            if not func_resps:
                state._last_log_meta = {
                    "kind": req_kind,
                    "bus": state.bus,
                    "tx_id": "0x7DF",
                    "rx_id": None,
                    "module": "BROADCAST",
                    "tx_summary": req_summary,
                    "rx_summary": "NO DATA",
                }
                return "" if not state.responses_enabled else "NO DATA"
            if not state.responses_enabled:
                state._last_log_meta = {
                    "kind": req_kind,
                    "bus": state.bus,
                    "tx_id": "0x7DF",
                    "rx_id": None,
                    "module": "BROADCAST",
                    "tx_summary": req_summary,
                    "rx_summary": "(ATR0 suppressed)",
                }
                return ""
            if resp_limit == 0:
                return "" if not state.responses_enabled else "OK"
            if resp_limit is not None and resp_limit > 0:
                func_resps = func_resps[:resp_limit]
            formatted_chunks: list[str] = []
            summaries: list[str] = []
            rx_ids: list[str] = []
            mods: list[str] = []
            for resp_rx_id, acr, resp_bytes in func_resps:
                formatted_chunks.append(self._format_can_response(resp_rx_id, resp_bytes, state))
                s, _ = _describe_uds_response(resp_bytes)
                summaries.append(f"{acr}: {s}")
                rx_ids.append(f"0x{resp_rx_id:03X}")
                mods.append(acr)
            state._last_log_meta = {
                "kind": req_kind,
                "bus": state.bus,
                "tx_id": "0x7DF",
                "rx_id": ",".join(rx_ids),
                "module": ",".join(mods),
                "tx_summary": req_summary,
                "rx_summary": "; ".join(summaries),
            }
            return "\r".join(formatted_chunks)

        # --- Non-CAN protocols (e.g. ATTP1 J1850, ATTP3 ISO 9141) have no virtual ECUs ---
        if state.protocol_code not in ("6", "B", "C", "0"):
            state._last_log_meta = {
                "kind": req_kind,
                "bus": state.bus,
                "tx_id": f"0x{state.tx_id:X}",
                "rx_id": None,
                "module": None,
                "tx_summary": req_summary,
                "rx_summary": f"NO DATA (protocol {state.protocol_code} inactive)",
            }
            return "NO DATA"

        # --- Physical ECU Request ---
        mod_acr = self.virtual.get_ecu_acronym(state.tx_id)
        expected_rx_id = state.fc_pairs.get(state.tx_id, state.tx_id + 0x08)
        try:
            uds_resp = self.virtual.send_isotp(state.tx_id, expected_rx_id, uds_req)
        except TimeoutError:
            state._last_log_meta = {
                "kind": req_kind,
                "bus": state.bus,
                "tx_id": f"0x{state.tx_id:03X}",
                "rx_id": f"0x{expected_rx_id:03X}",
                "module": mod_acr,
                "tx_summary": req_summary,
                "rx_summary": "NO DATA (no ECU at address)",
            }
            return "NO DATA"

        if state.rx_filter is not None and state.rx_filter != expected_rx_id:
            state._last_log_meta = {
                "kind": req_kind,
                "bus": state.bus,
                "tx_id": f"0x{state.tx_id:03X}",
                "rx_id": f"0x{expected_rx_id:03X}",
                "module": mod_acr,
                "tx_summary": req_summary,
                "rx_summary": f"Filtered by ATCRA 0x{state.rx_filter:03X}",
            }
            return "" if not state.responses_enabled else "NO DATA"

        resp_summary, is_nrc = _describe_uds_response(uds_resp)
        state._last_log_meta = {
            "kind": req_kind,
            "bus": state.bus,
            "tx_id": f"0x{state.tx_id:03X}",
            "rx_id": f"0x{expected_rx_id:03X}",
            "module": mod_acr,
            "tx_summary": req_summary,
            "rx_summary": resp_summary,
            "unknown": is_nrc,
        }

        if not uds_resp:
            return "" if not state.responses_enabled else "NO DATA"
        if resp_limit == 0:
            return "" if not state.responses_enabled else "OK"
        if not state.responses_enabled:
            return ""

        return self._format_can_response(expected_rx_id, uds_resp, state)
