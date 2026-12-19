"""High-level Dataverse dataset model with Dataverse JSON + DDI XML variable enrichment."""

from __future__ import annotations

import json
import logging
import urllib.parse
from pathlib import Path
from typing import Any, Literal

from jinja2 import Environment, FileSystemLoader
from pydantic import BaseModel, ConfigDict, PrivateAttr
from rdflib import Graph

from dartfx.croissant import normalize_croissant
from dartfx.crosswalk import CrosswalkEngine
from dartfx.crosswalk.writers.ddi_codebook import DdiCodebookWriter
from dartfx.ddi.ddicodebook import (
    CodebookMetadata,
    FileSummary,
    StudyAgent,
    VariableSummary,
    codebook_to_markdown,
    codeBookType,
    extract_codebook_metadata,
    loadxmlstring,
)
from dartfx.ddi.ddicodebook.utils import codebook_to_cdif_graph_with_stats

from .dataverse import DataverseApiError, DataverseServer
from .dv_json import (
    dataverse_metadata_to_ir,
    extract_dataverse_json_metadata,
    unwrap_dataverse_payload,
)

_TEMPLATES_DIR = Path(__file__).parent / "templates"

_CODE_ENV_ALIASES: dict[str, str] = {
    "python-dataverse": "python-dataverse",
    "python": "python-dataverse",
    "py": "python-dataverse",
    "dataverse": "python-dataverse",
    "python-requests": "python-requests",
    "requests": "python-requests",
    "r-dataverse": "r-dataverse",
    "r": "r-dataverse",
    "curl": "curl",
    "sh": "curl",
    "bash": "curl",
}


def normalize_persistent_id(raw_pid: str) -> str:
    """Normalize a Dataverse persistent identifier (e.g. strip https://doi.org/ prefix)."""
    pid = raw_pid.strip()
    low = pid.lower()
    if low.startswith("https://doi.org/"):
        return f"doi:{pid[len('https://doi.org/') :]}"
    if low.startswith("http://doi.org/"):
        return f"doi:{pid[len('http://doi.org/') :]}"
    if low.startswith("https://dx.doi.org/"):
        return f"doi:{pid[len('https://dx.doi.org/') :]}"
    if low.startswith("http://dx.doi.org/"):
        return f"doi:{pid[len('http://dx.doi.org/') :]}"
    if low.startswith("https://hdl.handle.net/"):
        return f"hdl:{pid[len('https://hdl.handle.net/') :]}"
    if low.startswith("http://hdl.handle.net/"):
        return f"hdl:{pid[len('http://hdl.handle.net/') :]}"
    return pid


