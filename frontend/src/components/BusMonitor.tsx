import { useState } from "react";
import { ChevronDown, ChevronUp, Pause, Play, Radio, Trash2 } from "lucide-react";
import type { BusFrameEvent } from "../types/openscan";

interface BusMonitorProps {
  frames: BusFrameEvent[];
  wsConnected: boolean;
  onClear: () => void;
}

export function BusMonitor({ frames, wsConnected, onClear }: BusMonitorProps) {
  const [expanded, setExpanded] = useState(true);
  const [paused, setPaused] = useState(false);

  const visibleFrames = paused ? frames : frames.slice(-80);

  return (
    <section className="border-t border-slate-800 bg-slate-950">
      <div className="flex items-center justify-between px-4 py-2 bg-slate-900/80">
        <button
          onClick={() => setExpanded((v) => !v)}
          className="inline-flex items-center gap-2 text-xs font-semibold text-slate-300 hover:text-slate-100 cursor-pointer"
        >
          <Radio
            className={`h-3.5 w-3.5 ${wsConnected ? "text-emerald-400" : "text-slate-500"}`}
          />
          <span>Live CAN / UDS Bus Monitor</span>
          <span className="rounded bg-slate-800 px-1.5 py-0.5 font-mono text-[10px] text-slate-400">
            {frames.length} frames
          </span>
          {expanded ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronUp className="h-3.5 w-3.5" />}
        </button>

        <div className="flex items-center gap-2">
          <button
            onClick={() => setPaused((p) => !p)}
            className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] text-slate-300 hover:bg-slate-700 cursor-pointer"
          >
            {paused ? <Play className="h-3 w-3" /> : <Pause className="h-3 w-3" />}
            {paused ? "Resume" : "Pause"}
          </button>
          <button
            onClick={onClear}
            className="inline-flex items-center gap-1 rounded border border-slate-700 bg-slate-800 px-2 py-1 text-[11px] text-slate-300 hover:bg-slate-700 cursor-pointer"
          >
            <Trash2 className="h-3 w-3" />
            Clear
          </button>
        </div>
      </div>

      {expanded && (
        <div className="h-44 overflow-y-auto px-4 py-2 font-mono text-[11px] space-y-0.5">
          {visibleFrames.length === 0 ? (
            <div className="py-8 text-center text-slate-600">
              Waiting for CAN / ISO-TP / UDS frames...
            </div>
          ) : (
            visibleFrames.map((f, idx) => (
              <div
                key={`${f.timestamp}-${idx}`}
                className="grid grid-cols-[84px_38px_64px_54px_205px_1fr] items-center gap-2 rounded px-1.5 py-0.5 hover:bg-slate-900"
              >
                <span className="text-slate-500">{f.timestamp}</span>
                <span
                  className={`rounded px-1 text-center font-bold ${
                    f.direction === "TX"
                      ? "bg-sky-500/15 text-sky-300"
                      : "bg-emerald-500/15 text-emerald-300"
                  }`}
                >
                  {f.direction}
                </span>
                <span
                  className={
                    f.bus === "HS-CAN"
                      ? "text-sky-400/90"
                      : f.bus === "HS2-CAN"
                        ? "text-emerald-400/90"
                        : "text-violet-400/90"
                  }
                >
                  {f.bus}
                </span>
                <span className="text-slate-200 font-semibold">{f.can_id}</span>
                <span className="text-slate-400 truncate">{f.data_hex}</span>
                <span className="text-slate-300 truncate">{f.uds_summary}</span>
              </div>
            ))
          )}
        </div>
      )}
    </section>
  );
}
