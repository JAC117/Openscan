import { useCallback, useEffect, useState } from "react";
import { api } from "../api/client";
import type { BusFrameEvent, OperationProgress } from "../types/openscan";

export function useOpenscanWebSockets() {
  const [frames, setFrames] = useState<BusFrameEvent[]>([]);
  const [wsConnected, setWsConnected] = useState(false);
  const [localProgress, setLocalProgress] = useState<OperationProgress | null>(null);
  const [backendProgress, setBackendProgress] = useState<OperationProgress | null>(null);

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

  const clearFrames = useCallback(() => {
    setFrames([]);
    void api.clearBusMonitor();
  }, []);

  // Live WebSocket connection to /ws/bus-monitor
  useEffect(() => {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${protocol}//${window.location.host}/ws/bus-monitor`;
    let socket: WebSocket | null = null;
    let closed = false;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;

    const connectWs = () => {
      socket = new WebSocket(wsUrl);
      socket.onopen = () => setWsConnected(true);
      socket.onclose = () => {
        setWsConnected(false);
        if (!closed) {
          reconnectTimer = setTimeout(connectWs, 2000);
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
      if (reconnectTimer) clearTimeout(reconnectTimer);
      socket?.close();
    };
  }, []);

  // Live WebSocket connection to /ws/progress
  useEffect(() => {
    const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${protocol}//${window.location.host}/ws/progress`;
    let socket: WebSocket | null = null;
    let closed = false;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;

    const connectWs = () => {
      socket = new WebSocket(wsUrl);
      socket.onclose = () => {
        if (!closed) {
          reconnectTimer = setTimeout(connectWs, 2000);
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
      if (reconnectTimer) clearTimeout(reconnectTimer);
      socket?.close();
    };
  }, []);

  // Fallback progress polling while an operation is active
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

  return {
    frames,
    wsConnected,
    clearFrames,
    activeProgress,
    startProgress,
    endProgress,
  };
}
