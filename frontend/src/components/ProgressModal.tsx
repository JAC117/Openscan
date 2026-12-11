import { useEffect, useState } from "react";
import { Activity, Cpu, HardDriveDownload, Loader2, Radar } from "lucide-react";
import type { OperationProgress } from "../types/openscan";

interface ProgressModalProps {
  progress: OperationProgress;
}

function formatElapsed(seconds: number): string {
  const mins = Math.floor(seconds / 60);
  const secs = seconds % 60;
  return `${mins}:${secs.toString().padStart(2, "0")}`;
}

export function ProgressModal({ progress }: ProgressModalProps) {
  const [elapsedSec, setElapsedSec] = useState(0);

  useEffect(() => {
    setElapsedSec(0);
    const id = window.setInterval(() => {
      setElapsedSec((prev) => prev + 1);
    }, 1000);
    return () => window.clearInterval(id);
  }, [progress.operation, progress.title]);

  const isDeterminate = progress.percent !== null && progress.percent !== undefined;
  const pct = isDeterminate ? Math.max(0, Math.min(100, progress.percent ?? 0)) : 0;

  const busBadgeClass =
    progress.bus === "HS-CAN"
      ? "bg-sky-500/15 text-sky-300 border-sky-500/30"
      : progress.bus === "HS2-CAN"
        ? "bg-emerald-500/15 text-emerald-300 border-emerald-500/30"
        : "bg-violet-500/15 text-violet-300 border-violet-500/30";

  const Icon =
    progress.operation === "master_backup" ||
    progress.operation === "master_restore" ||
    progress.operation === "backup_restore_preview" ||
    progress.operation === "backup_export" ||
    progress.operation === "backup_compare" ||
    progress.operation === "backup_load"
      ? HardDriveDownload
      : progress.operation === "detect_port"
        ? Radar
        : progress.operation === "pid_scan"
          ? Activity
          : Cpu;

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-live="polite"
      className="fixed inset-0 z-[60] flex items-center justify-center bg-slate-950/75 backdrop-blur-xs p-4"
    >
      <div className="w-full max-w-md rounded-2xl border border-slate-700/80 bg-slate-900 shadow-2xl overflow-hidden">
        {/* Header */}
        <div className="flex items-center gap-3 border-b border-slate-800 bg-slate-900/95 px-5 py-4">
          <div className="relative flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-sky-500/15 border border-sky-500/30 text-sky-400">
            <Icon className="h-5 w-5" />
            <Loader2 className="h-3.5 w-3.5 animate-spin text-sky-300 absolute -bottom-1 -right-1 rounded-full bg-slate-900" />
          </div>
          <div className="min-w-0 flex-1">
            <h3 className="truncate text-sm font-semibold text-slate-100">
              {progress.title || "Working..."}
            </h3>
            <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[11px] font-mono text-slate-400">
              <span>Elapsed {formatElapsed(elapsedSec)}</span>
              {progress.bus && (
                <span className={`rounded border px-1.5 py-0.2 text-[10px] font-semibold ${busBadgeClass}`}>
                  {progress.bus}
                </span>
              )}
              {progress.module && (
                <span className="rounded bg-slate-800 px-1.5 py-0.2 text-[10px] font-semibold text-slate-200">
                  {progress.module}
                </span>
              )}
            </div>
          </div>
        </div>

        {/* Body */}
        <div className="px-5 py-4 space-y-3">
          <p className="min-h-[2.25rem] text-xs leading-relaxed text-slate-300">
            {progress.detail || "Communicating over CAN bus, please keep ignition ON..."}
          </p>

          {/* Progress Bar */}
          <div className="space-y-1.5">
            <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-800 border border-slate-700/60">
              {isDeterminate ? (
                <div
                  className="h-full rounded-full bg-gradient-to-r from-sky-500 to-emerald-400 transition-all duration-200 ease-out"
                  style={{ width: `${Math.max(4, pct)}%` }}
                />
              ) : (
                <div className="h-full w-1/2 rounded-full bg-gradient-to-r from-sky-500/30 via-sky-400 to-emerald-400/40 animate-pulse mx-auto" />
              )}
            </div>

            <div className="flex items-center justify-between text-[11px] font-mono text-slate-400">
              <span>
                {isDeterminate
                  ? progress.total > 0
                    ? `${progress.current} / ${progress.total} (${pct}%)`
                    : `${pct}%`
                  : "Scanning live ECU data..."}
              </span>
              {progress.blocks_read > 0 && (
                <span className="text-sky-300 font-semibold">
                  {progress.operation === "scan"
                    ? `${progress.blocks_read} modules found`
                    : progress.operation === "pid_scan"
                      ? `${progress.blocks_read} PIDs responding`
                      : progress.operation === "master_restore"
                        ? `${progress.blocks_read} blocks restored`
                        : progress.operation === "backup_restore_preview"
                          ? `${progress.blocks_read} diffs found`
                          : `${progress.blocks_read} blocks read`}
                </span>
              )}
            </div>
          </div>

          <div className="rounded-lg bg-slate-950/70 border border-slate-800/80 px-3 py-2 text-[11px] text-slate-500">
            Do not unplug your OBD-II adapter or turn off ignition while data is being read.
          </div>
        </div>
      </div>
    </div>
  );
}
