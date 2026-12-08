import { useMemo, useState } from "react";
import { AlertTriangle, BookOpen, CheckCircle2, Search, Sliders } from "lucide-react";
import type { DecodedParameter, ReferenceParameter } from "../types/openscan";
import { decodeBitfield, encodeBitfield } from "../utils/asbuilt";

interface PlainEnglishEditorProps {
  parameters: DecodedParameter[];
  referenceParameters?: ReferenceParameter[];
  liveBlocks: Record<string, string>;
  stagedBlocks: Record<string, string>;
  onUpdateBlock: (blockLabel: string, newDataHex: string) => void;
}

const RISK_STYLES: Record<string, string> = {
  low: "bg-emerald-500/10 text-emerald-300 border-emerald-500/25",
  medium: "bg-amber-500/10 text-amber-300 border-amber-500/25",
  caution: "bg-rose-500/10 text-rose-300 border-rose-500/25",
};

export function PlainEnglishEditor({
  parameters,
  referenceParameters = [],
  liveBlocks,
  stagedBlocks,
  onUpdateBlock,
}: PlainEnglishEditorProps) {
  const [query, setQuery] = useState("");
  const [selectedCategory, setSelectedCategory] = useState<string>("All");

  const categories = useMemo(() => {
    const set = new Set(parameters.map((p) => p.category));
    return ["All", ...Array.from(set)];
  }, [parameters]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return parameters.filter((p) => {
      if (selectedCategory !== "All" && p.category !== selectedCategory) return false;
      if (!q) return true;
      return (
        p.name.toLowerCase().includes(q) ||
        p.description.toLowerCase().includes(q) ||
        p.block.toLowerCase().includes(q) ||
        p.category.toLowerCase().includes(q)
      );
    });
  }, [parameters, query, selectedCategory]);

  const filteredRef = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return referenceParameters;
    return referenceParameters.filter(
      (r) =>
        r.name.toLowerCase().includes(q) ||
        r.reference_value.toLowerCase().includes(q)
    );
  }, [referenceParameters, query]);

  if (parameters.length === 0 && referenceParameters.length === 0) {
    return (
      <div className="rounded-xl border border-slate-800 bg-slate-900/40 p-8 text-center text-sm text-slate-400">
        No community Plain-English definitions for this module yet. Switch to the{" "}
        <strong className="text-slate-200">As-Built Hex Editor</strong> tab to edit raw blocks.
      </div>
    );
  }

  return (
    <div className="space-y-5">
      {/* Search & Category Filter */}
      <div className="flex flex-wrap items-center gap-3">
        <div className="relative flex-1 min-w-[220px]">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-500" />
          <input
            type="text"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search all parameters, reference names, or block IDs (e.g. Bambi, TPMS, 726-27-01)..."
            className="h-9 w-full rounded-lg border border-slate-700 bg-slate-950 pl-9 pr-3 text-xs text-slate-100 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none"
          />
        </div>
        {parameters.length > 0 && (
          <div className="flex flex-wrap items-center gap-1.5">
            {categories.map((cat) => (
              <button
                key={cat}
                onClick={() => setSelectedCategory(cat)}
                className={`rounded-md px-2.5 py-1.5 text-xs font-medium transition cursor-pointer ${
                  selectedCategory === cat
                    ? "bg-sky-500/20 text-sky-300 border border-sky-500/40"
                    : "bg-slate-900 text-slate-400 border border-slate-800 hover:text-slate-200"
                }`}
              >
                {cat}
              </button>
            ))}
          </div>
        )}
      </div>

      {/* Mapped Editable Parameter Cards */}
      {filtered.length > 0 && (
        <div className="grid gap-3">
          {filtered.map((param) => {
            const liveHex = liveBlocks[param.block] ?? "";
            const stagedHex = stagedBlocks[param.block] ?? liveHex;
            const liveVal = decodeBitfield(liveHex, param.byte_index, param.mask);
            const stagedVal = decodeBitfield(stagedHex, param.byte_index, param.mask);
            const isModified = liveVal !== stagedVal;
            const matchedOption = param.options.find((o) => o.value === stagedVal);

            return (
              <div
                key={param.id}
                className={`rounded-xl border p-4 transition ${
                  isModified
                    ? "border-amber-500/50 bg-amber-500/[0.06]"
                    : "border-slate-800 bg-slate-900/60"
                }`}
              >
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div className="space-y-1 flex-1 min-w-[240px]">
                    <div className="flex flex-wrap items-center gap-2">
                      <Sliders className="h-3.5 w-3.5 text-sky-400 shrink-0" />
                      <h3 className="text-sm font-semibold text-slate-100">{param.name}</h3>
                      <span
                        className={`rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase ${
                          RISK_STYLES[param.risk] ?? RISK_STYLES.low
                        }`}
                      >
                        {param.risk} risk
                      </span>
                      {isModified && (
                        <span className="inline-flex items-center gap-1 rounded bg-amber-500/20 px-1.5 py-0.5 text-[10px] font-medium text-amber-300">
                          <AlertTriangle className="h-3 w-3" />
                          Staged
                        </span>
                      )}
                    </div>
                    <p className="text-xs text-slate-400">{param.description}</p>
                    <div className="flex flex-wrap items-center gap-3 pt-1 text-[11px] font-mono text-slate-500">
                      <span>Block {param.block}</span>
                      <span>Byte {param.byte_index}</span>
                      <span>Mask {param.mask_hex}</span>
                      <span className="text-slate-400">
                        Value: 0x{stagedVal.toString(16).toUpperCase()}
                      </span>
                    </div>
                  </div>

                  <div className="flex flex-col items-end gap-1.5 min-w-[230px]">
                    <select
                      aria-label={param.name}
                      value={matchedOption ? String(stagedVal) : "__custom__"}
                      onChange={(e) => {
                        const val = Number(e.target.value);
                        if (Number.isNaN(val)) return;
                        const updatedHex = encodeBitfield(
                          stagedHex,
                          param.byte_index,
                          param.mask,
                          val
                        );
                        onUpdateBlock(param.block, updatedHex);
                      }}
                      className="h-9 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 text-xs text-slate-100 focus:border-sky-500 focus:outline-none"
                    >
                      {!matchedOption && (
                        <option value="__custom__">
                          Custom (0x{stagedVal.toString(16).toUpperCase()})
                        </option>
                      )}
                      {param.options.map((opt) => (
                        <option key={opt.value} value={String(opt.value)}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                    {isModified ? (
                      <span className="text-[11px] text-amber-300">
                        Live: {param.options.find((o) => o.value === liveVal)?.label ?? `0x${liveVal.toString(16).toUpperCase()}`}
                      </span>
                    ) : (
                      <span className="inline-flex items-center gap-1 text-[11px] text-slate-500">
                        <CheckCircle2 className="h-3 w-3 text-emerald-500" />
                        Matches ECU
                      </span>
                    )}
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* Full Decoded Module Reference Catalog (Read-Only until bitmask mapped) */}
      {referenceParameters.length > 0 && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/40 overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-800 bg-slate-900/80 px-4 py-2.5">
            <div className="flex items-center gap-2 text-xs font-semibold text-slate-200">
              <BookOpen className="h-4 w-4 text-sky-400" />
              <span>
                Decoded Module Parameters — Read-Only Reference ({filteredRef.length} /{" "}
                {referenceParameters.length})
              </span>
            </div>
            <span className="rounded bg-slate-800 px-2 py-0.5 font-mono text-[10px] text-slate-400">
              Needs 7xx-xx-xx bitmask mapping to enable editing
            </span>
          </div>

          <div className="max-h-96 overflow-y-auto">
            <table className="w-full border-collapse text-left text-xs">
              <thead className="sticky top-0 bg-slate-950/95">
                <tr className="border-b border-slate-800 text-[11px] uppercase tracking-wider text-slate-500">
                  <th className="px-4 py-2 font-semibold">Parameter Name</th>
                  <th className="px-4 py-2 font-semibold">Captured Reference Value</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/60">
                {filteredRef.map((ref) => (
                  <tr key={ref.name} className="hover:bg-slate-800/30">
                    <td className="px-4 py-2 text-slate-200">{ref.name}</td>
                    <td className="px-4 py-2 font-mono text-sky-300/90">{ref.reference_value}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
