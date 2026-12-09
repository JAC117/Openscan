import { useEffect, useState } from "react";
import { Download, FileCode2, History, Upload, X } from "lucide-react";
import { api } from "../api/client";
import type { BackupMetadata, ParseFileResponse } from "../types/openscan";

interface BackupCompareModalProps {
  moduleAcronym: string;
  onApplyBlocks: (blocks: Record<string, string>) => void;
  onClose: () => void;
  onProgressStart?: (title: string, detail: string, operation?: string) => void;
  onProgressEnd?: () => void;
}

export function BackupCompareModal({
  moduleAcronym,
  onApplyBlocks,
  onClose,
  onProgressStart,
  onProgressEnd,
}: BackupCompareModalProps) {
  const [backups, setBackups] = useState<BackupMetadata[]>([]);
  const [parsed, setParsed] = useState<ParseFileResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api
      .listBackups(moduleAcronym)
      .then(setBackups)
      .catch(() => setBackups([]));
  }, [moduleAcronym]);

  const handleExportAbt = async () => {
    try {
      setBusy(true);
      onProgressStart?.(
        `Exporting ${moduleAcronym} Backup (.abt)`,
        `Reading live As-Built blocks from ${moduleAcronym}...`,
        "backup_export"
      );
      const { filename, content } = await api.exportModuleAbt(moduleAcronym);
      const blob = new Blob([content], { type: "text/plain;charset=utf-8" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = filename;
      link.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Export failed");
    } finally {
      setBusy(false);
      onProgressEnd?.();
    }
  };

  const handleFileUpload = async (file: File) => {
    try {
      setError(null);
      setBusy(true);
      onProgressStart?.(
        `Opening & Comparing ${file.name}`,
        `Parsing ${file.name} and comparing against live ${moduleAcronym} blocks...`,
        "backup_compare"
      );
      const text = await file.text();
      const res = await api.parseAsBuiltFile(file.name, text, moduleAcronym);
      setParsed(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to parse As-Built file");
    } finally {
      setBusy(false);
      onProgressEnd?.();
    }
  };

  const handleRestoreSavedBackup = async (backupId: string) => {
    try {
      setError(null);
      setBusy(true);
      onProgressStart?.(
        `Loading Saved ${moduleAcronym} Backup`,
        `Reading backup ${backupId} into staged editor...`,
        "backup_load"
      );
      const blocks = await api.loadBackupBlocks(backupId);
      onApplyBlocks(blocks);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load backup");
    } finally {
      setBusy(false);
      onProgressEnd?.();
    }
  };

  const handleStageParsed = () => {
    if (!parsed) return;
    const blockMap: Record<string, string> = {};
    for (const blk of parsed.blocks) {
      blockMap[blk.label] = blk.data_hex;
    }
    onApplyBlocks(blockMap);
    onClose();
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-xs p-4">
      <div className="w-full max-w-2xl rounded-2xl border border-slate-700 bg-slate-900 shadow-2xl overflow-hidden">
        <div className="flex items-center justify-between border-b border-slate-800 px-5 py-4">
          <div className="flex items-center gap-2.5">
            <FileCode2 className="h-5 w-5 text-sky-400" />
            <div>
              <h2 className="text-sm font-semibold text-slate-100">
                As-Built Backup, Import &amp; Compare — {moduleAcronym}
              </h2>
              <p className="text-xs text-slate-400">
                Supports FORScan <code className="font-mono">.abt</code> and official Motorcraft{" "}
                <code className="font-mono">.ab</code> XML files.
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

        <div className="max-h-[70vh] overflow-y-auto p-5 space-y-5">
          {error && (
            <div className="rounded-lg border border-rose-500/40 bg-rose-500/10 p-3 text-xs text-rose-200">
              {error}
            </div>
          )}

          {/* Export & Import Actions */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <button
              onClick={handleExportAbt}
              disabled={busy}
              className="flex items-center justify-center gap-2 rounded-xl border border-slate-700 bg-slate-800/80 px-4 py-3 text-xs font-medium text-slate-100 hover:bg-slate-800 cursor-pointer"
            >
              <Download className="h-4 w-4 text-sky-400" />
              Export Live {moduleAcronym} (.abt)
            </button>

            <label className="flex items-center justify-center gap-2 rounded-xl border border-dashed border-sky-500/40 bg-sky-500/10 px-4 py-3 text-xs font-medium text-sky-200 hover:bg-sky-500/15 cursor-pointer">
              <Upload className="h-4 w-4 text-sky-400" />
              Import .ab / .abt to Compare
              <input
                type="file"
                accept=".ab,.abt,.txt,.xml"
                className="hidden"
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) void handleFileUpload(f);
                }}
              />
            </label>
          </div>

          {/* Parsed File Comparison */}
          {parsed && (
            <div className="rounded-xl border border-slate-800 bg-slate-950/80 p-4 space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="space-y-1 text-xs text-slate-300">
                  <div>
                    Parsed <strong>{parsed.blocks.length}</strong> block(s) from{" "}
                    <code className="text-sky-300">.{parsed.file_format}</code>
                    {parsed.vin && (
                      <span className="ml-2 text-slate-400">
                        VIN: <code className="text-slate-200">{parsed.vin}</code>
                      </span>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center gap-2 text-[11px] font-mono">
                    {(() => {
                      const validCount = parsed.blocks.filter((b) => b.checksum_valid).length;
                      const allValid = validCount === parsed.blocks.length;
                      return (
                        <span
                          className={`rounded px-1.5 py-0.5 border ${
                            allValid
                              ? "bg-emerald-500/10 text-emerald-300 border-emerald-500/25"
                              : "bg-rose-500/10 text-rose-300 border-rose-500/30"
                          }`}
                        >
                          Checksums: {validCount}/{parsed.blocks.length} valid
                        </span>
                      );
                    })()}
                    {parsed.blocks.length > 0 && (
                      <span className="text-slate-500">
                        Range: {parsed.blocks[0].label} →{" "}
                        {parsed.blocks[parsed.blocks.length - 1].label}
                      </span>
                    )}
                  </div>
                </div>
                <button
                  onClick={handleStageParsed}
                  className="rounded-lg bg-sky-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-sky-500 cursor-pointer"
                >
                  Stage File Values into Editor
                </button>
              </div>

              {parsed.diffs.length === 0 ? (
                <div className="text-xs text-emerald-400">
                  All matching blocks in this file are identical to the live {moduleAcronym} ECU.
                </div>
              ) : (
                <div className="space-y-2">
                  <div className="text-[11px] font-semibold uppercase tracking-wider text-amber-300">
                    Differences vs. Live {moduleAcronym} ({parsed.diffs.length})
                  </div>
                  {parsed.diffs.map((d) => (
                    <div
                      key={d.label}
                      className="rounded-lg border border-slate-800 bg-slate-900 p-2.5 font-mono text-xs"
                    >
                      <div className="text-sky-300 font-bold mb-1">{d.label}</div>
                      <div className="text-slate-400">LIVE: {d.current_hex}</div>
                      <div className="text-amber-300">FILE: {d.target_hex}</div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* Automatic Pre-Write Backups */}
          <div>
            <div className="mb-2 flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wider text-slate-400">
              <History className="h-3.5 w-3.5 text-sky-400" />
              Saved Automatic Backups ({backups.length})
            </div>
            {backups.length === 0 ? (
              <div className="rounded-lg border border-slate-800 bg-slate-950/50 p-4 text-xs text-slate-500">
                No automatic backups recorded for {moduleAcronym} yet. Backups are automatically
                created every time you write As-Built changes.
              </div>
            ) : (
              <div className="space-y-2">
                {backups.map((b) => (
                  <div
                    key={b.backup_id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-800 bg-slate-950/70 px-3.5 py-2.5 text-xs"
                  >
                    <div>
                      <div className="font-mono text-slate-200">{b.filename}</div>
                      <div className="text-[11px] text-slate-500">
                        {b.block_count} blocks • reason: {b.reason}
                      </div>
                    </div>
                    <button
                      onClick={() => void handleRestoreSavedBackup(b.backup_id)}
                      disabled={busy}
                      className="rounded-md border border-sky-500/40 bg-sky-500/15 px-2.5 py-1 text-xs font-medium text-sky-300 hover:bg-sky-500/25 cursor-pointer"
                    >
                      Stage Restore
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
