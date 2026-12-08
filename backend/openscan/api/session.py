"""Diagnostic session manager coordinating adapters, UDS, As-Built, backups, and bus monitor."""

from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
import threading
from typing import Any

from ..adapters.base import BusFrameEvent, TransportAdapter
from ..adapters.elm327 import Elm327StnAdapter, list_serial_ports
from ..adapters.socketcan import SocketCanAdapter, list_socketcan_interfaces
from ..asbuilt.backup import (
    BackupManager,
    BackupMetadata,
    MasterBackupMetadata,
    MasterBackupModuleResult,
)
from ..asbuilt.bitfield import decode_parameter
from ..asbuilt.checksum import (
    calculate_checksum_for_label,
    format_hex_groups,
    parse_hex_string,
)
from ..asbuilt.formats import diff_asbuilt, parse_asbuilt_auto, serialize_abt
from ..database.ford_modules import DID_ASBUILT_MANIFEST, STANDARD_FORD_MODULES
from ..database.loader import (
    AsBuiltBlockDefinition,
    ModuleDefinition,
    VehicleDatabase,
    VehicleProfile,
)
from ..diagnostics.dtc import DtcDictionary
from ..diagnostics.pids import PidCatalog
from ..diagnostics.procedures import SERVICE_PROCEDURES, get_procedure
from ..protocols.uds import (
    DID_PART_NUMBER,
    DID_STRATEGY,
    DID_VIN,
    RESET_KEY_OFF_ON,
    SESSION_EXTENDED,
    UdsClient,
    UdsNegativeResponseError,
)
from .models import (
    AdapterOption,
    AffectedParameterDiff,
    AsBuiltBlockOut,
    AsBuiltPreviewResponse,
    AsBuiltWriteResponse,
    BackupMetadataOut,
    BlockDiffOut,
    ConnectionStatus,
    DecodedParameter,
    DiscoveredModule,
    DtcClearResponse,
    DtcRecordOut,
    DtcScanResponse,
    LiveDataPointOut,
    LiveDataSampleResponse,
    MasterBackupModuleResultOut,
    MasterBackupOut,
    ModuleAsBuiltResponse,
    ParameterOptionOut,
    ParsedBlockOut,
    ParseFileResponse,
    PidDefinitionOut,
    ReferenceParameterOut,
    ScanResponse,
    ServiceProcedureOut,
    ServiceProcedureRunResponse,
    VehicleProfileSummary,
)


