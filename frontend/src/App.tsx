import { useCallback, useEffect, useMemo, useState } from "react";
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Code2,
  FileCode2,
  HardDriveDownload,
  RotateCcw,
  Save,
  Sliders,
  Sparkles,
  Wrench,
} from "lucide-react";
import { api } from "./api/client";
import { AsBuiltHexEditor } from "./components/AsBuiltHexEditor";
import { BackupCompareModal } from "./components/BackupCompareModal";
import { BusMonitor } from "./components/BusMonitor";
import { ConnectionBar } from "./components/ConnectionBar";
import { DtcPanel } from "./components/DtcPanel";
import { LiveDataPanel } from "./components/LiveDataPanel";
import { MasterBackupPanel } from "./components/MasterBackupPanel";
import { ModuleSidebar } from "./components/ModuleSidebar";
import { PlainEnglishEditor } from "./components/PlainEnglishEditor";
import { ProgressModal } from "./components/ProgressModal";
import { ServiceProceduresPanel } from "./components/ServiceProceduresPanel";
import { WriteConfirmModal } from "./components/WriteConfirmModal";
import type {
  AdapterOption,
  AsBuiltPreviewResponse,
  BusFrameEvent,
  ConnectionStatus,
  DiscoveredModule,
  MasterBackup,
  ModuleAsBuilt,
  OperationProgress,
} from "./types/openscan";

