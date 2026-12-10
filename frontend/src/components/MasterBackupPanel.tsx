import { useEffect, useState } from "react";
import {
  Archive,
  CheckCircle2,
  Download,
  HardDriveDownload,
  History,
  Play,
  RefreshCw,
  XCircle,
} from "lucide-react";
import { api } from "../api/client";
import type { DiscoveredModule, MasterBackup } from "../types/openscan";
import { formatDateTime } from "../utils/datetime";

interface MasterBackupPanelProps {
  modules: DiscoveredModule[];
  autoBackupOnConnect: boolean;
  onToggleAutoBackup: (enabled: boolean) => void;
  latestRun: MasterBackup | null;
  onLatestRunChange: (backup: MasterBackup) => void;
  onNotify: (kind: "info" | "success" | "error", text: string) => void;
  onProgressStart?: (title: string, detail: string, operation?: string) => void;
  onProgressEnd?: () => void;
}

export function MasterBackupPanel({
  modules,
  autoBackupOnConnect,
  onToggleAutoBackup,
  latestRun,
  onLatestRunChange,
  onNotify,
  onProgressStart,
  onProgressEnd,
}: MasterBackupPanelProps) {
  const [history, setHistory] = useState<MasterBackup[]>([]);
  const [running, setRunning] = useState(false);

  const loadHistory = async () => {
    try {
      const list = await api.listMasterBackups();
      setHistory(list);
    } catch {
      setHistory([]);
    }
  };

  useEffect(() => {
    void loadHistory();
  }, [latestRun]);

  const handleRunMasterBackup = async () => {
    try {
      setRunning(true);
      onProgressStart?.(
        "Running Full-Vehicle Master Backup",
        `Reading all ${modules.length} discovered module(s) across HS-CAN, HS2-CAN & MS-CAN...`,
        "master_backup"
      );
      const result = await api.runMasterBackup();
      onLatestRunChange(result);
      await loadHistory();
      onNotify(
        "success",
        `Master Backup complete: saved ${result.module_count} modules (${result.total_blocks} blocks) into ${result.zip_filename}.`
      );
    } catch (err) {
      onNotify("error", err instanceof Error ? err.message : "Master Backup failed");
    } finally {
      setRunning(false);
      onProgressEnd?.();
    }
  };

  const activeReport = latestRun ?? history[0] ?? null;

  return (
    <div className="space-y-4">
      {/* Hero Action Bar */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-4 flex flex-wrap items-center justify-between gap-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2">
            <HardDriveDownload className="h-4 w-4 text-sky-400" />
            <h2 className="text-sm font-semibold text-slate-100">
              Automatic Full-Vehicle Master Backup
            </h2>
          </div>
          <p className="text-xs text-slate-400 max-w-xl">
            Systematically switches across HS-CAN, HS2-CAN &amp; MS-CAN, reads every discovered
            module ({modules.length} online), verifies Ford checksums, and saves individual{" "}
            <code className="text-sky-300">.abt</code> files plus a bundled{" "}
            <code className="text-sky-300">Master_Backup.zip</code> with zero user prompts.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <label className="inline-flex items-center gap-2 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-300 cursor-pointer select-none">
            <input
              type="checkbox"
              checked={autoBackupOnConnect}
              onChange={(e) => onToggleAutoBackup(e.target.checked)}
              className="h-3.5 w-3.5 rounded accent-sky-500"
            />
            Auto-Backup on Connect
          </label>

          <button
            onClick={() => void handleRunMasterBackup()}
            disabled={running}
            className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-sky-600 px-4 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-50 cursor-pointer"
          >
            {running ? (
              <>
                <RefreshCw className="h-3.5 w-3.5 animate-spin" />
                Backing Up All Modules...
              </>
            ) : (
              <>
                <Play className="h-3.5 w-3.5" />
                Run Full Master Backup
              </>
            )}
          </button>
        </div>
      </div>

      {/* Latest / Active Master Backup Breakdown */}
      {activeReport && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/60 overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 bg-slate-900/90 px-4 py-3">
            <div>
              <div className="flex items-center gap-2 text-xs font-semibold text-slate-100">
                <Archive className="h-4 w-4 text-emerald-400" />
                <span>{activeReport.zip_filename}</span>
              </div>
              <div className="mt-0.5 text-[11px] font-mono text-slate-400">
                VIN: {activeReport.vin} • {activeReport.module_count} modules •{" "}
                {activeReport.total_blocks} blocks •{" "}
                {formatDateTime(activeReport.timestamp)}
              </div>
            </div>

            <a
              href={api.masterBackupDownloadUrl(activeReport.master_id)}
              download={activeReport.zip_filename}
              className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-emerald-500 transition"
            >
              <Download className="h-3.5 w-3.5" />
              Download Master_Backup.zip
            </a>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-slate-800 bg-slate-950/60 text-[11px] uppercase tracking-wider text-slate-400">
                  <th className="px-4 py-2 font-semibold">Module</th>
                  <th className="px-3 py-2 font-semibold">Bus</th>
                  <th className="px-3 py-2 font-semibold">Blocks</th>
                  <th className="px-3 py-2 font-semibold">Saved File</th>
                  <th className="px-3 py-2 text-right font-semibold">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {activeReport.modules.map((mod) => (
                  <tr key={mod.acronym} className="hover:bg-slate-800/30">
                    <td className="px-4 py-2.5">
                      <span className="font-mono font-bold text-slate-100">{mod.acronym}</span>
                      <span className="ml-2 text-slate-400">{mod.name}</span>
                    </td>
                    <td className="px-3 py-2.5 font-mono">
                      <span
                        className={`rounded px-1.5 py-0.5 text-[10px] font-semibold ${
                          mod.bus === "HS-CAN"
                            ? "bg-sky-500/15 text-sky-300"
                            : mod.bus === "HS2-CAN"
                              ? "bg-emerald-500/15 text-emerald-300"
                              : "bg-violet-500/15 text-violet-300"
                        }`}
                      >
                        {mod.bus}
                      </span>
                    </td>
                    <td className="px-3 py-2.5 font-mono text-slate-300">{mod.block_count}</td>
                    <td className="px-3 py-2.5 font-mono text-[11px] text-slate-400">
                      {mod.filename ?? mod.error ?? "—"}
                    </td>
                    <td className="px-3 py-2.5 text-right">
                      {mod.status === "saved" ? (
                        <span className="inline-flex items-center gap-1 rounded bg-emerald-500/10 border border-emerald-500/25 px-2 py-0.5 text-[11px] text-emerald-300">
                          <CheckCircle2 className="h-3 w-3" />
                          Saved
                        </span>
                      ) : mod.status === "skipped" ? (
                        <span className="inline-flex items-center gap-1 rounded bg-slate-500/10 border border-slate-600/40 px-2 py-0.5 text-[11px] text-slate-400">
                          No As-Built
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 rounded bg-rose-500/10 border border-rose-500/25 px-2 py-0.5 text-[11px] text-rose-300">
                          <XCircle className="h-3 w-3" />
                          Error
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Master Backup History */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4 space-y-2.5">
        <div className="flex items-center gap-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
          <History className="h-3.5 w-3.5 text-sky-400" />
          Saved Master Backup Archives ({history.length})
        </div>
        {history.length === 0 ? (
          <div className="rounded-lg border border-dashed border-slate-800 p-6 text-center text-xs text-slate-500">
            No Master Backups saved yet. Click <strong>Run Full Master Backup</strong> above to
            automatically back up all modules on this vehicle.
          </div>
        ) : (
          <div className="space-y-2">
            {history.map((item) => (
              <div
                key={item.master_id}
                className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/70 px-3.5 py-2.5 text-xs"
              >
                <div>
                  <div className="font-mono font-medium text-slate-200">{item.zip_filename}</div>
                  <div className="text-[11px] text-slate-500">
                    {item.module_count} modules • {item.total_blocks} blocks •{" "}
                    {formatDateTime(item.timestamp)}
                  </div>
                </div>
                <a
                  href={api.masterBackupDownloadUrl(item.master_id)}
                  download={item.zip_filename}
                  className="inline-flex items-center gap-1.5 rounded-md border border-sky-500/40 bg-sky-500/15 px-3 py-1 text-xs font-medium text-sky-300 hover:bg-sky-500/25"
                >
                  <Download className="h-3.5 w-3.5" />
                  Download .zip
                </a>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
