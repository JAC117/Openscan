"""Tests for standalone simulator live vehicle switching and .abt / .zip file uploads."""

import base64
import io
from pathlib import Path
import zipfile

from fastapi.testclient import TestClient

from openscan.adapters.elm327 import Elm327StnAdapter
from openscan.api.app import create_app
from openscan.asbuilt.formats import serialize_abt
from openscan.protocols.uds import DID_VIN, UdsClient
from simulator.elm327_tcp_server import Elm327TcpSimulatorServer
from simulator.web_ui import create_simulator_app


def test_simulator_live_vehicle_switch_and_file_upload() -> None:
    server = Elm327TcpSimulatorServer(profile_id="ford_f150_2015_2020", host="127.0.0.1", port=0)
    server.start()
    try:
        sim_app = create_simulator_app(server)
        with TestClient(sim_app) as client:
            # 1. Verify initial F-150 status
            status = client.get("/api/sim/status").json()
            assert status["profile_id"] == "ford_f150_2015_2020"
            assert status["vin"] == "1FTEW1EG8JFA12345"

            # 2. Switch vehicle live to Ford Mustang S550
            sw = client.post(
                "/api/sim/vehicle",
                json={"profile_id": "ford_mustang_2015_2023"},
            )
            assert sw.status_code == 200
            assert sw.json()["vin"] == "1FA6P8CF5K5198765"

            # Confirm live TCP ELM327 endpoint immediately reports Mustang VIN
            adapter = Elm327StnAdapter(port=server.url)
            adapter.connect()
            try:
                uds = UdsClient(adapter)
                live_vin = uds.read_data_by_identifier(0x726, 0x72E, DID_VIN).decode("ascii")
                assert live_vin == "1FA6P8CF5K5198765"
            finally:
                adapter.disconnect()

            # 3. Upload a ZIP containing a modified BCM .abt with custom VIN & Bambi Mode enabled
            abt_text = serialize_abt(
                {"726-27-01": bytes.fromhex("0100000000")},
                vin="1FA6P8CF5K5999999",
                module_acronym="BCM",
            )
            zip_buf = io.BytesIO()
            with zipfile.ZipFile(zip_buf, "w") as zf:
                zf.writestr("1FA6P8CF5K5999999_BCM.abt", abt_text)

            up = client.post(
                "/api/sim/upload",
                json={
                    "filename": "Master_Backup.zip",
                    "content_base64": base64.b64encode(zip_buf.getvalue()).decode("ascii"),
                },
            )
            assert up.status_code == 200
            up_data = up.json()
            assert up_data["loaded_count"] == 1
            assert up_data["applied_blocks"] == 1
            assert up_data["status"]["vin"] == "1FA6P8CF5K5999999"

            # Verify live ECU over TCP reflects uploaded VIN and As-Built DID 0xDE1A
            adapter2 = Elm327StnAdapter(port=server.url)
            adapter2.connect()
            try:
                uds2 = UdsClient(adapter2)
                assert uds2.read_data_by_identifier(0x726, 0x72E, DID_VIN).decode("ascii") == "1FA6P8CF5K5999999"
                assert uds2.read_data_by_identifier(0x726, 0x72E, 0xDE1A) == bytes.fromhex("0100000000")
            finally:
                adapter2.disconnect()
    finally:
        server.stop()


def test_uploaded_custom_modules_visible_in_openscan_app(tmp_path) -> None:
    """Uploading real car .abt dumps (e.g. GWM 0x716, AWD 0x703) makes them discoverable & readable in Openscan."""
    from openscan.api.app import create_app

    server = Elm327TcpSimulatorServer(profile_id="ford_f150_2015_2020", host="127.0.0.1", port=0)
    server.start()
    try:
        # Upload a real-world AWD .abt (3-digit block 703-162-01) and GWM .abt into simulator
        awd_abt = ";Block 1\r\n703Q2G1000000000050\r\n703Q3G1310000000073\r\n"
        res = server.load_uploaded_file("MNARXXMAWR0000001_AWD_20260604_160705.abt", awd_abt.encode("utf-8"))
        assert res["applied_blocks"] == 2

        main_app = create_app(backup_dir=tmp_path / "backups")
        with TestClient(main_app) as client:
            client.post("/api/v1/connection/connect", json={"adapter_type": "elm327", "port": server.url})
            scan = client.post("/api/v1/vehicle/scan").json()
            assert scan["vin"] == "MNARXXMAWR0000001"
            acronyms = {m["acronym"] for m in scan["modules"]}
            assert "AWD" in acronyms

            awd = client.get("/api/v1/modules/AWD/asbuilt").json()
            labels = [b["block"] for b in awd["blocks"]]
            assert labels == ["703-162-01", "703-163-01"]
            assert awd["blocks"][1]["data_hex"] == "3100000000"
    finally:
        server.stop()


