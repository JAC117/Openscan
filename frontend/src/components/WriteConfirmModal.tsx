import { useState } from "react";
import { AlertTriangle, CheckCircle2, ShieldAlert, X } from "lucide-react";
import type { AsBuiltPreviewResponse } from "../types/openforscan";

interface WriteConfirmModalProps {
  preview: AsBuiltPreviewResponse;
  writeEnabled: boolean;
  busy: boolean;
  onConfirm: (resetModule: boolean) => void;
  onClose: () => void;
}

export function WriteConfirmModal({
  preview,
  writeEnabled,
  busy,
  onConfirm,
  onClose,
}: WriteConfirmModalProps) {
  const [resetModule, setResetModule] = useState(true);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-xs p-4">
      <div className="w-full max-w-2xl rounded-2xl border border-slate-700 bg-slate-900 shadow-2xl overflow-hidden">
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <ShieldAlert className="h-5 w-5 text-amber-400" />
            <div>
              <h2 className="text-sm font-semibold text-slate-100">
                Confirm ECU As-Built Write — {preview.acronym}
              </h2>
              <p className="text-xs text-slate-400">
                Review exact hex diffs and affected parameters before UDS 0x2E programming.
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-200 cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="max-h-[65vh] overflow-y-auto p-5 space-y-4">
          {!writeEnabled && (
            <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-200 flex items-start gap-2">
              <AlertTriangle className="h-4 w-4 text-rose-400 shrink-0 mt-0.5" />
              <div>
                <strong>Read-Only Safe Mode is active.</strong> Close this modal and click{" "}
                <em>Read-Only Safe Mode</em> in the top bar to explicitly unlock ECU writes.
              </div>
            </div>
          )}

          <div className="rounded-lg border border-emerald-500/30 bg-emerald-500/10 p-3 text-xs text-emerald-200 flex items-center gap-2">
            <CheckCircle2 className="h-4 w-4 text-emerald-400 shrink-0" />
            <span>
              An automatic timestamped <code className="font-mono">.abt</code> backup of the
              current live ECU state will be saved before writing.
            </span>
          </div>

          {/* Affected Plain-English Parameters */}
          {preview.affected_parameters.length > 0 && (
            <div>
              <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
                Affected Plain-English Settings ({preview.affected_parameters.length})
              </h3>
              <div className="space-y-1.5">
                {preview.affected_parameters.map((p) => (
                  <div
                    key={p.id}
                    className="rounded-lg border border-slate-800 bg-slate-950/70 px-3 py-2 text-xs"
                  >
                    <div className="font-medium text-slate-200">{p.name}</div>
                    <div className="mt-1 flex items-center gap-2 font-mono text-[11px]">
                      <span className="text-slate-400">{p.old_label}</span>
                      <span className="text-slate-600">→</span>
                      <span className="text-amber-300 font-semibold">{p.new_label}</span>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Raw Block Diffs */}
          <div>
            <h3 className="mb-2 text-xs font-semibold uppercase tracking-wider text-slate-400">
              As-Built Block Diff ({preview.block_diffs.length} block
              {preview.block_diffs.length === 1 ? "" : "s"})
            </h3>
            <div className="space-y-2">
              {preview.block_diffs.map((d) => (
                <div
                  key={d.label}
                  className="rounded-lg border border-slate-800 bg-slate-950 p-3 font-mono text-xs"
                >
                  <div className="font-bold text-sky-300 mb-1.5">{d.label}</div>
                  <div className="flex flex-col gap-1">
                    <div className="text-rose-300/90">
                      <span className="inline-block w-12 text-slate-500">OLD:</span>
                      {d.current_hex}
                    </div>
                    <div className="text-emerald-300">
                      <span className="inline-block w-12 text-slate-500">NEW:</span>
                      {d.target_hex}
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </div>

          <label className="flex items-center gap-2.5 text-xs text-slate-300 cursor-pointer select-none pt-1">
            <input
              type="checkbox"
              checked={resetModule}
              onChange={(e) => setResetModule(e.target.checked)}
              className="h-4 w-4 rounded border-slate-700 bg-slate-950 accent-sky-500"
            />
            Issue UDS Key Off/On Module Reset (<code className="font-mono text-sky-300">0x11 0x02</code>) after verified write
          </label>
        </div>

        <div className="flex items-center justify-end gap-2.5 border-t border-slate-800 bg-slate-950/60 px-5 py-3.5">
          <button
            onClick={onClose}
            disabled={busy}
            className="rounded-lg border border-slate-700 bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700 cursor-pointer"
          >
            Cancel
          </button>
          <button
            onClick={() => onConfirm(resetModule)}
            disabled={busy || !writeEnabled || !preview.has_changes}
            className="rounded-lg bg-amber-600 px-4 py-2 text-xs font-semibold text-white hover:bg-amber-500 disabled:opacity-40 cursor-pointer"
          >
            {busy ? "Writing via UDS 0x2E..." : "Backup & Write to ECU"}
          </button>
        </div>
      </div>
    </div>
  );
}
