"""Offline unit tests for DataverseDataset, dv_json, crosswalk plugin, CDIF, and DCAT generators."""

from __future__ import annotations

from typing import Any

from dartfx.crosswalk import CrosswalkEngine
from dartfx.dataverse import (
    DataverseCdifGenerator,
    DataverseDataset,
    DataverseDcatGenerator,
    DataverseServer,
    dataverse_metadata_to_ir,
    extract_dataverse_json_metadata,
    get_known_servers,
    is_dataverse_metadata_json,
    normalize_persistent_id,
)
from dartfx.dataverse.crosswalk import DataverseCrosswalkReader, get_dataverse_mapping_path

SAMPLE_DATAVERSE_JSON: dict[str, Any] = {
    "status": "OK",
    "data": {
        "id": 12345,
        "identifier": "DVN/TEST01",
        "protocol": "doi",
        "authority": "10.7910",
        "persistentUrl": "https://doi.org/10.7910/DVN/TEST01",
        "publicationDate": "2024-06-15",
        "publisher": "Harvard Dataverse",
        "latestVersion": {
            "versionNumber": 1,
            "versionMinorNumber": 2,
            "datasetPersistentId": "doi:10.7910/DVN/TEST01",
            "createTime": "2024-05-01T10:00:00Z",
            "lastUpdateTime": "2024-06-20T12:00:00Z",
            "releaseTime": "2024-06-15T09:00:00Z",
            "license": {"name": "CC0 1.0", "uri": "http://creativecommons.org/publicdomain/zero/1.0"},
            "termsOfUse": "Public domain dedication.",
            "metadataBlocks": {
                "citation": {
                    "displayName": "Citation Metadata",
                    "fields": [
                        {"typeName": "title", "value": "Household Survey Pilot"},
                        {"typeName": "subtitle", "value": "Wave 1"},
                        {
                            "typeName": "dsDescription",
                            "value": [{"dsDescriptionValue": {"value": "Pilot household survey dataset."}}],
                        },
                        {
                            "typeName": "author",
                            "value": [
                                {
                                    "authorName": {"value": "Doe, Jane"},
                                    "authorAffiliation": {"value": "Example University"},
                                    "authorIdentifierScheme": {"value": "ORCID"},
                                    "authorIdentifier": {"value": "0000-0002-1825-0097"},
                                }
                            ],
                        },
                        {
                            "typeName": "datasetContact",
                            "value": [
                                {
                                    "datasetContactName": {"value": "Doe, Jane"},
                                    "datasetContactEmail": {"value": "jane.doe@example.edu"},
                                }
                            ],
                        },
                        {
                            "typeName": "producer",
                            "value": [{"producerName": {"value": "Survey Lab"}}],
                        },
                        {
                            "typeName": "grantNumber",
                            "value": [
                                {
                                    "grantNumberAgency": {"value": "NSF"},
                                    "grantNumberValue": {"value": "123456"},
                                }
                            ],
                        },
                        {
                            "typeName": "keyword",
                            "value": [{"keywordValue": {"value": "household"}}],
                        },
                        {"typeName": "subject", "value": ["Social Sciences"]},
                        {"typeName": "language", "value": ["English"]},
                        {
                            "typeName": "timePeriodCovered",
                            "value": [
                                {
                                    "timePeriodCoveredStart": {"value": "2023-01-01"},
                                    "timePeriodCoveredEnd": {"value": "2023-12-31"},
                                }
                            ],
                        },
                    ],
                },
                "geospatial": {
                    "displayName": "Geospatial Metadata",
                    "fields": [
                        {
                            "typeName": "geographicCoverage",
                            "value": [{"country": {"value": "United States"}, "state": {"value": "Massachusetts"}}],
                        },
                        {
                            "typeName": "geographicBoundingBox",
                            "value": [
                                {
                                    "westLongitude": {"value": "-73.5"},
                                    "eastLongitude": {"value": "-69.9"},
                                    "northLatitude": {"value": "42.9"},
                                    "southLatitude": {"value": "41.2"},
                                }
                            ],
                        },
                    ],
                },
                "socialscience": {
                    "displayName": "Social Science and Humanities Metadata",
                    "fields": [
                        {"typeName": "unitOfAnalysis", "value": ["Household"]},
                        {"typeName": "universe", "value": ["Adult residents"]},
                        {"typeName": "samplingProcedure", "value": "Stratified random sample"},
                        {"typeName": "collectionMode", "value": ["Web survey"]},
                    ],
                },
                "biomedical": {
                    "displayName": "Life Sciences Metadata",
                    "fields": [{"typeName": "studyDesignType", "value": ["Ignored domain block"]}],
                },
            },
            "files": [
                {
                    "label": "survey.tab",
                    "dataFile": {
                        "id": 999,
                        "filename": "survey.tab",
                        "contentType": "text/tab-separated-values",
                        "filesize": 2048,
                        "UNF": "UNF:6:abc123==",
                        "tabularIngest": True,
                    },
                }
            ],
        },
    },
}

