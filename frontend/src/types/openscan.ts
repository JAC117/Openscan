export interface AdapterOption {
  id: string;
  adapter_type: "elm327" | "socketcan";
  label: string;
  description: string;
  port?: string | null;
  channel?: string | null;
}

export interface AutoDetectPortResponse {
  found: boolean;
  port?: string | null;
  baudrate?: number | null;
  firmware?: string | null;
  is_stn: boolean;
  description: string;
  adapters: AdapterOption[];
}

export interface OperationProgress {
  active: boolean;
  operation: string;
  title: string;
  detail: string;
  current: number;
  total: number;
  percent: number | null;
  module?: string | null;
  bus?: string | null;
  blocks_read: number;
}

export interface VehicleProfileSummary {
  id: string;
  display_name: string;
  make: string;
  model: string;
  platform: string;
  module_count: number;
}

export interface ConnectionStatus {
  connected: boolean;
  adapter_type?: string | null;
  adapter_name?: string | null;
  firmware?: string | null;
  current_bus: string;
  write_enabled: boolean;
  profile_id?: string | null;
  vehicle_name?: string | null;
  vin?: string | null;
}

export interface DiscoveredModule {
  acronym: string;
  name: string;
  bus: "HS-CAN" | "HS2-CAN" | "MS-CAN";
  tx_id: string;
  rx_id: string;
  part_number: string;
  strategy: string;
  block_count: number;
  parameter_count: number;
}

export interface ScanResponse {
  vin: string;
  profile_id: string;
  vehicle_name: string;
  modules: DiscoveredModule[];
}

export interface ParameterOption {
  label: string;
  value: number;
}

export interface DecodedParameter {
  id: string;
  name: string;
  category: string;
  block: string;
  byte_index: number;
  mask: number;
  mask_hex: string;
  risk: "low" | "medium" | "caution";
  description: string;
  current_value: number;
  current_label: string;
  options: ParameterOption[];
}

export interface AsBuiltBlock {
  block: string;
  did: string;
  data_length: number;
  data_hex: string;
  checksum: string;
  groups: string[];
  checksum_valid: boolean;
  description: string;
}

export interface ReferenceParameter {
  name: string;
  reference_value: string;
}

export interface ModuleAsBuilt {
  acronym: string;
  name: string;
  bus: "HS-CAN" | "HS2-CAN" | "MS-CAN";
  tx_id: string;
  part_number: string;
  strategy: string;
  blocks: AsBuiltBlock[];
  parameters: DecodedParameter[];
  reference_parameters?: ReferenceParameter[];
}

export interface BlockDiff {
  label: string;
  current_hex: string;
  target_hex: string;
  current_checksum: string;
  target_checksum: string;
  changed_byte_indices: number[];
}

export interface AffectedParameterDiff {
  id: string;
  name: string;
  block: string;
  old_label: string;
  new_label: string;
  risk: string;
}

export interface AsBuiltPreviewResponse {
  acronym: string;
  has_changes: boolean;
  block_diffs: BlockDiff[];
  affected_parameters: AffectedParameterDiff[];
}

export interface BackupMetadata {
  backup_id: string;
  vin: string;
  module_acronym: string;
  timestamp: string;
  filename: string;
  reason: string;
  block_count: number;
}

export interface AsBuiltWriteResponse {
  acronym: string;
  written_blocks: string[];
  verified: boolean;
  module_reset: boolean;
  backup: BackupMetadata;
  updated_module: ModuleAsBuilt;
}

export interface ParsedBlock {
  label: string;
  data_hex: string;
  checksum: string;
  expected_checksum: string;
  checksum_valid: boolean;
  groups: string[];
}

export interface ParseFileResponse {
  file_format: string;
  vin?: string | null;
  blocks: ParsedBlock[];
  diffs: BlockDiff[];
}

export interface BusFrameEvent {
  timestamp: string;
  direction: "TX" | "RX";
  bus: "HS-CAN" | "HS2-CAN" | "MS-CAN";
  can_id: string;
  data_hex: string;
  uds_summary: string;
}

// --- Phase 2 Types ---

export interface DtcRecord {
  module: string;
  code: string;
  ftb: string;
  full_code: string;
  raw_hex: string;
  status_byte: number;
  status_flags: string[];
  severity: "active" | "pending" | "stored";
  title: string;
  system: string;
  description: string;
  ftb_description: string;
  recommended_check: string;
}

