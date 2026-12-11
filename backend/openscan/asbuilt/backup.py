"""Automatic and manual As-Built backup manager."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import zipfile

from .formats import ParsedAsBuiltFile, parse_abt, serialize_abt

SAFE_TOKEN_RE = re.compile(r"[^A-Za-z0-9_-]+")


@dataclass(frozen=True)
class BackupMetadata:
    """Metadata describing a stored .abt backup file."""

    backup_id: str
    vin: str
    module_acronym: str
    timestamp: str
    filename: str
    path: str
    reason: str
    block_count: int


@dataclass(frozen=True)
class MasterBackupModuleResult:
    """Per-module outcome inside a full-vehicle Master Backup."""

    acronym: str
    name: str
    bus: str
    status: str  # "saved" or "error"
    block_count: int
    filename: str | None
    error: str | None = None


@dataclass(frozen=True)
class MasterBackupMetadata:
    """Metadata describing a complete multi-module Master Backup archive."""

    master_id: str
    vin: str
    vehicle_name: str
    timestamp: str
    zip_filename: str
    module_count: int
    total_blocks: int
    modules: list[MasterBackupModuleResult]


class BackupManager:
    """Manages timestamped .abt backups on disk."""

    def __init__(self, root_dir: Path | None = None) -> None:
        self.root_dir = root_dir or (Path.home() / ".openscan" / "backups")

    @staticmethod
    def _sanitize(token: str) -> str:
        return SAFE_TOKEN_RE.sub("_", token.strip()) or "UNKNOWN"

    def save_backup(
        self,
        *,
        vin: str,
        module_acronym: str,
        blocks: dict[str, bytes],
        reason: str = "pre-write-auto",
    ) -> BackupMetadata:
        """Persist a timestamped .abt backup before writing to an ECU."""
        safe_vin = self._sanitize(vin)
        safe_mod = self._sanitize(module_acronym)
        safe_reason = self._sanitize(reason)
        now = datetime.now(timezone.utc)
        ts_slug = now.strftime("%Y%m%dT%H%M%SZ")
        ts_iso = now.isoformat()

        vin_dir = self.root_dir / safe_vin
        vin_dir.mkdir(parents=True, exist_ok=True)

        filename = f"{safe_mod}_{ts_slug}_{safe_reason}.abt"
        file_path = vin_dir / filename
        # Ensure uniqueness if multiple backups happen within the same second
        counter = 1
        while file_path.exists():
            filename = f"{safe_mod}_{ts_slug}_{safe_reason}_{counter}.abt"
            file_path = vin_dir / filename
            counter += 1

        content = serialize_abt(blocks, vin=vin, module_acronym=module_acronym)
        file_path.write_text(content, encoding="utf-8")

        backup_id = f"{safe_vin}/{filename}"
        return BackupMetadata(
            backup_id=backup_id,
            vin=vin,
            module_acronym=module_acronym,
            timestamp=ts_iso,
            filename=filename,
            path=str(file_path),
            reason=reason,
            block_count=len(blocks),
        )

    def list_backups(
        self, *, vin: str | None = None, module_acronym: str | None = None
    ) -> list[BackupMetadata]:
        """List stored backups sorted newest-first."""
        if not self.root_dir.exists():
            return []

        results: list[BackupMetadata] = []
        search_dirs = (
            [self.root_dir / self._sanitize(vin)]
            if vin
            else [p for p in self.root_dir.iterdir() if p.is_dir()]
        )

        for vin_dir in search_dirs:
            if not vin_dir.exists():
                continue
            for file_path in vin_dir.glob("*.abt"):
                parts = file_path.stem.split("_", 2)
                mod = parts[0] if len(parts) >= 1 else "UNKNOWN"
                ts_slug = parts[1] if len(parts) >= 2 else ""
                reason = parts[2] if len(parts) >= 3 else "manual"
                if module_acronym and mod.upper() != module_acronym.upper():
                    continue
                try:
                    parsed = parse_abt(file_path.read_text(encoding="utf-8"))
                    block_count = len(parsed.blocks)
                    file_vin = parsed.vin or vin_dir.name
                except Exception:
                    block_count = 0
                    file_vin = vin_dir.name
                mtime_iso = datetime.fromtimestamp(
                    file_path.stat().st_mtime, tz=timezone.utc
                ).isoformat()
                results.append(
                    BackupMetadata(
                        backup_id=f"{vin_dir.name}/{file_path.name}",
                        vin=file_vin,
                        module_acronym=mod,
                        timestamp=ts_slug or mtime_iso,
                        filename=file_path.name,
                        path=str(file_path),
                        reason=reason,
                        block_count=block_count,
                    )
                )

        results.sort(key=lambda b: b.filename, reverse=True)
        return results

    def load_backup(self, backup_id: str) -> ParsedAsBuiltFile:
        """Load and parse a stored backup by its backup_id ('VIN/filename.abt')."""
        resolved = (self.root_dir / backup_id).resolve()
        root_resolved = self.root_dir.resolve()
        if resolved == root_resolved or not resolved.is_relative_to(root_resolved):
            raise ValueError("Invalid backup path")
        if not resolved.exists() or not resolved.is_file():
            raise FileNotFoundError(f"Backup not found: {backup_id}")
        return parse_abt(resolved.read_text(encoding="utf-8"))

    def save_master_backup(
        self,
        *,
        vin: str,
        vehicle_name: str,
        module_payloads: list[tuple[MasterBackupModuleResult, dict[str, bytes] | None]],
    ) -> MasterBackupMetadata:
        """Persist every module's .abt file plus a bundled Master_Backup .zip archive."""
        safe_vin = self._sanitize(vin)
        now = datetime.now(timezone.utc)
        ts_slug = now.strftime("%Y%m%d_%H%M%S")
        ts_iso = now.isoformat()

        master_slug = f"master_{ts_slug}"
        master_dir = self.root_dir / safe_vin / master_slug
        counter = 1
        while master_dir.exists():
            master_slug = f"master_{ts_slug}_{counter}"
            master_dir = self.root_dir / safe_vin / master_slug
            counter += 1
        master_dir.mkdir(parents=True, exist_ok=True)

        zip_filename = f"{safe_vin}_Master_Backup_{ts_slug}.zip"
        zip_path = master_dir / zip_filename

        final_results: list[MasterBackupModuleResult] = []
        total_blocks = 0

        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for mod_res, blocks in module_payloads:
                if mod_res.status == "saved" and blocks is not None:
                    safe_mod = self._sanitize(mod_res.acronym)
                    abt_filename = f"{safe_vin}_{safe_mod}_{ts_slug}.abt"
                    abt_content = serialize_abt(
                        blocks, vin=vin, module_acronym=mod_res.acronym
                    )
                    (master_dir / abt_filename).write_text(abt_content, encoding="utf-8")
                    zf.writestr(abt_filename, abt_content)
                    total_blocks += len(blocks)
                    final_results.append(
                        MasterBackupModuleResult(
                            acronym=mod_res.acronym,
                            name=mod_res.name,
                            bus=mod_res.bus,
                            status="saved",
                            block_count=len(blocks),
                            filename=abt_filename,
                            error=None,
                        )
                    )
                else:
                    final_results.append(mod_res)

            master_id = f"{safe_vin}/{master_slug}"
            meta = MasterBackupMetadata(
                master_id=master_id,
                vin=vin,
                vehicle_name=vehicle_name,
                timestamp=ts_iso,
                zip_filename=zip_filename,
                module_count=sum(1 for r in final_results if r.status == "saved"),
                total_blocks=total_blocks,
                modules=final_results,
            )
            manifest_json = json.dumps(asdict(meta), indent=2)
            (master_dir / "manifest.json").write_text(manifest_json, encoding="utf-8")
            zf.writestr("manifest.json", manifest_json)

        return meta

    def list_master_backups(self, *, vin: str | None = None) -> list[MasterBackupMetadata]:
        """List all saved Master Backups sorted newest-first."""
        if not self.root_dir.exists():
            return []

        search_dirs = (
            [self.root_dir / self._sanitize(vin)]
            if vin
            else [p for p in self.root_dir.iterdir() if p.is_dir()]
        )
        results: list[MasterBackupMetadata] = []
        for vin_dir in search_dirs:
            if not vin_dir.exists():
                continue
            for master_dir in vin_dir.glob("master_*"):
                manifest = master_dir / "manifest.json"
                if not manifest.exists():
                    continue
                try:
                    raw = json.loads(manifest.read_text(encoding="utf-8"))
                    modules = [MasterBackupModuleResult(**m) for m in raw.get("modules", [])]
                    results.append(
                        MasterBackupMetadata(
                            master_id=raw["master_id"],
                            vin=raw["vin"],
                            vehicle_name=raw.get("vehicle_name", ""),
                            timestamp=raw["timestamp"],
                            zip_filename=raw["zip_filename"],
                            module_count=int(raw["module_count"]),
                            total_blocks=int(raw["total_blocks"]),
                            modules=modules,
                        )
                    )
                except Exception:
                    continue

        results.sort(key=lambda m: m.timestamp, reverse=True)
        return results

    def get_master_backup_zip(self, master_id: str) -> tuple[str, bytes]:
        """Return (zip_filename, raw_bytes) for a stored Master Backup."""
        resolved_dir = (self.root_dir / master_id).resolve()
        root_resolved = self.root_dir.resolve()
        if resolved_dir == root_resolved or not resolved_dir.is_relative_to(root_resolved):
            raise ValueError("Invalid master backup path")
        manifest = resolved_dir / "manifest.json"
        if not manifest.exists():
            raise FileNotFoundError(f"Master backup not found: {master_id}")
        raw = json.loads(manifest.read_text(encoding="utf-8"))
        zip_name = raw["zip_filename"]
        zip_path = (resolved_dir / zip_name).resolve()
        if zip_path == resolved_dir or not zip_path.is_relative_to(resolved_dir):
            raise ValueError("Master backup manifest references a path outside its directory")
        if not zip_path.exists():
            raise FileNotFoundError(f"Master backup archive missing: {zip_name}")
        return zip_name, zip_path.read_bytes()

    @staticmethod
    def parse_master_backup_zip(
        zip_bytes: bytes,
        *,
        source_filename: str = "Master_Backup.zip",
        max_entries: int = 200,
        max_uncompressed_bytes: int = 16 * 1024 * 1024,
    ) -> tuple[str, str | None, list[dict[str, object]]]:
        """Extract module As-Built block maps from a Master Backup .zip archive.

        Works with both Openscan Master Backup zips (containing manifest.json) and
        generic FORScan .abt zip archives. Returns (source_label, backup_vin, modules)
        where each module item has keys: acronym, filename, blocks (dict[str, bytes]),
        and optional tx_id (int | None).
        """
        import io
        from .checksum import parse_block_label
        from .formats import parse_asbuilt_auto

        try:
            zf = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
        except zipfile.BadZipFile as exc:
            raise ValueError(f"Invalid .zip archive: {source_filename}") from exc

        with zf:
            infos = [i for i in zf.infolist() if not i.is_dir()]
            if len(infos) > max_entries:
                raise ValueError(f"Zip archive contains too many files ({len(infos)} > {max_entries})")
            total_size = sum(i.file_size for i in infos)
            if total_size > max_uncompressed_bytes:
                raise ValueError("Zip archive exceeds maximum uncompressed size limit (16 MB)")

            # Map basename -> ZipInfo for manifest lookup
            by_name: dict[str, zipfile.ZipInfo] = {}
            for info in infos:
                by_name[info.filename] = info
                by_name[Path(info.filename).name] = info

            backup_vin: str | None = None
            manifest_entries: list[tuple[str, str]] = []  # (acronym, filename)
            manifest_info = by_name.get("manifest.json")
            if manifest_info is not None:
                try:
                    raw_manifest = json.loads(zf.read(manifest_info).decode("utf-8"))
                    mv = raw_manifest.get("vin")
                    if isinstance(mv, str) and mv.strip():
                        backup_vin = mv.strip()
                    for m in raw_manifest.get("modules", []):
                        if m.get("status") == "saved" and m.get("filename") and m.get("acronym"):
                            manifest_entries.append((str(m["acronym"]).upper(), str(m["filename"])))
                except Exception:
                    manifest_entries = []

            extracted: list[dict[str, object]] = []
            seen_files: set[str] = set()

            def _parse_entry(info: zipfile.ZipInfo, acronym_hint: str | None = None) -> None:
                nonlocal backup_vin
                fname = Path(info.filename).name
                if fname in seen_files:
                    return
                seen_files.add(fname)
                text = zf.read(info).decode("utf-8", errors="replace")
                parsed = parse_asbuilt_auto(text, filename=fname)
                if not parsed.blocks:
                    return
                if not backup_vin and parsed.vin:
                    backup_vin = parsed.vin
                blocks = {b.label: b.data for b in parsed.blocks}
                first_tx: int | None = None
                try:
                    first_tx = parse_block_label(parsed.blocks[0].label).module_id
                except Exception:
                    first_tx = None
                extracted.append(
                    {
                        "acronym": acronym_hint,
                        "filename": fname,
                        "blocks": blocks,
                        "tx_id": first_tx,
                    }
                )

            for acr, fname in manifest_entries:
                info = by_name.get(fname)
                if info is not None:
                    _parse_entry(info, acronym_hint=acr)

            # Also parse any remaining .abt/.ab files in the archive (supports raw FORScan zips)
            for info in infos:
                lower = info.filename.lower()
                if lower.endswith((".abt", ".ab")) and not Path(info.filename).name.startswith("."):
                    _parse_entry(info, acronym_hint=None)

            if not extracted:
                raise ValueError(
                    f"No valid As-Built (.abt / .ab) module files found inside {source_filename}"
                )

            return source_filename, backup_vin, extracted

    def load_master_backup_archive(
        self, master_id: str
    ) -> tuple[str, str | None, list[dict[str, object]]]:
        """Load and parse all module .abt payloads from a stored Master Backup."""
        zip_name, zip_bytes = self.get_master_backup_zip(master_id)
        return self.parse_master_backup_zip(zip_bytes, source_filename=zip_name)

