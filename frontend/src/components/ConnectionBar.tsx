import {
  Cpu,
  Lock,
  Plug,
  PlugZap,
  Radar,
  RefreshCw,
  ScrollText,
  ShieldAlert,
  ShieldCheck,
  Unlock,
} from "lucide-react";
import type { AdapterOption, ConnectionStatus } from "../types/openscan";

interface ConnectionBarProps {
  adapters: AdapterOption[];
  selectedAdapterId: string;
  onSelectAdapter: (id: string) => void;
  tcpUrl: string;
  onTcpUrlChange: (url: string) => void;
  connection: ConnectionStatus;
  busy: boolean;
  changelogCount: number;
  onOpenChangeLog: () => void;
  onAutoDetectPort: () => void;
  onConnectAndScan: () => void;
  onDisconnect: () => void;
  onRescan: () => void;
  onToggleWriteMode: (enabled: boolean) => void;
}

export function ConnectionBar({
  adapters,
  selectedAdapterId,
  onSelectAdapter,
  tcpUrl,
  onTcpUrlChange,
  connection,
  busy,
  changelogCount,
  onOpenChangeLog,
  onAutoDetectPort,
  onConnectAndScan,
  onDisconnect,
  onRescan,
  onToggleWriteMode,
}: ConnectionBarProps) {
  const isTcpSelected = selectedAdapterId === "elm327:tcp";

  return (
    <header className="border-b border-slate-800 bg-slate-900/95 backdrop-blur px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        {/* Brand */}
        <div className="flex items-center gap-3">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-sky-500/15 border border-sky-500/30 text-sky-400">
            <Cpu className="h-5 w-5" />
          </div>
          <div>
            <div className="flex items-center gap-2">
              <h1 className="text-base font-semibold tracking-tight text-slate-100">
                Openscan
              </h1>
              <span className="rounded bg-sky-500/15 px-1.5 py-0.5 text-[10px] font-mono font-medium text-sky-300 border border-sky-500/25">
                v0.1.0 MIT
              </span>
            </div>
            <p className="text-xs text-slate-400">
              Open-Source Ford / Lincoln / Mazda Diagnostics Workstation
            </p>
          </div>
        </div>

        {/* Hardware Adapter Selector & Actions (Vehicle Auto-Detected via VIN) */}
        <div className="flex flex-wrap items-center gap-2">
          <select
            aria-label="Hardware adapter selection"
            value={selectedAdapterId}
            disabled={connection.connected || busy}
            onChange={(e) => onSelectAdapter(e.target.value)}
            className="h-9 rounded-md border border-slate-700 bg-slate-950 px-2.5 text-xs text-slate-100 focus:border-sky-500 focus:outline-none disabled:opacity-60 max-w-[280px]"
          >
            {adapters.map((a) => (
              <option key={a.id} value={a.id}>
                {a.label}
              </option>
            ))}
          </select>

          {!connection.connected && (
            <button
              onClick={onAutoDetectPort}
              disabled={busy}
              title="Scan all system COM / USB ports to automatically find your ELM327 / STN adapter"
              className="inline-flex h-9 items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-2.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50 transition cursor-pointer"
            >
              <Radar className="h-3.5 w-3.5 text-sky-400" />
              Auto-Detect COM
            </button>
          )}

          {isTcpSelected && !connection.connected && (
            <input
              aria-label="TCP or Wi-Fi ELM327 endpoint"
              type="text"
              value={tcpUrl}
              disabled={busy}
              onChange={(e) => onTcpUrlChange(e.target.value)}
              placeholder="socket://192.168.0.10:35000"
              className="h-9 w-48 rounded-md border border-slate-700 bg-slate-950 px-2.5 font-mono text-xs text-slate-100 focus:border-sky-500 focus:outline-none"
            />
          )}

          {!connection.connected ? (
            <button
              onClick={onConnectAndScan}
              disabled={busy || !selectedAdapterId}
              className="inline-flex h-9 items-center gap-1.5 rounded-md bg-sky-600 px-3.5 text-xs font-medium text-white hover:bg-sky-500 disabled:opacity-50 transition cursor-pointer"
            >
              <PlugZap className="h-3.5 w-3.5" />
              {busy ? "Working..." : "Connect & Scan"}
            </button>
          ) : (
            <>
              <button
                onClick={onRescan}
                disabled={busy}
                className="inline-flex h-9 items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-3 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50 transition cursor-pointer"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${busy ? "animate-spin" : ""}`} />
                Rescan
              </button>
              <button
                onClick={onDisconnect}
                disabled={busy}
                className="inline-flex h-9 items-center gap-1.5 rounded-md border border-rose-500/30 bg-rose-500/10 px-3 text-xs font-medium text-rose-300 hover:bg-rose-500/20 disabled:opacity-50 transition cursor-pointer"
              >
                <Plug className="h-3.5 w-3.5" />
                Disconnect
              </button>
            </>
          )}

          {/* Session Change Log Button (stays available after disconnect if changes were recorded) */}
          {(connection.connected || changelogCount > 0) && (
            <button
              onClick={onOpenChangeLog}
              title="View and save a Change Log of all ECU writes, DTC clears, and service procedures in this session"
              className={`inline-flex h-9 items-center gap-1.5 rounded-md border px-3 text-xs font-medium transition cursor-pointer ${
                changelogCount > 0
                  ? "border-sky-500/45 bg-sky-500/15 text-sky-200 hover:bg-sky-500/25"
                  : "border-slate-700 bg-slate-800 text-slate-300 hover:bg-slate-700"
              }`}
            >
              <ScrollText className="h-3.5 w-3.5 text-sky-400" />
              Change Log
              {changelogCount > 0 && (
                <span className="rounded-full bg-sky-500 px-1.5 py-0.2 text-[10px] font-mono font-bold text-slate-950">
                  {changelogCount}
                </span>
              )}
            </button>
          )}

          {/* Safety Interlock Toggle */}
          {connection.connected && (
            <button
              onClick={() => onToggleWriteMode(!connection.write_enabled)}
              title={
                connection.write_enabled
                  ? "Write Mode ACTIVE — ECU UDS 0x2E writes allowed (automatic .abt backup still enforced)"
                  : "Read-Only Mode ACTIVE — Click to unlock ECU Write Mode"
              }
              className={`inline-flex h-9 items-center gap-1.5 rounded-md border px-3 text-xs font-medium transition cursor-pointer ${
                connection.write_enabled
                  ? "border-amber-500/50 bg-amber-500/15 text-amber-300 hover:bg-amber-500/25"
                  : "border-emerald-500/40 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20"
              }`}
            >
              {connection.write_enabled ? (
                <>
                  <Unlock className="h-3.5 w-3.5" />
                  Write Mode Unlocked
                </>
              ) : (
                <>
                  <Lock className="h-3.5 w-3.5" />
                  Read-Only Safe Mode
                </>
              )}
            </button>
          )}
        </div>
      </div>

      {/* Vehicle Status Strip */}
      {connection.connected && (
        <div className="mt-2.5 flex flex-wrap items-center gap-x-5 gap-y-1.5 border-t border-slate-800/80 pt-2 text-xs text-slate-400">
          <span className="inline-flex items-center gap-1.5 text-emerald-400 font-medium">
            <span className="h-2 w-2 rounded-full bg-emerald-400 animate-pulse" />
            {connection.adapter_name}
          </span>
          {connection.vehicle_name && (
            <span>
              Vehicle: <strong className="text-slate-200">{connection.vehicle_name}</strong>
            </span>
          )}
          {connection.vin && (
            <span>
              VIN: <code className="rounded bg-slate-800 px-1.5 py-0.5 text-sky-300">{connection.vin}</code>
            </span>
          )}
          <span>
            Active Bus:{" "}
            <code
              className={`rounded px-1.5 py-0.5 font-medium ${
                connection.current_bus === "HS-CAN"
                  ? "bg-sky-500/15 text-sky-300"
                  : connection.current_bus === "HS2-CAN"
                    ? "bg-emerald-500/15 text-emerald-300"
                    : "bg-violet-500/15 text-violet-300"
              }`}
            >
              {connection.current_bus}
            </code>
          </span>
          <span className="ml-auto inline-flex items-center gap-1">
            {connection.write_enabled ? (
              <span className="inline-flex items-center gap-1 text-amber-300">
                <ShieldAlert className="h-3.5 w-3.5" />
                Auto pre-write .abt backup armed
              </span>
            ) : (
              <span className="inline-flex items-center gap-1 text-emerald-400">
                <ShieldCheck className="h-3.5 w-3.5" />
                ECU writes blocked (Read-Only)
              </span>
            )}
          </span>
        </div>
      )}
    </header>
  );
}