export interface DtcScanResponse {
  scanned_modules: string[];
  total_count: number;
  dtcs: DtcRecord[];
  failed_modules?: string[];
}

export interface DtcClearResponse {
  cleared_modules: string[];
  remaining_dtcs: DtcRecord[];
  failed_modules?: string[];
}

export interface PidDefinition {
  id: string;
  name: string;
  module: string;
  did: string;
  unit: string;
  min_value: number;
  max_value: number;
  color: string;
  description: string;
}

export interface LiveDataPoint {
  pid_id: string;
  module: string;
  value: number;
  unit: string;
  raw_hex: string;
}

export interface LiveDataSampleResponse {
  timestamp: string;
  epoch_ms: number;
  points: LiveDataPoint[];
  errors?: Record<string, string>;
}

export interface ServiceProcedure {
  id: string;
  name: string;
  module: string;
  kind: "routine" | "reset";
  risk: "low" | "medium" | "caution";
  requires_write_mode: boolean;
  description: string;
}

export interface ServiceProcedureRunResponse {
  procedure_id: string;
  name: string;
  module: string;
  status: "passed" | "completed_with_warnings";
  detail: string;
  raw_response_hex: string;
}

export interface MasterBackupModuleResult {
  acronym: string;
  name: string;
  bus: "HS-CAN" | "HS2-CAN" | "MS-CAN";
  status: "saved" | "skipped" | "error";
  block_count: number;
  filename?: string | null;
  error?: string | null;
}

export interface MasterBackup {
  master_id: string;
  vin: string;
  vehicle_name: string;
  timestamp: string;
  zip_filename: string;
  module_count: number;
  total_blocks: number;
  modules: MasterBackupModuleResult[];
}

export interface ChangeLogBlockChange {
  block: string;
  old_hex: string;
  new_hex: string;
  old_groups: string[];
  new_groups: string[];
}

export interface ChangeLogParameterChange {
  parameter_id: string;
  parameter_name: string;
  block: string;
  old_label: string;
  new_label: string;
}

export interface ChangeLogEntry {
  id: number;
  timestamp: string;
  kind: "asbuilt_write" | "dtc_clear" | "service_procedure";
  module: string;
  bus?: string | null;
  summary: string;
  verified?: boolean | null;
  module_reset?: boolean | null;
  backup_id?: string | null;
  block_changes: ChangeLogBlockChange[];
  parameter_changes: ChangeLogParameterChange[];
  details: Record<string, unknown>;
}

export interface SessionChangeLogResponse {
  session_started_at?: string | null;
  vin?: string | null;
  vehicle_name?: string | null;
  entry_count: number;
  entries: ChangeLogEntry[];
}

export interface SaveChangeLogResponse {
  filename: string;
  saved_path: string;
  format: "txt" | "json";
  entry_count: number;
  content: string;
}

export interface MasterRestoreModulePreview {
  acronym: string;
  name: string;
  bus: "HS-CAN" | "HS2-CAN" | "MS-CAN" | string;
  filename?: string | null;
  online: boolean;
  status: "ready" | "up_to_date" | "offline" | "error";
  backup_block_count: number;
  changed_block_count: number;
  unchanged_block_count: number;
  diffs: BlockDiff[];
  error?: string | null;
}

export interface MasterRestorePreviewResponse {
  source_label: string;
  master_id?: string | null;
  backup_vin?: string | null;
  live_vin?: string | null;
  vin_mismatch: boolean;
  total_modules: number;
  ready_modules: number;
  total_changed_blocks: number;
  modules: MasterRestoreModulePreview[];
}

export interface MasterRestoreModuleResult {
  acronym: string;
  name: string;
  bus: string;
  status: "restored" | "skipped" | "failed";
  written_blocks: string[];
  verified?: boolean | null;
  module_reset: boolean;
  backup_id?: string | null;
  error?: string | null;
}

export interface MasterRestoreExecuteResponse {
  source_label: string;
  mode: "full" | "partial";
  restored_count: number;
  skipped_count: number;
  failed_count: number;
  total_written_blocks: number;
  modules: MasterRestoreModuleResult[];
}




