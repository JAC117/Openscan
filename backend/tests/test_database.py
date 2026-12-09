"""Validate all community YAML vehicle profiles against JSON Schema and semantic rules."""

from openscan.asbuilt.bitfield import decode_parameter
from openscan.database.loader import VehicleDatabase


def test_all_community_yaml_profiles_valid() -> None:
    db = VehicleDatabase()
    profiles = db.list_profiles()
    assert len(profiles) >= 3

    expected_ids = {"ford_f150_2015_2020", "ford_focus_2012_2018", "ford_mustang_2015_2023"}
    assert expected_ids.issubset({p.id for p in profiles})

    # Verify every parameter decodes cleanly against its module's default block bytes
    for profile in profiles:
        for mod in profile.modules:
            block_map = {b.block: b.default_bytes for b in mod.asbuilt_blocks}
            for param in mod.parameters:
                val = decode_parameter(block_map[param.block], param.byte_index, param.mask)
                option_values = {opt.value for opt in param.options}
                assert val in option_values, (
                    f"{profile.id} {mod.acronym} {param.id}: default value {val:#x} "
                    f"not in defined options {option_values}"
                )


def test_three_digit_parameter_block_schema_valid() -> None:
    """Verify parameters referencing 3-digit block/line IDs pass JSON Schema validation."""
    db = VehicleDatabase()
    sample_raw = {
        "vehicle": {
            "id": "test_awd_3digit",
            "make": "Ford",
            "model": "Everest",
            "years": [2024],
            "platform": "T6.2",
            "sample_vin": "MNARXXMAWRSR38573",
        },
        "modules": [
            {
                "acronym": "AWD",
                "name": "All-Wheel Drive Module",
                "bus": "HS-CAN",
                "tx_id": 0x703,
                "rx_id": 0x70B,
                "part_number": "N1WZ-7G348-A",
                "strategy": "N1WZ-14C366-AA",
                "asbuilt_blocks": [
                    {
                        "block": "703-162-01",
                        "did": 0xDEA1,
                        "data_length": 5,
                        "default_hex": "0000 0000 00",
                    }
                ],
                "parameters": [
                    {
                        "id": "awd_torque_split",
                        "name": "AWD Torque Split Display",
                        "category": "Drivetrain",
                        "block": "703-162-01",
                        "byte_index": 0,
                        "mask": 0x01,
                        "risk": "low",
                        "description": "Enable AWD torque split telemetry.",
                        "options": [
                            {"label": "Disabled", "value": 0},
                            {"label": "Enabled", "value": 1},
                        ],
                    }
                ],
            }
        ],
    }
    db.validate_raw(sample_raw)


def test_everest_master_backup_evaluated_parameters() -> None:
    """Verify Next-Gen Everest U704 profile matches MNARXXMAWRSR38573 Master Backup and evaluated Plain-English parameters."""
    db = VehicleDatabase()
    everest = db.get_profile("ford_everest_2022_2026")
    assert everest.sample_vin == "MNARXXMAWRSR38573"
    assert len(everest.modules) == 29

    total_params = sum(len(m.parameters) for m in everest.modules)
    assert total_params >= 53

    # Spot-check key Plain-English parameters evaluated from MNARXXMAWRSR38573 Master Backup & FORScan dumps
    expected_values = [
        ("BCM", "everest_double_honk", "726-63-02", 0x01),
        ("BCM", "everest_bambi_mode", "726-39-02", 0x00),
        ("BCM", "everest_drl_with_turn_signal", "726-27-01", 0x01),
        ("BCM", "everest_remote_start_duration", "726-25-01", 0x02),
        ("BCM", "everest_ahb", "726-36-01", 0x00),
        ("BCM", "everest_ahb_fast_step", "726-36-01", 0x1B),
        ("BCM", "everest_ahb_slow_step", "726-36-02", 0x09),
        ("BCM", "everest_panic_retrigger_time", "726-02-02", 0x27),
        ("BCM", "everest_panic_max_activations", "726-01-02", 0x0A),
        ("BCM", "everest_handsfree_initial", "726-73-01", 0x00),
        ("BCM", "everest_tire_circ_low", "726-15-02", 0x6B),
        ("APIM", "everest_apim_splash", "7D0-03-01", 0x01),
        ("APIM", "everest_apim_cameras_at_speed", "7D0-01-01", 0xFC),
        ("IPC", "everest_ipc_beltminder", "720-01-01", 0x00),
        ("IPC", "everest_ipc_fuel_tank_low", "720-03-01", 0x20),
        ("IPC", "everest_ipc_awd_power_gauge", "720-07-01", 0x08),
        ("IPC", "everest_ipc_temps", "720-07-01", 0x0D),
        ("IPMA", "everest_ipma_arch_lf_low", "706-25-01", 0xB0),
        ("DDM", "everest_ddm_autofold", "740-03-16", 0x00),
        ("PDM", "everest_pdm_autofold", "741-03-16", 0x00),
        ("SCCM", "everest_sccm_turn_flashes", "724-01-01", 0x03),
    ]
    for mod_acr, param_id, expected_block, expected_val in expected_values:
        mod = everest.get_module(mod_acr)
        assert mod is not None, f"Missing module {mod_acr}"
        block_map = {b.block: b.default_bytes for b in mod.asbuilt_blocks}
        param = next((p for p in mod.parameters if p.id == param_id), None)
        assert param is not None, f"Missing parameter {param_id} on {mod_acr}"
        assert param.block == expected_block
        assert decode_parameter(block_map[param.block], param.byte_index, param.mask) == expected_val

