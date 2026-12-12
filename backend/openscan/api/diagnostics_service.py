"""Phase 2 diagnostics service: DTC scanning/clearing, Mode 22/01 live data, and service procedures."""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from ..database.loader import ModuleDefinition
from ..diagnostics.procedures import SERVICE_PROCEDURES, get_procedure
from ..protocols.uds import (
    RESET_KEY_OFF_ON,
    SESSION_EXTENDED,
    UdsNegativeResponseError,
)
from .models import (
    DtcClearResponse,
    DtcRecordOut,
    DtcScanResponse,
    LiveDataPointOut,
    LiveDataSampleResponse,
    PidDefinitionOut,
    ServiceProcedureOut,
    ServiceProcedureRunResponse,
)

if TYPE_CHECKING:
    from .session import DiagnosticSessionManager


class DiagnosticsService:
    """Coordinates UDS DTC diagnostics, Mode 22/01 live telemetry, and service routines."""

    def __init__(self, session: DiagnosticSessionManager) -> None:
        self._session = session
        self._pid_mode_cache: dict[str, str] = {}

    def reset_caches(self) -> None:
        self._pid_mode_cache.clear()

    def scan_dtcs(
        self,
        module_acronym: str | None = None,
        *,
        status_mask: int = 0x8F,
        include_snapshots: bool = True,
    ) -> DtcScanResponse:
        with self._session._lock:
            adapter, uds, profile = self._session._require_connected()
            if module_acronym:
                target_modules = [
                    m for m in profile.modules if m.acronym.upper() == module_acronym.upper()
                ]
            elif self._session.discovered:
                target_modules = [m for m in profile.modules if m.acronym in self._session.discovered]
            else:
                target_modules = list(profile.modules)
            if module_acronym and not target_modules:
                raise KeyError(f"Module {module_acronym} not found in profile {profile.id}")

            scanned: list[str] = []
            failed: list[str] = []
            all_dtcs: list[DtcRecordOut] = []
            for bus in ("HS-CAN", "HS2-CAN", "MS-CAN"):
                bus_mods = [m for m in target_modules if m.bus == bus]
                if not bus_mods:
                    continue
                adapter.set_bus(bus)
                for mod in bus_mods:
                    try:
                        raw_records = uds.read_dtc_by_status_mask(mod.tx_id, mod.rx_id, status_mask)
                        scanned.append(mod.acronym)
                        decoded = self._session.dtc_dict.decode_uds_0x59_02(mod.acronym, raw_records)
                        snapshots_supported = include_snapshots
                        for d in decoded:
                            snapshots: dict[str, str] = {}
                            if snapshots_supported and len(d.raw_hex) >= 6:
                                dtc_bytes = bytes.fromhex(d.raw_hex[:6])
                                for rec_num in (0x10, 0x11):
                                    try:
                                        snap = uds.read_dtc_snapshot(
                                            mod.tx_id, mod.rx_id, dtc_bytes, rec_num
                                        )
                                        if snap:
                                            snapshots[f"{rec_num:02X}"] = snap.hex().upper()
                                    except UdsNegativeResponseError as snap_exc:
                                        if snap_exc.nrc in (0x11, 0x12):
                                            snapshots_supported = False
                                            break
                                        continue
                                    except TimeoutError:
                                        snapshots_supported = False
                                        break
                                    except RuntimeError:
                                        continue
                            all_dtcs.append(DtcRecordOut(**asdict(d), snapshots=snapshots))
                    except Exception:
                        failed.append(mod.acronym)
                        continue

            return DtcScanResponse(
                scanned_modules=scanned,
                total_count=len(all_dtcs),
                dtcs=all_dtcs,
                failed_modules=failed,
            )

    def clear_dtcs(self, module_acronym: str | None = None) -> DtcClearResponse:
        with self._session._lock:
            adapter, uds, profile = self._session._require_connected()
            if not self._session.write_enabled:
                raise PermissionError(
                    "Clearing DTCs is blocked: Openscan is in Read-Only Mode. "
                    "Unlock Write Mode before clearing fault memory."
                )
            if module_acronym:
                target_modules = [
                    m for m in profile.modules if m.acronym.upper() == module_acronym.upper()
                ]
            elif self._session.discovered:
                target_modules = [m for m in profile.modules if m.acronym in self._session.discovered]
            else:
                target_modules = list(profile.modules)
            if module_acronym and not target_modules:
                raise KeyError(f"Module {module_acronym} not found in profile {profile.id}")

            cleared: list[str] = []
            failed_clear: list[str] = []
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
                        failed_clear.append(mod.acronym)
                        continue

            rescan = self.scan_dtcs(module_acronym=module_acronym)
            self._session.changelog.record_dtc_clear(
                cleared_modules=cleared,
                failed_modules=failed_clear,
                remaining_count=len(rescan.dtcs),
            )
            return DtcClearResponse(
                cleared_modules=cleared,
                remaining_dtcs=rescan.dtcs,
                failed_modules=failed_clear,
            )

    def list_live_pids(self) -> list[PidDefinitionOut]:
        with self._session._lock:
            _, _, profile = self._session._require_connected()
            avail_modules = {m.acronym for m in profile.modules}
            pids = self._session.pid_catalog.list_pids(available_modules=avail_modules)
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

    def sample_live_data(
        self,
        pid_ids: list[str],
        *,
        report_progress: bool = False,
        progress_title: str = "Scanning Live Data PIDs",
    ) -> LiveDataSampleResponse:
        with self._session._lock:
            adapter, uds, profile = self._session._require_connected()
            now = datetime.now(timezone.utc)
            points: list[LiveDataPointOut] = []
            errors: dict[str, str] = {}
            pcm_mod = profile.get_module("PCM")
            total = len(pid_ids)

            try:
                if report_progress:
                    self._session.events.update_progress(
                        operation="pid_scan",
                        title=progress_title,
                        detail=f"Probing {total} live data PID(s) on vehicle CAN modules...",
                        current=0,
                        total=total,
                        blocks_read=0,
                    )

                for idx, pid_id in enumerate(pid_ids, start=1):
                    pid = self._session.pid_catalog.get_pid(pid_id)
                    mod = profile.get_module(pid.module)
                    if report_progress:
                        self._session.events.update_progress(
                            operation="pid_scan",
                            title=progress_title,
                            detail=f"Probing {pid.name} (0x{pid.did:04X}) on {pid.module}...",
                            current=idx - 1,
                            total=total,
                            module=mod.acronym if mod else pid.module,
                            bus=mod.bus if mod else None,
                            blocks_read=len(points),
                        )

                    if mod is None:
                        errors[pid.id] = f"{pid.module} offline"
                        continue

                    is_std_obd_did = 0xF400 <= pid.did <= 0xF4FF
                    obd_pid_byte = pid.did & 0xFF
                    cached_mode = self._pid_mode_cache.get(pid.id)

                    raw: bytes | None = None
                    source_mod = mod
                    last_err: Exception | None = None

                    attempts: list[tuple[str, ModuleDefinition, str]] = []
                    if cached_mode == "mode01":
                        target = pcm_mod if (mod.acronym != "PCM" and pcm_mod is not None) else mod
                        attempts.append(("mode01", target, "mode01"))
                    elif cached_mode == "pcm_mode22" and pcm_mod is not None:
                        attempts.append(("mode22", pcm_mod, "pcm_mode22"))
                    elif cached_mode == "mode22":
                        attempts.append(("mode22", mod, "mode22"))
                    else:
                        attempts.append(("mode22", mod, "mode22"))
                        if is_std_obd_did:
                            if mod.acronym == "PCM":
                                attempts.append(("mode01", mod, "mode01"))
                            elif pcm_mod is not None:
                                attempts.append(("mode22", pcm_mod, "pcm_mode22"))
                                attempts.append(("mode01", pcm_mod, "mode01"))

                    for proto, target_mod, cache_key in attempts:
                        try:
                            adapter.set_bus(target_mod.bus)
                            if proto == "mode01":
                                raw = uds.read_obd_mode01(target_mod.tx_id, target_mod.rx_id, obd_pid_byte)
                            else:
                                raw = uds.read_data_by_identifier(
                                    target_mod.tx_id, target_mod.rx_id, pid.did
                                )
                            source_mod = target_mod
                            self._pid_mode_cache[pid.id] = cache_key
                            break
                        except (UdsNegativeResponseError, TimeoutError, RuntimeError) as exc:
                            last_err = exc
                            if cached_mode is not None:
                                self._pid_mode_cache.pop(pid.id, None)
                            continue

                    if raw is None:
                        if isinstance(last_err, UdsNegativeResponseError):
                            errors[pid.id] = f"N/A (NRC 0x{last_err.nrc:02X})"
                        elif isinstance(last_err, TimeoutError):
                            errors[pid.id] = "No response"
                        else:
                            errors[pid.id] = str(last_err or "Unsupported")
                        continue

                    try:
                        val = pid.decode_bytes(raw)
                    except ValueError as exc:
                        errors[pid.id] = str(exc)
                        continue

                    points.append(
                        LiveDataPointOut(
                            pid_id=pid.id,
                            module=source_mod.acronym,
                            value=val,
                            unit=pid.unit,
                            raw_hex=raw.hex().upper(),
                        )
                    )
                    if report_progress:
                        self._session.events.update_progress(
                            operation="pid_scan",
                            title=progress_title,
                            detail=f"{pid.name}: {val} {pid.unit} ({source_mod.acronym})",
                            current=idx,
                            total=total,
                            module=source_mod.acronym,
                            bus=source_mod.bus,
                            blocks_read=len(points),
                        )

                return LiveDataSampleResponse(
                    timestamp=now.strftime("%H:%M:%S.%f")[:-3],
                    epoch_ms=int(now.timestamp() * 1000),
                    points=points,
                    errors=errors,
                )
            finally:
                if report_progress:
                    self._session.events.clear_progress()

    def scan_live_pids(self) -> LiveDataSampleResponse:
        """Probe all available catalog PIDs against the live vehicle with progress reporting."""
        with self._session._lock:
            _, _, profile = self._session._require_connected()
            avail_modules = {m.acronym for m in profile.modules}
            all_pids = self._session.pid_catalog.list_pids(available_modules=avail_modules)
            return self.sample_live_data(
                [p.id for p in all_pids],
                report_progress=True,
                progress_title="Scanning Supported Live Data PIDs",
            )

    def list_service_procedures(self) -> list[ServiceProcedureOut]:
        with self._session._lock:
            _, _, profile = self._session._require_connected()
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
        with self._session._lock:
            adapter, uds, profile = self._session._require_connected()
            proc = get_procedure(procedure_id)
            if proc.requires_write_mode and not self._session.write_enabled:
                raise PermissionError(
                    f"Procedure '{proc.name}' requires Write Mode to be unlocked in the top bar."
                )

            mod = profile.get_module(proc.module)
            if mod is None:
                raise KeyError(f"Module {proc.module} not present in vehicle profile {profile.id}")

            adapter.set_bus(mod.bus)
            if proc.kind == "reset":
                resp = uds.ecu_reset(mod.tx_id, mod.rx_id, proc.reset_type or RESET_KEY_OFF_ON)
                result = ServiceProcedureRunResponse(
                    procedure_id=proc.id,
                    name=proc.name,
                    module=mod.acronym,
                    status="passed",
                    detail=f"{mod.acronym} completed UDS ECUReset (0x11 0x{(proc.reset_type or RESET_KEY_OFF_ON):02X}) cleanly.",
                    raw_response_hex=resp.hex().upper(),
                )
            else:
                assert proc.routine_id is not None
                if proc.requires_write_mode:
                    uds.diagnostic_session_control(mod.tx_id, mod.rx_id, SESSION_EXTENDED)
                resp = uds.routine_control(mod.tx_id, mod.rx_id, proc.routine_id, sub_function=0x01)

                if proc.routine_id == 0x0202 and len(resp) >= 2 and resp[0] == 0x01:
                    dtc_count = resp[1]
                    result = ServiceProcedureRunResponse(
                        procedure_id=proc.id,
                        name=proc.name,
                        module=mod.acronym,
                        status="completed_with_warnings",
                        detail=f"{mod.acronym} self-test finished with {dtc_count} DTC(s) present in fault memory.",
                        raw_response_hex=resp.hex().upper(),
                    )
                else:
                    result = ServiceProcedureRunResponse(
                        procedure_id=proc.id,
                        name=proc.name,
                        module=mod.acronym,
                        status="passed",
                        detail=f"{proc.name} completed successfully on {mod.acronym} (RID 0x{proc.routine_id:04X}).",
                        raw_response_hex=resp.hex().upper(),
                    )

            self._session.changelog.record_service_procedure(
                module=mod.acronym,
                bus=mod.bus,
                procedure_id=result.procedure_id,
                procedure_name=result.name,
                status=result.status,
                detail=result.detail,
            )
            return result
