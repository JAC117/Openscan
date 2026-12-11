"""FastAPI application and WebSocket endpoints for Openscan."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import re
import sys
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .models import (
    AdapterOption,
    AsBuiltEditRequest,
    AsBuiltPreviewResponse,
    AsBuiltWriteResponse,
    AutoDetectPortResponse,
    BackupMetadataOut,
    ConnectionStatus,
    ConnectRequest,
    DtcClearResponse,
    DtcScanResponse,
    ExportAbtResponse,
    LiveDataSampleRequest,
    LiveDataSampleResponse,
    MasterBackupOut,
    MasterRestoreExecuteRequest,
    MasterRestoreExecuteResponse,
    MasterRestorePreviewRequest,
    MasterRestorePreviewResponse,
    ModuleAsBuiltResponse,
    OperationProgressOut,
    ParseFileRequest,
    ParseFileResponse,
    PidDefinitionOut,
    SafetyModeRequest,
    SaveChangeLogRequest,
    SaveChangeLogResponse,
    ScanResponse,
    ServiceProcedureOut,
    ServiceProcedureRunResponse,
    SessionChangeLogResponse,
    VehicleProfileSummary,
)
from .session import DiagnosticSessionManager


def create_app(backup_dir: Path | None = None) -> FastAPI:
    session = DiagnosticSessionManager(backup_dir=backup_dir)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        session.set_event_loop(asyncio.get_running_loop())
        try:
            yield
        finally:
            session.shutdown()

    app = FastAPI(
        title="Openscan API",
        version="0.1.0",
        description="Open-source Ford/Lincoln/Mazda As-Built & UDS Diagnostics API",
        lifespan=lifespan,
    )

    local_origin_re = re.compile(r"^https?://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?$", re.IGNORECASE)

    app.add_middleware(
        CORSMiddleware,
        allow_origin_regex=local_origin_re.pattern,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization"],
    )

    @app.middleware("http")
    async def enforce_local_origin(request: Request, call_next):
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            origin = request.headers.get("origin")
            if origin and not local_origin_re.match(origin):
                # Permit same-origin LAN access (e.g. phone/tablet on http://192.168.x.x:8000)
                parsed = urlparse(origin)
                req_host = (request.headers.get("host") or "").strip().lower()
                origin_host = (parsed.netloc or "").strip().lower()
                is_same_origin = (
                    parsed.scheme in ("http", "https")
                    and bool(origin_host)
                    and bool(req_host)
                    and origin_host == req_host
                )
                if not is_same_origin:
                    return JSONResponse(
                        status_code=403,
                        content={"detail": f"Cross-origin state-mutating request blocked from origin: {origin}"},
                    )
        return await call_next(request)

    # Expose session manager on app state for testing
    app.state.session = session

    @app.get("/api/v1/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "version": "0.1.0"}

    @app.get("/api/v1/adapters", response_model=list[AdapterOption])
    def list_adapters() -> list[AdapterOption]:
        return session.list_adapters()

    @app.post("/api/v1/adapters/auto-detect", response_model=AutoDetectPortResponse)
    def auto_detect_adapter() -> AutoDetectPortResponse:
        return session.auto_detect_serial_port()

    @app.get("/api/v1/progress", response_model=OperationProgressOut)
    def get_progress() -> OperationProgressOut:
        return session.get_progress()

    @app.get("/api/v1/profiles", response_model=list[VehicleProfileSummary])
    def list_profiles() -> list[VehicleProfileSummary]:
        return session.list_profiles()

    @app.get("/api/v1/connection", response_model=ConnectionStatus)
    def get_connection() -> ConnectionStatus:
        return session.status()

    @app.post("/api/v1/connection/connect", response_model=ConnectionStatus)
    def connect_adapter(req: ConnectRequest) -> ConnectionStatus:
        try:
            return session.connect(
                adapter_type=req.adapter_type,
                profile_id=req.profile_id,
                port=req.port,
                baudrate=req.baudrate,
                channel=req.channel,
            )
        except (ValueError, KeyError, RuntimeError, OSError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/connection/disconnect", response_model=ConnectionStatus)
    def disconnect_adapter() -> ConnectionStatus:
        return session.disconnect()

    @app.post("/api/v1/connection/safety", response_model=ConnectionStatus)
    def set_safety_mode(req: SafetyModeRequest) -> ConnectionStatus:
        try:
            return session.set_write_enabled(req.write_enabled)
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/vehicle/scan", response_model=ScanResponse)
    def scan_vehicle() -> ScanResponse:
        try:
            return session.scan_vehicle()
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/modules/{acronym}/asbuilt", response_model=ModuleAsBuiltResponse)
    def get_module_asbuilt(acronym: str) -> ModuleAsBuiltResponse:
        try:
            return session.read_module_asbuilt(acronym)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/modules/{acronym}/asbuilt/preview", response_model=AsBuiltPreviewResponse)
    def preview_asbuilt(acronym: str, req: AsBuiltEditRequest) -> AsBuiltPreviewResponse:
        try:
            return session.preview_module_write(acronym, req.blocks)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/modules/{acronym}/asbuilt/write", response_model=AsBuiltWriteResponse)
    def write_asbuilt(acronym: str, req: AsBuiltEditRequest) -> AsBuiltWriteResponse:
        try:
            return session.write_module_asbuilt(
                acronym, req.blocks, reset_module=req.reset_module
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/modules/{acronym}/asbuilt/export", response_model=ExportAbtResponse)
    def export_asbuilt(acronym: str) -> ExportAbtResponse:
        try:
            filename, content = session.export_module_abt(acronym)
            return ExportAbtResponse(filename=filename, content=content)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/asbuilt/parse", response_model=ParseFileResponse)
    def parse_asbuilt_file(req: ParseFileRequest) -> ParseFileResponse:
        try:
            return session.parse_and_compare_file(
                filename=req.filename,
                content=req.content,
                compare_module=req.compare_module,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/backups", response_model=list[BackupMetadataOut])
    def list_backups(module: str | None = None) -> list[BackupMetadataOut]:
        return session.list_backups(module_acronym=module)

    @app.post("/api/v1/backups/master/run", response_model=MasterBackupOut)
    def run_master_backup() -> MasterBackupOut:
        try:
            return session.run_master_backup()
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/backups/master", response_model=list[MasterBackupOut])
    def list_master_backups() -> list[MasterBackupOut]:
        return session.list_master_backups()

    @app.post("/api/v1/backups/master/restore/preview", response_model=MasterRestorePreviewResponse)
    def preview_master_restore(req: MasterRestorePreviewRequest) -> MasterRestorePreviewResponse:
        try:
            return session.preview_master_restore(
                master_id=req.master_id,
                zip_base64=req.zip_base64,
                zip_filename=req.zip_filename,
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/backups/master/restore/execute", response_model=MasterRestoreExecuteResponse)
    def execute_master_restore(req: MasterRestoreExecuteRequest) -> MasterRestoreExecuteResponse:
        try:
            return session.execute_master_restore(
                master_id=req.master_id,
                zip_base64=req.zip_base64,
                zip_filename=req.zip_filename,
                mode=req.mode,
                modules=req.modules,
                reset_modules=req.reset_modules,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/backups/master/{master_id:path}/download")
    def download_master_backup(master_id: str) -> Response:
        try:
            filename, raw_bytes = session.download_master_backup_zip(master_id)
            return Response(
                content=raw_bytes,
                media_type="application/zip",
                headers={"Content-Disposition": f'attachment; filename="{filename}"'},
            )
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/backups/{backup_id:path}")
    def load_backup(backup_id: str) -> dict[str, str]:
        try:
            return session.load_backup_blocks(backup_id)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/bus-monitor/clear")
    def clear_bus_monitor() -> dict[str, bool]:
        session.clear_bus_history()
        return {"cleared": True}

    # --- Phase 2 Endpoints: DTCs, Live Data, Service Procedures ---

    @app.post("/api/v1/dtcs/scan", response_model=DtcScanResponse)
    def scan_dtcs(module: str | None = None) -> DtcScanResponse:
        try:
            return session.scan_dtcs(module_acronym=module)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/dtcs/clear", response_model=DtcClearResponse)
    def clear_dtcs(module: str | None = None) -> DtcClearResponse:
        try:
            return session.clear_dtcs(module_acronym=module)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/live-data/pids", response_model=list[PidDefinitionOut])
    def list_live_pids() -> list[PidDefinitionOut]:
        try:
            return session.list_live_pids()
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/live-data/sample", response_model=LiveDataSampleResponse)
    def sample_live_data(req: LiveDataSampleRequest) -> LiveDataSampleResponse:
        try:
            return session.sample_live_data(req.pid_ids, report_progress=req.report_progress)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/live-data/scan", response_model=LiveDataSampleResponse)
    def scan_live_pids() -> LiveDataSampleResponse:
        try:
            return session.scan_live_pids()
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/v1/procedures", response_model=list[ServiceProcedureOut])
    def list_procedures() -> list[ServiceProcedureOut]:
        try:
            return session.list_service_procedures()
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/v1/procedures/{procedure_id}/run", response_model=ServiceProcedureRunResponse)
    def run_procedure(procedure_id: str) -> ServiceProcedureRunResponse:
        try:
            return session.run_service_procedure(procedure_id)
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- Session Change Log Endpoints ---

    @app.get("/api/v1/changelog", response_model=SessionChangeLogResponse)
    def get_changelog() -> SessionChangeLogResponse:
        return session.get_changelog()

    @app.post("/api/v1/changelog/save", response_model=SaveChangeLogResponse)
    def save_changelog(req: SaveChangeLogRequest) -> SaveChangeLogResponse:
        try:
            return session.save_changelog(notes=req.notes, fmt=req.format)
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"Failed to save change log: {exc}") from exc

    @app.post("/api/v1/changelog/clear")
    def clear_changelog() -> dict[str, bool]:
        session.clear_changelog()
        return {"cleared": True}

    @app.websocket("/ws/bus-monitor")
    async def bus_monitor_ws(websocket: WebSocket) -> None:
        await websocket.accept()
        history, queue = session.subscribe_bus_monitor()
        try:
            for item in history:
                await websocket.send_json(item)
            while True:
                item = await queue.get()
                if item is None:
                    await websocket.close()
                    break
                await websocket.send_json(item)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            session.unsubscribe_bus_monitor(queue)

    @app.websocket("/ws/progress")
    async def progress_ws(websocket: WebSocket) -> None:
        await websocket.accept()
        snapshot, queue = session.subscribe_progress()
        try:
            await websocket.send_json(snapshot)
            while True:
                item = await queue.get()
                if item is None:
                    await websocket.close()
                    break
                await websocket.send_json(item)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            session.unsubscribe_progress(queue)

    # Serve built frontend bundle if present (single-command & standalone EXE mode)
    if getattr(sys, "frozen", False) and getattr(sys, "_MEIPASS", None):
        frontend_dist = Path(sys._MEIPASS) / "frontend" / "dist"
    else:
        frontend_dist = Path(__file__).resolve().parents[3] / "frontend" / "dist"
    if frontend_dist.is_dir():
        app.mount("/", StaticFiles(directory=str(frontend_dist), html=True), name="frontend")

    return app


app = create_app()
