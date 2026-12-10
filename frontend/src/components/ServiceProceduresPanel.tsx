import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Lock, Play, Wrench } from "lucide-react";
import { api } from "../api/client";
import type { ServiceProcedure, ServiceProcedureRunResponse } from "../types/openscan";

interface ServiceProceduresPanelProps {
  writeEnabled: boolean;
  onNotify: (kind: "info" | "success" | "error", text: string) => void;
  onChangeRecorded?: () => void;
}

export function ServiceProceduresPanel({
  writeEnabled,
  onNotify,
  onChangeRecorded,
}: ServiceProceduresPanelProps) {
  const [procedures, setProcedures] = useState<ServiceProcedure[]>([]);
  const [runningId, setRunningId] = useState<string | null>(null);
  const [history, setHistory] = useState<
    Array<ServiceProcedureRunResponse & { ranAt: string }>
  >([]);

  useEffect(() => {
    api
      .listProcedures()
      .then(setProcedures)
      .catch((err) =>
        onNotify("error", err instanceof Error ? err.message : "Failed to load procedures")
      );
  }, [onNotify]);

  const handleRun = async (proc: ServiceProcedure) => {
    try {
      setRunningId(proc.id);
      const res = await api.runProcedure(proc.id);
      onChangeRecorded?.();
      setHistory((prev) => [
        { ...res, ranAt: new Date().toLocaleTimeString() },
        ...prev,
      ]);
      onNotify(
        res.status === "passed" ? "success" : "info",
        res.detail
      );
    } catch (err) {
      onNotify("error", err instanceof Error ? err.message : "Procedure failed");
    } finally {
      setRunningId(null);
    }
  };

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-slate-800 bg-slate-900/60 px-4 py-3">
        <h2 className="text-sm font-semibold text-slate-100">
          Service Procedures &amp; Self-Tests (UDS 0x31 RoutineControl / 0x11 ECUReset)
        </h2>
        <p className="text-xs text-slate-400">
          Run on-demand KOEO self-tests, module reboots, and calibration resets with built-in Write Mode interlocks.
        </p>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
        {procedures.map((proc) => {
          const locked = proc.requires_write_mode && !writeEnabled;
          const isRunning = runningId === proc.id;

          return (
            <div
              key={proc.id}
              className="rounded-xl border border-slate-800 bg-slate-900/60 p-4 flex flex-col justify-between gap-3"
            >
              <div className="space-y-1.5">
                <div className="flex flex-wrap items-center gap-2">
                  <Wrench className="h-4 w-4 text-sky-400 shrink-0" />
                  <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[11px] font-bold text-sky-300">
                    {proc.module}
                  </span>
                  <h3 className="text-sm font-semibold text-slate-100">{proc.name}</h3>
                </div>
                <p className="text-xs text-slate-400">{proc.description}</p>
              </div>

              <div className="flex items-center justify-between pt-2 border-t border-slate-800/80">
                <div className="flex items-center gap-2 text-[11px]">
                  <span className="rounded bg-slate-950 border border-slate-800 px-2 py-0.5 font-mono text-slate-400">
                    {proc.kind === "reset" ? "UDS 0x11" : "UDS 0x31"}
                  </span>
                  {proc.requires_write_mode && (
                    <span className="inline-flex items-center gap-1 rounded bg-amber-500/10 border border-amber-500/30 px-2 py-0.5 text-amber-300">
                      <Lock className="h-3 w-3" />
                      Write Mode Required
                    </span>
                  )}
                </div>

                <button
                  onClick={() => void handleRun(proc)}
                  disabled={locked || isRunning}
                  title={locked ? "Unlock Write Mode in the top bar first" : "Run procedure"}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-500 disabled:opacity-40 cursor-pointer"
                >
                  <Play className="h-3.5 w-3.5" />
                  {isRunning ? "Running..." : "Run Procedure"}
                </button>
              </div>
            </div>
          );
        })}
      </div>

      {/* Execution Log */}
      {history.length > 0 && (
        <div className="rounded-xl border border-slate-800 bg-slate-950/70 p-4 space-y-2">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
            Execution Results ({history.length})
          </h3>
          {history.map((item, idx) => (
            <div
              key={`${item.procedure_id}-${idx}`}
              className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-900/70 px-3 py-2 text-xs"
            >
              <div className="flex items-center gap-2">
                {item.status === "passed" ? (
                  <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0" />
                ) : (
                  <AlertTriangle className="h-4 w-4 text-amber-400 shrink-0" />
                )}
                <span className="font-mono text-slate-500">{item.ranAt}</span>
                <span className="font-medium text-slate-200">{item.detail}</span>
              </div>
              <code className="text-[11px] text-slate-500">RX: {item.raw_response_hex}</code>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