SAMPLE_DDI_XML = """<?xml version="1.0" encoding="UTF-8"?>
<codeBook xmlns="ddi:codebook:2_5" version="2.5">
  <stdyDscr>
    <citation>
      <titlStmt>
        <titl>Household Survey Pilot</titl>
        <IDNo agency="DOI">doi:10.7910/DVN/TEST01</IDNo>
      </titlStmt>
    </citation>
  </stdyDscr>
  <fileDscr ID="f999">
    <fileTxt>
      <fileName>survey.tab</fileName>
      <dimensns>
        <caseQnty>100</caseQnty>
        <varQnty>2</varQnty>
      </dimensns>
    </fileTxt>
  </fileDscr>
  <dataDscr>
    <var ID="v1" name="hh_id" files="f999" intrvl="discrete">
      <labl>Household ID</labl>
      <varFormat type="numeric"/>
    </var>
    <var ID="v2" name="income" files="f999" intrvl="contin">
      <labl>Annual Income</labl>
      <sumStat type="min">1000</sumStat>
      <sumStat type="max">250000</sumStat>
      <varFormat type="numeric"/>
    </var>
  </dataDscr>
</codeBook>
"""


class _StubDataverseServer(DataverseServer):
    def __init__(self, server: str = "dataverse.harvard.edu", lookup_installation: bool = True) -> None:
        super().__init__(server=server, lookup_installation=lookup_installation)

    def get_dataset(self, identifier: str) -> Any:  # noqa: ARG002
        return SAMPLE_DATAVERSE_JSON

    def get_dataset_export(self, identifier: str, exporter: str) -> Any:  # noqa: ARG002
        if exporter == "ddi":
            return SAMPLE_DDI_XML
        if exporter == "croissant":
            return (
                '{"@context": {"@vocab": "https://schema.org/"}, '
                '"@type": "sc:Dataset", "name": "Household Survey Pilot"}'
            )
        if exporter == "schema.org":
            return '{"@context": "https://schema.org", "@type": "Dataset", "name": "Household Survey Pilot"}'
        return None


def test_known_servers_bundled() -> None:
    servers = get_known_servers()
    assert "dataverse.harvard.edu" in servers
    assert servers["dataverse.harvard.edu"].country_code == "US"


def test_normalize_persistent_id() -> None:
    assert normalize_persistent_id("https://doi.org/10.7910/DVN/TEST01") == "doi:10.7910/DVN/TEST01"
    assert normalize_persistent_id("doi:10.7910/DVN/TEST01") == "doi:10.7910/DVN/TEST01"
    assert normalize_persistent_id("https://hdl.handle.net/1902.1/12345") == "hdl:1902.1/12345"


