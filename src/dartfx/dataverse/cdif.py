"""CDIF 2.0 generator for Dataverse datasets and catalog search results."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from rdflib import Graph

from dartfx.cdif import (
    CDIF_CORE_PROFILE_URI,
    CDIF_DISCOVERY_PROFILE_URI,
    CdifBaseModel,
    CdifDataDescriptionDataset,
    CdifDiscoveryDataset,
    serialize_cdif,
    to_jsonld,
    to_rdf_graph,
    typed_model,
)
from dartfx.cdif.models.common import (
    CatalogRecord,
    DataCatalog,
    DataDownload,
    Identifier,
    ObjectReference,
    Organization,
)
from dartfx.crosswalk.writers import DdiCodebookCdifConverter

from .dataset import DataverseDataset
from .dataverse import DataverseServer


class DataverseCdifGenerator:
    """Generate CDIF 2.0 Discovery and Data Description metadata for Dataverse datasets and search results."""

    def __init__(
        self,
        server: DataverseServer,
        datasets: list[DataverseDataset | str] | None = None,
    ) -> None:
        self.server = server
        self.datasets: list[DataverseDataset] = []
        self._converter = DdiCodebookCdifConverter(
            api_service_type="Dataverse REST API",
            api_endpoint_name="Dataverse Dataset JSON Endpoint",
        )
        self.last_allocation_stats: dict[str, Any] = {}
        if datasets:
            self.add_datasets(datasets)

    def add_dataset(self, dataset: DataverseDataset | str) -> None:
        self.add_datasets([dataset])

    def add_datasets(self, datasets: list[DataverseDataset | str]) -> None:
        for item in datasets:
            if isinstance(item, DataverseDataset):
                self.datasets.append(item)
            elif isinstance(item, str):
                self.datasets.append(DataverseDataset(server=self.server, persistent_id=item))
            else:
                raise ValueError(f"Unexpected dataset type: {type(item)}")

    def build_discovery(
        self,
        dataset: DataverseDataset,
        include_variables: bool = True,
        files: list[str] | None = None,
        max_variables: int | None = None,
    ) -> CdifDiscoveryDataset:
        meta = dataset.build_metadata(include_variables=include_variables)
        model = self._converter.build_discovery(
            meta,
            include_variables=include_variables,
            files=files,
            max_variables=max_variables,
        )
        self.last_allocation_stats = dict(self._converter.last_allocation_stats or {})
        return model

    def build_data_description(
        self,
        dataset: DataverseDataset,
        include_stats: bool = True,
        include_codes: bool = False,
        max_codes: int = 20,
        files: list[str] | None = None,
        max_variables: int | None = None,
    ) -> CdifDataDescriptionDataset:
        meta = dataset.build_metadata(include_variables=True)
        model = self._converter.build_data_description(
            meta,
            include_stats=include_stats,
            include_codes=include_codes,
            max_codes=max_codes,
            files=files,
            max_variables=max_variables,
        )
        self.last_allocation_stats = dict(self._converter.last_allocation_stats or {})
        return model

    def build_combined(
        self,
        dataset: DataverseDataset,
        include_variables: bool = True,
        include_stats: bool = True,
        include_codes: bool = False,
        max_codes: int = 20,
        files: list[str] | None = None,
        max_variables: int | None = None,
    ) -> CdifDiscoveryDataset | CdifDataDescriptionDataset:
        meta = dataset.build_metadata(include_variables=include_variables)
        model = self._converter.build_combined(
            meta,
            include_variables=include_variables,
            include_stats=include_stats,
            include_codes=include_codes,
            max_codes=max_codes,
            files=files,
            max_variables=max_variables,
        )
        self.last_allocation_stats = dict(self._converter.last_allocation_stats or {})
        return model

    def build_from_search_result(self, item: dict[str, Any]) -> CdifDiscoveryDataset:
        """Map a single Dataverse ``/api/search`` item into a ``CdifDiscoveryDataset``."""
        inst = self.server.installation
        host = inst.clean_hostname
        pid = str(item.get("global_id") or item.get("identifier") or "")
        landing_page = str(item.get("url") or f"https://{host}/dataset.xhtml?persistentId={pid}")
        title = str(item.get("name") or pid or "Untitled Dataverse Dataset")
        description = str(item.get("description") or "") or None
        date_modified = str(item.get("updatedAt") or item.get("published_at") or datetime.now(UTC).isoformat())
        date_published = str(item["published_at"]) if item.get("published_at") else None

        cat_url = inst.url or f"https://{host}"
        cat_name = inst.name or host
        provider_org = typed_model(Organization(id=cat_url, name=cat_name, same_as=cat_url))

        publishers: list[Organization] = []
        if pub := item.get("publisher"):
            publishers.append(typed_model(Organization(name=str(pub))))
        else:
            publishers.append(provider_org)

        kw_items: list[str] = []
        for s in item.get("subjects") or []:
            kw_items.append(str(s))
        for k in item.get("keywords") or []:
            kw_items.append(str(k))

        downloads: list[DataDownload] = []
        if pid:
            downloads.append(
                typed_model(
                    DataDownload(
                        name=f"{title} (Dataverse JSON)",
                        content_url=f"https://{host}/api/datasets/:persistentId/?persistentId={pid}",
                        encoding_format=["application/json"],
                    )
                )
            )
            downloads.append(
                typed_model(
                    DataDownload(
                        name=f"{title} (DDI-Codebook XML)",
                        content_url=f"https://{host}/api/datasets/export/?exporter=ddi&persistentId={pid}",
                        encoding_format=["application/xml"],
                    )
                )
            )

        data_catalog = typed_model(DataCatalog(id=cat_url, name=cat_name, url=cat_url))
        subject_of = typed_model(
            CatalogRecord(
                id=f"{landing_page}#metadata",
                additional_type=[ObjectReference(id="dcat:CatalogRecord")],
                about=ObjectReference(id=landing_page),
                conforms_to=[
                    ObjectReference(id=CDIF_CORE_PROFILE_URI),
                    ObjectReference(id=CDIF_DISCOVERY_PROFILE_URI),
                ],
                included_in_data_catalog=[data_catalog],
                sd_date_published=date_modified,
            )
        )

        model = CdifDiscoveryDataset(
            id=landing_page,
            name=title,
            description=description,
            identifier=(
                typed_model(Identifier(property_id="dataverse:pid", value=pid, url=landing_page)) if pid else None
            ),
            date_modified=date_modified,
            date_published=date_published,
            conditions_of_access=f"Access governed by {cat_url}",
            url=landing_page,
            distribution=downloads or None,
            keywords=kw_items or None,
            publisher=publishers,
            provider=[provider_org],
            subject_of=subject_of,
            jsonld_context=CdifDiscoveryDataset.default_jsonld_context(),
        )
        model.validate_conformance(strict=True)
        return model

    def build_from_search_results(self, results_data: dict[str, Any]) -> list[CdifDiscoveryDataset]:
        """Map a Dataverse ``/api/search`` response dictionary into ``CdifDiscoveryDataset`` models."""
        data_block = results_data.get("data") if isinstance(results_data, dict) else None
        items = (
            data_block.get("items")
            if isinstance(data_block, dict)
            else (results_data.get("items") if isinstance(results_data, dict) else None)
        ) or []
        return [self.build_from_search_result(item) for item in items if isinstance(item, dict)]

    def to_jsonld(self, models: CdifBaseModel | Sequence[CdifBaseModel], indent: int = 2) -> str:
        return to_jsonld(models, indent=indent)

    def to_rdf_graph(self, models: CdifBaseModel | Sequence[CdifBaseModel]) -> Graph:
        return to_rdf_graph(models)

    def serialize(
        self, models: CdifBaseModel | Sequence[CdifBaseModel], flavor: str = "json-ld", indent: int = 2
    ) -> str:
        return serialize_cdif(models, flavor=flavor, indent=indent)
