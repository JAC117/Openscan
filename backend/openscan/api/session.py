"""Diagnostic session manager coordinating adapters, vehicle discovery, and domain services."""

from __future__ import annotations

import asyncio
from pathlib import Path
import threading
from typing import Any

from ..adapters.base import TransportAdapter
from ..adapters.elm327 import Elm327StnAdapter, detect_elm327_port, list_serial_ports
from ..adapters.socketcan import SocketCanAdapter, list_socketcan_interfaces
from ..asbuilt.backup import BackupManager
from ..database.ford_modules import DID_ASBUILT_MANIFEST, STANDARD_FORD_MODULES
from ..database.loader import (
    AsBuiltBlockDefinition,
    ModuleDefinition,
    VehicleDatabase,
    VehicleProfile,
)
from ..diagnostics.dtc import DtcDictionary
from ..diagnostics.pids import PidCatalog
from ..protocols.uds import (
    DID_PART_NUMBER,
    DID_STRATEGY,
    DID_VIN,
    UdsClient,
    UdsNegativeResponseError,
)
from .asbuilt_service import AsBuiltService
from .changelog import SessionChangeLog
from .diagnostics_service import DiagnosticsService
from .event_hub import SessionEventHub
from .models import (
    AdapterOption,
    AsBuiltPreviewResponse,
    AsBuiltWriteResponse,
    AutoDetectPortResponse,
    BackupMetadataOut,
    ConnectionStatus,
    DiscoveredModule,
    DtcClearResponse,
    DtcScanResponse,
    LiveDataSampleResponse,
    MasterBackupOut,
    MasterRestoreExecuteResponse,
    MasterRestorePreviewResponse,
    ModuleAsBuiltResponse,
    OperationProgressOut,
    ParseFileResponse,
    PidDefinitionOut,
    SaveChangeLogResponse,
    ScanResponse,
    ServiceProcedureOut,
    ServiceProcedureRunResponse,
    SessionChangeLogResponse,
    VehicleProfileSummary,
)


