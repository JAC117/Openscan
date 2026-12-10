"""Thread-safe session change log recorder and file exporter."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import threading
from typing import Any

from .models import (
    ChangeLogBlockChangeOut,
    ChangeLogEntryOut,
    ChangeLogParameterChangeOut,
    SaveChangeLogResponse,
    SessionChangeLogResponse,
)

SAFE_TOKEN_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def _format_utc_ddmmyyyy(iso_ts: str | None) -> str:
    if not iso_ts:
        return "N/A"
    try:
        dt = datetime.fromisoformat(iso_ts)
        return dt.astimezone(timezone.utc).strftime("%d/%m/%Y %H:%M:%S UTC")
    except ValueError:
        return iso_ts


class SessionChangeLog:
    """Records all ECU writes, DTC clears, and service procedures performed during a session."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._session_started_at: str | None = None
        self._vin: str | None = None
        self._vehicle_name: str | None = None
        self._entries: list[ChangeLogEntryOut] = []

    def start_session(self) -> None:
        """Reset log for a newly connected diagnostic session."""
        with self._lock:
            self._session_started_at = datetime.now(timezone.utc).isoformat()
            self._vin = None
            self._vehicle_name = None
            self._entries.clear()

    def update_vehicle(self, *, vin: str | None, vehicle_name: str | None) -> None:
        with self._lock:
            if self._session_started_at is None:
                self._session_started_at = datetime.now(timezone.utc).isoformat()
            if vin:
                self._vin = vin
            if vehicle_name:
                self._vehicle_name = vehicle_name

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()

    def record_asbuilt_write(
        self,
        *,
        module: str,
        bus: str | None,
        block_changes: list[ChangeLogBlockChangeOut],
        parameter_changes: list[ChangeLogParameterChangeOut],
        verified: bool,
        module_reset: bool,
        backup_id: str,
    ) -> ChangeLogEntryOut:
        with self._lock:
            if self._session_started_at is None:
                self._session_started_at = datetime.now(timezone.utc).isoformat()
            entry = ChangeLogEntryOut(
                id=len(self._entries) + 1,
                timestamp=datetime.now(timezone.utc).isoformat(),
                kind="asbuilt_write",
                module=module,
                bus=bus,
                summary=(
                    f"Wrote {len(block_changes)} As-Built block(s) to {module} "
                    f"(verified={'Yes' if verified else 'No'}, reset={'Yes' if module_reset else 'No'})"
                ),
                verified=verified,
                module_reset=module_reset,
                backup_id=backup_id,
                block_changes=block_changes,
                parameter_changes=parameter_changes,
            )
            self._entries.append(entry)
            return entry

    def record_dtc_clear(
        self,
        *,
        cleared_modules: list[str],
        failed_modules: list[str],
        remaining_count: int,
    ) -> ChangeLogEntryOut:
        with self._lock:
            if self._session_started_at is None:
                self._session_started_at = datetime.now(timezone.utc).isoformat()
            mod_label = ", ".join(cleared_modules) if cleared_modules else "None"
            detail = f"Cleared DTCs on {mod_label} via UDS 0x14 FF FF FF ({remaining_count} remaining)"
            if failed_modules:
                detail += f"; failed: {', '.join(failed_modules)}"
            entry = ChangeLogEntryOut(
                id=len(self._entries) + 1,
                timestamp=datetime.now(timezone.utc).isoformat(),
                kind="dtc_clear",
                module=mod_label,
                summary=detail,
                details={
                    "cleared_modules": list(cleared_modules),
                    "failed_modules": list(failed_modules),
                    "remaining_dtcs": remaining_count,
                },
            )
            self._entries.append(entry)
            return entry

    def record_service_procedure(
        self,
        *,
        module: str,
        bus: str | None,
        procedure_id: str,
        procedure_name: str,
        status: str,
        detail: str,
    ) -> ChangeLogEntryOut:
        with self._lock:
            if self._session_started_at is None:
                self._session_started_at = datetime.now(timezone.utc).isoformat()
            entry = ChangeLogEntryOut(
                id=len(self._entries) + 1,
                timestamp=datetime.now(timezone.utc).isoformat(),
                kind="service_procedure",
                module=module,
                bus=bus,
                summary=f"{procedure_name} ({status}): {detail}",
                details={
                    "procedure_id": procedure_id,
                    "procedure_name": procedure_name,
                    "status": status,
                },
            )
            self._entries.append(entry)
            return entry

    def snapshot(self) -> SessionChangeLogResponse:
        with self._lock:
            return SessionChangeLogResponse(
                session_started_at=self._session_started_at,
                vin=self._vin,
                vehicle_name=self._vehicle_name,
                entry_count=len(self._entries),
                entries=list(self._entries),
            )

    def render_text(self, *, notes: str = "") -> str:
        snap = self.snapshot()
        saved_at = datetime.now(timezone.utc).strftime("%d/%m/%Y %H:%M:%S UTC")
        lines = [
            "========================================================================",
            "OPENSCAN SESSION CHANGE LOG",
            "========================================================================",
            f"Vehicle         : {snap.vehicle_name or 'Unknown Vehicle'}",
            f"VIN             : {snap.vin or 'UNKNOWN'}",
            f"Session Started : {_format_utc_ddmmyyyy(snap.session_started_at)}",
            f"Saved At        : {saved_at}",
            f"Total Changes   : {snap.entry_count}",
        ]
        clean_notes = notes.strip()
        if clean_notes:
            lines.append(f"Session Notes   : {clean_notes}")
        lines.append("========================================================================")
        lines.append("")

        if not snap.entries:
            lines.append("No ECU writes, DTC clears, or service procedures recorded in this session.")
            lines.append("")
            return "\n".join(lines)

        kind_labels = {
            "asbuilt_write": "AS-BUILT WRITE",
            "dtc_clear": "DTC CLEAR",
            "service_procedure": "SERVICE PROCEDURE",
        }

        for entry in snap.entries:
            bus_part = f" ({entry.bus})" if entry.bus else ""
            lines.append(
                f"[{entry.id}] {_format_utc_ddmmyyyy(entry.timestamp)}  |  "
                f"{kind_labels.get(entry.kind, entry.kind.upper())}  |  {entry.module}{bus_part}"
            )
            lines.append(f"    Summary : {entry.summary}")
            if entry.backup_id:
                lines.append(f"    Backup  : {entry.backup_id}")
            if entry.parameter_changes:
                lines.append("    Parameters Changed:")
                for p in entry.parameter_changes:
                    lines.append(
                        f"      - {p.parameter_name} ({p.block}): {p.old_label} -> {p.new_label}"
                    )
            if entry.block_changes:
                lines.append("    Block Hex Changes:")
                for b in entry.block_changes:
                    old_fmt = "-".join(b.old_groups) if b.old_groups else b.old_hex
                    new_fmt = "-".join(b.new_groups) if b.new_groups else b.new_hex
                    lines.append(f"      - {b.block}: {old_fmt}  ->  {new_fmt}")
            lines.append("")

        return "\n".join(lines)

    def render_json(self, *, notes: str = "") -> str:
        snap = self.snapshot()
        payload: dict[str, Any] = {
            "saved_at": datetime.now(timezone.utc).isoformat(),
            "notes": notes.strip(),
            **snap.model_dump(),
        }
        return json.dumps(payload, indent=2) + "\n"

    def save_to_disk(
        self,
        backups_root_dir: Path,
        *,
        notes: str = "",
        fmt: str = "txt",
    ) -> SaveChangeLogResponse:
        snap = self.snapshot()
        safe_vin = SAFE_TOKEN_RE.sub("_", (snap.vin or "UNKNOWN").strip()) or "UNKNOWN"
        ts_slug = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        ext = "json" if fmt == "json" else "txt"
        content = self.render_json(notes=notes) if ext == "json" else self.render_text(notes=notes)

        out_dir = backups_root_dir / safe_vin / "changelogs"
        out_dir.mkdir(parents=True, exist_ok=True)
        filename = f"{safe_vin}_ChangeLog_{ts_slug}.{ext}"
        file_path = out_dir / filename
        counter = 1
        while file_path.exists():
            filename = f"{safe_vin}_ChangeLog_{ts_slug}_{counter}.{ext}"
            file_path = out_dir / filename
            counter += 1

        file_path.write_text(content, encoding="utf-8")
        return SaveChangeLogResponse(
            filename=filename,
            saved_path=str(file_path),
            format=ext,
            entry_count=snap.entry_count,
            content=content,
        )
