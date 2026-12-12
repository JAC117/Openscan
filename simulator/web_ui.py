"""Standalone Web Configuration Panel & Live FORScan Communications Monitor for the Openscan ECU Simulator."""

from __future__ import annotations

import asyncio
import base64
from typing import Any
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel

from simulator.elm327_tcp_server import Elm327TcpSimulatorServer

_LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class SwitchVehicleRequest(BaseModel):
    profile_id: str
    custom_vin: str | None = None


class UploadFileRequest(BaseModel):
    filename: str
    content_base64: str


SIM_UI_HTML = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Openscan Standalone ECU Simulator — FORScan &amp; Live Comms</title>
  <style>
    :root { color-scheme: dark; }
    * { box-sizing: border-box; }
    body {
      margin: 0; font-family: Inter, system-ui, -apple-system, sans-serif;
      background: #020617; color: #e2e8f0; line-height: 1.5;
    }
    .wrap { max-width: 1240px; margin: 0 auto; padding: 20px 20px 48px; }
    header {
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
      gap: 12px; padding-bottom: 16px; border-bottom: 1px solid #1e293b; margin-bottom: 18px;
    }
    h1 { margin: 0; font-size: 20px; color: #f8fafc; }
    .sub { font-size: 12px; color: #94a3b8; }
    .pills { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; }
    .pill {
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 12px; padding: 5px 10px; border-radius: 8px;
      background: #0f172a; border: 1px solid #1e293b; color: #38bdf8;
    }
    .pill.ok { color: #34d399; border-color: rgba(52,211,153,0.35); }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 16px; margin-bottom: 16px; }
    .card {
      background: #0f172a; border: 1px solid #1e293b; border-radius: 12px; padding: 16px; margin-bottom: 16px;
    }
    .grid .card { margin-bottom: 0; }
    .card h2 { margin: 0 0 10px; font-size: 14px; color: #f1f5f9; display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
    label { display: block; font-size: 12px; color: #94a3b8; margin-bottom: 4px; }
    select, input[type="text"] {
      width: 100%; height: 34px; border-radius: 8px; border: 1px solid #334155;
      background: #020617; color: #f8fafc; padding: 0 10px; font-size: 12px; margin-bottom: 10px;
    }
    .row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
    button {
      height: 34px; padding: 0 12px; border-radius: 8px; border: 0; font-size: 12px;
      font-weight: 600; cursor: pointer; background: #0284c7; color: #fff;
    }
    button:hover { background: #0ea5e9; }
    button.secondary { background: #1e293b; color: #cbd5e1; border: 1px solid #334155; }
    button.secondary:hover { background: #334155; }
    button.active { background: #d97706; color: #fff; }
    .drop {
      border: 1px dashed #38bdf8; border-radius: 10px; padding: 16px; text-align: center;
      background: rgba(56, 189, 248, 0.06); cursor: pointer; font-size: 12px; color: #bae6fd;
    }
    .drop:hover { background: rgba(56, 189, 248, 0.12); }
    .toast {
      margin-bottom: 16px; padding: 10px 14px; border-radius: 8px; font-size: 12px; display: none;
    }
    .toast.ok { display: block; background: rgba(16,185,129,0.14); border: 1px solid rgba(16,185,129,0.35); color: #a7f3d0; }
    .toast.err { display: block; background: rgba(244,63,94,0.14); border: 1px solid rgba(244,63,94,0.35); color: #fecdd3; }
    .hint {
      background: rgba(14, 165, 233, 0.08); border: 1px solid rgba(56, 189, 248, 0.28);
      border-radius: 10px; padding: 10px 14px; font-size: 12px; color: #cbd5e1; margin-bottom: 16px;
    }
    .hint code { color: #38bdf8; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
    table { width: 100%; border-collapse: collapse; font-size: 12px; }
    th, td { text-align: left; padding: 7px 9px; border-bottom: 1px solid #1e293b; vertical-align: top; }
    th { font-size: 11px; text-transform: uppercase; color: #94a3b8; position: sticky; top: 0; background: #0f172a; }
    .mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
    .hs { color: #38bdf8; } .hs2 { color: #34d399; } .ms { color: #c084fc; }
    .toolbar { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; margin-bottom: 10px; }
    .toolbar select, .toolbar input[type="text"] { width: auto; margin-bottom: 0; }
    .toolbar input[type="text"] { min-width: 220px; flex: 1; }
    .chk { display: inline-flex; align-items: center; gap: 6px; font-size: 12px; color: #cbd5e1; margin: 0 4px; cursor: pointer; }
    .log-box {
      max-height: 440px; overflow: auto; border: 1px solid #1e293b; border-radius: 8px; background: #020617;
    }
    .badge {
      display: inline-block; font-size: 10px; font-weight: 700; padding: 2px 6px; border-radius: 5px;
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
    }
    .b-AT { background: #1e293b; color: #94a3b8; }
    .b-ST { background: #172554; color: #60a5fa; }
    .b-OBD2 { background: #064e3b; color: #34d399; }
    .b-UDS { background: #3b0764; color: #d8b4fe; }
    .b-ISOTP { background: #422006; color: #fbbf24; }
    .b-ERROR { background: #4c0519; color: #fda4af; }
    tr.unknown-row { background: rgba(244, 63, 94, 0.09); }
    .raw-line { color: #f8fafc; word-break: break-all; }
    .dec-line { color: #94a3b8; font-size: 11px; }
    .stats { display: flex; gap: 12px; flex-wrap: wrap; font-size: 11px; color: #94a3b8; }
    .stats strong { color: #f8fafc; }
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div>
        <h1>Openscan Standalone ECU Simulator</h1>
        <div class="sub">FORScan-compatible STN2120 / ELM327 emulator + real-time communications inspector</div>
      </div>
      <div class="pills">
        <div class="pill" id="endpoint">socket://127.0.0.1:35000</div>
        <div class="pill ok" id="wsState">Live Stream: Connecting...</div>
      </div>
    </header>

    <div class="hint">
      <strong>Connect FORScan (Windows):</strong> Open FORScan &rarr; <strong>Settings (Gear)</strong> &rarr; <strong>Connection</strong> &rarr;
      Connection type: <code>WiFi</code> &rarr; IP Address: <code id="forscanHost">127.0.0.1</code> &rarr; Port: <code id="forscanPort">35000</code> &rarr;
      Click <strong>Connect to vehicle</strong>. Battery voltage emulated at <code id="battVolts">12.6V</code>. Every AT/ST/OBD-II/UDS frame is decoded live below.
    </div>

    <div id="toast" class="toast"></div>

    <div class="card">
      <h2>
        <span>Live Communications Inspector (FORScan / Openscan)</span>
        <div class="stats">
          <span>Clients: <strong id="statClients">0</strong></span>
          <span>Total: <strong id="statTotal">0</strong></span>
          <span>OBD/UDS: <strong id="statCan">0</strong></span>
          <span>Unhandled/NRC: <strong id="statUnknown" style="color:#fb7185">0</strong></span>
        </div>
      </h2>
      <div class="toolbar">
        <select id="filterKind">
          <option value="ALL">All Types</option>
          <option value="UDS">UDS</option>
          <option value="OBD2">OBD-II</option>
          <option value="AT">ELM327 (AT)</option>
          <option value="ST">STN2120 (ST)</option>
          <option value="ISOTP">ISO-TP</option>
          <option value="ERROR">Errors</option>
        </select>
        <input id="filterSearch" type="text" placeholder="Filter hex, DID, module, summary (e.g. F190, 0902, BCM)..." />
        <label class="chk"><input id="filterUnknown" type="checkbox" /> Unhandled / NRC only</label>
        <button id="pauseBtn" class="secondary">Pause</button>
        <button id="clearLogsBtn" class="secondary">Clear</button>
        <button id="expTxtBtn" class="secondary">Export .log</button>
        <button id="expJsonBtn" class="secondary">Export .json</button>
        <button id="expCsvBtn" class="secondary">Export .csv</button>
      </div>
      <div class="log-box" id="logBox">
        <table>
          <thead>
            <tr>
              <th style="width:52px">#</th>
              <th style="width:82px">Time</th>
              <th style="width:62px">Type</th>
              <th style="width:74px">Bus</th>
              <th style="width:110px">Module / ID</th>
              <th>TX (Client &rarr; Car)</th>
              <th>RX (Car &rarr; Client)</th>
              <th style="width:54px">ms</th>
            </tr>
          </thead>
          <tbody id="logRows">
            <tr><td colspan="8" style="color:#64748b">Waiting for FORScan or Openscan traffic on TCP port...</td></tr>
          </tbody>
        </table>
      </div>
    </div>

    <div class="grid">
      <div class="card">
        <h2>1. Vehicle &amp; VIN Configuration</h2>
        <label for="profile">Simulated Vehicle Profile</label>
        <select id="profile"></select>
        <label for="vin">Custom VIN (optional — overrides default profile VIN)</label>
        <input id="vin" type="text" class="mono" placeholder="Leave blank for profile default VIN" maxlength="17" />
        <div class="row">
          <button id="applyBtn">Switch Vehicle</button>
          <button id="resetBtn" class="secondary">Reset Factory State</button>
        </div>
      </div>

      <div class="card">
        <h2>2. Upload Real Car Dumps (.abt / .ab / .zip)</h2>
        <p class="sub" style="margin-top:0">
          Upload a single module <code>.abt</code>, Motorcraft <code>.ab</code> XML, or a full <code>Master_Backup.zip</code> to load its VIN and As-Built blocks into the running simulator.
        </p>
        <label class="drop" for="fileInput">
          <strong>Click to select .abt, .ab, or .zip file</strong><br/>
          <span>Updates active simulator VIN &amp; matching As-Built DIDs immediately</span>
          <input id="fileInput" type="file" accept=".abt,.ab,.zip,.xml,.txt" style="display:none" />
        </label>
      </div>
    </div>

    <div class="card">
      <h2>Active Simulated Vehicle: <span id="activeTitle">—</span> (<span id="activeVin" class="mono" style="color:#38bdf8">—</span>)</h2>
      <table>
        <thead>
          <tr><th>Module</th><th>Bus</th><th>CAN ID</th><th>As-Built Blocks</th><th>Seeded DTCs</th></tr>
        </thead>
        <tbody id="modRows"></tbody>
      </table>
    </div>

    <div class="card">
      <h2>Uploaded As-Built Files</h2>
      <table>
        <thead>
          <tr><th>Filename</th><th>Format</th><th>VIN</th><th>Blocks</th><th>Checksums</th><th>Applied to ECU</th></tr>
        </thead>
        <tbody id="fileRows">
          <tr><td colspan="6" style="color:#64748b">No files uploaded yet.</td></tr>
        </tbody>
      </table>
    </div>
  </div>

  <script>
    const $ = (id) => document.getElementById(id);
    const MAX_UI_LOGS = 1500;
    let allLogs = [];
    let paused = false;
    let renderScheduled = false;

    function escapeHtml(val) {
      return String(val ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
    }
    function showToast(ok, msg) {
      const el = $("toast");
      el.className = "toast " + (ok ? "ok" : "err");
      el.textContent = msg;
    }

    function matchesFilter(e) {
      const kind = $("filterKind").value;
      if (kind !== "ALL" && e.kind !== kind) return false;
      if ($("filterUnknown").checked && !e.unknown) return false;
      const q = $("filterSearch").value.trim().toLowerCase();
      if (q) {
        const hay = `${e.raw_tx} ${e.raw_rx} ${e.tx_summary} ${e.rx_summary} ${e.module || ""} ${e.tx_id || ""} ${e.rx_id || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    }

    function renderRowHtml(e) {
      const timeStr = (e.timestamp || "").slice(11, 23);
      const busCls = e.bus === "HS-CAN" ? "hs" : e.bus === "HS2-CAN" ? "hs2" : "ms";
      const modInfo = e.module ? `${escapeHtml(e.module)}<br/><span class="dec-line">${escapeHtml(e.tx_id || "")}&rarr;${escapeHtml(e.rx_id || "")}</span>` : `<span class="dec-line">—</span>`;
      const rawRxFlat = String(e.raw_rx || "").replace(/\r/g, " | ").replace(/\n/g, " | ");
      const rxDisplay = rawRxFlat.length > 140 ? rawRxFlat.slice(0, 140) + "…" : rawRxFlat;
      return `
        <tr class="${e.unknown ? "unknown-row" : ""}">
          <td class="mono">${escapeHtml(e.seq)}</td>
          <td class="mono">${escapeHtml(timeStr)}</td>
          <td><span class="badge b-${escapeHtml(e.kind)}">${escapeHtml(e.kind)}</span></td>
          <td class="mono ${busCls}">${escapeHtml(e.bus)}</td>
          <td class="mono">${modInfo}</td>
          <td>
            <div class="mono raw-line">${escapeHtml(e.raw_tx)}</div>
            <div class="dec-line">${escapeHtml(e.tx_summary)}</div>
          </td>
          <td>
            <div class="mono raw-line">${escapeHtml(rxDisplay || "(empty)")}</div>
            <div class="dec-line">${escapeHtml(e.rx_summary)}</div>
          </td>
          <td class="mono">${escapeHtml(e.duration_ms)}</td>
        </tr>
      `;
    }

    function updateStats() {
      $("statTotal").textContent = String(allLogs.length);
      $("statCan").textContent = String(allLogs.filter((e) => e.kind === "UDS" || e.kind === "OBD2").length);
      $("statUnknown").textContent = String(allLogs.filter((e) => e.unknown).length);
    }

    function renderLogs() {
      renderScheduled = false;
      updateStats();
      const filtered = allLogs.filter(matchesFilter);
      if (filtered.length === 0) {
        $("logRows").innerHTML = '<tr><td colspan="8" style="color:#64748b">No matching communications captured yet.</td></tr>';
        return;
      }
      const slice = filtered.slice(-400);
      $("logRows").innerHTML = slice.map(renderRowHtml).join("");
      if (!paused) {
        const box = $("logBox");
        box.scrollTop = box.scrollHeight;
      }
    }

    function scheduleRenderLogs() {
      if (renderScheduled) return;
      renderScheduled = true;
      requestAnimationFrame(renderLogs);
    }

    function connectLogSocket() {
      const proto = location.protocol === "https:" ? "wss:" : "ws:";
      const ws = new WebSocket(`${proto}//${location.host}/ws/sim/logs`);
      ws.onopen = () => {
        $("wsState").textContent = "Live Stream: Connected";
      };
      ws.onmessage = (ev) => {
        const msg = JSON.parse(ev.data);
        if (msg.type === "snapshot") {
          allLogs = msg.entries || [];
          renderLogs();
        } else if (msg.type === "entry" && msg.entry) {
          allLogs.push(msg.entry);
          if (allLogs.length > MAX_UI_LOGS) allLogs.shift();
          if (!paused) scheduleRenderLogs();
          else updateStats();
        }
      };
      ws.onclose = () => {
        $("wsState").textContent = "Live Stream: Reconnecting...";
        setTimeout(connectLogSocket, 1500);
      };
    }

    async function refresh() {
      const res = await fetch("/api/sim/status");
      const data = await res.json();
      $("endpoint").textContent = data.endpoint;
      $("forscanHost").textContent = data.tcp_host || "127.0.0.1";
      $("forscanPort").textContent = String(data.tcp_port || 35000);
      $("battVolts").textContent = `${Number(data.battery_voltage || 12.6).toFixed(1)}V`;
      $("statClients").textContent = String((data.connected_clients || []).length);
      $("activeTitle").textContent = data.vehicle_name;
      $("activeVin").textContent = data.vin;

      const sel = $("profile");
      const firstInit = sel.options.length === 0;
      if (firstInit) {
        for (const p of data.available_profiles) {
          const opt = document.createElement("option");
          opt.value = p.id;
          opt.textContent = `${p.display_name} (${p.module_count} modules)`;
          sel.appendChild(opt);
        }
        sel.value = data.profile_id;
      }

      $("modRows").innerHTML = data.modules.map((m) => `
        <tr>
          <td><strong class="mono">${escapeHtml(m.acronym)}</strong> — ${escapeHtml(m.name)}</td>
          <td class="mono ${m.bus === "HS-CAN" ? "hs" : m.bus === "HS2-CAN" ? "hs2" : "ms"}">${escapeHtml(m.bus)}</td>
          <td class="mono">${escapeHtml(m.tx_id)}</td>
          <td class="mono">${escapeHtml(m.asbuilt_blocks)}</td>
          <td class="mono">${escapeHtml(m.dtc_count)}</td>
        </tr>
      `).join("");

      if (data.uploaded_files.length === 0) {
        $("fileRows").innerHTML = '<tr><td colspan="6" style="color:#64748b">No files uploaded yet.</td></tr>';
      } else {
        $("fileRows").innerHTML = data.uploaded_files.map((f) => `
          <tr>
            <td class="mono">${escapeHtml(f.filename)}</td>
            <td class="mono">.${escapeHtml(f.format)}</td>
            <td class="mono">${escapeHtml(f.vin || "—")}</td>
            <td class="mono">${escapeHtml(f.total_blocks)}</td>
            <td class="mono" style="color:${f.valid_checksums === f.total_blocks ? "#34d399" : "#fb7185"}">${escapeHtml(f.valid_checksums)}/${escapeHtml(f.total_blocks)}</td>
            <td class="mono">${escapeHtml(f.applied_blocks)}</td>
          </tr>
        `).join("");
      }
    }

    $("filterKind").onchange = renderLogs;
    $("filterSearch").oninput = renderLogs;
    $("filterUnknown").onchange = renderLogs;
    $("pauseBtn").onclick = () => {
      paused = !paused;
      $("pauseBtn").textContent = paused ? "Resume" : "Pause";
      $("pauseBtn").className = paused ? "active" : "secondary";
      if (!paused) renderLogs();
    };
    $("clearLogsBtn").onclick = async () => {
      await fetch("/api/sim/logs/clear", { method: "POST" });
      allLogs = [];
      renderLogs();
    };
    $("expTxtBtn").onclick = () => { window.location.href = "/api/sim/logs/export?format=txt"; };
    $("expJsonBtn").onclick = () => { window.location.href = "/api/sim/logs/export?format=json"; };
    $("expCsvBtn").onclick = () => { window.location.href = "/api/sim/logs/export?format=csv"; };

    $("applyBtn").onclick = async () => {
      try {
        const res = await fetch("/api/sim/vehicle", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            profile_id: $("profile").value,
            custom_vin: $("vin").value.trim() || null,
          }),
        });
        if (!res.ok) throw new Error((await res.json()).detail || res.statusText);
        const data = await res.json();
        $("profile").value = data.profile_id;
        showToast(true, `Switched simulator to ${data.vehicle_name} (VIN ${data.vin}). Reconnect FORScan or click Rescan in Openscan.`);
        await refresh();
      } catch (e) {
        showToast(false, e.message);
      }
    };

    $("resetBtn").onclick = async () => {
      try {
        const res = await fetch("/api/sim/reset", { method: "POST" });
        if (!res.ok) throw new Error(res.statusText);
        const resetData = await res.json();
        $("vin").value = "";
        $("profile").value = resetData.profile_id;
        showToast(true, "Simulator reset to factory profile defaults.");
        await refresh();
      } catch (e) {
        showToast(false, e.message);
      }
    };

    $("fileInput").onchange = async (ev) => {
      const file = ev.target.files[0];
      if (!file) return;
      try {
        const buf = await file.arrayBuffer();
        const bytes = new Uint8Array(buf);
        let binary = "";
        for (let i = 0; i < bytes.length; i++) binary += String.fromCharCode(bytes[i]);
        const b64 = btoa(binary);

        const res = await fetch("/api/sim/upload", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ filename: file.name, content_base64: b64 }),
        });
        const body = await res.json();
        if (!res.ok) throw new Error(body.detail || res.statusText);
        showToast(
          true,
          `Loaded ${body.loaded_count} file(s): ${body.valid_checksums}/${body.total_blocks} valid checksums, applied ${body.applied_blocks} block(s) to live ECUs.`
        );
        await refresh();
      } catch (e) {
        showToast(false, e.message);
      } finally {
        ev.target.value = "";
      }
    };

    refresh();
    setInterval(refresh, 3000);
    connectLogSocket();
  </script>
</body>
</html>
"""


def create_simulator_app(server: Elm327TcpSimulatorServer) -> FastAPI:
    app = FastAPI(title="Openscan Standalone Simulator Control Panel", version="0.2.1")

    @app.middleware("http")
    async def localhost_origin_guard(request: Request, call_next):
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            origin = request.headers.get("origin")
            if origin:
                host = (urlparse(origin).hostname or "").lower()
                req_host = (request.url.hostname or "").lower()
                if host not in _LOCAL_HOSTS and host != req_host:
                    return JSONResponse(
                        status_code=403,
                        content={"detail": f"Cross-origin request blocked from {origin}"},
                    )
        return await call_next(request)

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return SIM_UI_HTML

    @app.get("/api/sim/status")
    def sim_status() -> dict[str, Any]:
        return server.status()

    @app.post("/api/sim/vehicle")
    def switch_vehicle(req: SwitchVehicleRequest) -> dict[str, Any]:
        try:
            return server.switch_profile(req.profile_id, custom_vin=req.custom_vin)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.post("/api/sim/reset")
    def reset_vehicle() -> dict[str, Any]:
        return server.reset_vehicle()

    @app.post("/api/sim/upload")
    def upload_file(req: UploadFileRequest) -> dict[str, Any]:
        try:
            raw = base64.b64decode(req.content_base64)
            return server.load_uploaded_file(req.filename, raw)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/sim/logs")
    def get_logs(
        since: int = Query(default=0, ge=0),
        kind: str | None = Query(default=None),
        search: str | None = Query(default=None),
        only_unknown: bool = Query(default=False),
        limit: int = Query(default=500, ge=1, le=5000),
    ) -> dict[str, Any]:
        entries = server.get_logs(
            since=since,
            kind=kind,
            search=search,
            only_unknown=only_unknown,
            limit=limit,
        )
        return {"count": len(entries), "entries": entries}

    @app.post("/api/sim/logs/clear")
    def clear_logs() -> dict[str, str]:
        server.clear_logs()
        return {"status": "cleared"}

    @app.get("/api/sim/logs/export")
    def export_logs(format: str = Query(default="txt")) -> Response:
        if format.lower() not in ("txt", "json", "csv"):
            raise HTTPException(status_code=400, detail="format must be txt, json, or csv")
        content, media_type, filename = server.export_logs(format)
        return PlainTextResponse(
            content=content,
            media_type=media_type,
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.websocket("/ws/sim/logs")
    async def ws_sim_logs(websocket: WebSocket) -> None:
        origin = websocket.headers.get("origin")
        if origin:
            host = (urlparse(origin).hostname or "").lower()
            req_host = (websocket.url.hostname or "").lower()
            if host not in _LOCAL_HOSTS and host != req_host:
                await websocket.close(code=1008)
                return
        await websocket.accept()
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=500)

        def _on_entry(entry: dict[str, Any]) -> None:
            def _push() -> None:
                if queue.full():
                    try:
                        queue.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                try:
                    queue.put_nowait(entry)
                except asyncio.QueueFull:
                    pass

            loop.call_soon_threadsafe(_push)

        server.add_log_listener(_on_entry)
        try:
            await websocket.send_json(
                {"type": "snapshot", "entries": server.get_logs(limit=400)}
            )
            while True:
                entry = await queue.get()
                await websocket.send_json({"type": "entry", "entry": entry})
        except WebSocketDisconnect:
            pass
        finally:
            server.remove_log_listener(_on_entry)

    return app
