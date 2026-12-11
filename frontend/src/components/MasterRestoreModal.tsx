import { Fragment, useMemo, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Lock,
  RotateCcw,
  ShieldAlert,
  X,
  XCircle,
} from "lucide-react";
import type {
  MasterRestoreExecuteResponse,
  MasterRestorePreviewResponse,
} from "../types/openscan";

interface MasterRestoreModalProps {
  preview: MasterRestorePreviewResponse;
  writeEnabled: boolean;
  busy: boolean;
  result: MasterRestoreExecuteResponse | null;
  onExecute: (options: {
    mode: "full" | "partial";
    modules: string[];
    resetModules: boolean;
  }) => void;
  onClose: () => void;
}

export function MasterRestoreModal({
  preview,
  writeEnabled,
  busy,
  result,
  onExecute,
  onClose,
}: MasterRestoreModalProps) {
  const readyAcronyms = useMemo(
    () => preview.modules.filter((m) => m.online && m.changed_block_count > 0).map((m) => m.acronym),
    [preview.modules]
  );
  const onlineAcronyms = useMemo(
    () => preview.modules.filter((m) => m.online).map((m) => m.acronym),
    [preview.modules]
  );

  const [restoreMode, setRestoreMode] = useState<"full" | "partial">("full");
  const [selectedModules, setSelectedModules] = useState<string[]>(() =>
    readyAcronyms.length > 0 ? readyAcronyms : onlineAcronyms
  );
  const [resetModules, setResetModules] = useState(true);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});

  const effectiveModules = useMemo(() => {
    if (restoreMode === "full") {
      return readyAcronyms;
    }
    return selectedModules;
  }, [restoreMode, readyAcronyms, selectedModules]);

  const effectiveBlockCount = useMemo(() => {
    const sel = new Set(effectiveModules);
    return preview.modules
      .filter((m) => sel.has(m.acronym))
      .reduce((acc, m) => acc + m.changed_block_count, 0);
  }, [preview.modules, effectiveModules]);

  const toggleModule = (acronym: string) => {
    setRestoreMode("partial");
    setSelectedModules((prev) =>
      prev.includes(acronym) ? prev.filter((x) => x !== acronym) : [...prev, acronym]
    );
  };

  const toggleExpand = (acronym: string) => {
    setExpanded((prev) => ({ ...prev, [acronym]: !prev[acronym] }));
  };

  const handleModeSwitch = (mode: "full" | "partial") => {
    setRestoreMode(mode);
    if (mode === "full") {
      setSelectedModules(readyAcronyms.length > 0 ? readyAcronyms : onlineAcronyms);
    }
  };

  const canRestore =
    writeEnabled && !busy && effectiveModules.length > 0 && effectiveBlockCount > 0;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 backdrop-blur-xs p-4">
      <div className="w-full max-w-4xl max-h-[90vh] flex flex-col rounded-2xl border border-slate-700 bg-slate-900 shadow-2xl overflow-hidden">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-amber-500/15 border border-amber-500/35 text-amber-400">
              <RotateCcw className="h-5 w-5" />
            </div>
            <div className="min-w-0">
              <h2 className="truncate text-sm font-semibold text-slate-100">
                {result ? "Backup Restore Complete" : "Restore Vehicle As-Built Backup"}
              </h2>
              <p className="truncate text-xs font-mono text-slate-400">
                {preview.source_label} • Backup VIN: {preview.backup_vin ?? "UNKNOWN"} •{" "}
                {preview.ready_modules} of {preview.total_modules} module(s) have differences (
                {preview.total_changed_blocks} block(s))
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            disabled={busy}
            aria-label="Close Restore Modal"
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100 disabled:opacity-40 cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-4">
          {result ? (
            <>
              {/* Post-Restore Summary Banner */}
              <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
                <div className="rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-3">
                  <div className="text-[11px] uppercase tracking-wider text-emerald-300">
                    Restored
                  </div>
                  <div className="mt-0.5 font-mono text-xl font-bold text-emerald-200">
                    {result.restored_count} module(s)
                  </div>
                  <div className="text-[11px] text-emerald-300/80">
                    {result.total_written_blocks} block(s) written
                  </div>
                </div>
                <div className="rounded-xl border border-slate-700 bg-slate-950/60 p-3">
                  <div className="text-[11px] uppercase tracking-wider text-slate-400">Skipped</div>
                  <div className="mt-0.5 font-mono text-xl font-bold text-slate-200">
                    {result.skipped_count} module(s)
                  </div>
                  <div className="text-[11px] text-slate-500">Unchanged or offline</div>
                </div>
                <div
                  className={`rounded-xl border p-3 ${
                    result.failed_count > 0
                      ? "border-rose-500/40 bg-rose-500/10"
                      : "border-slate-800 bg-slate-950/40"
                  }`}
                >
                  <div className="text-[11px] uppercase tracking-wider text-slate-400">Failed</div>
                  <div
                    className={`mt-0.5 font-mono text-xl font-bold ${
                      result.failed_count > 0 ? "text-rose-300" : "text-slate-400"
                    }`}
                  >
                    {result.failed_count} module(s)
                  </div>
                  <div className="text-[11px] text-slate-500">
                    {result.failed_count > 0 ? "Pre-write backup & rollback armed" : "No errors"}
                  </div>
                </div>
              </div>

              {/* Per-module Result Table */}
              <div className="rounded-xl border border-slate-800 bg-slate-950/60 overflow-hidden">
                <table className="w-full border-collapse text-left text-xs">
                  <thead>
                    <tr className="border-b border-slate-800 bg-slate-900/80 text-[11px] uppercase tracking-wider text-slate-400">
                      <th className="px-4 py-2 font-semibold">Module</th>
                      <th className="px-3 py-2 font-semibold">Bus</th>
                      <th className="px-3 py-2 font-semibold">Written</th>
                      <th className="px-3 py-2 font-semibold">Details / Pre-Restore Backup</th>
                      <th className="px-3 py-2 text-right font-semibold">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {result.modules.map((mod) => (
                      <tr key={mod.acronym}>
                        <td className="px-4 py-2.5">
                          <span className="font-mono font-bold text-slate-100">{mod.acronym}</span>
                          <span className="ml-2 text-slate-400">{mod.name}</span>
                        </td>
                        <td className="px-3 py-2.5 font-mono text-[11px] text-slate-300">
                          {mod.bus}
                        </td>
                        <td className="px-3 py-2.5 font-mono text-slate-300">
                          {mod.written_blocks.length}
                        </td>
                        <td className="px-3 py-2.5 font-mono text-[11px] text-slate-400">
                          {mod.error
                            ? mod.error
                            : mod.backup_id
                              ? `Verified=${mod.verified ? "Yes" : "No"} • Reset=${mod.module_reset ? "Yes" : "No"} • Backup: ${mod.backup_id}`
                              : "—"}
                        </td>
                        <td className="px-3 py-2.5 text-right">
                          {mod.status === "restored" ? (
                            <span className="inline-flex items-center gap-1 rounded bg-emerald-500/15 border border-emerald-500/30 px-2 py-0.5 text-[11px] text-emerald-300">
                              <CheckCircle2 className="h-3 w-3" />
                              Restored
                            </span>
                          ) : mod.status === "skipped" ? (
                            <span className="inline-flex items-center gap-1 rounded bg-slate-800 border border-slate-700 px-2 py-0.5 text-[11px] text-slate-400">
                              Skipped
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1 rounded bg-rose-500/15 border border-rose-500/30 px-2 py-0.5 text-[11px] text-rose-300">
                              <XCircle className="h-3 w-3" />
                              Failed
                            </span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          ) : (
            <>
              {/* VIN Mismatch Warning */}
              {preview.vin_mismatch && (
                <div className="flex items-start gap-2.5 rounded-xl border border-rose-500/45 bg-rose-500/10 p-3.5 text-xs text-rose-200">
                  <ShieldAlert className="h-4 w-4 shrink-0 text-rose-400 mt-0.5" />
                  <div>
                    <strong className="text-rose-100">VIN Mismatch Detected!</strong> This backup
                    belongs to VIN <code className="font-mono font-bold">{preview.backup_vin}</code>
                    , but the connected vehicle reports VIN{" "}
                    <code className="font-mono font-bold">{preview.live_vin}</code>. Writing As-Built
                    data from a different vehicle can cause module faults — use{" "}
                    <strong>Partial Restore</strong> and inspect every block diff carefully before
                    proceeding.
                  </div>
                </div>
              )}

              {/* Read-Only Safety Lock Notice */}
              {!writeEnabled && (
                <div className="flex items-center gap-2 rounded-xl border border-amber-500/35 bg-amber-500/10 px-4 py-2.5 text-xs text-amber-200">
                  <Lock className="h-4 w-4 shrink-0 text-amber-400" />
                  <span>
                    Openscan is in <strong>Read-Only Safe Mode</strong>. Close this dialog and click{" "}
                    <strong>Read-Only Safe Mode</strong> in the top bar to unlock Write Mode before
                    restoring modules.
                  </span>
                </div>
              )}

              {/* Restore Mode Selector */}
              <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3.5 flex flex-wrap items-center justify-between gap-3">
                <div className="space-y-1">
                  <div className="text-xs font-semibold text-slate-200">Restore Scope Setting</div>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => handleModeSwitch("full")}
                      className={`rounded-lg border px-3 py-1.5 text-xs font-semibold transition cursor-pointer ${
                        restoreMode === "full"
                          ? "border-sky-500 bg-sky-500/20 text-sky-200"
                          : "border-slate-700 bg-slate-900 text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      Full Backup Restore ({readyAcronyms.length} changed module
                      {readyAcronyms.length === 1 ? "" : "s"})
                    </button>
                    <button
                      type="button"
                      onClick={() => handleModeSwitch("partial")}
                      className={`rounded-lg border px-3 py-1.5 text-xs font-semibold transition cursor-pointer ${
                        restoreMode === "partial"
                          ? "border-sky-500 bg-sky-500/20 text-sky-200"
                          : "border-slate-700 bg-slate-900 text-slate-400 hover:text-slate-200"
                      }`}
                    >
                      Partial Restore (Choose Modules)
                    </button>
                  </div>
                </div>

                {restoreMode === "partial" && (
                  <div className="flex flex-wrap items-center gap-1.5 text-[11px]">
                    <button
                      type="button"
                      onClick={() => setSelectedModules(readyAcronyms)}
                      className="rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-slate-200 hover:bg-slate-700 cursor-pointer"
                    >
                      Changed Only ({readyAcronyms.length})
                    </button>
                    <button
                      type="button"
                      onClick={() => setSelectedModules(onlineAcronyms)}
                      className="rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-slate-200 hover:bg-slate-700 cursor-pointer"
                    >
                      Select All Online ({onlineAcronyms.length})
                    </button>
                    <button
                      type="button"
                      onClick={() => setSelectedModules([])}
                      className="rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-slate-400 hover:text-slate-200 cursor-pointer"
                    >
                      Clear
                    </button>
                  </div>
                )}
              </div>

              {/* Module Selection & Diff Table */}
              <div className="rounded-xl border border-slate-800 bg-slate-950/60 overflow-hidden">
                <table className="w-full border-collapse text-left text-xs">
                  <thead>
                    <tr className="border-b border-slate-800 bg-slate-900/90 text-[11px] uppercase tracking-wider text-slate-400">
                      <th className="w-10 px-3 py-2 text-center">Sel</th>
                      <th className="px-3 py-2 font-semibold">Module</th>
                      <th className="px-3 py-2 font-semibold">Bus</th>
                      <th className="px-3 py-2 font-semibold">Backup Blocks</th>
                      <th className="px-3 py-2 font-semibold">Differences vs Live</th>
                      <th className="px-3 py-2 text-right font-semibold">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {preview.modules.map((mod) => {
                      const isChecked =
                        restoreMode === "full"
                          ? mod.online && mod.changed_block_count > 0
                          : selectedModules.includes(mod.acronym);
                      const isExpanded = Boolean(expanded[mod.acronym]);
                      return (
                        <Fragment key={mod.acronym}>
                          <tr
                            className={`transition ${
                              isChecked ? "bg-sky-500/[0.06]" : "hover:bg-slate-800/30"
                            }`}
                          >
                            <td className="px-3 py-2.5 text-center">
                              <input
                                type="checkbox"
                                aria-label={`Select ${mod.acronym} for restore`}
                                checked={isChecked}
                                disabled={!mod.online}
                                onChange={() => toggleModule(mod.acronym)}
                                className="rounded border-slate-600 bg-slate-900 text-sky-500 disabled:opacity-30 cursor-pointer"
                              />
                            </td>
                            <td className="px-3 py-2.5">
                              <div className="flex items-center gap-1.5">
                                {mod.diffs.length > 0 ? (
                                  <button
                                    type="button"
                                    onClick={() => toggleExpand(mod.acronym)}
                                    className="text-slate-400 hover:text-slate-200 cursor-pointer"
                                    title="Inspect hex block differences"
                                  >
                                    {isExpanded ? (
                                      <ChevronDown className="h-3.5 w-3.5" />
                                    ) : (
                                      <ChevronRight className="h-3.5 w-3.5" />
                                    )}
                                  </button>
                                ) : (
                                  <span className="w-3.5" />
                                )}
                                <span className="font-mono font-bold text-slate-100">
                                  {mod.acronym}
                                </span>
                                <span className="text-slate-400 truncate max-w-[200px]">
                                  {mod.name}
                                </span>
                              </div>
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
                            <td className="px-3 py-2.5 font-mono text-slate-300">
                              {mod.backup_block_count}
                            </td>
                            <td className="px-3 py-2.5 font-mono text-[11px]">
                              {mod.changed_block_count > 0 ? (
                                <button
                                  type="button"
                                  onClick={() => toggleExpand(mod.acronym)}
                                  className="text-amber-300 hover:underline cursor-pointer"
                                >
                                  {mod.changed_block_count} block(s) differ
                                </button>
                              ) : mod.error ? (
                                <span className="text-slate-500">{mod.error}</span>
                              ) : (
                                <span className="text-emerald-400">Matches live ECU</span>
                              )}
                            </td>
                            <td className="px-3 py-2.5 text-right">
                              {mod.status === "ready" ? (
                                <span className="inline-flex items-center gap-1 rounded bg-amber-500/15 border border-amber-500/30 px-2 py-0.5 text-[10px] font-semibold text-amber-200">
                                  <AlertTriangle className="h-3 w-3" />
                                  Changed
                                </span>
                              ) : mod.status === "up_to_date" ? (
                                <span className="inline-flex items-center gap-1 rounded bg-emerald-500/10 border border-emerald-500/25 px-2 py-0.5 text-[10px] text-emerald-300">
                                  <CheckCircle2 className="h-3 w-3" />
                                  Up to Date
                                </span>
                              ) : mod.status === "offline" ? (
                                <span className="inline-flex items-center gap-1 rounded bg-slate-800 border border-slate-700 px-2 py-0.5 text-[10px] text-slate-400">
                                  Offline
                                </span>
                              ) : (
                                <span className="inline-flex items-center gap-1 rounded bg-rose-500/15 border border-rose-500/30 px-2 py-0.5 text-[10px] text-rose-300">
                                  Error
                                </span>
                              )}
                            </td>
                          </tr>
                          {isExpanded && mod.diffs.length > 0 && (
                            <tr className="bg-slate-950/90">
                              <td colSpan={6} className="px-8 py-2.5">
                                <div className="space-y-1 font-mono text-[11px]">
                                  <div className="font-sans text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                                    Blocks to Restore (Live ECU → Backup)
                                  </div>
                                  {mod.diffs.map((d) => (
                                    <div key={d.label} className="flex flex-wrap items-center gap-2">
                                      <span className="font-bold text-sky-300">{d.label}</span>
                                      <span className="text-rose-300">
                                        {d.current_hex} ({d.current_checksum})
                                      </span>
                                      <span className="text-slate-500">→</span>
                                      <span className="text-emerald-300 font-semibold">
                                        {d.target_hex} ({d.target_checksum})
                                      </span>
                                    </div>
                                  ))}
                                </div>
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {/* Options */}
              <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-950/60 px-4 py-3 text-xs text-slate-300">
                <label className="inline-flex items-center gap-2 cursor-pointer select-none">
                  <input
                    type="checkbox"
                    checked={resetModules}
                    onChange={(e) => setResetModules(e.target.checked)}
                    className="rounded border-slate-600 bg-slate-900 text-sky-500"
                  />
                  Perform ECU Key Off/On Reset (UDS 0x11 0x02) on each restored module after
                  readback verification
                </label>
                <span className="text-[11px] text-slate-400">
                  Automatic pre-restore <code>.abt</code> backups &amp; per-DID rollback stay armed.
                </span>
              </div>
            </>
          )}
        </div>

        {/* Footer */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-800 bg-slate-900/95 px-5 py-3.5">
          {result ? (
            <button
              onClick={onClose}
              className="ml-auto inline-flex h-9 items-center gap-1.5 rounded-lg bg-sky-600 px-4 text-xs font-semibold text-white hover:bg-sky-500 cursor-pointer"
            >
              Done
            </button>
          ) : (
            <>
              <div className="text-xs text-slate-400">
                {effectiveBlockCount > 0 ? (
                  <>
                    Ready to restore{" "}
                    <strong className="text-slate-100">{effectiveModules.length}</strong> module(s) (
                    <strong className="text-amber-300">{effectiveBlockCount}</strong> changed block
                    {effectiveBlockCount === 1 ? "" : "s"}).
                  </>
                ) : (
                  <span>
                    {preview.total_changed_blocks === 0
                      ? "All online modules already match this backup — nothing to restore."
                      : "Select at least one module with differences to restore."}
                  </span>
                )}
              </div>

              <div className="flex items-center gap-2">
                <button
                  onClick={onClose}
                  disabled={busy}
                  className="inline-flex h-9 items-center rounded-lg border border-slate-700 bg-slate-800 px-3.5 text-xs font-medium text-slate-300 hover:bg-slate-700 disabled:opacity-40 cursor-pointer"
                >
                  Cancel
                </button>
                <button
                  onClick={() =>
                    onExecute({
                      mode: restoreMode,
                      modules: effectiveModules,
                      resetModules,
                    })
                  }
                  disabled={!canRestore}
                  className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-amber-600 px-4 text-xs font-semibold text-white hover:bg-amber-500 disabled:opacity-40 cursor-pointer"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  {restoreMode === "full"
                    ? `Restore Full Backup (${effectiveBlockCount} blocks)`
                    : `Restore ${effectiveModules.length} Selected Module(s)`}
                </button>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
