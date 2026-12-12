"""Crosswalk plugin exposing Dataverse Metadata JSON and DataverseDataset to ``dartfx-crosswalk``."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from dartfx.crosswalk.base import SpecReader
from dartfx.crosswalk.ir.models import FairMetadataIR

from .dv_json import (
    dataverse_metadata_to_ir,
    extract_dataverse_json_metadata,
    is_dataverse_metadata_json,
)


def get_dataverse_mapping_path() -> Path:
    """Return the path to Dataverse's declarative crosswalk YAML mapping."""
    return Path(__file__).parent / "data" / "dataverse_crosswalk.yaml"


class DataverseCrosswalkReader(SpecReader):
    """Plugin ``SpecReader`` converting a ``DataverseDataset`` or Dataverse JSON payload into ``FairMetadataIR``."""

    spec_id = "dataverse"
    supported_versions = ("6.0",)

    def sniff(self, source: Any) -> str | None:
        """Detect ``DataverseDataset`` instances or Dataverse metadata JSON payloads."""
        cls_name = type(source).__name__
        mod_name = type(source).__module__
        if cls_name == "DataverseDataset" or ("dartfx.dataverse" in mod_name and hasattr(source, "build_metadata")):
            return "dataverse@6.0"

        parsed: Any = None
        if isinstance(source, dict):
            parsed = source
        elif isinstance(source, Path):
            try:
                text = source.read_text(encoding="utf-8", errors="replace").lstrip()
                if text.startswith("{"):
                    parsed = json.loads(text)
            except Exception:
                return None
        elif isinstance(source, str):
            stripped = source.strip()
            if stripped.startswith("{"):
                try:
                    parsed = json.loads(stripped)
                except json.JSONDecodeError:
                    return None
            elif not stripped.startswith("<"):
                p = Path(stripped)
                if p.is_file():
                    try:
                        text = p.read_text(encoding="utf-8", errors="replace").lstrip()
                        if text.startswith("{"):
                            parsed = json.loads(text)
                    except Exception:
                        return None

        if isinstance(parsed, dict) and is_dataverse_metadata_json(parsed):
            return "dataverse@6.0"
        return None

    def read(self, source: Any, **options: Any) -> FairMetadataIR:
        """Read a ``DataverseDataset`` or Dataverse metadata JSON payload into ``FairMetadataIR``."""
        include_variables = bool(options.get("include_variables", True))
        if hasattr(source, "build_metadata") and hasattr(source, "persistent_id"):
            meta = source.build_metadata(include_variables=include_variables)
            return dataverse_metadata_to_ir(meta, source_spec="dataverse", source_version="6.0")

        payload: dict[str, Any]
        if isinstance(source, dict):
            payload = source
        elif isinstance(source, Path):
            payload = json.loads(source.read_text(encoding="utf-8"))
        elif isinstance(source, str):
            stripped = source.strip()
            if stripped.startswith("{"):
                payload = json.loads(stripped)
            else:
                payload = json.loads(Path(stripped).read_text(encoding="utf-8"))
        else:
            raise TypeError(f"Unsupported Dataverse source type: {type(source).__name__}")

        if not isinstance(payload, dict):
            raise ValueError("Dataverse metadata JSON payload must be a JSON object.")

        meta = extract_dataverse_json_metadata(payload)
        return dataverse_metadata_to_ir(meta, source_spec="dataverse", source_version="6.0")
