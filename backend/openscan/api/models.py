"""Pydantic v2 API schemas for Openscan REST and WebSocket endpoints."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class AdapterOption(BaseModel):
    id: str
    adapter_type: str  # "elm327", "socketcan"
    label: str
    description: str
    port: str | None = None
    channel: str | None = None


class AutoDetectPortResponse(BaseModel):
    found: bool
    port: str | None = None
    baudrate: int | None = None
    firmware: str | None = None
    is_stn: bool = False
    description: str = ""
    adapters: list[AdapterOption] = []


class OperationProgressOut(BaseModel):
    active: bool = False
    operation: str = "idle"
    title: str = ""
    detail: str = ""
    current: int = 0
    total: int = 0
    percent: int | None = None
    module: str | None = None
    bus: str | None = None
    blocks_read: int = 0


class VehicleProfileSummary(BaseModel):
    id: str
    display_name: str
    make: str
    model: str
    platform: str
    module_count: int


class ConnectRequest(BaseModel):
    adapter_type: str = Field(..., pattern="^(elm327|socketcan)$")
    profile_id: str | None = None
    port: str | None = None
    baudrate: int = 115200
    channel: str | None = None


class SafetyModeRequest(BaseModel):
    write_enabled: bool


class ConnectionStatus(BaseModel):
    connected: bool
    adapter_type: str | None = None
    adapter_name: str | None = None
    firmware: str | None = None
    current_bus: str = "HS-CAN"
    write_enabled: bool = False
    profile_id: str | None = None
    vehicle_name: str | None = None
    vin: str | None = None


class DiscoveredModule(BaseModel):
    acronym: str
    name: str
    bus: str
    tx_id: str
    rx_id: str
    part_number: str
    strategy: str
    block_count: int
    parameter_count: int


class ScanResponse(BaseModel):
    vin: str
    profile_id: str
    vehicle_name: str
    modules: list[DiscoveredModule]


class ParameterOptionOut(BaseModel):
    label: str
    value: int


class DecodedParameter(BaseModel):
    id: str
    name: str
    category: str
    block: str
    byte_index: int
    mask: int
    mask_hex: str
    risk: str
    description: str
    current_value: int
    current_label: str
    options: list[ParameterOptionOut]


class AsBuiltBlockOut(BaseModel):
    block: str
    did: str
    data_length: int
    data_hex: str  # data bytes without checksum, uppercase hex
    checksum: str  # 2-char hex checksum
    groups: list[str]  # FORScan 4-char groups including checksum
    checksum_valid: bool
    description: str


class ReferenceParameterOut(BaseModel):
    name: str
    reference_value: str


class ModuleAsBuiltResponse(BaseModel):
    acronym: str
    name: str
    bus: str
    tx_id: str
    part_number: str
    strategy: str
    blocks: list[AsBuiltBlockOut]
    parameters: list[DecodedParameter]
    reference_parameters: list[ReferenceParameterOut] = []


class AsBuiltEditRequest(BaseModel):
    """Proposed As-Built block data (mapping block label -> data hex WITHOUT checksum)."""

    blocks: dict[str, str]
    reset_module: bool = True


class AffectedParameterDiff(BaseModel):
    id: str
    name: str
    block: str
    old_label: str
    new_label: str
    risk: str


class BlockDiffOut(BaseModel):
    label: str
    current_hex: str
    target_hex: str
    current_checksum: str
    target_checksum: str
    changed_byte_indices: list[int]


class AsBuiltPreviewResponse(BaseModel):
    acronym: str
    has_changes: bool
    block_diffs: list[BlockDiffOut]
    affected_parameters: list[AffectedParameterDiff]


class BackupMetadataOut(BaseModel):
    backup_id: str
    vin: str
    module_acronym: str
    timestamp: str
    filename: str
    reason: str
    block_count: int


class AsBuiltWriteResponse(BaseModel):
    acronym: str
    written_blocks: list[str]
    verified: bool
    module_reset: bool
    backup: BackupMetadataOut
    updated_module: ModuleAsBuiltResponse


class ParseFileRequest(BaseModel):
    filename: str
    content: str
    compare_module: str | None = None


class ParsedBlockOut(BaseModel):
    label: str
    data_hex: str
    checksum: str
    expected_checksum: str
    checksum_valid: bool
    groups: list[str]


class ParseFileResponse(BaseModel):
    file_format: str
    vin: str | None
    blocks: list[ParsedBlockOut]
    diffs: list[BlockDiffOut] = []


class ExportAbtResponse(BaseModel):
    filename: str
    content: str


# --- Phase 2: DTCs, Mode 22 Live Data & Service Procedures ---


class DtcRecordOut(BaseModel):
    module: str
    code: str
    ftb: str
    full_code: str
    raw_hex: str
    status_byte: int
    status_flags: list[str]
    severity: str
    title: str
    system: str
    description: str
    ftb_description: str
    recommended_check: str
    snapshots: dict[str, str] = {}


class DtcScanResponse(BaseModel):
    scanned_modules: list[str]
    total_count: int
    dtcs: list[DtcRecordOut]
    failed_modules: list[str] = []


class DtcClearResponse(BaseModel):
    cleared_modules: list[str]
    remaining_dtcs: list[DtcRecordOut]
    failed_modules: list[str] = []


class PidDefinitionOut(BaseModel):
    id: str
    name: str
    module: str
    did: str
    unit: str
    min_value: float
    max_value: float
    color: str
    description: str


class LiveDataSampleRequest(BaseModel):
    pid_ids: list[str]
    report_progress: bool = False


class LiveDataPointOut(BaseModel):
    pid_id: str
    module: str
    value: float
    unit: str
    raw_hex: str


class LiveDataSampleResponse(BaseModel):
    timestamp: str
    epoch_ms: int
    points: list[LiveDataPointOut]
    errors: dict[str, str] = {}


class ServiceProcedureOut(BaseModel):
    id: str
    name: str
    module: str
    kind: str
    risk: str
    requires_write_mode: bool
    description: str


class ServiceProcedureRunResponse(BaseModel):
    procedure_id: str
    name: str
    module: str
    status: str  # "passed", "completed_with_warnings"
    detail: str
    raw_response_hex: str


# --- Automatic Full-Vehicle Master Backup ---


class MasterBackupModuleResultOut(BaseModel):
    acronym: str
    name: str
    bus: str
    status: str  # "saved" or "error"
    block_count: int
    filename: str | None = None
    error: str | None = None


class MasterBackupOut(BaseModel):
    master_id: str
    vin: str
    vehicle_name: str
    timestamp: str
    zip_filename: str
    module_count: int
    total_blocks: int
    modules: list[MasterBackupModuleResultOut]


# --- Session Change Log ---


class ChangeLogBlockChangeOut(BaseModel):
    block: str
    old_hex: str
    new_hex: str
    old_groups: list[str]
    new_groups: list[str]


class ChangeLogParameterChangeOut(BaseModel):
    parameter_id: str
    parameter_name: str
    block: str
    old_label: str
    new_label: str


class ChangeLogEntryOut(BaseModel):
    id: int
    timestamp: str
    kind: Literal["asbuilt_write", "dtc_clear", "service_procedure"]
    module: str
    bus: str | None = None
    summary: str
    verified: bool | None = None
    module_reset: bool | None = None
    backup_id: str | None = None
    block_changes: list[ChangeLogBlockChangeOut] = []
    parameter_changes: list[ChangeLogParameterChangeOut] = []
    details: dict[str, Any] = {}


class SessionChangeLogResponse(BaseModel):
    session_started_at: str | None = None
    vin: str | None = None
    vehicle_name: str | None = None
    entry_count: int
    entries: list[ChangeLogEntryOut]


class SaveChangeLogRequest(BaseModel):
    notes: str = ""
    format: Literal["txt", "json"] = "txt"


class SaveChangeLogResponse(BaseModel):
    filename: str
    saved_path: str
    format: str
    entry_count: int
    content: str


# --- Full & Partial Master Backup Restore ---


class MasterRestorePreviewRequest(BaseModel):
    master_id: str | None = None
    zip_base64: str | None = None
    zip_filename: str | None = None


class MasterRestoreModulePreviewOut(BaseModel):
    acronym: str
    name: str
    bus: str
    filename: str | None = None
    online: bool
    status: Literal["ready", "up_to_date", "offline", "error"]
    backup_block_count: int
    changed_block_count: int
    unchanged_block_count: int
    diffs: list[BlockDiffOut] = []
    error: str | None = None


class MasterRestorePreviewResponse(BaseModel):
    source_label: str
    master_id: str | None = None
    backup_vin: str | None = None
    live_vin: str | None = None
    vin_mismatch: bool = False
    total_modules: int
    ready_modules: int
    total_changed_blocks: int
    modules: list[MasterRestoreModulePreviewOut]


class MasterRestoreExecuteRequest(BaseModel):
    master_id: str | None = None
    zip_base64: str | None = None
    zip_filename: str | None = None
    mode: Literal["full", "partial"] = "full"
    modules: list[str] = []
    reset_modules: bool = True


class MasterRestoreModuleResultOut(BaseModel):
    acronym: str
    name: str
    bus: str
    status: Literal["restored", "skipped", "failed"]
    written_blocks: list[str] = []
    verified: bool | None = None
    module_reset: bool = False
    backup_id: str | None = None
    error: str | None = None


class MasterRestoreExecuteResponse(BaseModel):
    source_label: str
    mode: Literal["full", "partial"]
    restored_count: int
    skipped_count: int
    failed_count: int
    total_written_blocks: int
    modules: list[MasterRestoreModuleResultOut]




