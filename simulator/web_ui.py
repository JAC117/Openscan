"""Standalone Web Configuration Panel for the Openscan ECU Simulator."""

from __future__ import annotations

import base64
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

from simulator.elm327_tcp_server import Elm327TcpSimulatorServer


class SwitchVehicleRequest(BaseModel):
    profile_id: str
    custom_vin: str | None = None


class UploadFileRequest(BaseModel):
    filename: str
    content_base64: str


SIM_UI_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>Openscan Standalone ECU Simulator — Configuration</title>
  <style>
    :root { color-scheme: dark; }
    * { box-sizing: border-box; }
    body {
      margin: 0; font-family: Inter, system-ui, -apple-system, sans-serif;
      background: #020617; color: #e2e8f0; line-height: 1.5;
    }
    .wrap { max-width: 960px; margin: 0 auto; padding: 24px 20px 48px; }
    header {
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between;
      gap: 12px; padding-bottom: 16px; border-bottom: 1px solid #1e293b; margin-bottom: 20px;
    }
    h1 { margin: 0; font-size: 20px; color: #f8fafc; }
    .sub { font-size: 12px; color: #94a3b8; }
    .pill {
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 12px; padding: 5px 10px; border-radius: 8px;
      background: #0f172a; border: 1px solid #1e293b; color: #38bdf8;
    }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 16px; margin-bottom: 16px; }
    .card {
      background: #0f172a; border: 1px solid #1e293b; border-radius: 12px; padding: 16px;
    }
    .card h2 { margin: 0 0 10px; font-size: 14px; color: #f1f5f9; }
    label { display: block; font-size: 12px; color: #94a3b8; margin-bottom: 4px; }
    select, input[type="text"] {
      width: 100%; height: 36px; border-radius: 8px; border: 1px solid #334155;
      background: #020617; color: #f8fafc; padding: 0 10px; font-size: 13px; margin-bottom: 10px;
    }
    .row { display: flex; gap: 8px; flex-wrap: wrap; }
    button {
      height: 36px; padding: 0 14px; border-radius: 8px; border: 0; font-size: 12px;
      font-weight: 600; cursor: pointer; background: #0284c7; color: #fff;
    }
    button:hover { background: #0ea5e9; }
    button.secondary { background: #1e293b; color: #cbd5e1; border: 1px solid #334155; }
    button.secondary:hover { background: #334155; }
    .drop {
      border: 1px dashed #38bdf8; border-radius: 10px; padding: 18px; text-align: center;
      background: rgba(56, 189, 248, 0.06); cursor: pointer; font-size: 12px; color: #bae6fd;
    }
    .drop:hover { background: rgba(56, 189, 248, 0.12); }
    .toast {
      margin-bottom: 16px; padding: 10px 14px; border-radius: 8px; font-size: 12px; display: none;
    }
    .toast.ok { display: block; background: rgba(16,185,129,0.14); border: 1px solid rgba(16,185,129,0.35); color: #a7f3d0; }
    .toast.err { display: block; background: rgba(244,63,94,0.14); border: 1px solid rgba(244,63,94,0.35); color: #fecdd3; }
    table { width: 100%; border-collapse: collapse; font-size: 12px; }
    th, td { text-align: left; padding: 8px 10px; border-bottom: 1px solid #1e293b; }
    th { font-size: 11px; text-transform: uppercase; color: #94a3b8; }
    .mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }
    .hs { color: #38bdf8; } .hs2 { color: #34d399; } .ms { color: #c084fc; }
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div>
        <h1>Openscan Standalone ECU Simulator</h1>
        <div class="sub">Configure simulated vehicle profile, custom VIN, and upload real .abt / .ab / Master_Backup.zip dumps</div>
      </div>
      <div class="pill" id="endpoint">socket://127.0.0.1:35000</div>
    </header>

    <div id="toast" class="toast"></div>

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

    <div class="card" style="margin-bottom: 16px;">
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

    async function refresh() {
      const res = await fetch("/api/sim/status");
      const data = await res.json();
      $("endpoint").textContent = data.endpoint;
      $("activeTitle").textContent = data.vehicle_name;
      $("activeVin").textContent = data.vin;

      const sel = $("profile");
      if (sel.options.length === 0) {
        for (const p of data.available_profiles) {
          const opt = document.createElement("option");
          opt.value = p.id;
          opt.textContent = `${p.display_name} (${p.module_count} modules)`;
          sel.appendChild(opt);
        }
      }
      sel.value = data.profile_id;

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
        showToast(true, `Switched simulator to ${data.vehicle_name} (VIN ${data.vin}). Click Rescan in Openscan to auto-detect.`);
        await refresh();
      } catch (e) {
        showToast(false, e.message);
      }
    };

    $("resetBtn").onclick = async () => {
      try {
        const res = await fetch("/api/sim/reset", { method: "POST" });
        if (!res.ok) throw new Error(res.statusText);
        $("vin").value = "";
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
  </script>
</body>
</html>
"""


def create_simulator_app(server: Elm327TcpSimulatorServer) -> FastAPI:
    app = FastAPI(title="Openscan Standalone Simulator Control Panel", version="0.1.0")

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

    return app