class DataverseDataset(BaseModel):
    """High-level wrapper for a Dataverse dataset identified by its persistent ID."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    server: DataverseServer
    persistent_id: str

    _native_json: dict[str, Any] | None = PrivateAttr(default=None)
    _native_json_loaded: bool = PrivateAttr(default=False)
    _ddi_xml: str | None = PrivateAttr(default=None)
    _ddi_xml_loaded: bool = PrivateAttr(default=False)
    _codebook: codeBookType | None = PrivateAttr(default=None)
    _codebook_parsed: bool = PrivateAttr(default=False)
    _schema_org: dict[str, Any] | None = PrivateAttr(default=None)
    _schema_org_loaded: bool = PrivateAttr(default=False)
    _native_croissant: dict[str, Any] | None = PrivateAttr(default=None)
    _native_croissant_loaded: bool = PrivateAttr(default=False)

    def __init__(self, server: DataverseServer, persistent_id: str, **kwargs: Any) -> None:
        super().__init__(server=server, persistent_id=normalize_persistent_id(persistent_id), **kwargs)

    @property
    def host(self) -> str:
        return self.server.installation.clean_hostname

    @property
    def landing_page(self) -> str:
        encoded = urllib.parse.quote(self.persistent_id, safe=":/")
        return f"https://{self.host}/dataset.xhtml?persistentId={encoded}"

    @property
    def json_download_url(self) -> str:
        encoded = urllib.parse.quote(self.persistent_id, safe=":/")
        return f"https://{self.host}/api/datasets/:persistentId/?persistentId={encoded}"

    @property
    def ddi_download_url(self) -> str:
        encoded = urllib.parse.quote(self.persistent_id, safe=":/")
        return f"https://{self.host}/api/datasets/export/?exporter=ddi&persistentId={encoded}"

    @property
    def schema_org_download_url(self) -> str:
        encoded = urllib.parse.quote(self.persistent_id, safe=":/")
        return f"https://{self.host}/api/datasets/export/?exporter=schema.org&persistentId={encoded}"

    def _fetch_export_text(self, exporter: str) -> str | None:
        try:
            raw = self.server.get_dataset_export(self.persistent_id, exporter)
            if isinstance(raw, str) and raw.strip():
                return raw
        except DataverseApiError as err:
            if err.status_code in (404, 400):
                return None
            raise
        except Exception as err:
            logging.debug("Dataverse export '%s' failed for %s: %s", exporter, self.persistent_id, err)
        return None

    def get_export(self, exporter: str) -> str:
        """Fetch raw metadata export for a given Dataverse exporter name (e.g. 'ddi', 'dcat', 'schema.org')."""
        raw = self.server.get_dataset_export(self.persistent_id, exporter)
        if raw is None:
            raise DataverseApiError(
                f"Export format '{exporter}' returned empty content for '{self.persistent_id}'",
                f"datasets/export/?exporter={exporter}&persistentId={self.persistent_id}",
                404,
            )
        return str(raw)

    @property
    def native_json(self) -> dict[str, Any]:
        if not self._native_json_loaded:
            self._native_json_loaded = True
            payload = self.server.get_dataset(self.persistent_id)
            if isinstance(payload, dict):
                self._native_json = payload
            else:
                self._native_json = None
        if not self._native_json:
            raise DataverseApiError(
                f"Dataset '{self.persistent_id}' not found on Dataverse server {self.host}",
                self.json_download_url,
                404,
            )
        return self._native_json

    @property
    def dataset_version(self) -> dict[str, Any]:
        _root, dv = unwrap_dataverse_payload(self.native_json)
        return dv

    def _ensure_exists(self) -> None:
        _ = self.native_json

    @property
    def has_tabular_files(self) -> bool:
        dv = self.dataset_version
        for entry in dv.get("files") or []:
            if not isinstance(entry, dict):
                continue
            df = entry.get("dataFile") or {}
            if not isinstance(df, dict):
                continue
            if df.get("UNF") or df.get("tabularIngest"):
                return True
            ct = str(df.get("contentType") or "").lower()
            if ct in ("text/tab-separated-values", "text/tsv", "text/csv", "application/x-stata", "application/x-spss"):
                return True
        return False

    @property
    def ddi_xml(self) -> str | None:
        if not self._ddi_xml_loaded:
            self._ddi_xml_loaded = True
            self._ddi_xml = self._fetch_export_text("ddi")
        return self._ddi_xml

    @property
    def codebook(self) -> codeBookType | None:
        if not self._codebook_parsed:
            self._codebook_parsed = True
            xml = self.ddi_xml
            if xml:
                try:
                    self._codebook = loadxmlstring(xml)
                except Exception as err:
                    logging.warning("Failed to parse Dataverse DDI XML for %s: %s", self.persistent_id, err)
                    self._codebook = None
        return self._codebook

    @property
    def native_schema_org(self) -> dict[str, Any] | None:
        if not self._schema_org_loaded:
            self._schema_org_loaded = True
            raw = self._fetch_export_text("schema.org")
            if raw:
                try:
                    parsed = json.loads(raw)
                    if isinstance(parsed, dict):
                        self._schema_org = parsed
                except json.JSONDecodeError:
                    self._schema_org = None
        return self._schema_org

    @property
    def native_croissant(self) -> dict[str, Any] | None:
        if not self._native_croissant_loaded:
            self._native_croissant_loaded = True
            raw = self._fetch_export_text("croissant")
            if raw:
                try:
                    parsed = json.loads(raw)
                    if isinstance(parsed, dict):
                        self._native_croissant = parsed
                except json.JSONDecodeError:
                    self._native_croissant = None
        return self._native_croissant

    @property
    def files(self) -> list[FileSummary]:
        return self.build_metadata(include_variables=False).files

    @property
    def variables(self) -> list[VariableSummary]:
        if not self.has_tabular_files:
            return []
        cb = self.codebook
        if cb is None:
            return []
        return extract_codebook_metadata(cb).variables

    @property
    def has_variables(self) -> bool:
        return bool(self.variables)

    def build_metadata(self, include_variables: bool = True) -> CodebookMetadata:
        """Build canonical ``CodebookMetadata`` from Dataverse JSON, enriched with DDI XML variables when tabular."""
        meta = extract_dataverse_json_metadata(
            self.native_json,
            host=self.host,
            persistent_id=self.persistent_id,
        )

        # Portal / ServerInstallation enrichment
        inst = self.server.installation
        meta.catalog_name = inst.name or inst.clean_hostname
        meta.catalog_url = inst.url
        meta.landing_page = meta.landing_page or self.landing_page
        meta.json_url = self.json_download_url
        if inst.name:
            meta.provider_org = StudyAgent(name=inst.name, uri=inst.about_url or inst.url)

        if include_variables and self.has_tabular_files:
            cb = self.codebook
            if cb is not None:
                xml_meta = extract_codebook_metadata(cb)
                meta.ddi_url = self.ddi_download_url
                if xml_meta.variables:
                    meta.variables = xml_meta.variables
                if xml_meta.files:
                    # Merge case/variable counts from DDI XML into Dataverse file entries by name
                    xml_by_name = {f.name: f for f in xml_meta.files if f.name}
                    for dv_file in meta.files:
                        match = xml_by_name.get(dv_file.name) if dv_file.name else None
                        if match:
                            if dv_file.case_count is None:
                                dv_file.case_count = match.case_count
                            if dv_file.variable_count is None:
                                dv_file.variable_count = match.variable_count
                    if not meta.files:
                        meta.files = xml_meta.files

        return meta

    def get_native_data(self, include_variables: bool = True) -> dict[str, Any]:
        """Return native Dataverse dataset JSON (optionally attaching parsed DDI variables)."""
        payload = dict(self.native_json)
        if include_variables and self.has_tabular_files:
            vars_list = self.variables
            if vars_list:
                payload["variables"] = [v.model_dump(mode="json") for v in vars_list]
        return payload

    def get_ddi_codebook(
        self,
        pretty: bool = False,
        include_variables: bool = True,
        max_variables: int | None = None,
        source: Literal["xml", "json", "auto"] = "xml",
        codebook_version: str = "2.6",
    ) -> str:
        """Return DDI-Codebook XML from upstream Dataverse (``xml``, default) or synthesized from JSON (``json``)."""
        self._ensure_exists()
        mode = source.strip().lower()
        if mode not in ("xml", "json", "auto"):
            raise ValueError(f"Unsupported DDI Codebook source '{source}'. Supported: xml, json, auto.")

        if mode in ("xml", "auto"):
            xml = self.ddi_xml
            if xml:
                if (not include_variables or max_variables is not None) and self.codebook is not None:
                    cb_copy = self.codebook.model_copy(deep=True)
                    if not include_variables:
                        cb_copy.dataDscr = []
                    elif max_variables is not None and cb_copy.dataDscr:
                        for dd in cb_copy.dataDscr:
                            if getattr(dd, "var", None):
                                dd.var = dd.var[: max(0, int(max_variables))]
                    return str(cb_copy.to_xml_string(pretty=pretty))
                if pretty:
                    try:
                        from lxml import etree  # type: ignore[import-untyped]

                        parser = etree.XMLParser(remove_blank_text=True)
                        root = etree.fromstring(xml.encode("utf-8"), parser=parser)
                        etree.indent(root, space="  ")
                        return str(etree.tostring(root, encoding="unicode"))
                    except Exception:
                        if self.codebook is not None:
                            return str(self.codebook.to_xml_string(pretty=True))
                return xml
            if mode == "xml":
                raise ValueError(f"Dataset '{self.persistent_id}' does not expose DDI-Codebook XML.")

        # mode == "json" or "auto" fallback
        meta = self.build_metadata(include_variables=include_variables)
        ir = dataverse_metadata_to_ir(meta, source_spec="dataverse", source_version="6.0")
        xml_str = str(
            DdiCodebookWriter().write(
                ir,
                version=codebook_version,
                include_variables=include_variables,
                max_variables=max_variables,
            )
        )
        if pretty:
            return str(loadxmlstring(xml_str).to_xml_string(pretty=True))
        return xml_str

    def get_ddi_cdif_graph_with_stats(
        self,
        use_skos: bool = True,
        files: list[str] | None = None,
        include_variables: bool = True,
        max_variables: int | None = None,
    ) -> tuple[Graph, dict[str, Any]]:
        """Convert Dataverse tabular dataset metadata to a DDI-CDI RDF graph with allocation stats."""
        self._ensure_exists()
        if not self.has_tabular_files:
            raise ValueError(
                f"Dataset '{self.persistent_id}' does not contain ingested tabular files for DDI-CDI generation."
            )
        cb = self.codebook
        if cb is None:
            raise ValueError(f"Dataset '{self.persistent_id}' does not expose DDI-Codebook XML for DDI-CDI.")

        effective_max = 0 if not include_variables else max_variables
        return codebook_to_cdif_graph_with_stats(
            cb,
            base_uri=self.landing_page,
            files=files,
            use_skos=use_skos,
            max_variables=effective_max,
            strict_ids=False,
        )

    def get_ddi_cdif_graph(
        self,
        use_skos: bool = True,
        files: list[str] | None = None,
        include_variables: bool = True,
        max_variables: int | None = None,
    ) -> Graph:
        graph, _ = self.get_ddi_cdif_graph_with_stats(
            use_skos=use_skos,
            files=files,
            include_variables=include_variables,
            max_variables=max_variables,
        )
        return graph

    def get_cdif(
        self,
        profile: str = "all",
        format: str = "json-ld",
        include_variables: bool = True,
        include_stats: bool = True,
        include_codes: bool = False,
        max_codes: int = 20,
        files: list[str] | None = None,
        max_variables: int | None = None,
    ) -> str:
        """Generate CDIF 2.0 metadata (Discovery, Data Description, or combined)."""
        from .cdif import DataverseCdifGenerator

        gen = DataverseCdifGenerator(server=self.server)
        norm = profile.strip().lower().replace("-", "_")
        if norm in ("discovery", "cdif_discovery"):
            model = gen.build_discovery(
                self,
                include_variables=include_variables,
                files=files,
                max_variables=max_variables,
            )
        elif norm in ("data_description", "datadescription", "cdif_data_description"):
            model = gen.build_data_description(
                self,
                include_stats=include_stats,
                include_codes=include_codes,
                max_codes=max_codes,
                files=files,
                max_variables=max_variables,
            )
        elif norm in ("all", "combined"):
            model = gen.build_combined(
                self,
                include_variables=include_variables,
                include_stats=include_stats,
                include_codes=include_codes,
                max_codes=max_codes,
                files=files,
                max_variables=max_variables,
            )
        else:
            raise ValueError(f"Unsupported CDIF profile '{profile}'. Use 'discovery', 'data_description', or 'all'.")
        return gen.serialize(model, flavor=format)

    def get_dcat_graph(self, profile: str = "ap-hvd") -> Graph:
        """Generate a DCAT RDF graph for this dataset."""
        from .dcat import DataverseDcatGenerator

        gen = DataverseDcatGenerator(server=self.server, datasets=[self], profile=profile)
        return gen.get_graph()

    def get_croissant(
        self,
        source: Literal["crosswalk", "ddi", "native", "auto"] = "crosswalk",
        include_codes: bool = True,
        max_codes: int = 100,
        files: list[str] | None = None,
        include_variables: bool = True,
        max_variables: int | None = None,
        croissant_version: str = "1.1",
    ) -> dict[str, Any]:
        """Return MLCommons Croissant JSON-LD via crosswalk (default) or Dataverse native exporter."""
        self._ensure_exists()
        mode = source.strip().lower()
        if mode not in ("crosswalk", "ddi", "native", "auto"):
            raise ValueError(f"Unsupported Croissant source '{source}'. Supported: crosswalk, ddi, native, auto.")

        if mode == "native":
            native = self.native_croissant
            if not native:
                raise ValueError(
                    f"Native Dataverse Croissant metadata is not available for dataset '{self.persistent_id}'."
                )
            return dict(normalize_croissant(native, enrichment={"url": self.landing_page}))

        if mode == "auto" and not self.has_tabular_files:
            native = self.native_croissant
            if native:
                return dict(normalize_croissant(native, enrichment={"url": self.landing_page}))

        meta = self.build_metadata(include_variables=include_variables)
        ir = dataverse_metadata_to_ir(meta, source_spec="dataverse", source_version="6.0")
        engine = CrosswalkEngine(load_plugins=False)
        return dict(
            engine.write(
                ir,
                f"croissant@{croissant_version}",
                include_codes=include_codes,
                max_codes=max_codes,
                files=files,
                include_variables=include_variables,
                max_variables=max_variables,
            )
        )

    def get_fair_metadata(self) -> dict[str, list[dict[str, Any]]]:
        """Return structured FAIR metadata fields derived from Dataverse metadata."""
        meta = self.build_metadata(include_variables=False)
        result: dict[str, list[dict[str, Any]]] = {}
        if meta.title:
            result["title"] = [{"value": meta.title}]
        if meta.abstract:
            result["description"] = [{"value": meta.abstract}]
        if meta.doi:
            result["doi"] = [{"value": meta.doi}]
        if meta.landing_page:
            result["landing_page"] = [{"value": meta.landing_page}]
        if meta.license or meta.license_url:
            result["license"] = [{"value": meta.license_url or meta.license, "label": meta.license}]
        if meta.authors:
            result["creators"] = [{"value": a.name, "affiliation": a.affiliation} for a in meta.authors if a.name]
        if meta.keywords:
            result["keywords"] = [{"value": k.value, "vocabulary": k.vocab} for k in meta.keywords if k.value]
        if meta.topics:
            result["subjects"] = [{"value": t.value, "vocabulary": t.vocab} for t in meta.topics if t.value]
        if meta.nations:
            result["spatial"] = [{"value": n.name} for n in meta.nations if n.name]
        if meta.date_published:
            result["date_published"] = [{"value": meta.date_published}]
        return result

    def get_markdown(self, sections: list[str] | None = None) -> str:
        """Render a Markdown description of this dataset."""
        meta = self.build_metadata(include_variables=True)
        if self.codebook is not None:
            return str(codebook_to_markdown(self.codebook, sections=sections))
        lines: list[str] = [f"# {meta.title or self.persistent_id}"]
        if meta.abstract:
            lines.extend(["", meta.abstract])
        lines.extend(["", "## Identification", f"- **Persistent ID**: `{self.persistent_id}`"])
        if meta.doi:
            lines.append(f"- **DOI**: `https://doi.org/{meta.doi}`")
        if meta.landing_page:
            lines.append(f"- **Landing Page**: {meta.landing_page}")
        if meta.authors:
            lines.extend(["", "## Authors"])
            for author in meta.authors:
                suffix = f" ({author.affiliation})" if author.affiliation else ""
                lines.append(f"- {author.name}{suffix}")
        if meta.files:
            lines.extend(["", "## Files"])
            for f in meta.files:
                lines.append(f"- `{f.name}` ({f.media_type or 'unknown type'})")
        return "\n".join(lines) + "\n"

    def get_code(self, environment: str, options: dict[str, Any] | None = None) -> str:
        """Generate a client code snippet for accessing this dataset."""
        _ = options
        key = _CODE_ENV_ALIASES.get(environment.strip().lower())
        if key is None:
            supported = ", ".join(sorted(set(_CODE_ENV_ALIASES.values())))
            raise ValueError(f"Unsupported code environment '{environment}'. Supported: {supported}.")
        env = Environment(loader=FileSystemLoader(str(_TEMPLATES_DIR)), autoescape=False)
        template = env.get_template(f"{key}.j2")
        return str(
            template.render(
                host=self.host,
                base_url=f"https://{self.host}",
                pid=self.persistent_id,
                json_url=self.json_download_url,
                ddi_url=self.ddi_download_url,
                schema_org_url=self.schema_org_download_url,
            )
        )
