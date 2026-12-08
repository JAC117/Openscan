"""Standalone TCP ELM327 / STN2120 Emulator wrapping VirtualFordAdapter with live reconfiguration."""

from __future__ import annotations

import io
from pathlib import Path
import socket
import threading
from typing import Any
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
        self.tx_id: int = 0x7DF
        self.rx_id: int = 0x7E8
        self.caf_enabled: bool = True
        self.responses_enabled: bool = True
        self.stn_seg_tx: bool = False
        self.reassembler = IsoTpReassembler()


class Elm327TcpSimulatorServer:
    """TCP server emulating an STN2120 (or generic ELM327) adapter connected to a virtual Ford vehicle."""

    def __init__(
        self,
        *,
        profile_id: str = "ford_f150_2015_2020",
        host: str = "127.0.0.1",
        port: int = 35000,
        emulate_stn: bool = True,
    ) -> None:
        self.db = VehicleDatabase()
        self._lock = threading.RLock()
        self.profile = self._resolve_profile(profile_id)
        self.virtual = VirtualFordAdapter(self.profile)
        self.virtual.connect()
        self.custom_vin: str | None = None
        self.uploaded_files: list[dict[str, Any]] = []

        self.host = host
        self.requested_port = port
        self.emulate_stn = emulate_stn
        self._sock: socket.socket | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.actual_port: int = port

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
            return {
                "endpoint": self.url,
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
        vin_bytes = vin.encode("ascii", errors="ignore")
        for bus_map in virtual._ecus_by_bus.values():
            for ecu in bus_map.values():
                ecu.vin = vin
                ecu.dids[DID_VIN] = vin_bytes

    def _apply_parsed_file(self, filename: str, text: str) -> dict[str, Any]:
        parsed = parse_asbuilt_auto(text, filename=filename)
        valid_cs = sum(1 for b in parsed.blocks if b.checksum_valid)

        # Group uploaded blocks by 12-bit CAN module TX ID (e.g. 0x726, 0x716, 0x6F0)
        by_mod_id: dict[int, list[Any]] = {}
        for rec in parsed.blocks:
            addr = parse_block_label(rec.label)
            by_mod_id.setdefault(addr.module_id, []).append(rec)

        applied_blocks = 0
        for tx_id, records in by_mod_id.items():
            # Find existing ECU across HS-CAN / HS2-CAN / MS-CAN, or dynamically create one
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

            # Preserve existing DID mapping for known blocks, assign 0xDF00+ for new blocks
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

            # Update module's block list and store compact manifest at DID 0xF1F0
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
            # Clear any stale manifest pages and store paged manifest at DID 0xF1F0+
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
        self._sock.listen(5)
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
                conn, _addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_client, args=(conn,), daemon=True).start()

    def _handle_client(self, conn: socket.socket) -> None:
        state = _ClientState()
        buf = b""
        with conn:
            conn.settimeout(1.0)
            while not self._stop_event.is_set():
                try:
                    chunk = conn.recv(1024)
                    if not chunk:
                        break
                    buf += chunk
                except socket.timeout:
                    continue
                except OSError:
                    break

                while b"\r" in buf or b"\n" in buf:
                    sep = b"\r" if b"\r" in buf else b"\n"
                    raw_cmd, buf = buf.split(sep, 1)
                    cmd = raw_cmd.decode("ascii", errors="ignore").strip().upper()
                    if not cmd:
                        continue
                    resp = self._process_command(cmd, state)
                    conn.sendall((resp + "\r>").encode("ascii"))

    def _process_command(self, cmd: str, state: _ClientState) -> str:
        with self._lock:
            if cmd == "ATZ":
                self.virtual.set_bus("HS-CAN")
                state.tx_id = 0x7DF
                state.rx_id = 0x7E8
                state.caf_enabled = True
                state.responses_enabled = True
                state.stn_seg_tx = False
                state.reassembler.reset()
                return "ELM327 v2.3"
            if cmd == "STI":
                if not self.emulate_stn:
                    return "?"
                return f"STN2120 v5.6.5 (Openscan Standalone Sim: {self.profile.id})"
            if cmd == "STCSEGT1":
                if not self.emulate_stn:
                    return "?"
                state.stn_seg_tx = True
                return "OK"
            if cmd == "STCSEGT0":
                if not self.emulate_stn:
                    return "?"
                state.stn_seg_tx = False
                return "OK"
            if cmd in ("STP33", "ATSP6"):
                if cmd == "STP33" and not self.emulate_stn:
                    return "?"
                self.virtual.set_bus("HS-CAN")
                return "OK"
            if cmd in ("STP53", "ATSPB"):
                if cmd == "STP53" and not self.emulate_stn:
                    return "?"
                self.virtual.set_bus("MS-CAN")
                return "OK"
            if cmd.startswith("STPBR"):
                if not self.emulate_stn:
                    return "?"
                baud_str = cmd[5:].strip()
                if self.virtual.current_bus in ("MS-CAN", "HS2-CAN"):
                    if baud_str == "500000":
                        self.virtual.set_bus("HS2-CAN")
                    elif baud_str == "125000":
                        self.virtual.set_bus("MS-CAN")
                return "OK"
            if cmd == "ATCAF0":
                state.caf_enabled = False
                state.reassembler.reset()
                return "OK"
            if cmd == "ATCAF1":
                state.caf_enabled = True
                state.reassembler.reset()
                return "OK"
            if cmd == "ATR0":
                state.responses_enabled = False
                return "OK"
            if cmd == "ATR1":
                state.responses_enabled = True
                return "OK"
            if cmd.startswith("ATSH") and len(cmd) >= 7:
                state.tx_id = int(cmd[4:7], 16)
                state.rx_id = state.tx_id + 0x08
                state.reassembler.reset()
                return "OK"
            if cmd.startswith("ATCRA") and len(cmd) >= 8:
                state.rx_id = int(cmd[5:8], 16)
                return "OK"
            if cmd.startswith("AT"):
                return "OK"
            if cmd.startswith("ST"):
                return "OK" if self.emulate_stn else "?"

            try:
                payload = bytes.fromhex(cmd.replace(" ", ""))
            except ValueError:
                return "?"

            if not state.caf_enabled:
                completed, needs_fc = state.reassembler.feed(payload)
                if needs_fc:
                    fc = FlowControlFrame().to_bytes()
                    return f"{state.rx_id:03X}{fc.hex().upper()}"
                if completed is None:
                    return "" if not state.responses_enabled else "NO DATA"
                uds_req = completed
            else:
                if len(payload) > 7 and not (self.emulate_stn and state.stn_seg_tx):
                    return "DATA ERROR"
                uds_req = payload

            try:
                uds_resp = self.virtual.send_isotp(state.tx_id, state.rx_id, uds_req)
            except TimeoutError:
                return "NO DATA"

            if not state.responses_enabled:
                return ""

            frames = segment_isotp(uds_resp)
            lines = [f"{state.rx_id:03X}{frame.hex().upper()}" for frame in frames]
            return "\r".join(lines)