def test_blank_vehicle_profile_only_exposes_uploaded_modules(tmp_path) -> None:
    """Blank vehicle starts with 0 modules so uploading a single .abt exposes only that module."""
    from openscan.api.app import create_app

    server = Elm327TcpSimulatorServer(profile_id="blank_vehicle", host="127.0.0.1", port=0)
    server.start()
    try:
        assert server.status()["modules"] == []
        awd_abt = ";Block 1\r\n703Q2G1000000000050\r\n"
        server.load_uploaded_file("MNARXXMAWR0000001_AWD_20260604_160705.abt", awd_abt.encode("utf-8"))
        assert len(server.status()["modules"]) == 1

        main_app = create_app(backup_dir=tmp_path / "backups")
        with TestClient(main_app) as client:
            client.post("/api/v1/connection/connect", json={"adapter_type": "elm327", "port": server.url})
            scan = client.post("/api/v1/vehicle/scan").json()
            assert scan["vin"] == "MNARXXMAWR0000001"
            assert [m["acronym"] for m in scan["modules"]] == ["AWD"]
    finally:
        server.stop()


def test_everest_multiline_did_and_nrc31_tolerance(tmp_path) -> None:
    """Verify multi-line Ford DIDs (e.g. 0xDE09 -> 726-10-01 + 726-10-02) read/write cleanly and missing DIDs (NRC 0x31) do not crash module load."""
    from openscan.api.app import create_app

    server = Elm327TcpSimulatorServer(profile_id="ford_everest_2022_2026", host="127.0.0.1", port=0)
    # Remove one DID (0xDE48 -> 726-73-01) to simulate a trim returning NRC 0x31
    bcm_ecu = server.virtual._ecus_by_bus["HS-CAN"][0x726]
    bcm_ecu.dids.pop(0xDE48, None)
    server.start()
    try:
        main_app = create_app(backup_dir=tmp_path / "backups")
        with TestClient(main_app) as client:
            client.post("/api/v1/connection/connect", json={"adapter_type": "elm327", "port": server.url})
            scan = client.post("/api/v1/vehicle/scan").json()
            assert scan["profile_id"] == "ford_everest_2022_2026"

            # Must succeed despite 0xDE48 returning NRC 0x31!
            bcm = client.get("/api/v1/modules/BCM/asbuilt")
            assert bcm.status_code == 200
            bcm_data = bcm.json()
            blocks_by_lbl = {b["block"]: b for b in bcm_data["blocks"]}
            assert "726-10-01" in blocks_by_lbl
            assert "726-10-02" in blocks_by_lbl
            assert blocks_by_lbl["726-10-01"]["data_hex"] == "0201000023"
            assert blocks_by_lbl["726-10-02"]["data_hex"] == "2301007800"
            assert "726-73-01" not in blocks_by_lbl

            # Editing line 726-10-02 must reassemble the full 10-byte DID 0xDE09 and verify cleanly!
            client.post("/api/v1/connection/safety", json={"write_enabled": True})
            wr = client.post(
                "/api/v1/modules/BCM/asbuilt/write",
                json={"blocks": {"726-10-02": "2601007800"}, "reset_module": False},
            )
            assert wr.status_code == 200
            assert wr.json()["verified"] is True
            assert bcm_ecu.dids[0xDE09] == bytes.fromhex("02010000232601007800")
    finally:
        server.stop()


