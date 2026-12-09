"""Community YAML vehicle profile database loader and schema validator."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import sys
from typing import Any

import jsonschema
import yaml

from ..asbuilt.checksum import parse_hex_string


@dataclass(frozen=True)
class ParameterOption:
    label: str
    value: int


@dataclass(frozen=True)
class ParameterDefinition:
    id: str
    name: str
    category: str
    block: str
    byte_index: int
    mask: int
    risk: str
    description: str
    options: list[ParameterOption]


@dataclass(frozen=True)
class AsBuiltBlockDefinition:
    block: str
    did: int
    data_length: int
    default_bytes: bytes
    description: str


@dataclass(frozen=True)
class ModuleDefinition:
    acronym: str
    name: str
    bus: str
    tx_id: int
    rx_id: int
    part_number: str
    strategy: str
    asbuilt_blocks: list[AsBuiltBlockDefinition]
    parameters: list[ParameterDefinition]

    def get_block(self, label: str) -> AsBuiltBlockDefinition | None:
        upper = label.upper()
        for blk in self.asbuilt_blocks:
            if blk.block.upper() == upper:
                return blk
        return None


@dataclass(frozen=True)
class VehicleProfile:
    id: str
    make: str
    model: str
    years: list[int]
    platform: str
    sample_vin: str
    description: str
    modules: list[ModuleDefinition]
    vin_prefixes: tuple[str, ...] = ()

    @property
    def display_name(self) -> str:
        min_y, max_y = min(self.years), max(self.years)
        year_str = f"{min_y}" if min_y == max_y else f"{min_y}-{max_y}"
        return f"{self.make} {self.model} ({year_str})"

    def get_module(self, acronym: str) -> ModuleDefinition | None:
        aliases = {
            "BDYCM": "BCM",
            "GEM": "BCM",
        }
        upper = acronym.upper()
        normalized = aliases.get(upper, upper)
        for mod in self.modules:
            if mod.acronym.upper() in (upper, normalized):
                return mod
        return None


def default_database_dir() -> Path:
    """Resolve the repository's (or PyInstaller bundle's) database/ directory."""
    if getattr(sys, "frozen", False):
        # Allow optional user-editable database/ folder beside Openscan.exe
        exe_override = Path(sys.executable).resolve().parent / "database"
        if (exe_override / "schema" / "vehicle_profile.schema.json").is_file():
            return exe_override
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass) / "database"
    # .../backend/openscan/database/loader.py -> .../database
    return Path(__file__).resolve().parents[3] / "database"


class VehicleDatabase:
    """Loads, validates, and indexes community YAML vehicle profiles."""

    def __init__(self, database_dir: Path | None = None) -> None:
        self.database_dir = database_dir or default_database_dir()
        self.schema_path = self.database_dir / "schema" / "vehicle_profile.schema.json"
        self.vehicles_dir = self.database_dir / "vehicles"
        self._schema: dict[str, Any] = json.loads(
            self.schema_path.read_text(encoding="utf-8")
        )
        self._profiles: dict[str, VehicleProfile] = {}
        self.reload()

    def validate_raw(self, raw_data: dict[str, Any]) -> None:
        """Validate a raw parsed YAML dict against the JSON Schema and semantic rules."""
        jsonschema.validate(instance=raw_data, schema=self._schema)

        for mod in raw_data["modules"]:
            block_lengths: dict[str, int] = {}
            for blk in mod["asbuilt_blocks"]:
                parsed_bytes = parse_hex_string(blk["default_hex"])
                if len(parsed_bytes) != blk["data_length"]:
                    raise ValueError(
                        f"Module {mod['acronym']} block {blk['block']} default_hex has "
                        f"{len(parsed_bytes)} bytes, expected data_length={blk['data_length']}"
                    )
                block_lengths[blk["block"]] = blk["data_length"]

            for param in mod["parameters"]:
                if param["block"] not in block_lengths:
                    raise ValueError(
                        f"Parameter {param['id']} references unknown block {param['block']}"
                    )
                if param["byte_index"] >= block_lengths[param["block"]]:
                    raise ValueError(
                        f"Parameter {param['id']} byte_index={param['byte_index']} exceeds "
                        f"block {param['block']} length {block_lengths[param['block']]}"
                    )

    def reload(self) -> None:
        """Reload and validate all YAML profiles from disk."""
        self._profiles.clear()
        for yaml_file in sorted(self.vehicles_dir.glob("*.yaml")):
            raw = yaml.safe_load(yaml_file.read_text(encoding="utf-8"))
            self.validate_raw(raw)
            profile = self._build_profile(raw)
            self._profiles[profile.id] = profile

    @staticmethod
    def _build_profile(raw: dict[str, Any]) -> VehicleProfile:
        veh = raw["vehicle"]
        modules: list[ModuleDefinition] = []
        for mod in raw["modules"]:
            blocks = [
                AsBuiltBlockDefinition(
                    block=blk["block"].upper(),
                    did=int(blk["did"]),
                    data_length=int(blk["data_length"]),
                    default_bytes=parse_hex_string(blk["default_hex"]),
                    description=blk.get("description", ""),
                )
                for blk in mod["asbuilt_blocks"]
            ]
            params = [
                ParameterDefinition(
                    id=p["id"],
                    name=p["name"],
                    category=p["category"],
                    block=p["block"].upper(),
                    byte_index=int(p["byte_index"]),
                    mask=int(p["mask"]),
                    risk=p["risk"],
                    description=p.get("description", ""),
                    options=[
                        ParameterOption(label=opt["label"], value=int(opt["value"]))
                        for opt in p["options"]
                    ],
                )
                for p in mod["parameters"]
            ]
            modules.append(
                ModuleDefinition(
                    acronym=mod["acronym"].upper(),
                    name=mod["name"],
                    bus=mod["bus"],
                    tx_id=int(mod["tx_id"]),
                    rx_id=int(mod["rx_id"]),
                    part_number=mod["part_number"],
                    strategy=mod["strategy"],
                    asbuilt_blocks=blocks,
                    parameters=params,
                )
            )
        return VehicleProfile(
            id=veh["id"],
            make=veh["make"],
            model=veh["model"],
            years=list(veh["years"]),
            platform=veh["platform"],
            sample_vin=veh["sample_vin"],
            description=veh.get("description", ""),
            modules=modules,
            vin_prefixes=tuple(p.strip().upper() for p in veh.get("vin_prefixes", []) if p.strip()),
        )

    def list_profiles(self) -> list[VehicleProfile]:
        return list(self._profiles.values())

    def get_profile(self, profile_id: str) -> VehicleProfile:
        if profile_id not in self._profiles:
            raise KeyError(f"Unknown vehicle profile: {profile_id}")
        return self._profiles[profile_id]

    def match_profile_by_vin(self, vin: str) -> VehicleProfile | None:
        """Auto-detect the best matching community vehicle profile from a 17-char VIN."""
        clean = vin.strip().upper()
        if not clean:
            return None

        # 1. Exact sample VIN match
        for profile in self._profiles.values():
            if profile.sample_vin.upper() == clean:
                return profile

        # 2. YAML-declared VIN prefix rules (longest matching prefix wins)
        best_prefix_profile: VehicleProfile | None = None
        best_prefix_len = 0
        for profile in self._profiles.values():
            for prefix in profile.vin_prefixes:
                if clean.startswith(prefix) and len(prefix) > best_prefix_len:
                    best_prefix_len = len(prefix)
                    best_prefix_profile = profile
        if best_prefix_profile is not None:
            return best_prefix_profile

        # 3. Longest shared VIN prefix fallback (>= 5 chars)
        best_profile: VehicleProfile | None = None
        best_len = 4
        for profile in self._profiles.values():
            sv = profile.sample_vin.upper()
            shared = 0
            for a, b in zip(clean, sv):
                if a == b:
                    shared += 1
                else:
                    break
            if shared > best_len:
                best_len = shared
                best_profile = profile
        return best_profile

    def load_reference_parameters(
        self, profile_id: str, module_acronym: str
    ) -> list[dict[str, str]]:
        """Load decoded read-only reference parameter names/values (e.g. from dumps2.zip)."""
        if profile_id != "ford_everest_2022_2026":
            return []

        ref_dir = self.database_dir / "references" / "everest_params"
        if not ref_dir.exists():
            return []

        acronym_to_file = {
            "BCM": "BdyCM.params.txt",
            "BDYCM": "BdyCM.params.txt",
            "APIM": "APIM.params.txt",
            "IPC": "IPC.params.txt",
            "IPMA": "IPMA.params.txt",
            "RCM": "RCM.params.txt",
        }
        filename = acronym_to_file.get(module_acronym.upper())
        if not filename:
            return []
        ref_path = ref_dir / filename
        if not ref_path.exists():
            return []

        results: list[dict[str, str]] = []
        seen: set[str] = set()
        for raw_line in ref_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            # Strip leading memory address token (e.g. "0x01aa568b  Name = Value")
            parts = line.split(None, 1)
            body = parts[1].strip() if len(parts) == 2 and parts[0].startswith("0x") else line
            if "=" not in body:
                continue
            name, value = body.split("=", 1)
            name = name.strip()
            value = value.strip()
            if not name or name.lower() in seen:
                continue
            seen.add(name.lower())
            results.append({"name": name, "reference_value": value})

        results.sort(key=lambda r: r["name"].lower())
        return results


