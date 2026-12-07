import { useEffect, useState } from "react";
import { CheckCircle2, RotateCcw } from "lucide-react";
import type { AsBuiltBlock } from "../types/openscan";
import { calculateFordChecksum, formatAsBuiltGroups } from "../utils/asbuilt";

interface AsBuiltHexEditorProps {
  blocks: AsBuiltBlock[];
  liveBlocks: Record<string, string>;
  stagedBlocks: Record<string, string>;
  onUpdateBlock: (blockLabel: string, newDataHex: string) => void;
  onRevertBlock: (blockLabel: string) => void;
}

export function AsBuiltHexEditor({
  blocks,
  liveBlocks,
  stagedBlocks,
  onUpdateBlock,
  onRevertBlock,
}: AsBuiltHexEditorProps) {
  const [drafts, setDrafts] = useState<Record<string, string>>({});

  // Clear local drafts when the module's block list changes
  useEffect(() => {
    setDrafts({});
  }, [blocks]);

  const handleDataInput = (block: AsBuiltBlock, rawInput: string) => {
    const cleaned = rawInput.replace(/[^0-9A-Fa-f]/g, "").toUpperCase();
    const expectedLen = block.data_length * 2;
    if (cleaned.length > expectedLen) return;

    if (cleaned.length === expectedLen) {
      setDrafts((prev) => {
        if (!(block.block in prev)) return prev;
        const next = { ...prev };
        delete next[block.block];
        return next;
      });
      onUpdateBlock(block.block, cleaned);
    } else {
      setDrafts((prev) => ({ ...prev, [block.block]: cleaned }));
    }
  };

  const handleDataBlur = (block: AsBuiltBlock, fallbackHex: string) => {
    const draft = drafts[block.block];
    if (draft === undefined) return;
    const expectedLen = block.data_length * 2;
    const committed = draft.length === 0 ? fallbackHex : draft.padEnd(expectedLen, "0");
    setDrafts((prev) => {
      const next = { ...prev };
      delete next[block.block];
      return next;
    });
    if (committed !== fallbackHex) {
      onUpdateBlock(block.block, committed);
    }
  };

  const handleRevert = (blockLabel: string) => {
    setDrafts((prev) => {
      if (!(blockLabel in prev)) return prev;
      const next = { ...prev };
      delete next[blockLabel];
      return next;
    });
    onRevertBlock(blockLabel);
  };

  return (
    <div className="space-y-3">
      <div className="rounded-lg border border-sky-500/25 bg-sky-500/[0.06] px-4 py-2.5 text-xs text-sky-200">
        <strong>Ford As-Built Hex Format:</strong> Edit data bytes directly in uppercase hex.
        The trailing 1-byte Ford checksum (<code className="text-sky-300">CS</code>) is
        recalculated automatically in real time using{" "}
        <code className="text-sky-300">(hi(ID) + lo(ID) + block + line + Σdata) &amp; 0xFF</code>.
      </div>

      <div className="overflow-x-auto rounded-xl border border-slate-800 bg-slate-900/60">
        <table className="w-full border-collapse text-left text-xs">
          <thead>
            <tr className="border-b border-slate-800 bg-slate-900/90 text-[11px] uppercase tracking-wider text-slate-400">
              <th className="px-4 py-2.5 font-semibold">Block</th>
              <th className="px-3 py-2.5 font-semibold">UDS DID</th>
              <th className="px-3 py-2.5 font-semibold">Data Bytes (Editable Hex)</th>
              <th className="px-3 py-2.5 font-semibold">FORScan Groups + CS</th>
              <th className="px-3 py-2.5 font-semibold">Checksum</th>
              <th className="px-3 py-2.5 font-semibold">Description</th>
              <th className="px-3 py-2.5 text-right font-semibold">Action</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-800/80">
            {blocks.map((blk) => {
              const expectedLen = blk.data_length * 2;
              const liveHex = liveBlocks[blk.block] ?? blk.data_hex;
              const stagedHex = stagedBlocks[blk.block] ?? liveHex;
              const draftHex = drafts[blk.block];
              const displayHex = draftHex ?? stagedHex;
              const previewHex =
                draftHex !== undefined
                  ? (draftHex.length === 0 ? stagedHex : draftHex.padEnd(expectedLen, "0"))
                  : stagedHex;
              const isIncomplete = draftHex !== undefined && draftHex.length < expectedLen;
              const isModified = previewHex !== liveHex;
              const liveCs = calculateFordChecksum(blk.block, liveHex);
              const stagedCs = calculateFordChecksum(blk.block, previewHex);
              const groups = formatAsBuiltGroups(previewHex, stagedCs);

              return (
                <tr
                  key={blk.block}
                  className={
                    isModified
                      ? "bg-amber-500/[0.07]"
                      : "hover:bg-slate-800/40 transition-colors"
                  }
                >
                  <td className="px-4 py-3 font-mono font-bold text-sky-300 whitespace-nowrap">
                    {blk.block}
                  </td>
                  <td className="px-3 py-3 font-mono text-slate-400 whitespace-nowrap">
                    {blk.did}
                  </td>
                  <td className="px-3 py-3">
                    <div className="flex flex-col gap-1">
                      <input
                        aria-label={`Hex data for ${blk.block}`}
                        type="text"
                        value={displayHex}
                        maxLength={expectedLen}
                        onChange={(e) => handleDataInput(blk, e.target.value)}
                        onBlur={() => handleDataBlur(blk, stagedHex)}
                        className={`h-8 w-36 rounded border px-2.5 font-mono text-xs tracking-wider focus:outline-none ${
                          isIncomplete
                            ? "border-sky-500/70 bg-slate-950 text-sky-200 focus:border-sky-400"
                            : isModified
                              ? "border-amber-500/60 bg-slate-950 text-amber-200 focus:border-amber-400"
                              : "border-slate-700 bg-slate-950 text-slate-100 focus:border-sky-500"
                        }`}
                      />
                      {isIncomplete && (
                        <span className="font-mono text-[10px] text-sky-400">
                          {displayHex.length}/{expectedLen} hex chars
                        </span>
                      )}
                      {isModified && (
                        <span className="font-mono text-[10px] text-slate-500">
                          ECU: {liveHex} (CS {liveCs})
                        </span>
                      )}
                    </div>
                  </td>
                  <td className="px-3 py-3 font-mono whitespace-nowrap">
                    <div className="inline-flex items-center gap-1.5">
                      {groups.map((grp, idx) => (
                        <span
                          key={idx}
                          className={`rounded px-1.5 py-0.5 ${
                            idx === groups.length - 1
                              ? "bg-slate-800 text-emerald-300 border border-emerald-500/25"
                              : isModified
                                ? "bg-amber-500/15 text-amber-200 border border-amber-500/30"
                                : "bg-slate-800/80 text-slate-200"
                          }`}
                        >
                          {grp}
                        </span>
                      ))}
                    </div>
                  </td>
                  <td className="px-3 py-3 whitespace-nowrap">
                    <span className="inline-flex items-center gap-1 rounded bg-emerald-500/10 border border-emerald-500/25 px-2 py-0.5 font-mono text-[11px] text-emerald-300">
                      <CheckCircle2 className="h-3 w-3" />
                      0x{stagedCs}
                    </span>
                  </td>
                  <td className="px-3 py-3 text-slate-400 max-w-xs">{blk.description}</td>
                  <td className="px-3 py-3 text-right whitespace-nowrap">
                    {isModified || isIncomplete ? (
                      <button
                        onClick={() => handleRevert(blk.block)}
                        className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] text-slate-200 hover:bg-slate-700 cursor-pointer"
                      >
                        <RotateCcw className="h-3 w-3" />
                        Revert
                      </button>
                    ) : (
                      <span className="text-[11px] text-slate-600">Synced</span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
