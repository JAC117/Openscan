import { useCallback, useMemo, useState } from "react";
import type { ModuleAsBuilt } from "../types/openscan";

export function useAsBuiltStaging(activeModule: ModuleAsBuilt | null) {
  const [liveByModule, setLiveByModule] = useState<Record<string, Record<string, string>>>({});
  const [stagedByModule, setStagedByModule] = useState<Record<string, Record<string, string>>>({});

  const liveBlocks = useMemo(() => {
    const map: Record<string, string> = {};
    if (activeModule) {
      for (const b of activeModule.blocks) map[b.block] = b.data_hex;
    }
    return map;
  }, [activeModule]);

  const stagedBlocks = useMemo(() => {
    if (!activeModule) return {};
    return stagedByModule[activeModule.acronym] ?? liveBlocks;
  }, [activeModule, stagedByModule, liveBlocks]);

  const activeDiffCount = useMemo(() => {
    return Object.keys(liveBlocks).filter(
      (k) => stagedBlocks[k] && stagedBlocks[k] !== liveBlocks[k]
    ).length;
  }, [liveBlocks, stagedBlocks]);

  const dirtyModules = useMemo(() => {
    const set = new Set<string>();
    for (const [acronym, staged] of Object.entries(stagedByModule)) {
      const base = activeModule?.acronym === acronym ? liveBlocks : liveByModule[acronym];
      if (!base) continue;
      if (Object.keys(base).some((k) => staged[k] !== undefined && staged[k] !== base[k])) {
        set.add(acronym);
      }
    }
    return set;
  }, [stagedByModule, liveByModule, activeModule, liveBlocks]);

  const recordModuleLive = useCallback((mod: ModuleAsBuilt, overwriteStaged = false) => {
    const liveMap: Record<string, string> = {};
    for (const blk of mod.blocks) {
      liveMap[blk.block] = blk.data_hex;
    }
    setLiveByModule((prev) => ({ ...prev, [mod.acronym]: liveMap }));
    setStagedByModule((prev) => ({
      ...prev,
      [mod.acronym]: overwriteStaged ? liveMap : (prev[mod.acronym] ?? liveMap),
    }));
  }, []);

  const clearAllStaging = useCallback(() => {
    setLiveByModule({});
    setStagedByModule({});
  }, []);

  const updateBlock = useCallback(
    (blockLabel: string, newDataHex: string) => {
      if (!activeModule) return;
      setStagedByModule((prev) => ({
        ...prev,
        [activeModule.acronym]: {
          ...(prev[activeModule.acronym] ?? liveBlocks),
          [blockLabel]: newDataHex,
        },
      }));
    },
    [activeModule, liveBlocks]
  );

  const revertBlock = useCallback(
    (blockLabel: string) => {
      if (!activeModule) return;
      updateBlock(blockLabel, liveBlocks[blockLabel]);
    },
    [activeModule, liveBlocks, updateBlock]
  );

  const revertAll = useCallback(() => {
    if (!activeModule) return;
    setStagedByModule((prev) => ({
      ...prev,
      [activeModule.acronym]: { ...liveBlocks },
    }));
  }, [activeModule, liveBlocks]);

  const applyImportedBlocks = useCallback(
    (imported: Record<string, string>): number => {
      if (!activeModule) return 0;
      const merged: Record<string, string> = { ...stagedBlocks };
      let applied = 0;
      for (const blk of activeModule.blocks) {
        if (imported[blk.block] && imported[blk.block].length === blk.data_length * 2) {
          merged[blk.block] = imported[blk.block];
          applied += 1;
        }
      }
      setStagedByModule((prev) => ({ ...prev, [activeModule.acronym]: merged }));
      return applied;
    },
    [activeModule, stagedBlocks]
  );

  return {
    liveBlocks,
    stagedBlocks,
    activeDiffCount,
    dirtyModules,
    recordModuleLive,
    clearAllStaging,
    updateBlock,
    revertBlock,
    revertAll,
    applyImportedBlocks,
  };
}