def test_everest_hs2_can_discovery_and_master_backup(tmp_path: Path) -> None:
    """Next-Gen Ford Everest HS2-CAN modules (pins 3/11 @ 500 kbps via STP53 + STPBR 500000) must be discovered and backed up."""
    server = Elm327TcpSimulatorServer(
        profile_id="ford_everest_2022_2026", host="127.0.0.1", port=0
    )
    server.start()
    try:
        main_app = create_app(backup_dir=tmp_path / "backups")
        with TestClient(main_app) as client:
            conn = client.post(
                "/api/v1/connection/connect",
                json={"adapter_type": "elm327", "port": server.url},
            )
            assert conn.status_code == 200

            scan = client.post("/api/v1/vehicle/scan").json()
            assert scan["profile_id"] == "ford_everest_2022_2026"
            by_acr = {m["acronym"]: m for m in scan["modules"]}
            assert len(by_acr) == 29
            # HS-CAN modules (13)
            for acr in (
                "BCM",
                "GWM",
                "IPMA",
                "AWD",
                "BCMC",
                "ABS",
                "PSCM",
                "PCM",
                "TCM",
                "RDTCM",
                "CCM",
                "SODL",
                "SODR",
            ):
                assert by_acr[acr]["bus"] == "HS-CAN"
            # HS2-CAN modules (16, discovered via STN STP53 + STPBR 500000)
            for acr in (
                "APIM",
                "IPC",
                "RCM",
                "DDM",
                "PDM",
                "ACM",
                "HVAC",
                "RGTM",
                "SCCM",
                "WACM",
                "DSM",
                "RTM",
                "TCU",
                "TRM",
                "ATCM",
                "FCIM",
            ):
                assert by_acr[acr]["bus"] == "HS2-CAN"

            master = client.post("/api/v1/backups/master/run")
            assert master.status_code == 200
            mdata = master.json()
            assert mdata["module_count"] == 29
            assert all(m["status"] == "saved" for m in mdata["modules"])
    finally:
        server.stop()


