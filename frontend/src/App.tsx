import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  HardDriveDownload,
  Sliders,
  Sparkles,
  Wrench,
} from "lucide-react";
import { api } from "./api/client";
import { AsBuiltWorkspace, type EditorTab } from "./components/AsBuiltWorkspace";
import { BackupCompareModal } from "./components/BackupCompareModal";
import { BusMonitor } from "./components/BusMonitor";
import { ChangeLogModal } from "./components/ChangeLogModal";
import { ConnectionBar } from "./components/ConnectionBar";
import { DtcPanel } from "./components/DtcPanel";
import { LiveDataPanel } from "./components/LiveDataPanel";
import { MasterBackupPanel } from "./components/MasterBackupPanel";
import { ModuleSidebar } from "./components/ModuleSidebar";
import { ProgressModal } from "./components/ProgressModal";
import { ServiceProceduresPanel } from "./components/ServiceProceduresPanel";
import { WriteConfirmModal } from "./components/WriteConfirmModal";
import { useAsBuiltStaging } from "./hooks/useAsBuiltStaging";
import { useOpenscanWebSockets } from "./hooks/useOpenscanWebSockets";
import type {
  AdapterOption,
  AsBuiltPreviewResponse,
  ConnectionStatus,
  DiscoveredModule,
  MasterBackup,
  ModuleAsBuilt,
} from "./types/openscan";

type WorkspaceMode = "asbuilt" | "backup" | "dtcs" | "livedata" | "procedures";

