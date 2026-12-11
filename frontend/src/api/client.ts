import type {
  AdapterOption,
  AsBuiltPreviewResponse,
  AsBuiltWriteResponse,
  AutoDetectPortResponse,
  BackupMetadata,
  ConnectionStatus,
  DtcClearResponse,
  DtcScanResponse,
  LiveDataSampleResponse,
  MasterBackup,
  MasterRestoreExecuteResponse,
  MasterRestorePreviewResponse,
  ModuleAsBuilt,
  OperationProgress,
  ParseFileResponse,
  PidDefinition,
  SaveChangeLogResponse,
  ScanResponse,
  ServiceProcedure,
  ServiceProcedureRunResponse,
  SessionChangeLogResponse,
  VehicleProfileSummary,
} from "../types/openscan";

async function apiFetch<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
    ...init,
  });
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = (await res.json()) as { detail?: string };
      if (body.detail) detail = body.detail;
    } catch {
      // ignore non-JSON error body
    }
    throw new Error(detail);
  }
  return (await res.json()) as T;
}

export const api = {
  listAdapters: () => apiFetch<AdapterOption[]>("/api/v1/adapters"),
  autoDetectPort: () =>
    apiFetch<AutoDetectPortResponse>("/api/v1/adapters/auto-detect", { method: "POST" }),
  getProgress: () => apiFetch<OperationProgress>("/api/v1/progress"),
  listProfiles: () => apiFetch<VehicleProfileSummary[]>("/api/v1/profiles"),
  getConnection: () => apiFetch<ConnectionStatus>("/api/v1/connection"),
  connect: (payload: {
    adapter_type: string;
    profile_id?: string;
    port?: string | null;
    channel?: string | null;
  }) =>
    apiFetch<ConnectionStatus>("/api/v1/connection/connect", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  disconnect: () =>
    apiFetch<ConnectionStatus>("/api/v1/connection/disconnect", { method: "POST" }),
  setSafetyMode: (write_enabled: boolean) =>
    apiFetch<ConnectionStatus>("/api/v1/connection/safety", {
      method: "POST",
      body: JSON.stringify({ write_enabled }),
    }),
  scanVehicle: () => apiFetch<ScanResponse>("/api/v1/vehicle/scan", { method: "POST" }),
  readModuleAsBuilt: (acronym: string) =>
    apiFetch<ModuleAsBuilt>(`/api/v1/modules/${encodeURIComponent(acronym)}/asbuilt`),
  previewAsBuilt: (acronym: string, blocks: Record<string, string>) =>
    apiFetch<AsBuiltPreviewResponse>(
      `/api/v1/modules/${encodeURIComponent(acronym)}/asbuilt/preview`,
      {
        method: "POST",
        body: JSON.stringify({ blocks }),
      }
    ),
  writeAsBuilt: (
    acronym: string,
    blocks: Record<string, string>,
    reset_module: boolean
  ) =>
    apiFetch<AsBuiltWriteResponse>(
      `/api/v1/modules/${encodeURIComponent(acronym)}/asbuilt/write`,
      {
        method: "POST",
        body: JSON.stringify({ blocks, reset_module }),
      }
    ),
  exportModuleAbt: (acronym: string) =>
    apiFetch<{ filename: string; content: string }>(
      `/api/v1/modules/${encodeURIComponent(acronym)}/asbuilt/export`
    ),
  parseAsBuiltFile: (filename: string, content: string, compare_module?: string) =>
    apiFetch<ParseFileResponse>("/api/v1/asbuilt/parse", {
      method: "POST",
      body: JSON.stringify({ filename, content, compare_module }),
    }),
  listBackups: (module?: string) =>
    apiFetch<BackupMetadata[]>(
      module ? `/api/v1/backups?module=${encodeURIComponent(module)}` : "/api/v1/backups"
    ),
  loadBackupBlocks: (backupId: string) =>
    apiFetch<Record<string, string>>(`/api/v1/backups/${encodeURI(backupId)}`),
  clearBusMonitor: () =>
    apiFetch<{ cleared: boolean }>("/api/v1/bus-monitor/clear", { method: "POST" }),
  // Phase 2
  scanDtcs: (module?: string) =>
    apiFetch<DtcScanResponse>(
      module ? `/api/v1/dtcs/scan?module=${encodeURIComponent(module)}` : "/api/v1/dtcs/scan",
      { method: "POST" }
    ),
  clearDtcs: (module?: string) =>
    apiFetch<DtcClearResponse>(
      module ? `/api/v1/dtcs/clear?module=${encodeURIComponent(module)}` : "/api/v1/dtcs/clear",
      { method: "POST" }
    ),
  listLivePids: () => apiFetch<PidDefinition[]>("/api/v1/live-data/pids"),
  sampleLiveData: (pid_ids: string[], report_progress = false) =>
    apiFetch<LiveDataSampleResponse>("/api/v1/live-data/sample", {
      method: "POST",
      body: JSON.stringify({ pid_ids, report_progress }),
    }),
  scanLivePids: () =>
    apiFetch<LiveDataSampleResponse>("/api/v1/live-data/scan", {
      method: "POST",
    }),
  listProcedures: () => apiFetch<ServiceProcedure[]>("/api/v1/procedures"),
  runProcedure: (procedureId: string) =>
    apiFetch<ServiceProcedureRunResponse>(
      `/api/v1/procedures/${encodeURIComponent(procedureId)}/run`,
      { method: "POST" }
    ),
  // Automatic Master Backup & Restore
  runMasterBackup: () =>
    apiFetch<MasterBackup>("/api/v1/backups/master/run", { method: "POST" }),
  listMasterBackups: () => apiFetch<MasterBackup[]>("/api/v1/backups/master"),
  masterBackupDownloadUrl: (masterId: string) =>
    `/api/v1/backups/master/${encodeURI(masterId)}/download`,
  previewMasterRestore: (payload: {
    master_id?: string;
    zip_base64?: string;
    zip_filename?: string;
  }) =>
    apiFetch<MasterRestorePreviewResponse>("/api/v1/backups/master/restore/preview", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  executeMasterRestore: (payload: {
    master_id?: string;
    zip_base64?: string;
    zip_filename?: string;
    mode: "full" | "partial";
    modules: string[];
    reset_modules: boolean;
  }) =>
    apiFetch<MasterRestoreExecuteResponse>("/api/v1/backups/master/restore/execute", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  // Session Change Log
  getChangeLog: () => apiFetch<SessionChangeLogResponse>("/api/v1/changelog"),
  saveChangeLog: (notes = "", format: "txt" | "json" = "txt") =>
    apiFetch<SaveChangeLogResponse>("/api/v1/changelog/save", {
      method: "POST",
      body: JSON.stringify({ notes, format }),
    }),
  clearChangeLog: () =>
    apiFetch<{ cleared: boolean }>("/api/v1/changelog/clear", { method: "POST" }),
};
