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

