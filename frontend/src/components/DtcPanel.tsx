import { useEffect, useState } from "react";
import {
  AlertOctagon,
  AlertTriangle,
  CheckCircle2,
  Info,
  RefreshCw,
  Trash2,
} from "lucide-react";
import { api } from "../api/client";
import type { DtcRecord } from "../types/openscan";

interface DtcPanelProps {
  writeEnabled: boolean;
  onNotify: (kind: "info" | "success" | "error", text: string) => void;
  onChangeRecorded?: () => void;
}

const SEVERITY_BADGE: Record<string, string> = {
  active: "bg-rose-500/15 text-rose-300 border-rose-500/30",
  pending: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  stored: "bg-sky-500/15 text-sky-300 border-sky-500/30",
};

export function DtcPanel({ writeEnabled, onNotify, onChangeRecorded }: DtcPanelProps) {
  const [dtcs, setDtcs] = useState<DtcRecord[]>([]);
  const [scannedModules, setScannedModules] = useState<string[]>([]);
  const [failedModules, setFailedModules] = useState<string[]>([]);
  const [moduleFilter, setModuleFilter] = useState<string>("ALL");
  const [busy, setBusy] = useState(false);

  const runScan = async () => {
    try {
      setBusy(true);
      const res = await api.scanDtcs();
      setDtcs(res.dtcs);
      setScannedModules(res.scanned_modules);
      setFailedModules(res.failed_modules ?? []);
      onNotify(
        res.total_count === 0 ? "success" : "info",
        `DTC Scan complete across ${res.scanned_modules.length} module(s): ${res.total_count} fault code(s) found.${
          res.failed_modules?.length ? ` ${res.failed_modules.length} module(s) did not respond.` : ""
        }`
      );
    } catch (err) {
      onNotify("error", err instanceof Error ? err.message : "DTC scan failed");
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    void runScan();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleClear = async (module?: string) => {
    if (!writeEnabled) {
      onNotify("error", "Unlock Write Mode in the top bar before clearing DTCs.");
      return;
    }
    try {
      setBusy(true);
      const res = await api.clearDtcs(module);
      onChangeRecorded?.();
      if (module) {
        // Re-scan all so remaining list reflects full vehicle state
        const full = await api.scanDtcs();
        setDtcs(full.dtcs);
        setScannedModules(full.scanned_modules);
        setFailedModules(full.failed_modules ?? []);
      } else {
        setDtcs(res.remaining_dtcs);
      }
      const failedClear = res.failed_modules ?? [];
      onNotify(
        failedClear.length > 0 ? "error" : "success",
        `Cleared DTCs on ${res.cleared_modules.join(", ") || "no modules"} via UDS 0x14 FF FF FF.${
          failedClear.length > 0 ? ` Failed to clear: ${failedClear.join(", ")}.` : ""
        }`
      );
    } catch (err) {
      onNotify("error", err instanceof Error ? err.message : "Failed to clear DTCs");
    } finally {
      setBusy(false);
    }
  };

  const visibleDtcs =
    moduleFilter === "ALL" ? dtcs : dtcs.filter((d) => d.module === moduleFilter);

  return (
    <div className="space-y-4">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/60 px-4 py-3">
        <div>
          <h2 className="text-sm font-semibold text-slate-100">
            Diagnostic Trouble Codes (ISO 14229 UDS 0x19 / 0x14)
          </h2>
          <p className="text-xs text-slate-400">
            Scanned {scannedModules.length} modules ({scannedModules.join(", ") || "—"}) •{" "}
            <strong className={dtcs.length > 0 ? "text-amber-300" : "text-emerald-400"}>
              {dtcs.length} DTC{dtcs.length === 1 ? "" : "s"}
            </strong>
            {!writeEnabled && dtcs.length > 0 && (
              <span className="ml-2 text-amber-400">
                • Unlock Write Mode to clear DTCs
              </span>
            )}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Filter DTCs by module"
            value={moduleFilter}
            onChange={(e) => setModuleFilter(e.target.value)}
            className="h-8 rounded-lg border border-slate-700 bg-slate-950 px-2.5 text-xs text-slate-200 focus:border-sky-500 focus:outline-none"
          >
            <option value="ALL">All Modules ({dtcs.length})</option>
            {scannedModules.map((mod) => (
              <option key={mod} value={mod}>
                {mod} ({dtcs.filter((d) => d.module === mod).length})
              </option>
            ))}
          </select>

          <button
            onClick={() => void runScan()}
            disabled={busy}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50 cursor-pointer"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${busy ? "animate-spin" : ""}`} />
            Read DTCs
          </button>

          <button
            onClick={() => void handleClear(moduleFilter === "ALL" ? undefined : moduleFilter)}
            disabled={busy || !writeEnabled || visibleDtcs.length === 0}
            title={writeEnabled ? "Clear diagnostic trouble codes via UDS 0x14" : "Unlock Write Mode in the top bar to clear DTCs"}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-rose-500/40 bg-rose-500/15 px-3 text-xs font-semibold text-rose-200 hover:bg-rose-500/25 disabled:opacity-40 cursor-pointer"
          >
            <Trash2 className="h-3.5 w-3.5" />
            {moduleFilter === "ALL" ? "Clear All DTCs" : `Clear ${moduleFilter} DTCs`}
          </button>
        </div>
      </div>

      {failedModules.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 rounded-xl border border-amber-500/30 bg-amber-500/[0.07] px-4 py-3 text-xs">
          <AlertTriangle className="h-4 w-4 shrink-0 text-amber-400" />
          <strong className="text-amber-200">No response from {failedModules.length} module(s):</strong>
          {failedModules.map((mod) => (
            <span
              key={mod}
              className="rounded border border-amber-500/30 bg-slate-950 px-1.5 py-0.5 font-mono text-[11px] font-bold text-amber-200"
            >
              {mod}
            </span>
          ))}
          <span className="text-slate-400">Their fault memory was not read, so DTCs may be missing.</span>
        </div>
      )}

      {/* DTC List */}
      {visibleDtcs.length === 0 ? (
        <div className="rounded-xl border border-emerald-500/25 bg-emerald-500/[0.05] p-10 text-center space-y-2">
          <CheckCircle2 className="mx-auto h-10 w-10 text-emerald-400" />
          <div className="text-sm font-semibold text-emerald-200">
            No Diagnostic Trouble Codes Present
          </div>
          <p className="text-xs text-slate-400">
            {failedModules.length > 0
              ? "Modules that responded report clean fault memory."
              : "All scanned HS-CAN, HS2-CAN, and MS-CAN modules report clean fault memory."}
          </p>
        </div>
      ) : (
        <div className="space-y-2.5">
          {visibleDtcs.map((dtc) => (
            <div
              key={`${dtc.module}-${dtc.full_code}`}
              className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 space-y-2"
            >
              <div className="flex flex-wrap items-start justify-between gap-3">
                <div className="flex flex-wrap items-center gap-2">
                  {dtc.severity === "active" ? (
                    <AlertOctagon className="h-4 w-4 text-rose-400 shrink-0" />
                  ) : dtc.severity === "pending" ? (
                    <AlertTriangle className="h-4 w-4 text-amber-400 shrink-0" />
                  ) : (
                    <Info className="h-4 w-4 text-sky-400 shrink-0" />
                  )}
                  <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-xs font-bold text-sky-300">
                    {dtc.module}
                  </span>
                  <span className="font-mono text-sm font-bold text-slate-100">
                    {dtc.full_code}
                  </span>
                  <span className="text-sm font-medium text-slate-200">— {dtc.title}</span>
                  <span
                    className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase ${
                      SEVERITY_BADGE[dtc.severity] ?? SEVERITY_BADGE.stored
                    }`}
                  >
                    {dtc.severity}
                  </span>
                </div>

                <button
                  onClick={() => void handleClear(dtc.module)}
                  disabled={busy || !writeEnabled}
                  title={writeEnabled ? `Clear DTCs on ${dtc.module}` : "Unlock Write Mode in the top bar to clear DTCs"}
                  className="rounded border border-slate-700 bg-slate-800 px-2.5 py-1 text-[11px] text-slate-300 hover:bg-slate-700 disabled:opacity-40 cursor-pointer"
                >
                  Clear {dtc.module}
                </button>
              </div>

              <p className="text-xs text-slate-300">{dtc.description}</p>

              <div className="flex flex-wrap items-center gap-2 text-[11px]">
                <span className="rounded bg-slate-950 border border-slate-800 px-2 py-0.5 font-mono text-slate-400">
                  FTB 0x{dtc.ftb}: {dtc.ftb_description}
                </span>
                <span className="rounded bg-slate-950 border border-slate-800 px-2 py-0.5 font-mono text-slate-400">
                  Status: 0x{dtc.status_byte.toString(16).padStart(2, "0").toUpperCase()}
                </span>
                {dtc.status_flags.map((flag) => (
                  <span
                    key={flag}
                    className="rounded bg-slate-800/80 px-2 py-0.5 text-slate-300"
                  >
                    {flag}
                  </span>
                ))}
              </div>

              <div className="rounded-lg bg-slate-950/70 border border-slate-800/80 px-3 py-2 text-xs text-slate-400">
                <strong className="text-slate-300">Recommended Check:</strong>{" "}
                {dtc.recommended_check}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
