"""DCAT generator for Dataverse repositories and datasets."""

from __future__ import annotations

from rdflib import Graph

from dartfx.crosswalk.writers import DdiCodebookDcatConverter
from dartfx.dcat import DcatProfile, resolve_dcat_profile

from .dataset import DataverseDataset
from .dataverse import DataverseServer


class DataverseDcatGenerator:
    """Generate W3C DCAT / DCAT-US / DCAT-AP / DCAT-AP HVD graphs for Dataverse catalogs and datasets."""

    def __init__(
        self,
        server: DataverseServer,
        datasets: list[DataverseDataset | str] | None = None,
        profile: DcatProfile | str = DcatProfile.AP_HVD,
    ) -> None:
        self.server = server
        self.profile = resolve_dcat_profile(profile)
        self.datasets: list[DataverseDataset] = []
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

    def get_graph(self, profile: DcatProfile | str | None = None) -> Graph:
        active = resolve_dcat_profile(profile) if profile is not None else self.profile
        converter = DdiCodebookDcatConverter(profile=active)
        inst = self.server.installation

        publishers: list[str] = []
        if inst.name:
            publishers.append(inst.name)
        elif inst.url:
            publishers.append(inst.url)

        spatial: list[str] = [inst.country] if inst.country else []
        sources = [ds.build_metadata(include_variables=False) for ds in self.datasets]
        return converter.build_graph(
            sources=sources,
            profile=active,
            catalog_uri=inst.url or f"https://{inst.clean_hostname}",
            catalog_title=inst.name or inst.clean_hostname,
            catalog_publishers=publishers,
            catalog_spatial=spatial,
        )
