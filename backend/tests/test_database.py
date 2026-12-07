"""Validate all community YAML vehicle profiles against JSON Schema and semantic rules."""

from openforscan.asbuilt.bitfield import decode_parameter
from openforscan.database.loader import VehicleDatabase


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