def test_extract_dataverse_json_metadata_core_blocks() -> None:
    assert is_dataverse_metadata_json(SAMPLE_DATAVERSE_JSON)
    assert is_dataverse_metadata_json({"datasetVersion": SAMPLE_DATAVERSE_JSON["data"]["latestVersion"]})
    assert not is_dataverse_metadata_json({"foo": "bar"})

    meta = extract_dataverse_json_metadata(SAMPLE_DATAVERSE_JSON, host="dataverse.harvard.edu")
    assert meta.title == "Household Survey Pilot"
    assert meta.alternate_title == "Wave 1"
    assert meta.doi == "10.7910/DVN/TEST01"
    assert meta.version == "1.2"
    assert meta.authors[0].name == "Doe, Jane"
    assert meta.authors[0].uri == "https://orcid.org/0000-0002-1825-0097"
    assert meta.nations[0].name == "United States"
    assert len(meta.geo_bounding_boxes) == 1
    assert meta.analysis_units == ["Household"]
    assert meta.universe == ["Adult residents"]
    assert meta.license == "CC0 1.0"
    assert len(meta.files) == 1
    assert meta.files[0].id == "999"

    ir = dataverse_metadata_to_ir(meta)
    assert ir.identification.doi == "10.7910/DVN/TEST01"
    assert ir.descriptive.title == "Household Survey Pilot"
    assert ir.provenance.source_spec == "dataverse"


def test_crosswalk_reader_and_mapping_path() -> None:
    assert get_dataverse_mapping_path().is_file()
    reader = DataverseCrosswalkReader()
    assert reader.sniff(SAMPLE_DATAVERSE_JSON) == "dataverse@6.0"
    ir = reader.read(SAMPLE_DATAVERSE_JSON)
    assert ir.descriptive.title == "Household Survey Pilot"

    engine = CrosswalkEngine(load_plugins=True)
    assert "dataverse" in engine.list_readers()
    result = engine.convert(SAMPLE_DATAVERSE_JSON, source_spec="dataverse", target_spec="dcat:ap-hvd")
    assert result.output is not None


def test_dataset_generators_and_exports() -> None:
    server = _StubDataverseServer(server="dataverse.harvard.edu", lookup_installation=True)
    ds = DataverseDataset(server=server, persistent_id="doi:10.7910/DVN/TEST01")

    assert ds.has_tabular_files is True
    assert len(ds.variables) == 2

    dcat_graph = DataverseDcatGenerator(server=server, datasets=[ds], profile="ap-hvd").get_graph()
    assert len(dcat_graph) > 0

    cdif_gen = DataverseCdifGenerator(server=server)
    cdif_model = cdif_gen.build_discovery(ds)
    assert "Household Survey Pilot" in cdif_gen.serialize(cdif_model, flavor="json-ld")

    search_models = cdif_gen.build_from_search_results(
        {
            "status": "OK",
            "data": {
                "items": [
                    {
                        "name": "Search Hit",
                        "global_id": "doi:10.7910/DVN/SEARCH1",
                        "url": "https://dataverse.harvard.edu/dataset.xhtml?persistentId=doi:10.7910/DVN/SEARCH1",
                        "publisher": "Harvard Dataverse",
                        "subjects": ["Social Sciences"],
                    }
                ]
            },
        }
    )
    assert len(search_models) == 1

    croissant_cw = ds.get_croissant(source="crosswalk")
    assert "@context" in croissant_cw
    croissant_native = ds.get_croissant(source="native")
    assert croissant_native.get("name") == "Household Survey Pilot"

    ddi_xml = ds.get_ddi_codebook(source="xml")
    assert "<codeBook" in ddi_xml
    ddi_synth = ds.get_ddi_codebook(source="json")
    assert "<codeBook" in ddi_synth
    assert 'version="2.6"' in ddi_synth
    assert 'xmlns="ddi:codebook:2_6"' in ddi_synth

    ddi_synth_25 = ds.get_ddi_codebook(source="json", codebook_version="2.5", pretty=True)
    assert 'version="2.5"' in ddi_synth_25
    assert 'xmlns="ddi:codebook:2_5"' in ddi_synth_25

    md = ds.get_markdown()
    assert "Household Survey Pilot" in md
    snippet = ds.get_code("curl")
    assert "doi:10.7910/DVN/TEST01" in snippet