def test_real_hardware_full_did_sweep_and_large_ipma_block(tmp_path: Path) -> None:
    """Real STN hardware path must sweep all live 0xDE00+ / 0xDEA0+ DIDs beyond starter YAML,
    reassemble >1000B multi-frame IPMA blocks, and mark 0-As-Built modules as skipped."""
    import io
    import zipfile
    from openscan.asbuilt.formats import parse_abt
    from openscan.database.loader import ModuleDefinition
    from simulator.virtual_ford import _SimulatedEcu

    class _RealStnEmulator(Elm327TcpSimulatorServer):
        def _process_command(self, cmd: str, state):  # type: ignore[override]
            if cmd == "STI":
                return "STN2120 v5.6.5"
            return super()._process_command(cmd, state)

    server = _RealStnEmulator(profile_id="ford_everest_2022_2026", host="127.0.0.1", port=0)

    # 1. Seed BCM with extra contiguous blocks 0xDE04..0xDE08 and 0xDE0A beyond starter YAML
    bcm_ecu = server.virtual._ecus_by_bus["HS-CAN"][0x726]
    for did in range(0xDE04, 0xDE09):
        bcm_ecu.dids[did] = bytes([0x10 + (did & 0x0F), 0x22, 0x33, 0x44, 0x55])
    bcm_ecu.dids[0xDE0A] = bytes.fromhex("AA BB CC DD EE")

    # 2. Seed IPMA with a 1,005-byte (201 x 5-byte lines!) Block 2 payload at 0xDE01
    ipma_ecu = server.virtual._ecus_by_bus["HS-CAN"][0x706]
    ipma_ecu.dids[0xDE01] = bytes((i % 251 for i in range(1005)))

    # 3. Replace TCM (0x7E1 on HS-CAN) with Blocks 162, 163, gap 164, 165 to test 1-block gap tolerance
    tcm_def = ModuleDefinition(
        acronym="TCM",
        name="Transmission Control Module",
        bus="HS-CAN",
        tx_id=0x7E1,
        rx_id=0x7E9,
        part_number="N1WT-7Z369-AB",
        strategy="N1WT-7J104-AB",
        asbuilt_blocks=[],
        parameters=[],
    )
    tcm_ecu = _SimulatedEcu(definition=tcm_def, vin=server.active_vin)
    tcm_ecu.dids[0xDEA1] = bytes(10)  # 2 lines (7E1-162-01..02)
    tcm_ecu.dids[0xDEA2] = bytes(5)   # 1 line  (7E1-163-01)
    # 0xDEA3 absent (1-block gap, matching real Everest TCM!)
    tcm_ecu.dids[0xDEA4] = bytes(15)  # 3 lines (7E1-165-01..03)
    server.virtual._ecus_by_bus["HS-CAN"][0x7E1] = tcm_ecu

    # 4. Seed APIM (HS2-CAN) with extra blocks 0xDE03 & 0xDE04 beyond starter YAML (15 starter + 2 extra = 17)
    apim_ecu = server.virtual._ecus_by_bus["HS2-CAN"][0x7D0]
    for did in (0xDE03, 0xDE04):
        apim_ecu.dids[did] = bytes([0xA0, 0xB0, 0xC0, 0xD0, did & 0xFF])

    # 5. Seed OCS (0x765 on HS2-CAN) with ZERO As-Built DIDs
    ocs_def = ModuleDefinition(
        acronym="OCS",
        name="Occupant Classification System Module",
        bus="HS2-CAN",
        tx_id=0x765,
        rx_id=0x76D,
        part_number="N1WT-19G275-AA",
        strategy="N1WT-14C090-AA",
        asbuilt_blocks=[],
        parameters=[],
    )
    server.virtual._ecus_by_bus["HS2-CAN"][0x765] = _SimulatedEcu(
        definition=ocs_def, vin=server.active_vin
    )

    server.start()
    try:
        main_app = create_app(backup_dir=tmp_path / "backups")
        with TestClient(main_app) as client:
            client.post(
                "/api/v1/connection/connect",
                json={"adapter_type": "elm327", "port": server.url},
            )
            scan = client.post("/api/v1/vehicle/scan").json()
            by_acr = {m["acronym"]: m for m in scan["modules"]}
            assert "TCM" in by_acr and by_acr["TCM"]["bus"] == "HS-CAN"
            assert "OCS" in by_acr and by_acr["OCS"]["bus"] == "HS2-CAN"
            assert "APIM" in by_acr and by_acr["APIM"]["bus"] == "HS2-CAN"

            master = client.post("/api/v1/backups/master/run").json()
            mod_results = {m["acronym"]: m for m in master["modules"]}

            # OCS had 0 As-Built DIDs -> cleanly skipped
            assert mod_results["OCS"]["status"] == "skipped"
            assert mod_results["OCS"]["block_count"] == 0

            # TCM discovered Blocks 162, 163, and 165 across the 1-block gap -> 6 lines
            assert mod_results["TCM"]["status"] == "saved"
            assert mod_results["TCM"]["block_count"] == 6

            # IPMA discovered 8 starter lines + Block 2 (201 lines from 1,005-byte ISO-TP payload) = 209
            assert mod_results["IPMA"]["status"] == "saved"
            assert mod_results["IPMA"]["block_count"] == 209

            # APIM on HS2-CAN swept beyond starter YAML (18 starter + 2 extra = 20 lines)
            assert mod_results["APIM"]["status"] == "saved"
            assert mod_results["APIM"]["block_count"] == 20

            # BCM merged starter blocks + extra probed blocks -> > 60 lines
            assert mod_results["BCM"]["status"] == "saved"
            assert mod_results["BCM"]["block_count"] >= 60

            # Verify ZIP archive contains valid .abt files with 100% valid checksums and 3-digit lines
            dl = client.get(f"/api/v1/backups/master/{master['master_id']}/download")
            assert dl.status_code == 200
            with zipfile.ZipFile(io.BytesIO(dl.content)) as zf:
                abt_names = [n for n in zf.namelist() if n.endswith(".abt")]
                assert not any("_OCS_" in n for n in abt_names)
                ipma_name = next(n for n in abt_names if "_IPMA_" in n)
                parsed_ipma = parse_abt(zf.read(ipma_name).decode("utf-8"), filename=ipma_name)
                assert len(parsed_ipma.blocks) == 209
                assert "706-02-201" in {b.label for b in parsed_ipma.blocks}
                assert all(b.checksum_valid for b in parsed_ipma.blocks)
    finally:
        server.stop()




