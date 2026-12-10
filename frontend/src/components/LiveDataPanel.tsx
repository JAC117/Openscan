import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Activity, Download, Pause, Play, Radar, Trash2 } from "lucide-react";
import { api } from "../api/client";
import type { PidDefinition } from "../types/openscan";

interface LiveDataPanelProps {
  vin: string | null;
  onNotify: (kind: "info" | "success" | "error", text: string) => void;
  onProgressStart?: (
    title: string,
    detail: string,
    operation?: string,
    module?: string,
    bus?: string
  ) => void;
  onProgressEnd?: () => void;
}

interface SampleRow {
  timestamp: string;
  epoch_ms: number;
  values: Record<string, number>;
  rawHex: Record<string, string>;
}

const MAX_SAMPLES = 60;

const PREFERRED_DEFAULTS = [
  "pcm_battery_voltage",
  "pcm_engine_rpm",
  "pcm_coolant_temp",
  "pcm_vehicle_speed",
  "bcm_battery_voltage",
  "ipc_engine_rpm",
  "ipc_coolant_temp",
  "ipc_vehicle_speed",
];

export function LiveDataPanel({
  vin,
  onNotify,
  onProgressStart,
  onProgressEnd,
}: LiveDataPanelProps) {
  const [pids, setPids] = useState<PidDefinition[]>([]);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [streaming, setStreaming] = useState(true);
  const [initialized, setInitialized] = useState(false);
  const [scanningPids, setScanningPids] = useState(false);
  const [samples, setSamples] = useState<SampleRow[]>([]);
  const [pidErrors, setPidErrors] = useState<Record<string, string>>({});
  const [pidStatus, setPidStatus] = useState<Record<string, "ok" | "na">>({});
  const [pollError, setPollError] = useState<string | null>(null);
  const timerRef = useRef<number | null>(null);

  useEffect(() => {
    let cancelled = false;
    const bootstrapLiveData = async () => {
      setScanningPids(true);
      onProgressStart?.(
        "Scanning Live Data PIDs",
        "Loading PID catalog and probing initial vehicle sensors...",
        "pid_scan"
      );
      try {
        const list = await api.listLivePids();
        if (cancelled) return;
        setPids(list);
        const avail = new Set(list.map((p) => p.id));
        const preferred = PREFERRED_DEFAULTS.filter((id) => avail.has(id)).slice(0, 4);
        const initialIds = preferred.length > 0 ? preferred : list.slice(0, 4).map((p) => p.id);
        setSelectedIds(initialIds);

        if (initialIds.length > 0) {
          const firstRes = await api.sampleLiveData(initialIds, true);
          if (cancelled) return;
          setPollError(null);
          setPidErrors(firstRes.errors ?? {});
          const statusUpdates: Record<string, "ok" | "na"> = {};
          const map: Record<string, number> = {};
          const rawMap: Record<string, string> = {};
          for (const pt of firstRes.points) {
            map[pt.pid_id] = pt.value;
            rawMap[pt.pid_id] = pt.raw_hex;
            statusUpdates[pt.pid_id] = "ok";
          }
          for (const errId of Object.keys(firstRes.errors ?? {})) {
            statusUpdates[errId] = "na";
          }
          setPidStatus((prev) => ({ ...prev, ...statusUpdates }));
          if (firstRes.points.length > 0) {
            setSamples([
              {
                timestamp: firstRes.timestamp,
                epoch_ms: firstRes.epoch_ms,
                values: map,
                rawHex: rawMap,
              },
            ]);
          }
        }
      } catch (err) {
        if (!cancelled) {
          const msg = err instanceof Error ? err.message : "Failed to load PIDs";
          setPollError(msg);
          onNotify("error", msg);
        }
      } finally {
        if (!cancelled) {
          setInitialized(true);
          setScanningPids(false);
        }
        onProgressEnd?.();
      }
    };

    void bootstrapLiveData();
    return () => {
      cancelled = true;
    };
  }, [onNotify, onProgressStart, onProgressEnd]);

  const handleScanAllPids = useCallback(async () => {
    if (scanningPids) return;
    setScanningPids(true);
    setPollError(null);
    onProgressStart?.(
      "Scanning Supported Live Data PIDs",
      `Probing all ${pids.length || "available"} catalog PIDs on live CAN modules...`,
      "pid_scan"
    );
    try {
      const res = await api.scanLivePids();
      const statusUpdates: Record<string, "ok" | "na"> = {};
      const map: Record<string, number> = {};
      const rawMap: Record<string, string> = {};
      for (const pt of res.points) {
        map[pt.pid_id] = pt.value;
        rawMap[pt.pid_id] = pt.raw_hex;
        statusUpdates[pt.pid_id] = "ok";
      }
      for (const errId of Object.keys(res.errors ?? {})) {
        statusUpdates[errId] = "na";
      }
      setPidStatus((prev) => ({ ...prev, ...statusUpdates }));
      setPidErrors(res.errors ?? {});
      if (res.points.length > 0) {
        setSamples((prev) => [
          ...prev.slice(-(MAX_SAMPLES - 1)),
          { timestamp: res.timestamp, epoch_ms: res.epoch_ms, values: map, rawHex: rawMap },
        ]);
        // If none of the currently selected PIDs responded, auto-pick up to 4 working PIDs
        const workingIds = res.points.map((p) => p.pid_id);
        setSelectedIds((prev) => {
          const hasWorking = prev.some((id) => workingIds.includes(id));
          return hasWorking ? prev : workingIds.slice(0, 4);
        });
      }
      const totalChecked = res.points.length + Object.keys(res.errors ?? {}).length;
      onNotify(
        res.points.length > 0 ? "success" : "info",
        `PID scan complete: ${res.points.length} of ${totalChecked || pids.length} PID(s) responding.`
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : "PID scan failed";
      setPollError(msg);
      onNotify("error", msg);
    } finally {
      setScanningPids(false);
      onProgressEnd?.();
    }
  }, [scanningPids, pids.length, onNotify, onProgressStart, onProgressEnd]);

  useEffect(() => {
    if (!initialized || scanningPids || !streaming || selectedIds.length === 0) return;
    let cancelled = false;

    const pollLoop = async () => {
      try {
        const res = await api.sampleLiveData(selectedIds, false);
        if (cancelled) return;
        setPollError(null);
        setPidErrors((prev) => ({ ...prev, ...(res.errors ?? {}) }));
        const map: Record<string, number> = {};
        const rawMap: Record<string, string> = {};
        const statusUpdates: Record<string, "ok" | "na"> = {};
        for (const pt of res.points) {
          map[pt.pid_id] = pt.value;
          rawMap[pt.pid_id] = pt.raw_hex;
          statusUpdates[pt.pid_id] = "ok";
        }
        for (const errId of Object.keys(res.errors ?? {})) {
          statusUpdates[errId] = "na";
        }
        if (Object.keys(statusUpdates).length > 0) {
          setPidStatus((prev) => ({ ...prev, ...statusUpdates }));
        }
        if (res.points.length > 0) {
          setSamples((prev) => [
            ...prev.slice(-(MAX_SAMPLES - 1)),
            { timestamp: res.timestamp, epoch_ms: res.epoch_ms, values: map, rawHex: rawMap },
          ]);
        }
      } catch (err) {
        if (!cancelled) {
          setPollError(err instanceof Error ? err.message : "Live data polling error");
        }
      }
      if (!cancelled) {
        timerRef.current = window.setTimeout(() => void pollLoop(), 600);
      }
    };

    void pollLoop();
    return () => {
      cancelled = true;
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    };
  }, [initialized, scanningPids, streaming, selectedIds]);

  const togglePid = (id: string) => {
    setSelectedIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  };

  const selectedPids = useMemo(
    () => pids.filter((p) => selectedIds.includes(p.id)),
    [pids, selectedIds]
  );

  const exportCsv = () => {
    if (samples.length === 0 || selectedPids.length === 0) return;
    const header = ["timestamp", ...selectedPids.map((p) => `${p.name} (${p.unit})`)];
    const rows = samples.map((s) => [
      s.timestamp,
      ...selectedPids.map((p) => (s.values[p.id] !== undefined ? String(s.values[p.id]) : "")),
    ]);
    const csv = [header.join(","), ...rows.map((r) => r.join(","))].join("\n") + "\n";
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `openscan_livedata_${vin ?? "vehicle"}.csv`;
    a.click();
    URL.revokeObjectURL(url);
    onNotify("success", `Exported ${samples.length} telemetry samples to CSV.`);
  };

  const latest = samples[samples.length - 1];

  return (
    <div className="space-y-4">
      {/* Controls */}
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-900/60 px-4 py-3">
        <div className="flex items-center gap-2">
          <Activity className={`h-4 w-4 ${streaming ? "text-emerald-400 animate-pulse" : "text-slate-500"}`} />
          <div>
            <h2 className="text-sm font-semibold text-slate-100">
              Mode 22 &amp; OBD-II Live Data Oscilloscope
            </h2>
            <p className="text-xs text-slate-400">
              Polling {selectedPids.length} PID(s) • {samples.length} samples buffered
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2">
          <button
            onClick={() => void handleScanAllPids()}
            disabled={scanningPids || pids.length === 0}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-emerald-500/40 bg-emerald-500/15 px-3 text-xs font-semibold text-emerald-200 hover:bg-emerald-500/25 disabled:opacity-40 cursor-pointer"
          >
            <Radar className="h-3.5 w-3.5" />
            {scanningPids ? "Scanning PIDs..." : "Scan PIDs"}
          </button>
          <button
            onClick={() => setStreaming((s) => !s)}
            disabled={scanningPids}
            className={`inline-flex h-8 items-center gap-1.5 rounded-lg px-3 text-xs font-semibold disabled:opacity-40 cursor-pointer ${
              streaming
                ? "bg-amber-500/20 text-amber-300 border border-amber-500/40"
                : "bg-emerald-600 text-white hover:bg-emerald-500"
            }`}
          >
            {streaming ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
            {streaming ? "Pause Stream" : "Start Stream"}
          </button>
          <button
            onClick={() => {
              setSamples([]);
              setPidErrors({});
            }}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-3 text-xs text-slate-300 hover:bg-slate-700 cursor-pointer"
          >
            <Trash2 className="h-3.5 w-3.5" />
            Clear
          </button>
          <button
            onClick={exportCsv}
            disabled={samples.length === 0}
            className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-sky-500/40 bg-sky-500/15 px-3 text-xs font-medium text-sky-200 hover:bg-sky-500/25 disabled:opacity-40 cursor-pointer"
          >
            <Download className="h-3.5 w-3.5" />
            Export CSV
          </button>
        </div>
      </div>

      {pollError && (
        <div className="rounded-lg border border-rose-500/35 bg-rose-500/10 px-3.5 py-2 text-xs text-rose-200">
          Live data error: {pollError}
        </div>
      )}

      {/* Live Numeric KPI Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
        {selectedPids.map((pid) => {
          const val = latest?.values[pid.id];
          const rawHex = latest?.rawHex[pid.id];
          const pidErr = pidErrors[pid.id];
          const series = samples
            .map((s) => s.values[pid.id])
            .filter((v): v is number => v !== undefined);
          const minVal = series.length ? Math.min(...series) : undefined;
          const maxVal = series.length ? Math.max(...series) : undefined;

          return (
            <div
              key={pid.id}
              className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5"
            >
              <div className="flex items-center justify-between text-[11px] text-slate-400">
                <span className="truncate font-medium">{pid.name}</span>
                <span className="font-mono text-slate-500 shrink-0 ml-2">
                  {pid.module} {pid.did}
                </span>
              </div>
              <div className="mt-1.5 flex items-baseline justify-between gap-2">
                <div className="flex items-baseline gap-1.5">
                  <span
                    className="font-mono text-2xl font-bold"
                    style={{ color: pidErr && val === undefined ? "#94a3b8" : pid.color }}
                  >
                    {val !== undefined ? val.toFixed(pid.unit === "V" ? 2 : 1) : "--"}
                  </span>
                  <span className="text-xs text-slate-400">{pid.unit}</span>
                </div>
                {pidErr && val === undefined && (
                  <span
                    title={pidErr}
                    className="rounded bg-amber-500/15 border border-amber-500/30 px-1.5 py-0.5 text-[10px] font-mono text-amber-300 truncate max-w-[110px]"
                  >
                    {pidErr}
                  </span>
                )}
              </div>
              <div className="mt-1 flex items-center justify-between font-mono text-[10px] text-slate-500">
                <span>Min: {minVal !== undefined ? minVal.toFixed(1) : "--"}</span>
                {rawHex ? (
                  <span className="text-slate-600">0x{rawHex}</span>
                ) : null}
                <span>Max: {maxVal !== undefined ? maxVal.toFixed(1) : "--"}</span>
              </div>
            </div>
          );
        })}
      </div>

      {/* Multi-Channel Normalized SVG Oscilloscope */}
      <div className="rounded-xl border border-slate-800 bg-slate-950 p-4">
        <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs">
          <span className="font-semibold text-slate-300">
            Real-Time Multi-Channel Oscilloscope (Normalized 0–100% Scale)
          </span>
          <div className="flex flex-wrap items-center gap-3">
            {selectedPids.map((pid) => (
              <span key={pid.id} className="inline-flex items-center gap-1.5 text-[11px] text-slate-300">
                <span
                  className="h-2 w-2 rounded-full"
                  style={{ backgroundColor: pid.color }}
                />
                {pid.name}
              </span>
            ))}
          </div>
        </div>

        <svg viewBox="0 0 800 220" className="w-full h-52 overflow-visible">
          {/* Horizontal grid lines */}
          {[0, 25, 50, 75, 100].map((pct) => {
            const y = 200 - (pct / 100) * 180;
            return (
              <g key={pct}>
                <line
                  x1={0}
                  y1={y}
                  x2={800}
                  y2={y}
                  stroke="#1e293b"
                  strokeDasharray="4 4"
                />
                <text x={4} y={y - 3} fill="#475569" fontSize="10" fontFamily="monospace">
                  {pct}%
                </text>
              </g>
            );
          })}

          {/* Channel waveforms */}
          {selectedPids.map((pid) => {
            if (samples.length < 2) return null;
            const span = Math.max(0.001, pid.max_value - pid.min_value);
            const points = samples
              .map((s, idx) => {
                const v = s.values[pid.id];
                if (v === undefined) return null;
                const norm = Math.max(0, Math.min(1, (v - pid.min_value) / span));
                const x = (idx / Math.max(1, MAX_SAMPLES - 1)) * 800;
                const y = 200 - norm * 180;
                return `${x.toFixed(1)},${y.toFixed(1)}`;
              })
              .filter(Boolean)
              .join(" ");

            return (
              <polyline
                key={pid.id}
                fill="none"
                stroke={pid.color}
                strokeWidth="2.2"
                strokeLinejoin="round"
                points={points}
              />
            );
          })}
        </svg>
      </div>

      {/* PID Picker */}
      <div className="rounded-xl border border-slate-800 bg-slate-900/50 p-4">
        <h3 className="mb-2.5 text-xs font-semibold uppercase tracking-wider text-slate-400">
          Available Mode 22 PIDs ({pids.length})
        </h3>
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-2">
          {pids.map((pid) => {
            const active = selectedIds.includes(pid.id);
            const st = pidStatus[pid.id];
            return (
              <button
                key={pid.id}
                onClick={() => togglePid(pid.id)}
                title={st === "na" ? pidErrors[pid.id] || "Not supported on this vehicle" : pid.description}
                className={`flex items-center justify-between rounded-lg border px-3 py-2 text-left text-xs transition cursor-pointer ${
                  active
                    ? "border-sky-500/50 bg-sky-500/10 text-slate-100"
                    : st === "na"
                      ? "border-slate-800/70 bg-slate-950/40 text-slate-500 hover:border-slate-700"
                      : "border-slate-800 bg-slate-950/60 text-slate-400 hover:border-slate-700"
                }`}
              >
                <div className="flex items-center gap-2 min-w-0">
                  <span
                    className="h-2.5 w-2.5 rounded-full shrink-0"
                    style={{ backgroundColor: active ? pid.color : "#334155" }}
                  />
                  <span className="truncate font-medium">{pid.name}</span>
                </div>
                <div className="flex items-center gap-1.5 ml-2 shrink-0">
                  {st === "ok" && (
                    <span className="rounded bg-emerald-500/15 border border-emerald-500/30 px-1 py-0.2 text-[9px] font-mono font-semibold text-emerald-300">
                      OK
                    </span>
                  )}
                  {st === "na" && (
                    <span className="rounded bg-amber-500/10 border border-amber-500/25 px-1 py-0.2 text-[9px] font-mono text-amber-400">
                      N/A
                    </span>
                  )}
                  <span className="font-mono text-[10px] text-slate-500">
                    {pid.module} • {pid.unit}
                  </span>
                </div>
              </button>
            );
          })}
        </div>
      </div>
    </div>
  );
}
