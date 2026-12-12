"""As-Built reading, DID probing, preview/write, backup, and Master Backup service."""

from __future__ import annotations

import base64
from dataclasses import asdict
import time
from typing import TYPE_CHECKING, Any

from ..asbuilt.backup import (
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
from ..database.ford_modules import STANDARD_FORD_MODULES
from ..database.loader import AsBuiltBlockDefinition, ModuleDefinition
from ..protocols.uds import (
    DID_ACTIVE_SESSION,
    RESET_HARD,
    RESET_KEY_OFF_ON,
    RESET_SOFT,
    SESSION_DEFAULT,
    SESSION_EXTENDED,
    UdsClient,
    UdsNegativeResponseError,
)

MIN_WRITE_BATTERY_VOLTAGE = 11.8
from .models import (
    AffectedParameterDiff,
    AsBuiltBlockOut,
    AsBuiltPreviewResponse,
    AsBuiltWriteResponse,
    BackupMetadataOut,
    BlockDiffOut,
    ChangeLogBlockChangeOut,
    ChangeLogParameterChangeOut,
    DecodedParameter,
    MasterBackupModuleResultOut,
    MasterBackupOut,
    MasterRestoreExecuteResponse,
    MasterRestoreModulePreviewOut,
    MasterRestoreModuleResultOut,
    MasterRestorePreviewResponse,
    ModuleAsBuiltResponse,
    ParameterOptionOut,
    ParsedBlockOut,
    ParseFileResponse,
    ReferenceParameterOut,
)

if TYPE_CHECKING:
    from .session import DiagnosticSessionManager


class AsBuiltService:
    """Handles live As-Built reads, DID sweeping, diff previews, verified writes, and backups."""

    def __init__(self, session: DiagnosticSessionManager) -> None:
        self._session = session

    @staticmethod
    def split_did_into_lines(
        tx_id: int, did: int, raw: bytes, defined_lines: list[AsBuiltBlockDefinition]
    ) -> list[tuple[AsBuiltBlockDefinition, bytes]]:
        """Split a raw Ford As-Built DID payload into standard <=5-byte As-Built lines."""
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

    def _probe_standard_ford_dids(
        self,
        uds: UdsClient,
        mod: ModuleDefinition,
        already_read: dict[int, bytes] | None = None,
        progress_cb: Any = None,
    ) -> dict[int, bytes]:
        """Auto-discover all live Ford As-Built DIDs (0xDE00..0xDE7F and 0xDEA0..0xDEAF) on real ECUs."""
        known = already_read or {}
        found_raw: dict[int, bytes] = {}
        ranges = (
            range(0xDE00, 0xDE80),  # Standard Blocks 1..128
            range(0xDEA0, 0xDEB0),  # AWD / TCM Blocks 161..176
        )
        in_extended_session = False
        tried_extended_session = False
        try:
            for did_range in ranges:
                consecutive_misses = 0
                found_in_range = False
                for did in did_range:
                    if did in known:
                        found_raw[did] = known[did]
                        consecutive_misses = 0
                        found_in_range = True
                        continue
                    if progress_cb is not None:
                        lines_est = sum(max(1, (len(v) + 4) // 5) for v in {**known, **found_raw}.values())
                        progress_cb(did, lines_est)
                    try:
                        raw = uds.read_data_by_identifier(mod.tx_id, mod.rx_id, did)
                        found_raw[did] = raw
                        consecutive_misses = 0
                        found_in_range = True
                        if progress_cb is not None:
                            lines_est = sum(max(1, (len(v) + 4) // 5) for v in {**known, **found_raw}.values())
                            progress_cb(did, lines_est)
                    except UdsNegativeResponseError as exc:
                        # Mirror FORScan: on first session/range miss, enter Extended Session (0x10 0x03) once and retry
                        if not tried_extended_session and exc.nrc in (0x31, 0x33, 0x7F):
                            tried_extended_session = True
                            try:
                                uds.diagnostic_session_control(mod.tx_id, mod.rx_id, SESSION_EXTENDED)
                                in_extended_session = True
                                raw = uds.read_data_by_identifier(mod.tx_id, mod.rx_id, did)
                                found_raw[did] = raw
                                consecutive_misses = 0
                                found_in_range = True
                                if progress_cb is not None:
                                    lines_est = sum(max(1, (len(v) + 4) // 5) for v in {**known, **found_raw}.values())
                                    progress_cb(did, lines_est)
                                continue
                            except (UdsNegativeResponseError, TimeoutError):
                                pass
                        consecutive_misses += 1
                        if (not found_in_range and consecutive_misses >= 4) or (
                            found_in_range and consecutive_misses >= 9
                        ):
                            break
                    except TimeoutError:
                        break
        finally:
            if in_extended_session:
                try:
                    uds.diagnostic_session_control(mod.tx_id, mod.rx_id, SESSION_DEFAULT)
                except Exception:
                    pass
        return found_raw

    def read_module_live_blocks(
        self,
        mod: ModuleDefinition,
        *,
        progress_op: str | None = None,
        progress_title: str | None = None,
        outer_current: int | None = None,
        outer_total: int | None = None,
        outer_blocks_base: int = 0,
    ) -> dict[str, bytes]:
        s = self._session
        with s._lock:
            adapter, uds, _ = s._require_connected()
            adapter.set_bus(mod.bus)
            is_sim = s._is_simulator_adapter(adapter)
            mod_key = mod.acronym.upper()

            by_did: dict[int, list[AsBuiltBlockDefinition]] = {}
            for blk in mod.asbuilt_blocks:
                by_did.setdefault(blk.did, []).append(blk)

            total_known_dids = len(by_did)
            raw_by_did: dict[int, bytes] = {}
            for did_idx, did in enumerate(by_did, start=1):
                if progress_op:
                    lines_est = outer_blocks_base + sum(
                        max(1, (len(v) + 4) // 5) for v in raw_by_did.values()
                    )
                    if outer_total is not None and outer_current is not None:
                        pct = int(round(((outer_current - 1) / max(outer_total, 1)) * 100))
                        detail = f"Module {outer_current}/{outer_total}: {mod.acronym} ({mod.bus}) — reading DID 0x{did:04X}"
                        cur, tot = outer_current, outer_total
                    else:
                        pct = (
                            int(round((did_idx / max(total_known_dids, 1)) * 100))
                            if (is_sim or mod_key in s._fully_probed_modules)
                            else None
                        )
                        detail = f"Reading {mod.acronym} (0x{mod.tx_id:03X}) on {mod.bus} — DID 0x{did:04X}"
                        cur, tot = did_idx, total_known_dids
                    s.events.update_progress(
                        operation=progress_op,
                        title=progress_title or f"Opening {mod.acronym}",
                        detail=detail,
                        current=cur,
                        total=tot,
                        percent=pct,
                        module=mod.acronym,
                        bus=mod.bus,
                        blocks_read=lines_est,
                    )
                try:
                    raw_by_did[did] = uds.read_data_by_identifier(mod.tx_id, mod.rx_id, did)
                except UdsNegativeResponseError:
                    continue

            should_probe = (not raw_by_did) or (not is_sim and mod_key not in s._fully_probed_modules)
            if should_probe:
                def _on_probe_did(did: int, lines_est: int) -> None:
                    if not progress_op:
                        return
                    if outer_total is not None and outer_current is not None:
                        pct = int(round(((outer_current - 1) / max(outer_total, 1)) * 100))
                        detail = f"Module {outer_current}/{outer_total}: {mod.acronym} ({mod.bus}) — scanning DID 0x{did:04X}"
                        cur, tot = outer_current, outer_total
                    else:
                        pct = None
                        detail = f"Scanning {mod.acronym} (0x{mod.tx_id:03X}) on {mod.bus} — DID 0x{did:04X}"
                        cur, tot = 0, 0
                    s.events.update_progress(
                        operation=progress_op,
                        title=progress_title or f"Opening {mod.acronym}",
                        detail=detail,
                        current=cur,
                        total=tot,
                        percent=pct,
                        module=mod.acronym,
                        bus=mod.bus,
                        blocks_read=outer_blocks_base + lines_est,
                    )

                probed_raw = self._probe_standard_ford_dids(
                    uds, mod, already_read=raw_by_did, progress_cb=_on_probe_did
                )
                raw_by_did.update(probed_raw)
                s._fully_probed_modules.add(mod_key)

            live: dict[str, bytes] = {}
            resolved_defs: list[AsBuiltBlockDefinition] = []
            for did in sorted(raw_by_did.keys()):
                raw = raw_by_did[did]
                blk_list = by_did.get(did, [])
                for blk_def, chunk in self.split_did_into_lines(mod.tx_id, did, raw, blk_list):
                    resolved_defs.append(blk_def)
                    live[blk_def.block] = chunk

            if resolved_defs and [b.block for b in resolved_defs] != [
                b.block for b in mod.asbuilt_blocks
            ]:
                s._update_active_module_blocks(mod.acronym, resolved_defs)

            return live

    @staticmethod
    def decode_parameters(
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
        s = self._session
        with s._lock:
            _, _, profile = s._require_connected()
            mod = profile.get_module(acronym)
            if mod is None:
                raise KeyError(f"Module {acronym} not found in profile {profile.id}")

            s.events.update_progress(
                operation="read_module",
                title=f"Opening {mod.acronym} ({mod.name})",
                detail=f"Switching to {mod.bus} and reading As-Built blocks from 0x{mod.tx_id:03X}...",
                module=mod.acronym,
                bus=mod.bus,
            )
            try:
                live_blocks = self.read_module_live_blocks(
                    mod,
                    progress_op="read_module",
                    progress_title=f"Opening {mod.acronym} ({mod.name})",
                )
                assert s.active_profile is not None
                mod = s.active_profile.get_module(acronym) or mod
                disc = s.discovered.get(mod.acronym)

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
                    for r in s.db.load_reference_parameters(profile.id, mod.acronym)
                ]

                return ModuleAsBuiltResponse(
                    acronym=mod.acronym,
                    name=mod.name,
                    bus=mod.bus,
                    tx_id=f"0x{mod.tx_id:03X}",
                    part_number=disc.part_number if disc else mod.part_number,
                    strategy=disc.strategy if disc else mod.strategy,
                    blocks=blocks_out,
                    parameters=self.decode_parameters(mod, live_blocks),
                    reference_parameters=ref_params,
                )
            finally:
                s.events.clear_progress()

    @staticmethod
    def _parse_proposed_blocks(
        mod: ModuleDefinition, proposed_hex_map: dict[str, str]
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
        s = self._session
        with s._lock:
            _, _, profile = s._require_connected()
            mod = profile.get_module(acronym)
            if mod is None:
                raise KeyError(f"Module {acronym} not found")

            live = self.read_module_live_blocks(mod)
            assert s.active_profile is not None
            mod = s.active_profile.get_module(acronym) or mod
            proposed = {**live, **self._parse_proposed_blocks(mod, proposed_hex_map)}
            diffs = diff_asbuilt(live, proposed)

            old_params = {p.id: p for p in self.decode_parameters(mod, live)}
            new_params = {p.id: p for p in self.decode_parameters(mod, proposed)}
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
        s = self._session
        with s._lock:
            adapter, uds, profile = s._require_connected()
            if not s.write_enabled:
                raise PermissionError(
                    "ECU Write blocked: Openscan is currently in Read-Only Mode. "
                    "Explicitly unlock Write Mode before committing changes."
                )

            mod = profile.get_module(acronym)
            if mod is None:
                raise KeyError(f"Module {acronym} not found")

            # Pre-write battery voltage safety check on real hardware adapters
            is_sim = s._is_simulator_adapter(adapter)
            if not is_sim:
                voltage = adapter.read_voltage()
                if voltage is not None and voltage < MIN_WRITE_BATTERY_VOLTAGE:
                    raise RuntimeError(
                        f"ECU Write blocked: battery voltage too low ({voltage:.1f}V < "
                        f"{MIN_WRITE_BATTERY_VOLTAGE:.1f}V). Connect a battery charger before writing."
                    )

            live = self.read_module_live_blocks(mod)
            assert s.active_profile is not None
            mod = s.active_profile.get_module(acronym) or mod
            parsed_updates = self._parse_proposed_blocks(mod, proposed_hex_map)
            changed_blocks = {
                label: data for label, data in parsed_updates.items() if live.get(label) != data
            }
            if not changed_blocks:
                raise ValueError("No As-Built changes detected to write")

            # 1. Mandatory automatic pre-write .abt backup (never fabricate profile.sample_vin)
            vin = s.vin or "UNKNOWN"
            backup_meta: BackupMetadata = s.backups.save_backup(
                vin=vin,
                module_acronym=mod.acronym,
                blocks=live,
                reason="pre-write-auto",
            )

            # 2. Group changed lines by DID, reassemble complete DID payloads, and verify live DID length
            merged = {**live, **changed_blocks}
            dids_to_write: dict[int, bytes] = {}
            original_dids: dict[int, bytes] = {}
            by_did: dict[int, list[AsBuiltBlockDefinition]] = {}
            for blk in mod.asbuilt_blocks:
                by_did.setdefault(blk.did, []).append(blk)

            adapter.set_bus(mod.bus)
            for label in sorted(changed_blocks.keys()):
                blk_def = mod.get_block(label)
                assert blk_def is not None
                if blk_def.did not in dids_to_write:
                    did_lines = by_did[blk_def.did]
                    missing = [b.block for b in did_lines if b.block not in merged]
                    if missing:
                        raise ValueError(
                            f"Refusing to write DID 0x{blk_def.did:04X}: missing live line(s) {missing}"
                        )
                    full_payload = b"".join(merged[b.block] for b in did_lines)
                    live_did_raw = uds.read_data_by_identifier(mod.tx_id, mod.rx_id, blk_def.did)
                    if len(full_payload) != len(live_did_raw):
                        raise ValueError(
                            f"Refusing to write DID 0x{blk_def.did:04X}: reassembled payload length "
                            f"({len(full_payload)} bytes) does not match live ECU DID length "
                            f"({len(live_did_raw)} bytes)"
                        )
                    dids_to_write[blk_def.did] = full_payload
                    original_dids[blk_def.did] = live_did_raw

            # 3. Enter Extended Diagnostic Session (0x10 0x03) and write DIDs (0x2E) with S3 TesterPresent keep-alive
            uds.diagnostic_session_control(mod.tx_id, mod.rx_id, SESSION_EXTENDED)
            last_keepalive = time.monotonic()

            attempted_dids: list[int] = []
            verified = True
            try:
                try:
                    for did, full_payload in dids_to_write.items():
                        if time.monotonic() - last_keepalive >= 2.5:
                            uds.tester_present(mod.tx_id, mod.rx_id)
                            last_keepalive = time.monotonic()
                        attempted_dids.append(did)
                        uds.write_data_by_identifier(mod.tx_id, mod.rx_id, did, full_payload)
                except Exception as exc:
                    rollback_errors = self._rollback_dids(mod, uds, attempted_dids, original_dids)
                    msg = (
                        f"As-Built write failed ({exc}); restored pre-write DID data "
                        f"(backup {backup_meta.backup_id})."
                    )
                    if rollback_errors:
                        msg += (
                            " Rollback incomplete for DID(s): "
                            + ", ".join(f"0x{d:04X}" for d in rollback_errors)
                            + "."
                        )
                    raise RuntimeError(msg) from exc

                written_labels = sorted(changed_blocks.keys())

                # 4. Verify readback and active session (0x22 0xD100) before exiting Extended Session
                for did, expected_payload in dids_to_write.items():
                    readback = uds.read_data_by_identifier(mod.tx_id, mod.rx_id, did)
                    if readback != expected_payload:
                        verified = False
                try:
                    uds.read_data_by_identifier(mod.tx_id, mod.rx_id, DID_ACTIVE_SESSION)
                except Exception:
                    pass
            finally:
                # Always return ECU to Default Session (0x10 0x01) to flush shadow buffers cleanly
                try:
                    uds.diagnostic_session_control(mod.tx_id, mod.rx_id, SESSION_DEFAULT)
                except Exception:
                    pass

            # 5. Optional ECU Reset (Hard Reset 0x01 -> Key Off/On 0x02 -> Soft 0x03 fallback)
            did_reset = False
            if reset_module and verified:
                if not is_sim:
                    time.sleep(0.5)
                uds.ecu_reset_with_fallback(
                    mod.tx_id, mod.rx_id, (RESET_HARD, RESET_KEY_OFF_ON, RESET_SOFT)
                )
                did_reset = True

            # 6. Allow real ECUs time to reboot after reset before reading back live state
            if did_reset and not is_sim:
                time.sleep(1.5)

            updated: ModuleAsBuiltResponse | None = None
            last_read_err: Exception | None = None
            max_attempts = 4 if did_reset else 1
            for attempt in range(max_attempts):
                try:
                    updated = self.read_module_asbuilt(mod.acronym)
                    break
                except (TimeoutError, RuntimeError) as exc:
                    last_read_err = exc
                    if attempt < max_attempts - 1:
                        time.sleep(1.0 if not is_sim else 0.05)
            if updated is None:
                raise RuntimeError(
                    f"ECU write succeeded (verified={verified}, reset={did_reset}), "
                    f"but post-write readback timed out while module rebooted: {last_read_err}"
                ) from last_read_err

            old_params = {p.id: p for p in self.decode_parameters(mod, live)}
            new_params = {p.id: p for p in self.decode_parameters(mod, merged)}
            param_changes = [
                ChangeLogParameterChangeOut(
                    parameter_id=pid,
                    parameter_name=old_p.name,
                    block=old_p.block,
                    old_label=old_p.current_label,
                    new_label=new_params[pid].current_label,
                )
                for pid, old_p in old_params.items()
                if pid in new_params and old_p.current_value != new_params[pid].current_value
            ]
            block_changes = [
                ChangeLogBlockChangeOut(
                    block=label,
                    old_hex=live[label].hex().upper() if label in live else "",
                    new_hex=changed_blocks[label].hex().upper(),
                    old_groups=format_hex_groups(live[label]) if label in live else [],
                    new_groups=format_hex_groups(changed_blocks[label]),
                )
                for label in written_labels
            ]
            s.changelog.record_asbuilt_write(
                module=mod.acronym,
                bus=mod.bus,
                block_changes=block_changes,
                parameter_changes=param_changes,
                verified=verified,
                module_reset=did_reset,
                backup_id=backup_meta.backup_id,
            )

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

    @staticmethod
    def _rollback_dids(
        mod: ModuleDefinition,
        uds: UdsClient,
        dids: list[int],
        original_dids: dict[int, bytes],
    ) -> list[int]:
        """Best-effort per-DID restore using full pre-write DID payloads (multi-line DID safe)."""
        failed: list[int] = []
        try:
            uds.diagnostic_session_control(mod.tx_id, mod.rx_id, SESSION_EXTENDED)
        except Exception:
            pass
        for did in dids:
            orig_payload = original_dids.get(did)
            if orig_payload is None:
                failed.append(did)
                continue
            try:
                uds.write_data_by_identifier(mod.tx_id, mod.rx_id, did, orig_payload)
            except Exception:
                failed.append(did)
        try:
            uds.diagnostic_session_control(mod.tx_id, mod.rx_id, SESSION_DEFAULT)
        except Exception:
            pass
        return failed

    def export_module_abt(self, acronym: str) -> tuple[str, str]:
        s = self._session
        with s._lock:
            _, _, profile = s._require_connected()
            mod = profile.get_module(acronym)
            if mod is None:
                raise KeyError(f"Module {acronym} not found")
            s.events.update_progress(
                operation="backup_export",
                title=f"Exporting {mod.acronym} Backup (.abt)",
                detail=f"Reading live blocks from {mod.acronym} ({mod.bus})...",
                module=mod.acronym,
                bus=mod.bus,
            )
            try:
                live = self.read_module_live_blocks(
                    mod,
                    progress_op="backup_export",
                    progress_title=f"Exporting {mod.acronym} Backup (.abt)",
                )
                vin = s.vin or "UNKNOWN"
                content = serialize_abt(live, vin=vin, module_acronym=mod.acronym)
                filename = f"{vin}_{mod.acronym}.abt"
                return filename, content
            finally:
                s.events.clear_progress()

    def parse_and_compare_file(
        self, filename: str, content: str, compare_module: str | None = None
    ) -> ParseFileResponse:
        s = self._session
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
            with s._lock:
                if s.adapter and s.adapter.connected and s.active_profile:
                    mod = s.active_profile.get_module(compare_module)
                    if mod is not None:
                        s.events.update_progress(
                            operation="backup_compare",
                            title=f"Comparing Backup Against {mod.acronym}",
                            detail=f"Reading live blocks from {mod.acronym} ({mod.bus}) to diff against {filename}...",
                            module=mod.acronym,
                            bus=mod.bus,
                        )
                        try:
                            live = self.read_module_live_blocks(
                                mod,
                                progress_op="backup_compare",
                                progress_title=f"Comparing Backup Against {mod.acronym}",
                            )
                            target = {b.label: b.data for b in parsed.blocks}
                            diffs = diff_asbuilt(live, target)
                            diffs_out = [BlockDiffOut(**asdict(d)) for d in diffs]
                        finally:
                            s.events.clear_progress()

        return ParseFileResponse(
            file_format=parsed.file_format,
            vin=parsed.vin,
            blocks=blocks_out,
            diffs=diffs_out,
        )

    def list_backups(self, module_acronym: str | None = None) -> list[BackupMetadataOut]:
        items = self._session.backups.list_backups(
            vin=self._session.vin, module_acronym=module_acronym
        )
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
        parsed = self._session.backups.load_backup(backup_id)
        return {b.label: b.data.hex().upper() for b in parsed.blocks}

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
        s = self._session
        with s._lock:
            adapter, _, profile = s._require_connected()
            if not s.discovered:
                s.scan_vehicle()
                assert s.active_profile is not None
                profile = s.active_profile

            target_modules = (
                [m for m in profile.modules if m.acronym in s.discovered]
                if s.discovered
                else list(profile.modules)
            )
            ordered_modules = [
                m
                for bus in ("HS-CAN", "HS2-CAN", "MS-CAN")
                for m in target_modules
                if m.bus == bus
            ]
            total_mods = len(ordered_modules)

            vin = s.vin or "UNKNOWN"
            payloads: list[tuple[MasterBackupModuleResult, dict[str, bytes] | None]] = []
            total_lines_saved = 0

            s.events.update_progress(
                operation="master_backup",
                title="Running Full-Vehicle Master Backup",
                detail=f"Preparing to back up {total_mods} module(s) across HS-CAN, HS2-CAN & MS-CAN...",
                current=0,
                total=total_mods,
                percent=0,
                blocks_read=0,
            )
            try:
                for mod_idx, mod in enumerate(ordered_modules, start=1):
                    adapter.set_bus(mod.bus)
                    s.events.update_progress(
                        operation="master_backup",
                        title="Running Full-Vehicle Master Backup",
                        detail=f"Module {mod_idx}/{total_mods}: reading {mod.acronym} ({mod.name}) on {mod.bus}...",
                        current=mod_idx - 1,
                        total=total_mods,
                        module=mod.acronym,
                        bus=mod.bus,
                        blocks_read=total_lines_saved,
                    )
                    try:
                        blocks = self.read_module_live_blocks(
                            mod,
                            progress_op="master_backup",
                            progress_title="Running Full-Vehicle Master Backup",
                            outer_current=mod_idx,
                            outer_total=total_mods,
                            outer_blocks_base=total_lines_saved,
                        )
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
                        total_lines_saved += len(blocks)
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

                s.events.update_progress(
                    operation="master_backup",
                    title="Running Full-Vehicle Master Backup",
                    detail=f"Packaging {total_lines_saved} As-Built blocks into Master_Backup.zip...",
                    current=total_mods,
                    total=total_mods,
                    percent=99,
                    blocks_read=total_lines_saved,
                )
                meta = s.backups.save_master_backup(
                    vin=vin,
                    vehicle_name=profile.display_name,
                    module_payloads=payloads,
                )
                return self._master_to_out(meta)
            finally:
                s.events.clear_progress()

    def list_master_backups(self) -> list[MasterBackupOut]:
        items = self._session.backups.list_master_backups(vin=self._session.vin)
        return [self._master_to_out(m) for m in items]

    def download_master_backup_zip(self, master_id: str) -> tuple[str, bytes]:
        return self._session.backups.get_master_backup_zip(master_id)

    def _load_restore_source(
        self,
        *,
        master_id: str | None = None,
        zip_base64: str | None = None,
        zip_filename: str | None = None,
    ) -> tuple[str, str | None, list[dict[str, Any]]]:
        s = self._session
        if master_id:
            source_label, backup_vin, raw_entries = s.backups.load_master_backup_archive(master_id)
        elif zip_base64:
            try:
                raw_bytes = base64.b64decode(zip_base64, validate=True)
            except Exception as exc:
                raise ValueError("Invalid base64-encoded .zip backup payload") from exc
            source_label, backup_vin, raw_entries = s.backups.parse_master_backup_zip(
                raw_bytes,
                source_filename=(zip_filename or "Master_Backup.zip").strip() or "Master_Backup.zip",
            )
        else:
            raise ValueError("Provide either master_id or zip_base64 to restore a backup")

        assert s.active_profile is not None
        profile = s.active_profile
        by_tx = {m.tx_id: m for m in profile.modules}
        online_set = set(s.discovered.keys()) if s.discovered else {m.acronym for m in profile.modules}

        resolved_by_acronym: dict[str, dict[str, Any]] = {}
        for item in raw_entries:
            acr_hint = item.get("acronym")
            tx_id = item.get("tx_id")
            fname = str(item.get("filename") or "")
            blocks = dict(item["blocks"])  # type: ignore[arg-type]

            mod_def: ModuleDefinition | None = None
            if isinstance(acr_hint, str) and acr_hint:
                mod_def = profile.get_module(acr_hint)
            if mod_def is None and isinstance(tx_id, int):
                mod_def = by_tx.get(tx_id)

            if mod_def is not None:
                acronym = mod_def.acronym
                name = mod_def.name
                bus = mod_def.bus
                online = acronym in online_set
            elif isinstance(tx_id, int) and tx_id in STANDARD_FORD_MODULES:
                acronym, name, bus = STANDARD_FORD_MODULES[tx_id]
                online = False
            else:
                acronym = (
                    str(acr_hint).upper()
                    if isinstance(acr_hint, str) and acr_hint
                    else (f"0x{tx_id:03X}" if isinstance(tx_id, int) else fname.split(".")[0].upper())
                )
                name = f"Module {acronym}"
                bus = "HS-CAN"
                online = False

            existing = resolved_by_acronym.get(acronym)
            if existing is None:
                resolved_by_acronym[acronym] = {
                    "acronym": acronym,
                    "name": name,
                    "bus": bus,
                    "filename": fname or None,
                    "online": online,
                    "mod_def": mod_def,
                    "blocks": blocks,
                }
            else:
                existing["blocks"].update(blocks)

        bus_order = {"HS-CAN": 0, "HS2-CAN": 1, "MS-CAN": 2}
        ordered = sorted(
            resolved_by_acronym.values(),
            key=lambda m: (bus_order.get(m["bus"], 9), m["acronym"]),
        )
        return source_label, backup_vin, ordered

    def preview_master_restore(
        self,
        *,
        master_id: str | None = None,
        zip_base64: str | None = None,
        zip_filename: str | None = None,
    ) -> MasterRestorePreviewResponse:
        """Compare all modules in a Master Backup against the connected vehicle's live state."""
        s = self._session
        with s._lock:
            adapter, _, profile = s._require_connected()
            if not s.discovered:
                s.scan_vehicle()
                assert s.active_profile is not None
                profile = s.active_profile

            source_label, backup_vin, entries = self._load_restore_source(
                master_id=master_id,
                zip_base64=zip_base64,
                zip_filename=zip_filename,
            )

            live_vin = s.vin
            vin_mismatch = bool(
                backup_vin
                and live_vin
                and backup_vin.upper() != "UNKNOWN"
                and live_vin.upper() != "UNKNOWN"
                and backup_vin.upper() != live_vin.upper()
            )

            total = len(entries)
            previews: list[MasterRestoreModulePreviewOut] = []
            ready_count = 0
            total_changed = 0

            s.events.update_progress(
                operation="backup_restore_preview",
                title="Analyzing Master Backup for Restore",
                detail=f"Comparing {total} backup module(s) against live vehicle...",
                current=0,
                total=total,
                percent=0,
                blocks_read=0,
            )
            try:
                for idx, entry in enumerate(entries, start=1):
                    acronym: str = entry["acronym"]
                    name: str = entry["name"]
                    bus: str = entry["bus"]
                    backup_blocks: dict[str, bytes] = entry["blocks"]
                    mod_def: ModuleDefinition | None = entry["mod_def"]
                    online: bool = bool(entry["online"])

                    s.events.update_progress(
                        operation="backup_restore_preview",
                        title="Analyzing Master Backup for Restore",
                        detail=f"Checking {acronym} ({idx}/{total}) on {bus}...",
                        current=idx - 1,
                        total=total,
                        module=acronym,
                        bus=bus,
                        blocks_read=total_changed,
                    )

                    if not online or mod_def is None:
                        previews.append(
                            MasterRestoreModulePreviewOut(
                                acronym=acronym,
                                name=name,
                                bus=bus,
                                filename=entry["filename"],
                                online=False,
                                status="offline",
                                backup_block_count=len(backup_blocks),
                                changed_block_count=0,
                                unchanged_block_count=0,
                                diffs=[],
                                error="Module not detected on connected vehicle",
                            )
                        )
                        continue

                    try:
                        adapter.set_bus(mod_def.bus)
                        live = self.read_module_live_blocks(mod_def)
                        # Compare only blocks present on the live module
                        comparable_backup = {
                            lbl: data for lbl, data in backup_blocks.items() if lbl in live
                        }
                        proposed = {**live, **comparable_backup}
                        diffs = diff_asbuilt(live, proposed)
                        changed_n = len(diffs)
                        unchanged_n = max(0, len(comparable_backup) - changed_n)
                        status: Any = "ready" if changed_n > 0 else "up_to_date"
                        if changed_n > 0:
                            ready_count += 1
                            total_changed += changed_n
                        previews.append(
                            MasterRestoreModulePreviewOut(
                                acronym=acronym,
                                name=name,
                                bus=bus,
                                filename=entry["filename"],
                                online=True,
                                status=status,
                                backup_block_count=len(backup_blocks),
                                changed_block_count=changed_n,
                                unchanged_block_count=unchanged_n,
                                diffs=[BlockDiffOut(**asdict(d)) for d in diffs],
                                error=None,
                            )
                        )
                    except Exception as exc:
                        previews.append(
                            MasterRestoreModulePreviewOut(
                                acronym=acronym,
                                name=name,
                                bus=bus,
                                filename=entry["filename"],
                                online=True,
                                status="error",
                                backup_block_count=len(backup_blocks),
                                changed_block_count=0,
                                unchanged_block_count=0,
                                diffs=[],
                                error=str(exc),
                            )
                        )

                return MasterRestorePreviewResponse(
                    source_label=source_label,
                    master_id=master_id,
                    backup_vin=backup_vin,
                    live_vin=live_vin,
                    vin_mismatch=vin_mismatch,
                    total_modules=len(previews),
                    ready_modules=ready_count,
                    total_changed_blocks=total_changed,
                    modules=previews,
                )
            finally:
                s.events.clear_progress()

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
        """Restore a full Master Backup or a user-selected subset of modules to the live vehicle.

        Every module write delegates to write_module_asbuilt(), enforcing Write Mode,
        automatic pre-write backups, live DID length checks, per-DID rollback,
        readback verification, conditional ECUReset, and Session Change Log recording.
        """
        s = self._session
        with s._lock:
            _, _, profile = s._require_connected()
            if not s.write_enabled:
                raise PermissionError(
                    "Backup Restore blocked: Openscan is currently in Read-Only Mode. "
                    "Unlock Write Mode in the top bar before restoring modules."
                )

            if not s.discovered:
                s.scan_vehicle()
                assert s.active_profile is not None
                profile = s.active_profile

            source_label, _, entries = self._load_restore_source(
                master_id=master_id,
                zip_base64=zip_base64,
                zip_filename=zip_filename,
            )

            selected_upper = {m.strip().upper() for m in (modules or []) if m.strip()}
            if mode == "partial":
                if not selected_upper:
                    raise ValueError("Select at least one module to restore in Partial Restore mode.")
                available_acronyms = {e["acronym"].upper() for e in entries}
                unknown = sorted(selected_upper - available_acronyms)
                if unknown:
                    raise ValueError(
                        f"Requested module(s) not present in backup archive: {', '.join(unknown)}"
                    )
                target_entries = [e for e in entries if e["acronym"].upper() in selected_upper]
            else:
                target_entries = (
                    [e for e in entries if e["acronym"].upper() in selected_upper]
                    if selected_upper
                    else entries
                )

            total = len(target_entries)
            results: list[MasterRestoreModuleResultOut] = []
            restored_count = 0
            skipped_count = 0
            failed_count = 0
            total_written = 0

            s.events.update_progress(
                operation="master_restore",
                title=(
                    "Restoring Full Vehicle Backup"
                    if mode == "full"
                    else f"Restoring {total} Selected Module(s)"
                ),
                detail=f"Preparing to restore {total} module(s) from {source_label}...",
                current=0,
                total=total,
                percent=0,
                blocks_read=0,
            )
            try:
                for idx, entry in enumerate(target_entries, start=1):
                    acronym: str = entry["acronym"]
                    name: str = entry["name"]
                    bus: str = entry["bus"]
                    backup_blocks: dict[str, bytes] = entry["blocks"]
                    mod_def: ModuleDefinition | None = entry["mod_def"]
                    online: bool = bool(entry["online"])

                    s.events.update_progress(
                        operation="master_restore",
                        title=(
                            "Restoring Full Vehicle Backup"
                            if mode == "full"
                            else f"Restoring {total} Selected Module(s)"
                        ),
                        detail=f"Module {idx}/{total}: restoring {acronym} ({name}) on {bus}...",
                        current=idx - 1,
                        total=total,
                        module=acronym,
                        bus=bus,
                        blocks_read=total_written,
                    )

                    if not online or mod_def is None:
                        skipped_count += 1
                        results.append(
                            MasterRestoreModuleResultOut(
                                acronym=acronym,
                                name=name,
                                bus=bus,
                                status="skipped",
                                error="Module offline / not detected on vehicle",
                            )
                        )
                        continue

                    try:
                        live = self.read_module_live_blocks(mod_def)
                        # Filter to blocks recognized by this live module
                        proposed_hex = {
                            lbl: data.hex().upper()
                            for lbl, data in backup_blocks.items()
                            if lbl in live and live[lbl] != data
                        }
                        if not proposed_hex:
                            skipped_count += 1
                            results.append(
                                MasterRestoreModuleResultOut(
                                    acronym=acronym,
                                    name=name,
                                    bus=bus,
                                    status="skipped",
                                    error="Already matches backup (no differences)",
                                )
                            )
                            continue

                        write_res = self.write_module_asbuilt(
                            acronym,
                            proposed_hex,
                            reset_module=reset_modules,
                        )
                        restored_count += 1
                        total_written += len(write_res.written_blocks)
                        results.append(
                            MasterRestoreModuleResultOut(
                                acronym=acronym,
                                name=name,
                                bus=bus,
                                status="restored",
                                written_blocks=write_res.written_blocks,
                                verified=write_res.verified,
                                module_reset=write_res.module_reset,
                                backup_id=write_res.backup.backup_id,
                                error=None if write_res.verified else "Readback verification mismatch",
                            )
                        )
                    except Exception as exc:
                        failed_count += 1
                        results.append(
                            MasterRestoreModuleResultOut(
                                acronym=acronym,
                                name=name,
                                bus=bus,
                                status="failed",
                                error=str(exc),
                            )
                        )

                return MasterRestoreExecuteResponse(
                    source_label=source_label,
                    mode="partial" if mode == "partial" else "full",
                    restored_count=restored_count,
                    skipped_count=skipped_count,
                    failed_count=failed_count,
                    total_written_blocks=total_written,
                    modules=results,
                )
            finally:
                s.events.clear_progress()

