import {
  CheckCircle2,
  Code2,
  FileCode2,
  RotateCcw,
  Save,
  Sliders,
} from "lucide-react";
import type { ModuleAsBuilt } from "../types/openscan";
import { AsBuiltHexEditor } from "./AsBuiltHexEditor";
import { PlainEnglishEditor } from "./PlainEnglishEditor";

export type EditorTab = "plain" | "hex";

interface AsBuiltWorkspaceProps {
  activeModule: ModuleAsBuilt;
  activeTab: EditorTab;
  onTabChange: (tab: EditorTab) => void;
  liveBlocks: Record<string, string>;
  stagedBlocks: Record<string, string>;
  activeDiffCount: number;
  busy: boolean;
  onOpenBackupModal: () => void;
  onRevertAll: () => void;
  onOpenWritePreview: () => void;
  onUpdateBlock: (blockLabel: string, newDataHex: string) => void;
  onRevertBlock: (blockLabel: string) => void;
}

export function AsBuiltWorkspace({
  activeModule,
  activeTab,
  onTabChange,
  liveBlocks,
  stagedBlocks,
  activeDiffCount,
  busy,
  onOpenBackupModal,
  onRevertAll,
  onOpenWritePreview,
  onUpdateBlock,
  onRevertBlock,
}: AsBuiltWorkspaceProps) {
  return (
    <>
      {/* Module Header & Toolbar */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 bg-slate-900/40 px-5 py-3">
        <div>
          <div className="flex items-center gap-2.5">
            <h2 className="text-base font-bold text-slate-100 font-mono">
              {activeModule.acronym}
            </h2>
            <span className="text-sm text-slate-300">{activeModule.name}</span>
            <span
              className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold ${
                activeModule.bus === "HS-CAN"
                  ? "bg-sky-500/15 text-sky-300"
                  : activeModule.bus === "HS2-CAN"
                    ? "bg-emerald-500/15 text-emerald-300"
                    : "bg-violet-500/15 text-violet-300"
              }`}
            >
              {activeModule.bus} • {activeModule.tx_id}
            </span>
          </div>
          <div className="mt-0.5 flex items-center gap-4 text-[11px] font-mono text-slate-500">
            <span>Part: {activeModule.part_number}</span>
            <span>Strategy: {activeModule.strategy}</span>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {/* View Switcher */}
          <div className="inline-flex rounded-lg border border-slate-800 bg-slate-950 p-0.5">
            <button
              onClick={() => onTabChange("plain")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition cursor-pointer ${
                activeTab === "plain"
                  ? "bg-sky-500/20 text-sky-300"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              <Sliders className="h-3.5 w-3.5" />
              Plain-English (
              {activeModule.parameters.length +
                (activeModule.reference_parameters?.length ?? 0)}
              )
            </button>
            <button
              onClick={() => onTabChange("hex")}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-xs font-medium transition cursor-pointer ${
                activeTab === "hex"
                  ? "bg-sky-500/20 text-sky-300"
                  : "text-slate-400 hover:text-slate-200"
              }`}
            >
              <Code2 className="h-3.5 w-3.5" />
              As-Built Hex ({activeModule.blocks.length})
            </button>
          </div>

          <button
            onClick={onOpenBackupModal}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 cursor-pointer"
          >
            <FileCode2 className="h-3.5 w-3.5 text-sky-400" />
            Backup / Compare
          </button>

          {activeDiffCount > 0 && (
            <button
              onClick={onRevertAll}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-300 hover:bg-slate-700 cursor-pointer"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Revert ({activeDiffCount})
            </button>
          )}

          <button
            onClick={onOpenWritePreview}
            disabled={activeDiffCount === 0 || busy}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-semibold transition cursor-pointer ${
              activeDiffCount > 0
                ? "bg-amber-600 text-white hover:bg-amber-500"
                : "bg-slate-800 text-slate-500 cursor-not-allowed"
            }`}
          >
            {activeDiffCount > 0 ? (
              <>
                <Save className="h-3.5 w-3.5" />
                Write {activeDiffCount} Block{activeDiffCount === 1 ? "" : "s"}
              </>
            ) : (
              <>
                <CheckCircle2 className="h-3.5 w-3.5" />
                Synced
              </>
            )}
          </button>
        </div>
      </div>

      {/* Active Editor Content */}
      <div className="flex-1 overflow-y-auto p-5">
        {activeTab === "plain" ? (
          <PlainEnglishEditor
            parameters={activeModule.parameters}
            referenceParameters={activeModule.reference_parameters}
            liveBlocks={liveBlocks}
            stagedBlocks={stagedBlocks}
            onUpdateBlock={onUpdateBlock}
          />
        ) : (
          <AsBuiltHexEditor
            blocks={activeModule.blocks}
            liveBlocks={liveBlocks}
            stagedBlocks={stagedBlocks}
            onUpdateBlock={onUpdateBlock}
            onRevertBlock={onRevertBlock}
          />
        )}
      </div>
    </>
  );
}
