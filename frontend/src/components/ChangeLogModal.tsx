import { useEffect, useState } from "react";
import {
  CheckCircle2,
  Download,
  FileJson,
  FileText,
  Save,
  ScrollText,
  Trash2,
  X,
} from "lucide-react";
import { api } from "../api/client";
import type { SessionChangeLogResponse } from "../types/openscan";
import { formatDateTime } from "../utils/datetime";

interface ChangeLogModalProps {
  onClose: () => void;
  onNotify: (kind: "info" | "success" | "error", text: string) => void;
  onCountChange?: (count: number) => void;
}

const KIND_STYLE: Record<string, { label: string; cls: string }> = {
  asbuilt_write: {
    label: "As-Built Write",
    cls: "bg-sky-500/15 text-sky-300 border-sky-500/30",
  },
  dtc_clear: {
    label: "DTC Clear",
    cls: "bg-amber-500/15 text-amber-300 border-amber-500/30",
  },
  service_procedure: {
    label: "Service Procedure",
    cls: "bg-violet-500/15 text-violet-300 border-violet-500/30",
  },
};

export function ChangeLogModal({ onClose, onNotify, onCountChange }: ChangeLogModalProps) {
  const [log, setLog] = useState<SessionChangeLogResponse | null>(null);
  const [notes, setNotes] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [lastSavedPath, setLastSavedPath] = useState<string | null>(null);

  const loadLog = async () => {
    try {
      setLoading(true);
      const data = await api.getChangeLog();
      setLog(data);
      onCountChange?.(data.entry_count);
    } catch (err) {
      onNotify("error", err instanceof Error ? err.message : "Failed to load change log");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void loadLog();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const triggerBrowserDownload = (filename: string, content: string, format: "txt" | "json") => {
    const mime = format === "json" ? "application/json;charset=utf-8" : "text/plain;charset=utf-8";
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleSave = async (format: "txt" | "json", alsoDownload: boolean) => {
    try {
      setSaving(true);
      const res = await api.saveChangeLog(notes, format);
      setLastSavedPath(res.saved_path);
      if (alsoDownload) {
        triggerBrowserDownload(res.filename, res.content, format);
      }
      onNotify(
        "success",
        alsoDownload
          ? `Saved ${res.filename} (${res.entry_count} change(s)) to ${res.saved_path} and started download.`
          : `Saved ${res.filename} (${res.entry_count} change(s)) to ${res.saved_path}.`
      );
    } catch (err) {
      onNotify("error", err instanceof Error ? err.message : "Failed to save change log");
    } finally {
      setSaving(false);
    }
  };

  const handleClear = async () => {
    try {
      setSaving(true);
      await api.clearChangeLog();
      await loadLog();
      setLastSavedPath(null);
      onNotify("info", "Cleared current session change log.");
    } catch (err) {
      onNotify("error", err instanceof Error ? err.message : "Failed to clear change log");
    } finally {
      setSaving(false);
    }
  };

  const entries = log?.entries ?? [];

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-950/80 backdrop-blur-xs p-4">
      <div className="w-full max-w-3xl max-h-[88vh] flex flex-col rounded-2xl border border-slate-700 bg-slate-900 shadow-2xl overflow-hidden">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-sky-500/15 border border-sky-500/30 text-sky-400">
              <ScrollText className="h-5 w-5" />
            </div>
            <div>
              <h2 className="text-sm font-semibold text-slate-100">
                Session Change Log ({entries.length} {entries.length === 1 ? "change" : "changes"})
              </h2>
              <p className="text-xs text-slate-400 font-mono">
                {log?.vehicle_name ?? "No vehicle scanned"} • VIN: {log?.vin ?? "UNKNOWN"}
                {log?.session_started_at ? ` • Started ${formatDateTime(log.session_started_at)}` : ""}
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            aria-label="Close Change Log"
            className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-800 hover:text-slate-100 cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        {/* Entries Body */}
        <div className="flex-1 overflow-y-auto p-5 space-y-3">
          {loading ? (
            <div className="py-10 text-center text-xs text-slate-400">Loading session log...</div>
          ) : entries.length === 0 ? (
            <div className="rounded-xl border border-dashed border-slate-800 bg-slate-950/50 p-8 text-center space-y-1.5">
              <ScrollText className="mx-auto h-8 w-8 text-slate-600" />
              <div className="text-sm font-medium text-slate-300">
                No changes recorded yet in this session
              </div>
              <p className="text-xs text-slate-500">
                All As-Built writes, DTC clears, and service procedures performed during this session
                are automatically logged here so you can save a complete record.
              </p>
            </div>
          ) : (
            entries.map((entry) => {
              const badge = KIND_STYLE[entry.kind] ?? {
                label: entry.kind,
                cls: "bg-slate-800 text-slate-300 border-slate-700",
              };
              return (
                <div
                  key={entry.id}
                  className="rounded-xl border border-slate-800 bg-slate-950/70 p-4 space-y-2.5"
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="font-mono text-[11px] text-slate-500">#{entry.id}</span>
                      <span className={`rounded border px-2 py-0.5 text-[10px] font-semibold uppercase ${badge.cls}`}>
                        {badge.label}
                      </span>
                      <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-xs font-bold text-slate-100">
                        {entry.module}
                      </span>
                      {entry.bus && (
                        <span className="font-mono text-[10px] text-slate-400">{entry.bus}</span>
                      )}
                    </div>
                    <span className="font-mono text-[11px] text-slate-500">
                      {formatDateTime(entry.timestamp)}
                    </span>
                  </div>

                  <p className="text-xs text-slate-200">{entry.summary}</p>

                  {entry.backup_id && (
                    <div className="text-[11px] font-mono text-slate-400">
                      Auto Pre-Write Backup: <span className="text-sky-300">{entry.backup_id}</span>
                    </div>
                  )}

                  {entry.parameter_changes.length > 0 && (
                    <div className="rounded-lg border border-slate-800/80 bg-slate-900/70 p-2.5 space-y-1">
                      <div className="text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                        Plain-English Parameters Changed
                      </div>
                      {entry.parameter_changes.map((p) => (
                        <div key={`${entry.id}-${p.parameter_id}`} className="text-xs text-slate-300">
                          <span className="font-medium text-slate-100">{p.parameter_name}</span>{" "}
                          <span className="font-mono text-[11px] text-slate-500">({p.block})</span>:{" "}
                          <span className="text-rose-300 line-through">{p.old_label}</span>{" "}
                          <span className="text-slate-500">→</span>{" "}
                          <span className="text-emerald-300 font-medium">{p.new_label}</span>
                        </div>
                      ))}
                    </div>
                  )}

                  {entry.block_changes.length > 0 && (
                    <div className="rounded-lg border border-slate-800/80 bg-slate-900/70 p-2.5 space-y-1 font-mono text-[11px]">
                      <div className="font-sans text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                        Raw As-Built Hex Changes
                      </div>
                      {entry.block_changes.map((b) => (
                        <div key={`${entry.id}-${b.block}`} className="flex flex-wrap items-center gap-2">
                          <span className="font-bold text-sky-300">{b.block}</span>
                          <span className="text-rose-300">
                            {b.old_groups.length ? b.old_groups.join("-") : b.old_hex}
                          </span>
                          <span className="text-slate-500">→</span>
                          <span className="text-emerald-300 font-semibold">
                            {b.new_groups.length ? b.new_groups.join("-") : b.new_hex}
                          </span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              );
            })
          )}

          {/* Optional Notes */}
          <div className="pt-1 space-y-1.5">
            <label className="block text-[11px] font-semibold uppercase tracking-wider text-slate-400">
              Session Notes (optional, included in saved file)
            </label>
            <textarea
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              rows={2}
              placeholder="e.g., Enabled TPMS menu, DPF load %, and Sport mode on 2024 Everest..."
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-slate-100 placeholder:text-slate-600 focus:border-sky-500 focus:outline-none"
            />
          </div>

          {lastSavedPath && (
            <div className="flex items-center gap-2 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-3 py-2 text-xs text-emerald-200">
              <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-400" />
              <span className="truncate font-mono">Saved to: {lastSavedPath}</span>
            </div>
          )}
        </div>

        {/* Footer Actions */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-800 bg-slate-900/95 px-5 py-3.5">
          <button
            onClick={() => void handleClear()}
            disabled={saving || entries.length === 0}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 text-xs text-slate-300 hover:bg-slate-700 disabled:opacity-40 cursor-pointer"
          >
            <Trash2 className="h-3.5 w-3.5" />
            Clear Log
          </button>

          <div className="flex flex-wrap items-center gap-2">
            <button
              onClick={() => void handleSave("txt", false)}
              disabled={saving}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-40 cursor-pointer"
            >
              <Save className="h-3.5 w-3.5 text-sky-400" />
              Save to Backups Folder
            </button>
            <button
              onClick={() => void handleSave("json", true)}
              disabled={saving}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-sky-500/40 bg-sky-500/15 px-3 text-xs font-medium text-sky-200 hover:bg-sky-500/25 disabled:opacity-40 cursor-pointer"
            >
              <FileJson className="h-3.5 w-3.5" />
              Save &amp; Download .json
            </button>
            <button
              onClick={() => void handleSave("txt", true)}
              disabled={saving}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-40 cursor-pointer"
            >
              <Download className="h-3.5 w-3.5" />
              <FileText className="h-3.5 w-3.5" />
              Save &amp; Download .txt
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
