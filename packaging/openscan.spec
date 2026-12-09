# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec file for building a standalone single-file Openscan executable."""

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).resolve().parent
BACKEND = ROOT / "backend"

datas = [
    (str(ROOT / "database"), "database"),
    (str(ROOT / "frontend" / "dist"), "frontend/dist"),
]
datas += collect_data_files("jsonschema_specifications")
datas += collect_data_files("referencing")

hiddenimports = [
    # Uvicorn dynamic protocol / loop / lifespan loaders
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.http.httptools_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.protocols.websockets.websockets_impl",
    "uvicorn.protocols.websockets.wsproto_impl",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "uvicorn.lifespan.off",
    # PySerial COM enumeration & socket:// URL handler (simulator / WiFi ELM327)
    "serial",
    "serial.tools",
    "serial.tools.list_ports",
    "serial.tools.list_ports_common",
    "serial.tools.list_ports_windows",
    "serial.tools.list_ports_posix",
    "serial.win32",
    "serial.urlhandler",
    "serial.urlhandler.protocol_socket",
    "serial.urlhandler.protocol_rfc2217",
    # Async / FastAPI / WebSockets
    "anyio._backends._asyncio",
    "websockets",
    "websockets.legacy",
    "websockets.legacy.server",
]
hiddenimports += collect_submodules("openscan")

a = Analysis(
    [str(ROOT / "packaging" / "openscan_exe.py")],
    pathex=[str(BACKEND)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "numpy", "pandas", "PIL", "scipy"],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="Openscan",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