type EditorTab = "plain" | "hex";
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
  const [liveByModule, setLiveByModule] = useState<Record<string, Record<string, string>>>({});
  const [stagedByModule, setStagedByModule] = useState<Record<string, Record<string, string>>>({});
  const [workspaceMode, setWorkspaceMode] = useState<WorkspaceMode>("asbuilt");
  const [activeTab, setActiveTab] = useState<EditorTab>("plain");

  const [busy, setBusy] = useState(false);
  const [localProgress, setLocalProgress] = useState<OperationProgress | null>(null);
  const [backendProgress, setBackendProgress] = useState<OperationProgress | null>(null);
  const [toast, setToast] = useState<{ kind: "info" | "success" | "error"; text: string } | null>(
    null
  );
  const [previewModal, setPreviewModal] = useState<AsBuiltPreviewResponse | null>(null);
  const [showBackupModal, setShowBackupModal] = useState(false);
  const [autoBackupOnConnect, setAutoBackupOnConnect] = useState<boolean>(() => {
    try {
      return window.localStorage.getItem("openscan_auto_backup") === "true";
    } catch {
      return false;
    }
  });
  const [latestMasterBackup, setLatestMasterBackup] = useState<MasterBackup | null>(null);

  const handleToggleAutoBackup = (enabled: boolean) => {
    setAutoBackupOnConnect(enabled);
    try {
      window.localStorage.setItem("openscan_auto_backup", String(enabled));
    } catch {
      // ignore storage errors
    }
  };

  // WebSocket live bus monitor state
  const [frames, setFrames] = useState<BusFrameEvent[]>([]);
  const [wsConnected, setWsConnected] = useState(false);

  const showToast = useCallback((kind: "info" | "success" | "error", text: string) => {
    setToast({ kind, text });
  }, []);

  const startProgress = useCallback(
    (title: string, detail: string, operation = "working", module?: string, bus?: string) => {
      setLocalProgress({
        active: true,
        operation,
        title,
        detail,
        current: 0,
        total: 0,
        percent: null,
        module: module ?? null,
        bus: bus ?? null,
        blocks_read: 0,
      });
    },
    []
  );

  const endProgress = useCallback(() => {
    setLocalProgress(null);
    setBackendProgress((prev) => (prev?.active ? null : prev));
  }, []);

  useEffect(() => {
    api
      .listAdapters()
      .then((list) => {
        setAdapters(list);
        if (list.length > 0) setSelectedAdapterId(list[0].id);
      })
      .catch((err) => showToast("error", err instanceof Error ? err.message : "Failed to load adapters"));

    api
      .getConnection()
      .then(setConnection)
      .catch(() => {});
  }, [showToast]);

  // Live WebSocket connection to /ws/bus-monitor
  useEffect(() => {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${protocol}//${window.location.host}/ws/bus-monitor`;
    let socket: WebSocket | null = null;
    let closed = false;

    const connectWs = () => {
      socket = new WebSocket(wsUrl);
      socket.onopen = () => setWsConnected(true);
      socket.onclose = () => {
        setWsConnected(false);
        if (!closed) {
          setTimeout(connectWs, 2000);
        }
      };
      socket.onmessage = (event) => {
        try {
          const frame = JSON.parse(event.data as string) as BusFrameEvent;
          setFrames((prev) => [...prev.slice(-249), frame]);
        } catch {
          // ignore malformed event
        }
      };
    };

    connectWs();
    return () => {
      closed = true;
      socket?.close();
    };
  }, []);

  // Live WebSocket connection to /ws/progress for real-time module/backup/scan progress
  useEffect(() => {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${protocol}//${window.location.host}/ws/progress`;
    let socket: WebSocket | null = null;
    let closed = false;

    const connectWs = () => {
      socket = new WebSocket(wsUrl);
      socket.onclose = () => {
        if (!closed) {
          setTimeout(connectWs, 2000);
        }
      };
      socket.onmessage = (event) => {
        try {
          const prog = JSON.parse(event.data as string) as OperationProgress;
          setBackendProgress(prog.active ? prog : null);
        } catch {
          // ignore malformed event
        }
      };
    };

    connectWs();
    return () => {
      closed = true;
      socket?.close();
    };
  }, []);

  // Fallback progress polling while an operation is active (in case WS is momentarily reconnecting)
  useEffect(() => {
    if (!localProgress) return;
    const id = window.setInterval(() => {
      api
        .getProgress()
        .then((prog) => {
          if (prog.active) setBackendProgress(prog);
        })
        .catch(() => {});
    }, 450);
    return () => window.clearInterval(id);
  }, [localProgress]);

  const activeProgress: OperationProgress | null =
    backendProgress?.active ? backendProgress : localProgress;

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
      if (res.adapters.length > 0) {
        setAdapters(res.adapters);
      }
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
      const liveMap: Record<string, string> = {};
      for (const blk of data.blocks) {
        liveMap[blk.block] = blk.data_hex;
      }
      setLiveByModule((prev) => ({
        ...prev,
        [data.acronym]: liveMap,
      }));
      setStagedByModule((prev) => ({
        ...prev,
        [data.acronym]: prev[data.acronym] ?? liveMap,
      }));
      setModules((prev) =>
        prev.map((m) => (m.acronym === data.acronym ? { ...m, block_count: data.blocks.length } : m))
      );
      const status = await api.getConnection();
      setConnection(status);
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
        chosen.id === "elm327:auto" ? "Auto-Detecting COM Port & Connecting" : "Connecting & Scanning Vehicle",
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
      setLiveByModule({});
      setStagedByModule({});
      const status = await api.getConnection();
      setConnection(status);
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
      setLiveByModule({});
      setStagedByModule({});
      const status = await api.getConnection();
      setConnection(status);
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
      const status = await api.disconnect();
      setConnection(status);
      setModules([]);
      setSelectedAcronym(null);
      setActiveModule(null);
      setLiveByModule({});
      setStagedByModule({});
      showToast("info", "Disconnected from adapter.");
    } finally {
      setBusy(false);
    }
  };

  const handleToggleWriteMode = async (enabled: boolean) => {
    try {
      const status = await api.setSafetyMode(enabled);
      setConnection(status);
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
    return Object.keys(liveBlocks).filter((k) => stagedBlocks[k] && stagedBlocks[k] !== liveBlocks[k])
      .length;
  }, [liveBlocks, stagedBlocks]);

  const dirtyModules = useMemo(() => {
    const set = new Set<string>();
    for (const [acronym, staged] of Object.entries(stagedByModule)) {
      const base =
        activeModule?.acronym === acronym ? liveBlocks : liveByModule[acronym];
      if (!base) continue;
      if (Object.keys(base).some((k) => staged[k] !== undefined && staged[k] !== base[k])) {
        set.add(acronym);
      }
    }
    return set;
  }, [stagedByModule, liveByModule, activeModule, liveBlocks]);

  const handleUpdateBlock = (blockLabel: string, newDataHex: string) => {
    if (!activeModule) return;
    setStagedByModule((prev) => ({
      ...prev,
      [activeModule.acronym]: {
        ...(prev[activeModule.acronym] ?? liveBlocks),
        [blockLabel]: newDataHex,
      },
    }));
  };

  const handleRevertBlock = (blockLabel: string) => {
    if (!activeModule) return;
    handleUpdateBlock(blockLabel, liveBlocks[blockLabel]);
  };

  const handleRevertAll = () => {
    if (!activeModule) return;
    setStagedByModule((prev) => ({
      ...prev,
      [activeModule.acronym]: { ...liveBlocks },
    }));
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
      const freshLive: Record<string, string> = {};
      for (const blk of result.updated_module.blocks) {
        freshLive[blk.block] = blk.data_hex;
      }
      setLiveByModule((prev) => ({ ...prev, [result.updated_module.acronym]: freshLive }));
      setStagedByModule((prev) => ({ ...prev, [result.updated_module.acronym]: freshLive }));
      setPreviewModal(null);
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
    const merged: Record<string, string> = { ...stagedBlocks };
    let applied = 0;
    for (const blk of activeModule.blocks) {
      if (imported[blk.block] && imported[blk.block].length === blk.data_length * 2) {
        merged[blk.block] = imported[blk.block];
        applied += 1;
      }
    }
    setStagedByModule((prev) => ({ ...prev, [activeModule.acronym]: merged }));
    showToast("info", `Staged ${applied} matching block(s) into ${activeModule.acronym}. Review and write when ready.`);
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
        onAutoDetectPort={() => void handleAutoDetectPort()}
        onConnectAndScan={() => void handleConnectAndScan()}
        onDisconnect={() => void handleDisconnect()}
        onRescan={() => void handleRescan()}
        onToggleWriteMode={(enabled) => void handleToggleWriteMode(enabled)}
      />

      {/* Toast Notification Banner */}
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

      {/* Main Split Workspace */}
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
              {/* Top-Level Workspace Mode Navigation */}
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
                          onClick={() => setActiveTab("plain")}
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
                          onClick={() => setActiveTab("hex")}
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
                        onClick={() => setShowBackupModal(true)}
                        className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 cursor-pointer"
                      >
                        <FileCode2 className="h-3.5 w-3.5 text-sky-400" />
                        Backup / Compare
                      </button>

                      {activeDiffCount > 0 && (
                        <button
                          onClick={handleRevertAll}
                          className="inline-flex items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-300 hover:bg-slate-700 cursor-pointer"
                        >
                          <RotateCcw className="h-3.5 w-3.5" />
                          Revert ({activeDiffCount})
                        </button>
                      )}

                      <button
                        onClick={() => void handleOpenWritePreview()}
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
                        onUpdateBlock={handleUpdateBlock}
                      />
                    ) : (
                      <AsBuiltHexEditor
                        blocks={activeModule.blocks}
                        liveBlocks={liveBlocks}
                        stagedBlocks={stagedBlocks}
                        onUpdateBlock={handleUpdateBlock}
                        onRevertBlock={handleRevertBlock}
                      />
                    )}
                  </div>
                </>
              )}

              {workspaceMode === "backup" && (
                <div className="flex-1 overflow-y-auto p-5">
                  <MasterBackupPanel
                    modules={modules}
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
                    onNotify={showToast}
                    onProgressStart={startProgress}
                    onProgressEnd={endProgress}
                  />
                </div>
              )}

              {workspaceMode === "dtcs" && (
                <div className="flex-1 overflow-y-auto p-5">
                  <DtcPanel onNotify={showToast} />
                </div>
              )}

              {workspaceMode === "livedata" && (
                <div className="flex-1 overflow-y-auto p-5">
                  <LiveDataPanel vin={connection.vin ?? null} onNotify={showToast} />
                </div>
              )}

              {workspaceMode === "procedures" && (
                <div className="flex-1 overflow-y-auto p-5">
                  <ServiceProceduresPanel
                    writeEnabled={connection.write_enabled}
                    onNotify={showToast}
                  />
                </div>
              )}
            </>
          )}
        </main>
      </div>

      {/* Bottom Live CAN/UDS Bus Monitor */}
      <BusMonitor
        frames={frames}
        wsConnected={wsConnected}
        onClear={() => {
          setFrames([]);
          void api.clearBusMonitor();
        }}
      />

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

      {activeProgress && <ProgressModal progress={activeProgress} />}
    </div>
  );
}

export default App;