export function App() {
  const [adapters, setAdapters] = useState<AdapterOption[]>([]);
  const [selectedAdapterId, setSelectedAdapterId] = useState<string>("");
  const [tcpUrl, setTcpUrl] = useState<string>("socket://127.0.0.1:35000");
  const [connection, setConnection] = useState<ConnectionStatus>({
    connected: false,
    current_bus: "HS-CAN",
    write_enabled: false,
  });
  const [modules, setModules] = useState<DiscoveredModule[]>([]);
  const [selectedAcronym, setSelectedAcronym] = useState<string | null>(null);
  const [activeModule, setActiveModule] = useState<ModuleAsBuilt | null>(null);
  const [workspaceMode, setWorkspaceMode] = useState<WorkspaceMode>("asbuilt");
  const [activeTab, setActiveTab] = useState<EditorTab>("plain");

  const [busy, setBusy] = useState(false);
  const [toast, setToast] = useState<{ kind: "info" | "success" | "error"; text: string } | null>(
    null
  );
  const [previewModal, setPreviewModal] = useState<AsBuiltPreviewResponse | null>(null);
  const [showBackupModal, setShowBackupModal] = useState(false);
  const [showChangeLogModal, setShowChangeLogModal] = useState(false);
  const [changelogCount, setChangelogCount] = useState(0);
  const [autoBackupOnConnect, setAutoBackupOnConnect] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem("openscan_auto_backup") === "true";
    } catch {
      return false;
    }
  });
  const [latestMasterBackup, setLatestMasterBackup] = useState<MasterBackup | null>(null);

  const { frames, wsConnected, clearFrames, activeProgress, startProgress, endProgress } =
    useOpenscanWebSockets();

  const {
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
  } = useAsBuiltStaging(activeModule);

  const showToast = useCallback((kind: "info" | "success" | "error", text: string) => {
    setToast({ kind, text });
  }, []);

  const refreshChangelogCount = useCallback(() => {
    api
      .getChangeLog()
      .then((res) => setChangelogCount(res.entry_count))
      .catch(() => {});
  }, []);

  const handleToggleAutoBackup = (enabled: boolean) => {
    setAutoBackupOnConnect(enabled);
    try {
      window.localStorage.setItem("openscan_auto_backup", String(enabled));
    } catch {
      // ignore storage errors
    }
  };

  useEffect(() => {
    api
      .listAdapters()
      .then((list) => {
        setAdapters(list);
        if (list.length > 0) setSelectedAdapterId(list[0].id);
      })
      .catch((err) =>
        showToast("error", err instanceof Error ? err.message : "Failed to load adapters")
      );

    api
      .getConnection()
      .then(setConnection)
      .catch(() => {});

    refreshChangelogCount();
  }, [showToast, refreshChangelogCount]);

  const handleAutoDetectPort = async () => {
    try {
      setBusy(true);
      setToast(null);
      startProgress(
        "Auto-Detecting COM Port",
        "Probing available COM / USB serial ports for an ELM327 / STN adapter...",
        "detect_port"
      );
      const res = await api.autoDetectPort();
      if (res.adapters.length > 0) setAdapters(res.adapters);
      if (res.found && res.port) {
        const matchId = `elm327:${res.port}`;
        setSelectedAdapterId(
          res.adapters.some((a) => a.id === matchId) ? matchId : res.adapters[0]?.id ?? ""
        );
        showToast(
          "success",
          `Detected ${res.firmware ?? "ELM327 / STN"} on ${res.port} (${res.baudrate ?? 115200} bps). Click Connect & Scan to start.`
        );
      } else {
        showToast("error", res.description || "No ELM327 / STN adapter detected on any COM port.");
      }
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "Auto-detect failed");
    } finally {
      setBusy(false);
      endProgress();
    }
  };

  const loadModule = async (acronym: string) => {
    const modMeta = modules.find((m) => m.acronym === acronym);
    try {
      setBusy(true);
      setSelectedAcronym(acronym);
      startProgress(
        `Opening ${acronym}${modMeta ? ` (${modMeta.name})` : ""}`,
        `Reading live As-Built blocks from ${acronym}${modMeta ? ` on ${modMeta.bus}` : ""}...`,
        "read_module",
        acronym,
        modMeta?.bus
      );
      const data = await api.readModuleAsBuilt(acronym);
      setActiveModule(data);
      recordModuleLive(data);
      setModules((prev) =>
        prev.map((m) => (m.acronym === data.acronym ? { ...m, block_count: data.blocks.length } : m))
      );
      setConnection(await api.getConnection());
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "Failed to read module As-Built");
    } finally {
      setBusy(false);
      endProgress();
    }
  };

  const handleConnectAndScan = async () => {
    const chosen = adapters.find((a) => a.id === selectedAdapterId);
    if (!chosen) return;
    try {
      setBusy(true);
      setToast(null);
      startProgress(
        chosen.id === "elm327:auto"
          ? "Auto-Detecting COM Port & Connecting"
          : "Connecting & Scanning Vehicle",
        chosen.id === "elm327:auto"
          ? "Probing COM ports to find your ELM327 / STN adapter..."
          : `Connecting to ${chosen.label}...`,
        "connect"
      );
      await api.connect({
        adapter_type: chosen.adapter_type,
        port: chosen.id === "elm327:tcp" ? tcpUrl : chosen.port,
        channel: chosen.channel,
      });
      startProgress(
        "Scanning Vehicle Modules",
        "Reading VIN and scanning HS-CAN, HS2-CAN & MS-CAN modules...",
        "scan"
      );
      const scan = await api.scanVehicle();
      setModules(scan.modules);
      clearAllStaging();
      setConnection(await api.getConnection());
      refreshChangelogCount();
      showToast(
        "success",
        `Connected to ${scan.vehicle_name} (VIN ${scan.vin}) — discovered ${scan.modules.length} modules across HS-CAN, HS2-CAN & MS-CAN.`
      );
      if (scan.modules.length > 0) {
        await loadModule(scan.modules[0].acronym);
      }
      if (autoBackupOnConnect) {
        startProgress(
          "Running Full-Vehicle Master Backup",
          `Backing up all ${scan.modules.length} discovered modules...`,
          "master_backup"
        );
        const master = await api.runMasterBackup();
        setLatestMasterBackup(master);
        setModules((prev) =>
          prev.map((m) => {
            const backed = master.modules.find((bm) => bm.acronym === m.acronym);
            return backed ? { ...m, block_count: backed.block_count } : m;
          })
        );
        showToast(
          "success",
          `Connected to ${scan.vehicle_name} & auto-saved Master Backup (${master.module_count} modules, ${master.total_blocks} blocks).`
        );
      }
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "Connection failed");
    } finally {
      setBusy(false);
      endProgress();
    }
  };

  const handleRescan = async () => {
    try {
      setBusy(true);
      startProgress(
        "Rescanning Vehicle Modules",
        "Scanning HS-CAN, HS2-CAN & MS-CAN modules...",
        "scan"
      );
      const scan = await api.scanVehicle();
      setModules(scan.modules);
      clearAllStaging();
      setConnection(await api.getConnection());
      const nextAcronym =
        selectedAcronym && scan.modules.some((m) => m.acronym === selectedAcronym)
          ? selectedAcronym
          : scan.modules[0]?.acronym ?? null;
      if (nextAcronym) {
        await loadModule(nextAcronym);
      } else {
        setActiveModule(null);
      }
      showToast("info", `Rescan complete: ${scan.modules.length} modules online (VIN ${scan.vin}).`);
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "Rescan failed");
    } finally {
      setBusy(false);
      endProgress();
    }
  };

  const handleDisconnect = async () => {
    try {
      setBusy(true);
      setConnection(await api.disconnect());
      setModules([]);
      setSelectedAcronym(null);
      setActiveModule(null);
      clearAllStaging();
      showToast("info", "Disconnected from adapter.");
    } finally {
      setBusy(false);
    }
  };

  const handleToggleWriteMode = async (enabled: boolean) => {
    try {
      setConnection(await api.setSafetyMode(enabled));
      showToast(
        enabled ? "info" : "success",
        enabled
          ? "Write Mode unlocked. Automatic pre-write .abt backups remain enforced."
          : "Read-Only Safe Mode enabled. ECU writes are blocked."
      );
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "Could not change safety mode");
    }
  };

  const handleOpenWritePreview = async () => {
    if (!activeModule) return;
    try {
      setBusy(true);
      const preview = await api.previewAsBuilt(activeModule.acronym, stagedBlocks);
      if (!preview.has_changes) {
        showToast("info", "No As-Built changes staged to write.");
        return;
      }
      setPreviewModal(preview);
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "Preview failed");
    } finally {
      setBusy(false);
    }
  };

  const handleConfirmWrite = async (resetModule: boolean) => {
    if (!activeModule) return;
    try {
      setBusy(true);
      const result = await api.writeAsBuilt(activeModule.acronym, stagedBlocks, resetModule);
      setActiveModule(result.updated_module);
      recordModuleLive(result.updated_module, true);
      setPreviewModal(null);
      refreshChangelogCount();
      showToast(
        "success",
        `Wrote ${result.written_blocks.length} block(s) to ${result.acronym} (verified=${result.verified}, backup=${result.backup.filename}).`
      );
    } catch (err) {
      showToast("error", err instanceof Error ? err.message : "ECU write failed");
    } finally {
      setBusy(false);
    }
  };

  const handleApplyImportedBlocks = (imported: Record<string, string>) => {
    if (!activeModule) return;
    const applied = applyImportedBlocks(imported);
    showToast(
      "info",
      `Staged ${applied} matching block(s) into ${activeModule.acronym}. Review and write when ready.`
    );
  };

  return (
    <div className="flex h-screen flex-col bg-slate-950 text-slate-100 overflow-hidden">
      <ConnectionBar
        adapters={adapters}
        selectedAdapterId={selectedAdapterId}
        onSelectAdapter={setSelectedAdapterId}
        tcpUrl={tcpUrl}
        onTcpUrlChange={setTcpUrl}
        connection={connection}
        busy={busy}
        changelogCount={changelogCount}
        onOpenChangeLog={() => setShowChangeLogModal(true)}
        onAutoDetectPort={() => void handleAutoDetectPort()}
        onConnectAndScan={() => void handleConnectAndScan()}
        onDisconnect={() => void handleDisconnect()}
        onRescan={() => void handleRescan()}
        onToggleWriteMode={(enabled) => void handleToggleWriteMode(enabled)}
      />

      {toast && (
        <div
          className={`flex items-center justify-between px-4 py-2 text-xs border-b ${
            toast.kind === "error"
              ? "bg-rose-500/15 border-rose-500/30 text-rose-200"
              : toast.kind === "success"
                ? "bg-emerald-500/15 border-emerald-500/30 text-emerald-200"
                : "bg-sky-500/15 border-sky-500/30 text-sky-200"
          }`}
        >
          <span>{toast.text}</span>
          <button
            onClick={() => setToast(null)}
            className="text-current opacity-70 hover:opacity-100 cursor-pointer ml-4"
          >
            Dismiss
          </button>
        </div>
      )}

      <div className="flex flex-1 min-h-0 overflow-hidden">
        <ModuleSidebar
          modules={modules}
          selectedAcronym={selectedAcronym}
          dirtyModules={dirtyModules}
          onSelectModule={(acronym) => void loadModule(acronym)}
        />

        <main className="flex-1 flex flex-col min-w-0 overflow-hidden">
          {!connection.connected ? (
            <div className="flex flex-1 flex-col items-center justify-center p-8 text-center">
              <div className="max-w-md space-y-4">
                <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-sky-500/10 border border-sky-500/25 text-sky-400">
                  <Sparkles className="h-7 w-7" />
                </div>
                <h2 className="text-lg font-semibold text-slate-100">
                  Ready for Vehicle Diagnostics &amp; As-Built Editing
                </h2>
                <p className="text-xs leading-relaxed text-slate-400">
                  Select your connected <strong>ELM327 / STN USB, Bluetooth, Wi-Fi/TCP</strong>{" "}
                  (OBDLink EX, vLinker FS) or <strong>Linux SocketCAN</strong> adapter in the top
                  bar, then click <strong>Connect &amp; Scan</strong> to discover HS-CAN, HS2-CAN
                  &amp; MS-CAN modules.
                </p>
              </div>
            </div>
          ) : (
            <>
              <div className="flex flex-wrap items-center gap-1.5 border-b border-slate-800 bg-slate-900/70 px-5 py-2">
                {(
                  [
                    { id: "asbuilt", label: "As-Built Config", icon: Sliders },
                    { id: "backup", label: "Master Backup", icon: HardDriveDownload },
                    { id: "dtcs", label: "DTC Diagnostics", icon: AlertTriangle },
                    { id: "livedata", label: "Live Data & Oscilloscope", icon: Activity },
                    { id: "procedures", label: "Service Procedures", icon: Wrench },
                  ] as const
                ).map(({ id, label, icon: Icon }) => (
                  <button
                    key={id}
                    onClick={() => setWorkspaceMode(id)}
                    className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-xs font-semibold transition cursor-pointer ${
                      workspaceMode === id
                        ? "bg-sky-600 text-white shadow-xs"
                        : "text-slate-400 hover:bg-slate-800 hover:text-slate-200"
                    }`}
                  >
                    <Icon className="h-3.5 w-3.5" />
                    {label}
                  </button>
                ))}
              </div>

              {workspaceMode === "asbuilt" && activeModule && (
                <AsBuiltWorkspace
                  activeModule={activeModule}
                  activeTab={activeTab}
                  onTabChange={setActiveTab}
                  liveBlocks={liveBlocks}
                  stagedBlocks={stagedBlocks}
                  activeDiffCount={activeDiffCount}
                  busy={busy}
                  onOpenBackupModal={() => setShowBackupModal(true)}
                  onRevertAll={revertAll}
                  onOpenWritePreview={() => void handleOpenWritePreview()}
                  onUpdateBlock={updateBlock}
                  onRevertBlock={revertBlock}
                />
              )}

              {workspaceMode === "backup" && (
                <div className="flex-1 overflow-y-auto p-5">
                  <MasterBackupPanel
                    modules={modules}
                    writeEnabled={connection.write_enabled}
                    autoBackupOnConnect={autoBackupOnConnect}
                    onToggleAutoBackup={handleToggleAutoBackup}
                    latestRun={latestMasterBackup}
                    onLatestRunChange={(master) => {
                      setLatestMasterBackup(master);
                      setModules((prev) =>
                        prev.map((m) => {
                          const backed = master.modules.find((bm) => bm.acronym === m.acronym);
                          return backed ? { ...m, block_count: backed.block_count } : m;
                        })
                      );
                    }}
                    onRestoreCompleted={(restoredAcronyms) => {
                      refreshChangelogCount();
                      if (
                        activeModule &&
                        restoredAcronyms.includes(activeModule.acronym)
                      ) {
                        void loadModule(activeModule.acronym);
                      }
                    }}
                    onNotify={showToast}
                    onProgressStart={startProgress}
                    onProgressEnd={endProgress}
                  />
                </div>
              )}

              {workspaceMode === "dtcs" && (
                <div className="flex-1 overflow-y-auto p-5">
                  <DtcPanel
                    writeEnabled={connection.write_enabled}
                    onNotify={showToast}
                    onChangeRecorded={refreshChangelogCount}
                  />
                </div>
              )}

              {workspaceMode === "livedata" && (
                <div className="flex-1 overflow-y-auto p-5">
                  <LiveDataPanel
                    vin={connection.vin ?? null}
                    onNotify={showToast}
                    onProgressStart={startProgress}
                    onProgressEnd={endProgress}
                  />
                </div>
              )}

              {workspaceMode === "procedures" && (
                <div className="flex-1 overflow-y-auto p-5">
                  <ServiceProceduresPanel
                    writeEnabled={connection.write_enabled}
                    onNotify={showToast}
                    onChangeRecorded={refreshChangelogCount}
                  />
                </div>
              )}
            </>
          )}
        </main>
      </div>

      <BusMonitor frames={frames} wsConnected={wsConnected} onClear={clearFrames} />

      {previewModal && (
        <WriteConfirmModal
          preview={previewModal}
          writeEnabled={connection.write_enabled}
          busy={busy}
          onConfirm={(resetMod) => void handleConfirmWrite(resetMod)}
          onClose={() => setPreviewModal(null)}
        />
      )}

      {showBackupModal && activeModule && (
        <BackupCompareModal
          moduleAcronym={activeModule.acronym}
          onApplyBlocks={handleApplyImportedBlocks}
          onClose={() => setShowBackupModal(false)}
          onProgressStart={startProgress}
          onProgressEnd={endProgress}
        />
      )}

      {showChangeLogModal && (
        <ChangeLogModal
          onClose={() => setShowChangeLogModal(false)}
          onNotify={showToast}
          onCountChange={setChangelogCount}
        />
      )}

      {activeProgress && <ProgressModal progress={activeProgress} />}
    </div>
  );
}

export default App;
