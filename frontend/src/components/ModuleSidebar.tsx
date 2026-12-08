import { CircuitBoard } from "lucide-react";
import type { DiscoveredModule } from "../types/openscan";

interface ModuleSidebarProps {
  modules: DiscoveredModule[];
  selectedAcronym: string | null;
  dirtyModules: Set<string>;
  onSelectModule: (acronym: string) => void;
}

export function ModuleSidebar({
  modules,
  selectedAcronym,
  dirtyModules,
  onSelectModule,
}: ModuleSidebarProps) {
  const hsModules = modules.filter((m) => m.bus === "HS-CAN");
  const hs2Modules = modules.filter((m) => m.bus === "HS2-CAN");
  const msModules = modules.filter((m) => m.bus === "MS-CAN");

  const renderGroup = (title: string, badgeColor: string, items: DiscoveredModule[]) => {
    if (items.length === 0) return null;
    return (
      <div className="mb-4">
        <div className="mb-1.5 flex items-center justify-between px-2">
          <span className={`text-[11px] font-semibold uppercase tracking-wider ${badgeColor}`}>
            {title}
          </span>
          <span className="text-[11px] font-mono text-slate-500">{items.length}</span>
        </div>
        <div className="space-y-1">
          {items.map((mod) => {
            const isSelected = mod.acronym === selectedAcronym;
            const isDirty = dirtyModules.has(mod.acronym);
            return (
              <button
                key={mod.acronym}
                onClick={() => onSelectModule(mod.acronym)}
                className={`w-full rounded-lg border px-3 py-2.5 text-left transition cursor-pointer ${
                  isSelected
                    ? "border-sky-500/60 bg-sky-500/15 text-slate-100"
                    : "border-transparent bg-slate-900/60 text-slate-300 hover:border-slate-700 hover:bg-slate-800/80"
                }`}
              >
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-sm font-bold text-slate-100">
                      {mod.acronym}
                    </span>
                    <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
                      {mod.tx_id}
                    </span>
                  </div>
                  {isDirty && (
                    <span
                      title="Unsaved staged changes"
                      className="h-2 w-2 rounded-full bg-amber-400"
                    />
                  )}
                </div>
                <div className="mt-0.5 truncate text-xs text-slate-400">{mod.name}</div>
                <div className="mt-1 flex items-center justify-between text-[10px] font-mono text-slate-500">
                  <span className="truncate">{mod.part_number}</span>
                  <span>{mod.block_count} blk</span>
                </div>
              </button>
            );
          })}
        </div>
      </div>
    );
  };

  return (
    <aside className="w-64 shrink-0 border-r border-slate-800 bg-slate-900/50 p-3 overflow-y-auto">
      <div className="mb-3 flex items-center gap-2 px-1 text-xs font-semibold uppercase tracking-wider text-slate-400">
        <CircuitBoard className="h-4 w-4 text-sky-400" />
        Discovered Modules
      </div>

      {modules.length === 0 ? (
        <div className="rounded-lg border border-dashed border-slate-800 p-4 text-center text-xs text-slate-500">
          Connect an adapter and scan the vehicle to discover HS-CAN, HS2-CAN &amp; MS-CAN modules.
        </div>
      ) : (
        <>
          {renderGroup("HS-CAN (500 kbps)", "text-sky-400", hsModules)}
          {renderGroup("HS2-CAN (500 kbps)", "text-emerald-400", hs2Modules)}
          {renderGroup("MS-CAN (125 kbps)", "text-violet-400", msModules)}
        </>
      )}
    </aside>
  );
}