class DiagnosticSessionManager:
    """Stateful façade coordinating adapter lifecycle, module discovery, and diagnostic services."""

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

        # Lock-free connection status snapshot so GET /api/v1/connection never blocks on scans/backups
        self._status_lock = threading.Lock()
        self._status_snapshot = ConnectionStatus(connected=False, write_enabled=False)

        # Composed domain services
        self.events = SessionEventHub()
        self.changelog = SessionChangeLog()
        self.asbuilt = AsBuiltService(self)
        self.diagnostics = DiagnosticsService(self)

    # --- WebSocket / Progress Event Hub Delegation ---

    def set_event_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self.events.set_event_loop(loop)

    def get_progress(self) -> OperationProgressOut:
        return self.events.get_progress()

    def subscribe_progress(self) -> tuple[dict[str, Any], asyncio.Queue[dict[str, Any]]]:
        return self.events.subscribe_progress()

    def unsubscribe_progress(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self.events.unsubscribe_progress(queue)

    def subscribe_bus_monitor(self) -> tuple[list[dict[str, Any]], asyncio.Queue[dict[str, Any]]]:
        return self.events.subscribe_bus_monitor()

    def unsubscribe_bus_monitor(self, queue: asyncio.Queue[dict[str, Any]]) -> None:
        self.events.unsubscribe_bus_monitor(queue)

    def clear_bus_history(self) -> None:
        self.events.clear_bus_history()

    # --- Profiles & Adapter Discovery ---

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
        serial_ports = list_serial_ports()

        auto_option = AdapterOption(
            id="elm327:auto",
            adapter_type="elm327",
            label="Auto-Detect COM Port (ELM327 / STN)",
            description="Automatically probe all COM/USB serial ports & baud rates to find your OBD adapter",
            port="auto",
        )

        if serial_ports:
            options.append(auto_option)

        for port in serial_ports:
            options.append(
                AdapterOption(
                    id=f"elm327:{port['device']}",
                    adapter_type="elm327",
                    label=f"ELM327 / STN Serial ({port['device']} — {port['description']})",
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

        options.append(
            AdapterOption(
                id="elm327:tcp",
                adapter_type="elm327",
                label="ELM327 / STN Wi-Fi / TCP (socket://)",
                description="Connect to a Wi-Fi/TCP ELM327/STN adapter (e.g. socket://192.168.0.10:35000)",
                port="socket://127.0.0.1:35000",
            )
        )

        if not serial_ports:
            options.append(auto_option)
        return options

    def auto_detect_serial_port(self) -> AutoDetectPortResponse:
        """Actively probe all COM/tty ports to find a connected ELM327 / STN adapter."""
        self.events.update_progress(
            operation="detect_port",
            title="Auto-Detecting COM Port",
            detail="Scanning system COM / USB serial ports...",
            current=0,
            total=0,
        )
        try:
            def _on_probe(msg: str, idx: int, total: int) -> None:
                self.events.update_progress(
                    operation="detect_port",
                    title="Auto-Detecting COM Port",
                    detail=msg,
                    current=idx,
                    total=total,
                )

            result = detect_elm327_port(progress_cb=_on_probe)
            return AutoDetectPortResponse(
                found=bool(result["found"]),
                port=result.get("port"),
                baudrate=result.get("baudrate"),
                firmware=result.get("firmware"),
                is_stn=bool(result.get("is_stn")),
                description=str(result.get("description") or ""),
                adapters=self.list_adapters(),
            )
        finally:
            self.events.clear_progress()

    # --- Connection & Safety Mode Lifecycle ---

    def _refresh_status_snapshot(self) -> ConnectionStatus:
        with self._lock:
            if not self.adapter or not self.adapter.connected:
                snap = ConnectionStatus(connected=False, write_enabled=False)
            else:
                info = self.adapter.info()
                snap = ConnectionStatus(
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
            with self._status_lock:
                self._status_snapshot = snap
        return snap

    def status(self) -> ConnectionStatus:
        with self._status_lock:
            snap = self._status_snapshot
        adapter = self.adapter
        if snap.connected and adapter is not None:
            live_bus = adapter.current_bus
            if live_bus != snap.current_bus:
                return snap.model_copy(update={"current_bus": live_bus})
        return snap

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

            try:
                if adapter_type == "elm327":
                    resolved_port = (port or "").strip()
                    resolved_baud = baudrate
                    if not resolved_port or resolved_port.lower() == "auto":
                        self.events.update_progress(
                            operation="detect_port",
                            title="Auto-Detecting COM Port",
                            detail="Probing COM ports for ELM327 / STN adapter...",
                        )
                        detected = detect_elm327_port(
                            progress_cb=lambda msg, idx, total: self.events.update_progress(
                                operation="detect_port",
                                title="Auto-Detecting COM Port",
                                detail=msg,
                                current=idx,
                                total=total,
                            )
                        )
                        if not detected["found"] or not detected["port"]:
                            raise RuntimeError(
                                detected.get("description")
                                or "No ELM327 / STN adapter found on any COM port."
                            )
                        resolved_port = str(detected["port"])
                        resolved_baud = int(detected.get("baudrate") or baudrate)

                    self.events.update_progress(
                        operation="connect",
                        title="Connecting to Adapter",
                        detail=f"Initializing ELM327 / STN on {resolved_port} ({resolved_baud} bps)...",
                    )
                    adapter: TransportAdapter = Elm327StnAdapter(
                        port=resolved_port, baudrate=resolved_baud
                    )
                elif adapter_type == "socketcan":
                    self.events.update_progress(
                        operation="connect",
                        title="Connecting to SocketCAN",
                        detail=f"Opening Linux SocketCAN interface {channel or 'can0'}...",
                    )
                    adapter = SocketCanAdapter(channel=channel or "can0")
                else:
                    raise ValueError(f"Unsupported adapter_type: {adapter_type}")

                adapter.add_listener(self.events.on_bus_frame)
                adapter.connect()

                self.adapter = adapter
                self.uds = UdsClient(adapter)
                self.active_profile = profile
                self.write_enabled = False  # Always default to Read-Only Mode for safety
                self.vin = None
                self.discovered.clear()
                self._fully_probed_modules.clear()
                self.diagnostics.reset_caches()
                self.changelog.start_session()
                if profile is not None:
                    self.changelog.update_vehicle(vin=None, vehicle_name=profile.display_name)
                return self._refresh_status_snapshot()
            finally:
                self.events.clear_progress()

    def disconnect(self) -> ConnectionStatus:
        with self._lock:
            if self.adapter is not None:
                try:
                    self.adapter.remove_listener(self.events.on_bus_frame)
                    self.adapter.disconnect()
                finally:
                    self.adapter = None
                    self.uds = None
            self.active_profile = None
            self.vin = None
            self.write_enabled = False
            self.discovered.clear()
            self._fully_probed_modules.clear()
            self.diagnostics.reset_caches()
            return self._refresh_status_snapshot()

    def shutdown(self) -> None:
        """Release all WebSocket subscribers and disconnect adapter for clean process exit."""
        self.events.shutdown()
        self.disconnect()

    def set_write_enabled(self, enabled: bool) -> ConnectionStatus:
        with self._lock:
            if not self.adapter or not self.adapter.connected:
                raise RuntimeError("Connect to an adapter before changing Write Mode")
            self.write_enabled = enabled
            return self._refresh_status_snapshot()

    def _require_adapter(self) -> tuple[TransportAdapter, UdsClient]:
        with self._lock:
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
        info = adapter.info()
        fw = (info.get("firmware") or "").upper()
        name = (info.get("name") or "").upper()
        return adapter.adapter_type == "virtual" or "SIM" in fw or "VIRTUAL" in fw or "VIRTUAL" in name

    # --- Vehicle & Module Discovery ---

    def _probe_vin(self, adapter: TransportAdapter, uds: UdsClient) -> str | None:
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
                    data_length=0,
                    default_bytes=b"",
                    description=fallback_desc.get(upper, "As-Built Block"),
                )
            )
        return dynamic

    def _update_active_module_blocks(
        self, acronym: str, new_blocks: list[AsBuiltBlockDefinition]
    ) -> ModuleDefinition | None:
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
                vin_prefixes=self.active_profile.vin_prefixes,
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

    def scan_vehicle(self) -> ScanResponse:
        with self._lock:
            adapter, uds = self._require_adapter()
            self.discovered.clear()
            self._fully_probed_modules.clear()
            is_sim = self._is_simulator_adapter(adapter)

            self.events.update_progress(
                operation="scan",
                title="Scanning Vehicle Modules",
                detail="Reading Vehicle Identification Number (VIN 0xF190) on HS-CAN...",
                bus="HS-CAN",
            )
            try:
                detected_vin = self._probe_vin(adapter, uds)
                matched_profile = self.db.match_profile_by_vin(detected_vin) if detected_vin else None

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

                profile_buses = {m.bus for m in matched_profile.modules} if matched_profile else set()
                if "MS-CAN" in profile_buses and "HS2-CAN" not in profile_buses:
                    secondary_buses = ("MS-CAN", "HS2-CAN")
                else:
                    secondary_buses = ("HS2-CAN", "MS-CAN")

                active_modules: list[ModuleDefinition] = []
                found_tx_ids: set[int] = set()
                pins_3_11_found = False

                for bus_idx, bus in enumerate(("HS-CAN", *secondary_buses)):
                    if bus in ("HS2-CAN", "MS-CAN") and pins_3_11_found and not is_sim:
                        continue

                    remaining = [
                        mod for tx_id, mod in candidates_by_tx.items() if tx_id not in found_tx_ids
                    ]
                    if not remaining:
                        break

                    remaining.sort(key=lambda m: (0 if m.bus == bus else 1, m.tx_id))
                    adapter.set_bus(bus)
                    found_on_this_bus = 0

                    for idx_in_bus, mod in enumerate(remaining, start=1):
                        base_pct = 0 if bus_idx == 0 else 50
                        step_pct = base_pct + int(round((idx_in_bus / max(len(remaining), 1)) * 50))
                        self.events.update_progress(
                            operation="scan",
                            title="Scanning Vehicle Modules",
                            detail=f"Probing {mod.acronym} (0x{mod.tx_id:03X}) on {bus} — {len(active_modules)} found so far",
                            current=idx_in_bus,
                            total=len(remaining),
                            percent=min(99, step_pct),
                            module=mod.acronym,
                            bus=bus,
                            blocks_read=len(active_modules),
                        )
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
                                bus=bus,
                                tx_id=mod.tx_id,
                                rx_id=mod.rx_id,
                                part_number=part_str,
                                strategy=strat_str,
                                asbuilt_blocks=block_defs,
                                parameters=mod.parameters,
                            )
                            active_modules.append(resolved_mod)
                            self.discovered[resolved_mod.acronym] = DiscoveredModule(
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
                        except Exception:
                            continue

                    if bus in ("HS2-CAN", "MS-CAN") and found_on_this_bus > 0:
                        pins_3_11_found = True

                if matched_profile is None and detected_vin:
                    matched_profile = self.db.match_profile_by_vin(detected_vin)

                # Abort if the connection was replaced or dropped mid-scan so we
                # never publish results gathered against a stale adapter.
                if self.adapter is not adapter or not adapter.connected:
                    raise RuntimeError("Adapter disconnected during vehicle scan")

                # Never fabricate a profile's sample_vin as the live vehicle's VIN
                self.vin = detected_vin or "UNKNOWN"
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
                        vin_prefixes=matched_profile.vin_prefixes,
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
                self._refresh_status_snapshot()
                self.changelog.update_vehicle(
                    vin=self.vin,
                    vehicle_name=self.active_profile.display_name,
                )
                return ScanResponse(
                    vin=self.vin,
                    profile_id=self.active_profile.id,
                    vehicle_name=self.active_profile.display_name,
                    modules=list(self.discovered.values()),
                )
            finally:
                self.events.clear_progress()

    # --- As-Built & Backup Delegation ---

    def read_module_asbuilt(self, acronym: str) -> ModuleAsBuiltResponse:
        return self.asbuilt.read_module_asbuilt(acronym)

    def preview_module_write(
        self, acronym: str, proposed_hex_map: dict[str, str]
    ) -> AsBuiltPreviewResponse:
        return self.asbuilt.preview_module_write(acronym, proposed_hex_map)

    def write_module_asbuilt(
        self, acronym: str, proposed_hex_map: dict[str, str], *, reset_module: bool = True
    ) -> AsBuiltWriteResponse:
        return self.asbuilt.write_module_asbuilt(
            acronym, proposed_hex_map, reset_module=reset_module
        )

    def export_module_abt(self, acronym: str) -> tuple[str, str]:
        return self.asbuilt.export_module_abt(acronym)

    def parse_and_compare_file(
        self, filename: str, content: str, compare_module: str | None = None
    ) -> ParseFileResponse:
        return self.asbuilt.parse_and_compare_file(
            filename=filename, content=content, compare_module=compare_module
        )

    def list_backups(self, module_acronym: str | None = None) -> list[BackupMetadataOut]:
        return self.asbuilt.list_backups(module_acronym=module_acronym)

    def load_backup_blocks(self, backup_id: str) -> dict[str, str]:
        return self.asbuilt.load_backup_blocks(backup_id)

    def run_master_backup(self) -> MasterBackupOut:
        return self.asbuilt.run_master_backup()

    def list_master_backups(self) -> list[MasterBackupOut]:
        return self.asbuilt.list_master_backups()

    def download_master_backup_zip(self, master_id: str) -> tuple[str, bytes]:
        return self.asbuilt.download_master_backup_zip(master_id)

    def preview_master_restore(
        self,
        *,
        master_id: str | None = None,
        zip_base64: str | None = None,
        zip_filename: str | None = None,
    ) -> MasterRestorePreviewResponse:
        return self.asbuilt.preview_master_restore(
            master_id=master_id,
            zip_base64=zip_base64,
            zip_filename=zip_filename,
        )

    def execute_master_restore(
        self,
        *,
        master_id: str | None = None,
        zip_base64: str | None = None,
        zip_filename: str | None = None,
        mode: str = "full",
        modules: list[str] | None = None,
        reset_modules: bool = True,
    ) -> MasterRestoreExecuteResponse:
        return self.asbuilt.execute_master_restore(
            master_id=master_id,
            zip_base64=zip_base64,
            zip_filename=zip_filename,
            mode=mode,
            modules=modules,
            reset_modules=reset_modules,
        )

    # --- Phase 2 Diagnostics Delegation ---

    def scan_dtcs(self, module_acronym: str | None = None) -> DtcScanResponse:
        return self.diagnostics.scan_dtcs(module_acronym=module_acronym)

    def clear_dtcs(self, module_acronym: str | None = None) -> DtcClearResponse:
        return self.diagnostics.clear_dtcs(module_acronym=module_acronym)

    def list_live_pids(self) -> list[PidDefinitionOut]:
        return self.diagnostics.list_live_pids()

    def sample_live_data(
        self, pid_ids: list[str], *, report_progress: bool = False
    ) -> LiveDataSampleResponse:
        return self.diagnostics.sample_live_data(pid_ids, report_progress=report_progress)

    def scan_live_pids(self) -> LiveDataSampleResponse:
        return self.diagnostics.scan_live_pids()

    def list_service_procedures(self) -> list[ServiceProcedureOut]:
        return self.diagnostics.list_service_procedures()

    def run_service_procedure(self, procedure_id: str) -> ServiceProcedureRunResponse:
        return self.diagnostics.run_service_procedure(procedure_id)

    # --- Session Change Log ---

    def get_changelog(self) -> SessionChangeLogResponse:
        return self.changelog.snapshot()

    def save_changelog(self, *, notes: str = "", fmt: str = "txt") -> SaveChangeLogResponse:
        return self.changelog.save_to_disk(self.backups.root_dir, notes=notes, fmt=fmt)

    def clear_changelog(self) -> None:
        self.changelog.clear()