class DiagnosticSessionManager:
    """Stateful orchestrator for an active Openscan diagnostic session."""

    def __init__(
        self,
        database: VehicleDatabase | None = None,
        backup_dir: Path | None = None,
    ) -> None:
        self.db = database or VehicleDatabase()
        self.dtc_dict = DtcDictionary(database_dir=self.db.database_dir)
        self.pid_catalog = PidCatalog(database_dir=self.db.database_dir)
        self.backups = BackupManager(root_dir=backup_dir)
        self.adapter: TransportAdapter | None = None
        self.uds: UdsClient | None = None
        self.active_profile: VehicleProfile | None = None
        self.vin: str | None = None
        self.write_enabled: bool = False
        self.discovered: dict[str, DiscoveredModule] = {}
        self._fully_probed_modules: set[str] = set()
        self._lock = threading.RLock()

        # Bus monitor ring buffer & async WebSocket subscribers
        self._frame_history: deque[dict[str, Any]] = deque(maxlen=250)
        self._ws_queues: set[asyncio.Queue[dict[str, Any]]] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def set_event_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def _on_bus_frame(self, event: BusFrameEvent) -> None:
        payload = asdict(event)
        self._frame_history.append(payload)
        if not self._ws_queues:
            return
        for queue in list(self._ws_queues):
            if self._loop and self._loop.is_running():
                self._loop.call_soon_threadsafe(self._enqueue_nowait, queue, payload)
            else:
                self._enqueue_nowait(queue, payload)

    @staticmethod
    def _enqueue_nowait(queue: asyncio.Queue[dict[str, Any]], item: dict[str, Any]) -> None:
        try:
            queue.put_nowait(item)
        except asyncio.QueueFull:
            pass

    def subscribe_bus_monitor(self) -> tuple[list[dict[str, Any]], asyncio.Queue[dict[str, Any]]]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=200)
        self._ws_queues.add(queue)
        return list(self._frame_history), queue

    def unsubscribe_bus_monitor(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self._ws_queues.discard(queue)

    def clear_bus_history(self) -> None:
        self._frame_history.clear()

    def list_profiles(self) -> list[VehicleProfileSummary]:
        return [
            VehicleProfileSummary(
                id=p.id,
                display_name=p.display_name,
                make=p.make,
                model=p.model,
                platform=p.platform,
                module_count=len(p.modules),
            )
            for p in self.db.list_profiles()
        ]

    def list_adapters(self) -> list[AdapterOption]:
        options: list[AdapterOption] = []

        for port in list_serial_ports():
            options.append(
                AdapterOption(
                    id=f"elm327:{port['device']}",
                    adapter_type="elm327",
                    label=f"ELM327 / STN Serial ({port['device']})",
                    description=port["description"],
                    port=port["device"],
                )
            )

        for iface in list_socketcan_interfaces():
            options.append(
                AdapterOption(
                    id=f"socketcan:{iface}",
                    adapter_type="socketcan",
                    label=f"Linux SocketCAN ({iface})",
                    description=f"Direct kernel CAN interface {iface}",
                    channel=iface,
                )
            )

        # Wi-Fi / TCP ELM327 (OBDLink MX Wi-Fi, Wi-Fi ELM327 dongles, or standalone TCP simulator)
        options.append(
            AdapterOption(
                id="elm327:tcp",
                adapter_type="elm327",
                label="ELM327 / STN Wi-Fi / TCP (socket://)",
                description="Connect to a Wi-Fi/TCP ELM327/STN adapter (e.g. socket://192.168.0.10:35000)",
                port="socket://127.0.0.1:35000",
            )
        )
        return options

    def status(self) -> ConnectionStatus:
        with self._lock:
            if not self.adapter or not self.adapter.connected:
                return ConnectionStatus(connected=False, write_enabled=False)
            info = self.adapter.info()
            return ConnectionStatus(
                connected=True,
                adapter_type=self.adapter.adapter_type,
                adapter_name=info.get("name"),
                firmware=info.get("firmware"),
                current_bus=self.adapter.current_bus,
                write_enabled=self.write_enabled,
                profile_id=self.active_profile.id if self.active_profile else None,
                vehicle_name=self.active_profile.display_name if self.active_profile else None,
                vin=self.vin,
            )

    def connect(
        self,
        *,
        adapter_type: str,
        profile_id: str | None = None,
        port: str | None = None,
        baudrate: int = 115200,
        channel: str | None = None,
    ) -> ConnectionStatus:
        with self._lock:
            self.disconnect()
            profile = self.db.get_profile(profile_id) if profile_id else None

            if adapter_type == "elm327":
                if not port:
                    raise ValueError("Serial port or socket:// URL is required for ELM327/STN adapter")
                adapter: TransportAdapter = Elm327StnAdapter(port=port, baudrate=baudrate)
            elif adapter_type == "socketcan":
                adapter = SocketCanAdapter(channel=channel or "can0")
            else:
                raise ValueError(f"Unsupported adapter_type: {adapter_type}")

            adapter.add_listener(self._on_bus_frame)
            adapter.connect()

            self.adapter = adapter
            self.uds = UdsClient(adapter)
            self.active_profile = profile
            # Always default to Read-Only Mode for safety!
            self.write_enabled = False
            self.vin = None
            self.discovered.clear()
            self._fully_probed_modules.clear()
            return self.status()

    def disconnect(self) -> ConnectionStatus:
        with self._lock:
            if self.adapter is not None:
                try:
                    self.adapter.remove_listener(self._on_bus_frame)
                    self.adapter.disconnect()
                finally:
                    self.adapter = None
                    self.uds = None
            self.active_profile = None
            self.vin = None
            self.write_enabled = False
            self.discovered.clear()
            self._fully_probed_modules.clear()
            return self.status()

    def set_write_enabled(self, enabled: bool) -> ConnectionStatus:
        with self._lock:
            if not self.adapter or not self.adapter.connected:
                raise RuntimeError("Connect to an adapter before changing Write Mode")
            self.write_enabled = enabled
            return self.status()

    def _require_adapter(self) -> tuple[TransportAdapter, UdsClient]:
        if not self.adapter or not self.adapter.connected or not self.uds:
            raise RuntimeError("No active adapter connection")
        return self.adapter, self.uds

    def _require_connected(self) -> tuple[TransportAdapter, UdsClient, VehicleProfile]:
        adapter, uds = self._require_adapter()
        if not self.active_profile:
            self.scan_vehicle()
        if not self.active_profile:
            raise RuntimeError("Could not identify connected vehicle")
        return adapter, uds, self.active_profile

    @staticmethod
    def _is_simulator_adapter(adapter: TransportAdapter) -> bool:
        """Detect whether the connected transport is the Openscan virtual/TCP simulator."""
        info = adapter.info()
        fw = (info.get("firmware") or "").upper()
        name = (info.get("name") or "").upper()
        return adapter.adapter_type == "virtual" or "SIM" in fw or "VIRTUAL" in fw or "VIRTUAL" in name

    def _probe_vin(self, adapter: TransportAdapter, uds: UdsClient) -> str | None:
        """Probe standard Ford HS-CAN modules (BCM, PCM, IPC, APIM) for DID 0xF190 (VIN)."""
        adapter.set_bus("HS-CAN")
        for tx_id, rx_id in ((0x726, 0x72E), (0x7E0, 0x7E8), (0x720, 0x728), (0x7D0, 0x7D8)):
            try:
                raw = uds.read_data_by_identifier(tx_id, rx_id, DID_VIN)
                candidate = raw.decode("ascii", errors="ignore").strip("\x00 ").upper()
                if len(candidate) >= 11:
                    return candidate
            except Exception:
                continue
        return None

    def _read_dynamic_block_defs(
        self, uds: UdsClient, tx_id: int, rx_id: int, fallback: list[AsBuiltBlockDefinition]
    ) -> list[AsBuiltBlockDefinition]:
        """Read optional paged As-Built block manifest (DID 0xF1F0+) if advertised by simulator ECU."""
        entries: list[str] = []
        for page in range(16):
            try:
                raw = uds.read_data_by_identifier(tx_id, rx_id, DID_ASBUILT_MANIFEST + page)
                text = raw.decode("ascii", errors="ignore").strip()
                if not text:
                    break
                entries.extend(part for part in text.split(",") if ":" in part)
            except Exception:
                break

        if not entries:
            return fallback

        fallback_desc = {b.block.upper(): b.description for b in fallback}
        dynamic: list[AsBuiltBlockDefinition] = []
        for entry in entries:
            lbl, did_hex = entry.split(":", 1)
            upper = lbl.strip().upper()
            dynamic.append(
                AsBuiltBlockDefinition(
                    block=upper,
                    did=int(did_hex.strip(), 16),
                    data_length=0,  # determined dynamically on live read
                    default_bytes=b"",
                    description=fallback_desc.get(upper, "As-Built Block"),
                )
            )
        return dynamic

    def scan_vehicle(self) -> ScanResponse:
        with self._lock:
            adapter, uds = self._require_adapter()
            self.discovered.clear()
            self._fully_probed_modules.clear()
            is_sim = self._is_simulator_adapter(adapter)

            # 1. Auto-detect VIN directly from the connected vehicle
            detected_vin = self._probe_vin(adapter, uds)
            matched_profile = self.db.match_profile_by_vin(detected_vin) if detected_vin else None

            # Build candidate module list: matched profile modules (if any) + all standard Ford CAN IDs
            candidates_by_tx: dict[int, ModuleDefinition] = {}
            if matched_profile is not None:
                for m in matched_profile.modules:
                    candidates_by_tx[m.tx_id] = m
            for tx_id, (acronym, full_name, bus_name) in STANDARD_FORD_MODULES.items():
                if tx_id not in candidates_by_tx:
                    candidates_by_tx[tx_id] = ModuleDefinition(
                        acronym=acronym,
                        name=full_name,
                        bus=bus_name,
                        tx_id=tx_id,
                        rx_id=tx_id + 0x08,
                        part_number="UNKNOWN",
                        strategy="UNKNOWN",
                        asbuilt_blocks=[],
                        parameters=[],
                    )

            # Choose pins 3 & 11 bus order: prefer MS-CAN first only if matched profile is explicitly MS-CAN,
            # otherwise prefer HS2-CAN (500 kbps on pins 3/11, used by 2018+ / Next-Gen Ford) before MS-CAN (125 kbps).
            profile_buses = {m.bus for m in matched_profile.modules} if matched_profile else set()
            if "MS-CAN" in profile_buses and "HS2-CAN" not in profile_buses:
                secondary_buses = ("MS-CAN", "HS2-CAN")
            else:
                secondary_buses = ("HS2-CAN", "MS-CAN")

            active_modules: list[ModuleDefinition] = []
            found_tx_ids: set[int] = set()
            pins_3_11_found = False

            # 2. Scan HS-CAN (pins 6/14, 500k), then pins 3/11 (HS2-CAN 500k and/or MS-CAN 125k).
            # Every unfound candidate is probed across buses because modern Fords move modules
            # (e.g. APIM, IPC, RCM, SCCM, TCU) from HS-CAN onto HS2-CAN.
            for bus in ("HS-CAN", *secondary_buses):
                if bus in ("HS2-CAN", "MS-CAN") and pins_3_11_found and not is_sim:
                    # Physical OBD pins 3 & 11 run at a single speed (500k HS2-CAN OR 125k MS-CAN)
                    continue

                remaining = [
                    mod for tx_id, mod in candidates_by_tx.items() if tx_id not in found_tx_ids
                ]
                if not remaining:
                    break

                # Prioritize modules expected on this bus first
                remaining.sort(key=lambda m: (0 if m.bus == bus else 1, m.tx_id))
                adapter.set_bus(bus)
                found_on_this_bus = 0

                for mod in remaining:
                    try:
                        part_str = mod.part_number
                        strat_str = mod.strategy
                        responded = False

                        try:
                            part_raw = uds.read_data_by_identifier(
                                mod.tx_id, mod.rx_id, DID_PART_NUMBER
                            )
                            part_str = (
                                part_raw.decode("ascii", errors="ignore").strip("\x00 ") or part_str
                            )
                            responded = True
                        except UdsNegativeResponseError:
                            # Module IS alive on the bus even if it doesn't support 0xF113
                            responded = True

                        try:
                            strat_raw = uds.read_data_by_identifier(
                                mod.tx_id, mod.rx_id, DID_STRATEGY
                            )
                            strat_str = (
                                strat_raw.decode("ascii", errors="ignore").strip("\x00 ")
                                or strat_str
                            )
                            responded = True
                        except UdsNegativeResponseError:
                            responded = True
                        except TimeoutError:
                            if not responded:
                                raise

                        if not responded:
                            continue

                        found_tx_ids.add(mod.tx_id)
                        found_on_this_bus += 1

                        if detected_vin is None:
                            try:
                                vin_raw = uds.read_data_by_identifier(mod.tx_id, mod.rx_id, DID_VIN)
                                cand = vin_raw.decode("ascii", errors="ignore").strip("\x00 ").upper()
                                if len(cand) >= 11:
                                    detected_vin = cand
                            except Exception:
                                pass

                        block_defs = (
                            self._read_dynamic_block_defs(
                                uds, mod.tx_id, mod.rx_id, mod.asbuilt_blocks
                            )
                            if is_sim
                            else mod.asbuilt_blocks
                        )
                        resolved_mod = ModuleDefinition(
                            acronym=mod.acronym,
                            name=mod.name,
                            bus=bus,  # Record the actual CAN bus where this ECU responded
                            tx_id=mod.tx_id,
                            rx_id=mod.rx_id,
                            part_number=part_str,
                            strategy=strat_str,
                            asbuilt_blocks=block_defs,
                            parameters=mod.parameters,
                        )
                        active_modules.append(resolved_mod)
                        disc = DiscoveredModule(
                            acronym=resolved_mod.acronym,
                            name=resolved_mod.name,
                            bus=resolved_mod.bus,
                            tx_id=f"0x{resolved_mod.tx_id:03X}",
                            rx_id=f"0x{resolved_mod.rx_id:03X}",
                            part_number=part_str,
                            strategy=strat_str,
                            block_count=len(resolved_mod.asbuilt_blocks),
                            parameter_count=len(resolved_mod.parameters),
                        )
                        self.discovered[resolved_mod.acronym] = disc
                    except Exception:
                        continue

                if bus in ("HS2-CAN", "MS-CAN") and found_on_this_bus > 0:
                    pins_3_11_found = True

            if matched_profile is None and detected_vin:
                matched_profile = self.db.match_profile_by_vin(detected_vin)

            self.vin = detected_vin or (matched_profile.sample_vin if matched_profile else "UNKNOWN")
            if matched_profile is not None:
                self.active_profile = VehicleProfile(
                    id=matched_profile.id,
                    make=matched_profile.make,
                    model=matched_profile.model,
                    years=matched_profile.years,
                    platform=matched_profile.platform,
                    sample_vin=self.vin,
                    description=matched_profile.description,
                    modules=active_modules,
                )
            else:
                self.active_profile = VehicleProfile(
                    id="detected_vehicle",
                    make="Ford / Mazda",
                    model=f"Detected Vehicle ({self.vin})" if self.vin != "UNKNOWN" else "Blank Vehicle",
                    years=[2026],
                    platform="CAN",
                    sample_vin=self.vin,
                    description="Auto-detected CAN vehicle",
                    modules=active_modules,
                )
            return ScanResponse(
                vin=self.vin,
                profile_id=self.active_profile.id,
                vehicle_name=self.active_profile.display_name,
                modules=list(self.discovered.values()),
            )

    @staticmethod
    def _split_did_into_lines(
        tx_id: int, did: int, raw: bytes, defined_lines: list[AsBuiltBlockDefinition]
    ) -> list[tuple[AsBuiltBlockDefinition, bytes]]:
        """Split a raw Ford As-Built DID payload into standard <=5-byte As-Built lines."""
        # If explicit line definitions exist and sum cleanly to len(raw), map directly
        if defined_lines:
            if len(defined_lines) == 1 and len(raw) <= 5:
                return [(defined_lines[0], raw)]
            expected_total = sum(
                b.data_length if b.data_length > 0 else 5 for b in defined_lines
            )
            if len(defined_lines) > 1 and expected_total == len(raw):
                out: list[tuple[AsBuiltBlockDefinition, bytes]] = []
                offset = 0
                for b in defined_lines:
                    ln = b.data_length if b.data_length > 0 else 5
                    out.append((b, raw[offset : offset + ln]))
                    offset += ln
                return out

        # Standard Ford 5-byte chunking: DID 0xDE00 -> Block 01, 0xDE01 -> Block 02, etc.
        if 0xDE00 <= did <= 0xDEFF:
            block_num = (did - 0xDE00) + 1
            block_str = f"{block_num:02d}"
        elif defined_lines:
            parts = defined_lines[0].block.split("-")
            block_str = parts[1] if len(parts) == 3 else f"{did & 0xFF:02X}"
        else:
            block_str = f"{did & 0xFF:02X}"

        desc_by_label = {b.block.upper(): b.description for b in defined_lines}
        result: list[tuple[AsBuiltBlockDefinition, bytes]] = []
        if not raw:
            return result
        for line_idx, offset in enumerate(range(0, len(raw), 5), start=1):
            chunk = raw[offset : offset + 5]
            label = f"{tx_id:03X}-{block_str}-{line_idx:02d}"
            blk_def = AsBuiltBlockDefinition(
                block=label,
                did=did,
                data_length=len(chunk),
                default_bytes=chunk,
                description=desc_by_label.get(label, f"As-Built Block {block_str}"),
            )
            result.append((blk_def, chunk))
        return result

    def _update_active_module_blocks(
        self, acronym: str, new_blocks: list[AsBuiltBlockDefinition]
    ) -> ModuleDefinition | None:
        """Cache live-discovered As-Built block layout onto the active profile module."""
        if not self.active_profile:
            return None
        updated_modules: list[ModuleDefinition] = []
        target: ModuleDefinition | None = None
        for m in self.active_profile.modules:
            if m.acronym.upper() == acronym.upper():
                target = ModuleDefinition(
                    acronym=m.acronym,
                    name=m.name,
                    bus=m.bus,
                    tx_id=m.tx_id,
                    rx_id=m.rx_id,
                    part_number=m.part_number,
                    strategy=m.strategy,
                    asbuilt_blocks=new_blocks,
                    parameters=m.parameters,
                )
                updated_modules.append(target)
            else:
                updated_modules.append(m)
        if target is not None:
            self.active_profile = VehicleProfile(
                id=self.active_profile.id,
                make=self.active_profile.make,
                model=self.active_profile.model,
                years=self.active_profile.years,
                platform=self.active_profile.platform,
                sample_vin=self.active_profile.sample_vin,
                description=self.active_profile.description,
                modules=updated_modules,
            )
            if target.acronym in self.discovered:
                d = self.discovered[target.acronym]
                self.discovered[target.acronym] = DiscoveredModule(
                    acronym=d.acronym,
                    name=d.name,
                    bus=d.bus,
                    tx_id=d.tx_id,
                    rx_id=d.rx_id,
                    part_number=d.part_number,
                    strategy=d.strategy,
                    block_count=len(new_blocks),
                    parameter_count=d.parameter_count,
                )
        return target

    def _probe_standard_ford_dids(
        self,
        uds: UdsClient,
        mod: ModuleDefinition,
        already_read: dict[int, bytes] | None = None,
    ) -> dict[int, bytes]:
        """Auto-discover all live Ford As-Built DIDs (0xDE00..0xDE7F and 0xDEA0..0xDEAF) on real ECUs."""
        known = already_read or {}
        found_raw: dict[int, bytes] = {}
        ranges = (
            range(0xDE00, 0xDE80),  # Standard Blocks 1..128
            range(0xDEA0, 0xDEB0),  # AWD / TCM Blocks 161..176
        )
        for did_range in ranges:
            consecutive_misses = 0
            found_in_range = False
            for did in did_range:
                if did in known:
                    found_raw[did] = known[did]
                    consecutive_misses = 0
                    found_in_range = True
                    continue
                try:
                    raw = uds.read_data_by_identifier(mod.tx_id, mod.rx_id, did)
                    found_raw[did] = raw
                    consecutive_misses = 0
                    found_in_range = True
                except UdsNegativeResponseError:
                    consecutive_misses += 1
                    # Stop quickly if the start of a range isn't supported, or after 4 misses post-hit
                    if (not found_in_range and consecutive_misses >= 3) or (
                        found_in_range and consecutive_misses >= 4
                    ):
                        break
                except TimeoutError:
                    break
        return found_raw

    def _read_module_live_blocks(self, mod: ModuleDefinition) -> dict[str, bytes]:
        with self._lock:
            adapter, uds, _ = self._require_connected()
            adapter.set_bus(mod.bus)
            is_sim = self._is_simulator_adapter(adapter)
            mod_key = mod.acronym.upper()

            # Group configured blocks by unique DID so multi-line DIDs are read once
            by_did: dict[int, list[AsBuiltBlockDefinition]] = {}
            for blk in mod.asbuilt_blocks:
                by_did.setdefault(blk.did, []).append(blk)

            raw_by_did: dict[int, bytes] = {}
            for did in by_did:
                try:
                    raw_by_did[did] = uds.read_data_by_identifier(mod.tx_id, mod.rx_id, did)
                except UdsNegativeResponseError:
                    # Skip DIDs unsupported on this vehicle trim/calibration (e.g. NRC 0x31)
                    continue

            # Sweep all standard Ford 0xDE00+ / 0xDEA0+ DIDs if:
            # - no starter DIDs succeeded (or module had none), OR
            # - connected to a real vehicle ECU that hasn't been fully probed yet this session
            should_probe = (not raw_by_did) or (not is_sim and mod_key not in self._fully_probed_modules)
            if should_probe:
                probed_raw = self._probe_standard_ford_dids(uds, mod, already_read=raw_by_did)
                raw_by_did.update(probed_raw)
                self._fully_probed_modules.add(mod_key)

            # Build ordered As-Built lines, preserving configured YAML descriptions where available
            live: dict[str, bytes] = {}
            resolved_defs: list[AsBuiltBlockDefinition] = []
            for did in sorted(raw_by_did.keys()):
                raw = raw_by_did[did]
                blk_list = by_did.get(did, [])
                for blk_def, chunk in self._split_did_into_lines(mod.tx_id, did, raw, blk_list):
                    resolved_defs.append(blk_def)
                    live[blk_def.block] = chunk

            if resolved_defs and [b.block for b in resolved_defs] != [
                b.block for b in mod.asbuilt_blocks
            ]:
                self._update_active_module_blocks(mod.acronym, resolved_defs)

            return live

    @staticmethod
    def _decode_parameters(
        mod: ModuleDefinition, block_map: dict[str, bytes]
    ) -> list[DecodedParameter]:
        decoded: list[DecodedParameter] = []
        for param in mod.parameters:
            blk_bytes = block_map.get(param.block)
            if blk_bytes is None or param.byte_index >= len(blk_bytes):
                continue
            val = decode_parameter(blk_bytes, param.byte_index, param.mask)
            matched_label = f"Custom (0x{val:X})"
            for opt in param.options:
                if opt.value == val:
                    matched_label = opt.label
                    break
            decoded.append(
                DecodedParameter(
                    id=param.id,
                    name=param.name,
                    category=param.category,
                    block=param.block,
                    byte_index=param.byte_index,
                    mask=param.mask,
                    mask_hex=f"0x{param.mask:02X}",
                    risk=param.risk,
                    description=param.description,
                    current_value=val,
                    current_label=matched_label,
                    options=[ParameterOptionOut(label=o.label, value=o.value) for o in param.options],
                )
            )
        return decoded

    def read_module_asbuilt(self, acronym: str) -> ModuleAsBuiltResponse:
        with self._lock:
            _, _, profile = self._require_connected()
            mod = profile.get_module(acronym)
            if mod is None:
                raise KeyError(f"Module {acronym} not found in profile {profile.id}")

            live_blocks = self._read_module_live_blocks(mod)
            # Re-fetch mod in case _read_module_live_blocks cached newly discovered blocks
            mod = self.active_profile.get_module(acronym) or mod
            disc = self.discovered.get(mod.acronym)

            blocks_out: list[AsBuiltBlockOut] = []
            for blk in mod.asbuilt_blocks:
                data = live_blocks.get(blk.block)
                if data is None:
                    continue
                cs = calculate_checksum_for_label(blk.block, data)
                blocks_out.append(
                    AsBuiltBlockOut(
                        block=blk.block,
                        did=f"0x{blk.did:04X}",
                        data_length=len(data),
                        data_hex=data.hex().upper(),
                        checksum=f"{cs:02X}",
                        groups=format_hex_groups(data + bytes([cs])),
                        checksum_valid=True,
                        description=blk.description,
                    )
                )

            ref_params = [
                ReferenceParameterOut(name=r["name"], reference_value=r["reference_value"])
                for r in self.db.load_reference_parameters(profile.id, mod.acronym)
            ]

            return ModuleAsBuiltResponse(
                acronym=mod.acronym,
                name=mod.name,
                bus=mod.bus,
                tx_id=f"0x{mod.tx_id:03X}",
                part_number=disc.part_number if disc else mod.part_number,
                strategy=disc.strategy if disc else mod.strategy,
                blocks=blocks_out,
                parameters=self._decode_parameters(mod, live_blocks),
                reference_parameters=ref_params,
            )

    def _parse_proposed_blocks(
        self, mod: ModuleDefinition, proposed_hex_map: dict[str, str]
    ) -> dict[str, bytes]:
        parsed: dict[str, bytes] = {}
        for label, hex_val in proposed_hex_map.items():
            upper = label.upper()
            blk_def = mod.get_block(upper)
            if blk_def is None:
                raise ValueError(f"Unknown block {upper} for module {mod.acronym}")
            raw = parse_hex_string(hex_val)
            if blk_def.data_length > 0 and len(raw) != blk_def.data_length:
                raise ValueError(
                    f"Block {upper} requires {blk_def.data_length} data bytes, got {len(raw)}"
                )
            parsed[upper] = raw
        return parsed

    def preview_module_write(
        self, acronym: str, proposed_hex_map: dict[str, str]
    ) -> AsBuiltPreviewResponse:
        with self._lock:
            _, _, profile = self._require_connected()
            mod = profile.get_module(acronym)
            if mod is None:
                raise KeyError(f"Module {acronym} not found")

            live = self._read_module_live_blocks(mod)
            mod = self.active_profile.get_module(acronym) or mod
            proposed = {**live, **self._parse_proposed_blocks(mod, proposed_hex_map)}
            diffs = diff_asbuilt(live, proposed)

            old_params = {p.id: p for p in self._decode_parameters(mod, live)}
            new_params = {p.id: p for p in self._decode_parameters(mod, proposed)}
            affected: list[AffectedParameterDiff] = []
            for pid, old_p in old_params.items():
                new_p = new_params[pid]
                if old_p.current_value != new_p.current_value:
                    affected.append(
                        AffectedParameterDiff(
                            id=pid,
                            name=old_p.name,
                            block=old_p.block,
                            old_label=old_p.current_label,
                            new_label=new_p.current_label,
                            risk=old_p.risk,
                        )
                    )

            return AsBuiltPreviewResponse(
                acronym=mod.acronym,
                has_changes=len(diffs) > 0,
                block_diffs=[BlockDiffOut(**asdict(d)) for d in diffs],
                affected_parameters=affected,
            )

    def write_module_asbuilt(
        self, acronym: str, proposed_hex_map: dict[str, str], *, reset_module: bool = True
    ) -> AsBuiltWriteResponse:
        with self._lock:
            adapter, uds, profile = self._require_connected()
            if not self.write_enabled:
                raise PermissionError(
                    "ECU Write blocked: Openscan is currently in Read-Only Mode. "
                    "Explicitly unlock Write Mode before committing changes."
                )

            mod = profile.get_module(acronym)
            if mod is None:
                raise KeyError(f"Module {acronym} not found")

            live = self._read_module_live_blocks(mod)
            mod = self.active_profile.get_module(acronym) or mod
            parsed_updates = self._parse_proposed_blocks(mod, proposed_hex_map)
            changed_blocks = {
                label: data for label, data in parsed_updates.items() if live.get(label) != data
            }
            if not changed_blocks:
                raise ValueError("No As-Built changes detected to write")

            # 1. Mandatory automatic pre-write .abt backup
            vin = self.vin or profile.sample_vin
            backup_meta: BackupMetadata = self.backups.save_backup(
                vin=vin,
                module_acronym=mod.acronym,
                blocks=live,
                reason="pre-write-auto",
            )

            # 2. Group changed lines by DID and reassemble complete DID payloads
            merged = {**live, **changed_blocks}
            dids_to_write: dict[int, bytes] = {}
            by_did: dict[int, list[AsBuiltBlockDefinition]] = {}
            for blk in mod.asbuilt_blocks:
                by_did.setdefault(blk.did, []).append(blk)

            for label in sorted(changed_blocks.keys()):
                blk_def = mod.get_block(label)
                assert blk_def is not None
                if blk_def.did not in dids_to_write:
                    full_payload = b"".join(
                        merged[b.block] for b in by_did[blk_def.did] if b.block in merged
                    )
                    dids_to_write[blk_def.did] = full_payload

            # 3. Switch bus, enter Extended Diagnostic Session (0x10 0x03), write DIDs (0x2E)
            adapter.set_bus(mod.bus)
            uds.diagnostic_session_control(mod.tx_id, mod.rx_id, SESSION_EXTENDED)

            for did, full_payload in dids_to_write.items():
                uds.write_data_by_identifier(mod.tx_id, mod.rx_id, did, full_payload)

            written_labels = sorted(changed_blocks.keys())

            # 4. Verify readback before reset
            verified = True
            for did, expected_payload in dids_to_write.items():
                readback = uds.read_data_by_identifier(mod.tx_id, mod.rx_id, did)
                if readback != expected_payload:
                    verified = False

            # 5. Optional ECU Key Off/On Reset (0x11 0x02)
            did_reset = False
            if reset_module:
                uds.ecu_reset(mod.tx_id, mod.rx_id, RESET_KEY_OFF_ON)
                did_reset = True

            updated = self.read_module_asbuilt(mod.acronym)
            return AsBuiltWriteResponse(
                acronym=mod.acronym,
                written_blocks=written_labels,
                verified=verified,
                module_reset=did_reset,
                backup=BackupMetadataOut(
                    backup_id=backup_meta.backup_id,
                    vin=backup_meta.vin,
                    module_acronym=backup_meta.module_acronym,
                    timestamp=backup_meta.timestamp,
                    filename=backup_meta.filename,
                    reason=backup_meta.reason,
                    block_count=backup_meta.block_count,
                ),
                updated_module=updated,
            )

    def export_module_abt(self, acronym: str) -> tuple[str, str]:
        with self._lock:
            _, _, profile = self._require_connected()
            mod = profile.get_module(acronym)
            if mod is None:
                raise KeyError(f"Module {acronym} not found")
            live = self._read_module_live_blocks(mod)
            vin = self.vin or profile.sample_vin
            content = serialize_abt(live, vin=vin, module_acronym=mod.acronym)
            filename = f"{vin}_{mod.acronym}.abt"
            return filename, content

    def parse_and_compare_file(
        self, filename: str, content: str, compare_module: str | None = None
    ) -> ParseFileResponse:
        parsed = parse_asbuilt_auto(content, filename=filename)
        blocks_out = [
            ParsedBlockOut(
                label=b.label,
                data_hex=b.data.hex().upper(),
                checksum=f"{b.checksum:02X}",
                expected_checksum=f"{b.expected_checksum:02X}",
                checksum_valid=b.checksum_valid,
                groups=b.groups,
            )
            for b in parsed.blocks
        ]

        diffs_out: list[BlockDiffOut] = []
        if compare_module:
            with self._lock:
                if self.adapter and self.adapter.connected and self.active_profile:
                    mod = self.active_profile.get_module(compare_module)
                    if mod is not None:
                        live = self._read_module_live_blocks(mod)
                        target = {b.label: b.data for b in parsed.blocks}
                        diffs = diff_asbuilt(live, target)
                        diffs_out = [BlockDiffOut(**asdict(d)) for d in diffs]

        return ParseFileResponse(
            file_format=parsed.file_format,
            vin=parsed.vin,
            blocks=blocks_out,
            diffs=diffs_out,
        )

    def list_backups(self, module_acronym: str | None = None) -> list[BackupMetadataOut]:
        items = self.backups.list_backups(vin=self.vin, module_acronym=module_acronym)
        return [
            BackupMetadataOut(
                backup_id=b.backup_id,
                vin=b.vin,
                module_acronym=b.module_acronym,
                timestamp=b.timestamp,
                filename=b.filename,
                reason=b.reason,
                block_count=b.block_count,
            )
            for b in items
        ]

    def load_backup_blocks(self, backup_id: str) -> dict[str, str]:
        parsed = self.backups.load_backup(backup_id)
        return {b.label: b.data.hex().upper() for b in parsed.blocks}

    # --- Phase 2: DTC Diagnostics, Mode 22 Live Data & Service Procedures ---

    def scan_dtcs(self, module_acronym: str | None = None) -> DtcScanResponse:
        with self._lock:
            adapter, uds, profile = self._require_connected()
            target_modules = (
                [m for m in profile.modules if m.acronym.upper() == module_acronym.upper()]
                if module_acronym
                else list(profile.modules)
            )
            if module_acronym and not target_modules:
                raise KeyError(f"Module {module_acronym} not found in profile {profile.id}")

            scanned: list[str] = []
            all_dtcs: list[DtcRecordOut] = []
            for bus in ("HS-CAN", "HS2-CAN", "MS-CAN"):
                bus_mods = [m for m in target_modules if m.bus == bus]
                if not bus_mods:
                    continue
                adapter.set_bus(bus)
                for mod in bus_mods:
                    try:
                        raw_records = uds.read_dtc_by_status_mask(mod.tx_id, mod.rx_id, 0xFF)
                        scanned.append(mod.acronym)
                        decoded = self.dtc_dict.decode_uds_0x59_02(mod.acronym, raw_records)
                        all_dtcs.extend(DtcRecordOut(**asdict(d)) for d in decoded)
                    except Exception:
                        continue

            return DtcScanResponse(
                scanned_modules=scanned,
                total_count=len(all_dtcs),
                dtcs=all_dtcs,
            )

    def clear_dtcs(self, module_acronym: str | None = None) -> DtcClearResponse:
        with self._lock:
            adapter, uds, profile = self._require_connected()
            target_modules = (
                [m for m in profile.modules if m.acronym.upper() == module_acronym.upper()]
                if module_acronym
                else list(profile.modules)
            )
            if module_acronym and not target_modules:
                raise KeyError(f"Module {module_acronym} not found in profile {profile.id}")

            cleared: list[str] = []
            for bus in ("HS-CAN", "HS2-CAN", "MS-CAN"):
                bus_mods = [m for m in target_modules if m.bus == bus]
                if not bus_mods:
                    continue
                adapter.set_bus(bus)
                for mod in bus_mods:
                    try:
                        uds.clear_diagnostic_information(mod.tx_id, mod.rx_id, 0xFFFFFF)
                        cleared.append(mod.acronym)
                    except Exception:
                        continue

            rescan = self.scan_dtcs(module_acronym=module_acronym)
            return DtcClearResponse(cleared_modules=cleared, remaining_dtcs=rescan.dtcs)

    def list_live_pids(self) -> list[PidDefinitionOut]:
        with self._lock:
            _, _, profile = self._require_connected()
            avail_modules = {m.acronym for m in profile.modules}
            pids = self.pid_catalog.list_pids(available_modules=avail_modules)
            return [
                PidDefinitionOut(
                    id=p.id,
                    name=p.name,
                    module=p.module,
                    did=f"0x{p.did:04X}",
                    unit=p.unit,
                    min_value=p.min_value,
                    max_value=p.max_value,
                    color=p.color,
                    description=p.description,
                )
                for p in pids
            ]

    def sample_live_data(self, pid_ids: list[str]) -> LiveDataSampleResponse:
        with self._lock:
            adapter, uds, profile = self._require_connected()
            now = datetime.now(timezone.utc)
            points: list[LiveDataPointOut] = []

            for pid_id in pid_ids:
                pid = self.pid_catalog.get_pid(pid_id)
                mod = profile.get_module(pid.module)
                if mod is None:
                    continue
                adapter.set_bus(mod.bus)
                raw = uds.read_data_by_identifier(mod.tx_id, mod.rx_id, pid.did)
                val = pid.decode_bytes(raw)
                points.append(
                    LiveDataPointOut(
                        pid_id=pid.id,
                        module=mod.acronym,
                        value=val,
                        unit=pid.unit,
                        raw_hex=raw.hex().upper(),
                    )
                )

            return LiveDataSampleResponse(
                timestamp=now.strftime("%H:%M:%S.%f")[:-3],
                epoch_ms=int(now.timestamp() * 1000),
                points=points,
            )

    def list_service_procedures(self) -> list[ServiceProcedureOut]:
        with self._lock:
            _, _, profile = self._require_connected()
            avail_modules = {m.acronym for m in profile.modules}
            return [
                ServiceProcedureOut(
                    id=p.id,
                    name=p.name,
                    module=p.module,
                    kind=p.kind,
                    risk=p.risk,
                    requires_write_mode=p.requires_write_mode,
                    description=p.description,
                )
                for p in SERVICE_PROCEDURES
                if p.module in avail_modules
            ]

    def run_service_procedure(self, procedure_id: str) -> ServiceProcedureRunResponse:
        with self._lock:
            adapter, uds, profile = self._require_connected()
            proc = get_procedure(procedure_id)
            if proc.requires_write_mode and not self.write_enabled:
                raise PermissionError(
                    f"Procedure '{proc.name}' requires Write Mode to be unlocked in the top bar."
                )

            mod = profile.get_module(proc.module)
            if mod is None:
                raise KeyError(f"Module {proc.module} not present in vehicle profile {profile.id}")

            adapter.set_bus(mod.bus)
            if proc.kind == "reset":
                resp = uds.ecu_reset(mod.tx_id, mod.rx_id, proc.reset_type or RESET_KEY_OFF_ON)
                return ServiceProcedureRunResponse(
                    procedure_id=proc.id,
                    name=proc.name,
                    module=mod.acronym,
                    status="passed",
                    detail=f"{mod.acronym} completed UDS ECUReset (0x11 0x{(proc.reset_type or RESET_KEY_OFF_ON):02X}) cleanly.",
                    raw_response_hex=resp.hex().upper(),
                )

            # RoutineControl (0x31 0x01 <RID>)
            assert proc.routine_id is not None
            if proc.requires_write_mode:
                uds.diagnostic_session_control(mod.tx_id, mod.rx_id, SESSION_EXTENDED)
            resp = uds.routine_control(mod.tx_id, mod.rx_id, proc.routine_id, sub_function=0x01)

            if proc.routine_id == 0x0202 and len(resp) >= 2 and resp[0] == 0x01:
                dtc_count = resp[1]
                return ServiceProcedureRunResponse(
                    procedure_id=proc.id,
                    name=proc.name,
                    module=mod.acronym,
                    status="completed_with_warnings",
                    detail=f"{mod.acronym} self-test finished with {dtc_count} DTC(s) present in fault memory.",
                    raw_response_hex=resp.hex().upper(),
                )

            return ServiceProcedureRunResponse(
                procedure_id=proc.id,
                name=proc.name,
                module=mod.acronym,
                status="passed",
                detail=f"{proc.name} completed successfully on {mod.acronym} (RID 0x{proc.routine_id:04X}).",
                raw_response_hex=resp.hex().upper(),
            )

    # --- Automatic Full-Vehicle Master Backup ---

    @staticmethod
    def _master_to_out(meta: MasterBackupMetadata) -> MasterBackupOut:
        return MasterBackupOut(
            master_id=meta.master_id,
            vin=meta.vin,
            vehicle_name=meta.vehicle_name,
            timestamp=meta.timestamp,
            zip_filename=meta.zip_filename,
            module_count=meta.module_count,
            total_blocks=meta.total_blocks,
            modules=[
                MasterBackupModuleResultOut(
                    acronym=m.acronym,
                    name=m.name,
                    bus=m.bus,
                    status=m.status,
                    block_count=m.block_count,
                    filename=m.filename,
                    error=m.error,
                )
                for m in meta.modules
            ],
        )

    def run_master_backup(self) -> MasterBackupOut:
        """Systematically scan all discovered HS-CAN, HS2-CAN & MS-CAN modules and save every .abt + ZIP archive."""
        with self._lock:
            adapter, uds, profile = self._require_connected()
            if not self.discovered:
                self.scan_vehicle()
                assert self.active_profile is not None
                profile = self.active_profile

            target_modules = (
                [m for m in profile.modules if m.acronym in self.discovered]
                if self.discovered
                else list(profile.modules)
            )

            vin = self.vin or profile.sample_vin
            payloads: list[tuple[MasterBackupModuleResult, dict[str, bytes] | None]] = []

            for bus in ("HS-CAN", "HS2-CAN", "MS-CAN"):
                bus_mods = [m for m in target_modules if m.bus == bus]
                if not bus_mods:
                    continue
                adapter.set_bus(bus)
                for mod in bus_mods:
                    try:
                        blocks = self._read_module_live_blocks(mod)
                        if not blocks:
                            payloads.append(
                                (
                                    MasterBackupModuleResult(
                                        acronym=mod.acronym,
                                        name=mod.name,
                                        bus=mod.bus,
                                        status="skipped",
                                        block_count=0,
                                        filename=None,
                                        error="No As-Built configuration DIDs on this module",
                                    ),
                                    None,
                                )
                            )
                            continue
                        payloads.append(
                            (
                                MasterBackupModuleResult(
                                    acronym=mod.acronym,
                                    name=mod.name,
                                    bus=mod.bus,
                                    status="saved",
                                    block_count=len(blocks),
                                    filename=None,
                                ),
                                blocks,
                            )
                        )
                    except Exception as exc:
                        payloads.append(
                            (
                                MasterBackupModuleResult(
                                    acronym=mod.acronym,
                                    name=mod.name,
                                    bus=mod.bus,
                                    status="error",
                                    block_count=0,
                                    filename=None,
                                    error=str(exc),
                                ),
                                None,
                            )
                        )

            meta = self.backups.save_master_backup(
                vin=vin,
                vehicle_name=profile.display_name,
                module_payloads=payloads,
            )
            return self._master_to_out(meta)

    def list_master_backups(self) -> list[MasterBackupOut]:
        items = self.backups.list_master_backups(vin=self.vin)
        return [self._master_to_out(m) for m in items]

    def download_master_backup_zip(self, master_id: str) -> tuple[str, bytes]:
        return self.backups.get_master_backup_zip(master_id)


