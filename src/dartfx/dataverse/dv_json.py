"""Parser for Dataverse Metadata JSON (Native API & ``dataverse_json`` export) -> CodebookMetadata & FairMetadataIR.

Scope: covers the core Dataverse metadata blocks (``citation``, ``geospatial``,
``socialscience``) plus dataset version access/rights and file listings.
Additional domain-specific blocks (biomedical, astrophysics, journal, etc.)
are intentionally excluded.
"""

from __future__ import annotations

import re
import urllib.parse
from typing import Any

from dartfx.crosswalk.ir.models import (
    AccessAndRightsFacet,
    Agent,
    AgentsFacet,
    BoundingBox,
    CodeCategory,
    CodeList,
    CoverageFacet,
    DescriptiveFacet,
    DistributionFile,
    DistributionsFacet,
    FairMetadataIR,
    FieldConstraints,
    IdentificationFacet,
    Identifier,
    MethodologyFacet,
    ProvenanceFacet,
    StructureFacet,
    TableStructure,
    VariableField,
    VariableStats,
)
from dartfx.crosswalk.ir.models import TemporalRange as IrTemporalRange
from dartfx.ddi.ddicodebook.extract import (
    CodebookMetadata,
    FileSummary,
    GeoBoundingBox,
    StudyAgent,
    StudyFunding,
    StudyIdentifier,
    StudyKeyword,
    StudyNation,
    TemporalRange,
)

_DOI_RE = re.compile(r"(?:https?://(?:dx\.)?doi\.org/|doi:\s*)(10\.\d{4,9}/[^\s]+)|^(10\.\d{4,9}/[^\s]+)$", re.I)


def _clean_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if value is None:
        return []
    return [value]


def _extract_doi(value: str | None) -> str | None:
    if not value:
        return None
    m = _DOI_RE.search(value.strip())
    if m:
        return m.group(1) or m.group(2)
    return None


def _has_metadata_blocks(obj: Any) -> bool:
    if not isinstance(obj, dict):
        return False
    mb = obj.get("metadataBlocks")
    if not isinstance(mb, dict):
        return False
    citation = mb.get("citation")
    return isinstance(citation, dict) and isinstance(citation.get("fields"), list)


def is_dataverse_metadata_json(payload: dict[str, Any]) -> bool:
    """Return True if ``payload`` resembles a Dataverse dataset JSON object.

    Recognizes:
    1. Native API envelope: ``{"status": "OK", "data": {"latestVersion": {"metadataBlocks": ...}}}``
       (or ``data.datasetVersion.metadataBlocks``).
    2. ``exporter=dataverse_json`` format: ``{"datasetVersion": {"metadataBlocks": ...}}``.
    3. Bare ``datasetVersion`` dict with ``metadataBlocks.citation.fields``.
    """
    if not isinstance(payload, dict):
        return False

    data_block = payload.get("data")
    if isinstance(data_block, dict):
        if _has_metadata_blocks(data_block.get("latestVersion")) or _has_metadata_blocks(
            data_block.get("datasetVersion")
        ):
            return True

    if _has_metadata_blocks(payload.get("datasetVersion")) or _has_metadata_blocks(payload.get("latestVersion")):
        return True

    return _has_metadata_blocks(payload)


def unwrap_dataverse_payload(payload: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return ``(dataset_root, dataset_version)`` normalizing Native API and export shapes."""
    if not isinstance(payload, dict):
        return {}, {}

    data_block = payload.get("data")
    if isinstance(data_block, dict) and (
        _has_metadata_blocks(data_block.get("latestVersion")) or _has_metadata_blocks(data_block.get("datasetVersion"))
    ):
        dv = data_block.get("latestVersion") or data_block.get("datasetVersion") or {}
        return data_block, dv

    if _has_metadata_blocks(payload.get("datasetVersion")):
        return payload, payload["datasetVersion"]

    if _has_metadata_blocks(payload.get("latestVersion")):
        return payload, payload["latestVersion"]

    if _has_metadata_blocks(payload):
        return payload, payload

    return payload, {}


def _fields_by_name(metadata_blocks: dict[str, Any], block_name: str) -> dict[str, dict[str, Any]]:
    """Index ``metadataBlocks[block_name].fields`` by ``typeName``."""
    block = _as_dict(metadata_blocks.get(block_name))
    fields = _as_list(block.get("fields"))
    out: dict[str, dict[str, Any]] = {}
    for entry in fields:
        if isinstance(entry, dict):
            name = _clean_str(entry.get("typeName"))
            if name:
                out[name] = entry
    return out


def _primitive_values(field_entry: dict[str, Any] | None) -> list[str]:
    if not field_entry:
        return []
    val = field_entry.get("value")
    if isinstance(val, list):
        return [s for item in val if (s := _clean_str(item))]
    s = _clean_str(val)
    return [s] if s else []


def _first_primitive(field_entry: dict[str, Any] | None) -> str | None:
    vals = _primitive_values(field_entry)
    return vals[0] if vals else None


def _compound_items(field_entry: dict[str, Any] | None) -> list[dict[str, dict[str, Any]]]:
    if not field_entry:
        return []
    val = field_entry.get("value")
    items = val if isinstance(val, list) else ([val] if isinstance(val, dict) else [])
    return [item for item in items if isinstance(item, dict)]


def _subfield_value(item: dict[str, Any], key: str) -> str | None:
    sub = item.get(key)
    if isinstance(sub, dict):
        return _clean_str(sub.get("value"))
    return _clean_str(sub)


def _derive_persistent_id(root: dict[str, Any], dv: dict[str, Any], explicit_pid: str | None) -> str | None:
    if explicit_pid:
        return explicit_pid
    for candidate in (
        root.get("persistentId"),
        dv.get("datasetPersistentId"),
        root.get("identifier"),
    ):
        # Avoid bare short identifiers without protocol unless nothing else exists
        if isinstance(candidate, str) and (":" in candidate):
            return candidate.strip()

    protocol = _clean_str(root.get("protocol"))
    authority = _clean_str(root.get("authority"))
    identifier = _clean_str(root.get("identifier"))
    if protocol and authority and identifier:
        return f"{protocol}:{authority}/{identifier}"
    if identifier:
        return identifier
    return None


def _parse_float(raw: str | None) -> float | None:
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def extract_dataverse_json_metadata(
    payload: dict[str, Any],
    *,
    host: str | None = None,
    persistent_id: str | None = None,
) -> CodebookMetadata:
    """Parse a Dataverse JSON payload (Native API or ``dataverse_json`` export) into ``CodebookMetadata``."""
    root, dv = unwrap_dataverse_payload(payload)
    blocks = _as_dict(dv.get("metadataBlocks"))

    citation = _fields_by_name(blocks, "citation")
    geospatial = _fields_by_name(blocks, "geospatial")
    social = _fields_by_name(blocks, "socialscience")

    pid = _derive_persistent_id(root, dv, persistent_id)
    doi = _extract_doi(pid) or _extract_doi(_clean_str(root.get("persistentUrl")))

    clean_host = host.replace("https://", "").replace("http://", "").strip("/") if host else None
    landing_page = _clean_str(root.get("persistentUrl"))
    if not landing_page and clean_host and pid:
        landing_page = f"https://{clean_host}/dataset.xhtml?persistentId={urllib.parse.quote(pid, safe=':/')}"

    meta = CodebookMetadata(id=pid or "dataset", doi=doi, landing_page=landing_page)

    # Identifiers
    if pid:
        meta.identifiers.append(StudyIdentifier(value=pid, agency="DOI" if doi else None, is_doi=bool(doi)))
    for item in _compound_items(citation.get("otherId")):
        oval = _subfield_value(item, "otherIdValue")
        oagency = _subfield_value(item, "otherIdAgency")
        if oval:
            is_d = bool(_extract_doi(oval))
            meta.identifiers.append(StudyIdentifier(value=oval, agency=oagency, is_doi=is_d))
            if is_d and not meta.doi:
                meta.doi = _extract_doi(oval)

    # Version
    ver_major = dv.get("versionNumber")
    ver_minor = dv.get("versionMinorNumber")
    if ver_major is not None:
        meta.version = f"{ver_major}.{ver_minor if ver_minor is not None else 0}"

    # Dates / Provenance
    meta.date_published = (
        _clean_str(root.get("publicationDate"))
        or _clean_str(dv.get("releaseTime"))
        or _first_primitive(citation.get("distributionDate"))
    )
    meta.date_created = _clean_str(dv.get("createTime")) or _first_primitive(citation.get("productionDate"))
    meta.date_modified = _clean_str(dv.get("lastUpdateTime")) or _clean_str(dv.get("releaseTime"))

    # Citation: Title & descriptions
    meta.title = _first_primitive(citation.get("title")) or pid
    meta.alternate_title = _first_primitive(citation.get("subtitle")) or _first_primitive(
        citation.get("alternativeTitle")
    )
    descriptions: list[str] = []
    for item in _compound_items(citation.get("dsDescription")):
        dval = _subfield_value(item, "dsDescriptionValue")
        if dval:
            descriptions.append(dval)
    if descriptions:
        meta.abstract = "\n\n".join(descriptions)

    # Citation: Languages
    langs = _primitive_values(citation.get("language"))
    if langs:
        meta.language = langs[0]

    # Citation: Authors
    for item in _compound_items(citation.get("author")):
        name = _subfield_value(item, "authorName")
        if not name:
            continue
        affil = _subfield_value(item, "authorAffiliation")
        id_scheme = _subfield_value(item, "authorIdentifierScheme")
        id_val = _subfield_value(item, "authorIdentifier")
        ror: str | None = None
        uri: str | None = None
        if id_val and id_scheme:
            low_scheme = id_scheme.lower()
            if "ror" in low_scheme:
                ror = id_val
            elif "orcid" in low_scheme:
                uri = id_val if id_val.startswith("http") else f"https://orcid.org/{id_val}"
            elif id_val.startswith(("http://", "https://")):
                uri = id_val
        meta.authors.append(StudyAgent(name=name, affiliation=affil, role="creator", ror=ror, uri=uri))

    # Citation: Contacts
    for item in _compound_items(citation.get("datasetContact")):
        name = _subfield_value(item, "datasetContactName")
        email = _subfield_value(item, "datasetContactEmail")
        affil = _subfield_value(item, "datasetContactAffiliation")
        if name or email:
            meta.contacts.append(StudyAgent(name=name or email or "", affiliation=affil, email=email, role="contact"))

    # Citation: Producers & Distributors
    for item in _compound_items(citation.get("producer")):
        name = _subfield_value(item, "producerName")
        if name:
            meta.producers.append(
                StudyAgent(
                    name=name,
                    affiliation=_subfield_value(item, "producerAffiliation"),
                    uri=_subfield_value(item, "producerURL"),
                    role="producer",
                )
            )
    for item in _compound_items(citation.get("distributor")):
        name = _subfield_value(item, "distributorName")
        if name:
            meta.distributors.append(
                StudyAgent(
                    name=name,
                    affiliation=_subfield_value(item, "distributorAffiliation"),
                    uri=_subfield_value(item, "distributorURL"),
                    role="distributor",
                )
            )

    # Citation: Funding / Grants
    for item in _compound_items(citation.get("grantNumber")):
        agency = _subfield_value(item, "grantNumberAgency")
        grant_id = _subfield_value(item, "grantNumberValue")
        if agency:
            meta.funders.append(StudyFunding(agency=agency, grant_number=grant_id, role="funder"))

    # Citation: Keywords & Subjects / Topics
    for item in _compound_items(citation.get("keyword")):
        kw = _subfield_value(item, "keywordValue")
        if kw:
            meta.keywords.append(StudyKeyword(value=kw, vocab=_subfield_value(item, "keywordVocabulary")))
    for subj in _primitive_values(citation.get("subject")):
        meta.topics.append(StudyKeyword(value=subj, vocab="Dataverse Subject"))
    for item in _compound_items(citation.get("topicClassification")):
        tv = _subfield_value(item, "topicClassValue")
        if tv:
            meta.topics.append(StudyKeyword(value=tv, vocab=_subfield_value(item, "topicClassVocab")))

    # Citation: Temporal coverage
    for item in _compound_items(citation.get("timePeriodCovered")):
        start = _subfield_value(item, "timePeriodCoveredStart")
        end = _subfield_value(item, "timePeriodCoveredEnd")
        if start or end:
            meta.temporal_coverage.append(TemporalRange(start=start, end=end, label="timePeriodCovered"))
    for item in _compound_items(citation.get("dateOfCollection")):
        start = _subfield_value(item, "dateOfCollectionStart")
        end = _subfield_value(item, "dateOfCollectionEnd")
        if start or end:
            meta.temporal_coverage.append(TemporalRange(start=start, end=end, label="dateOfCollection"))

    # Geospatial block
    seen_countries: set[str] = set()
    for item in _compound_items(geospatial.get("geographicCoverage")):
        country = _subfield_value(item, "country")
        if country and country not in seen_countries:
            seen_countries.add(country)
            meta.nations.append(StudyNation(name=country))
        parts = [
            p
            for p in (
                _subfield_value(item, "city"),
                _subfield_value(item, "state"),
                _subfield_value(item, "otherGeographicCoverage"),
            )
            if p
        ]
        if parts:
            meta.geog_cover.append(", ".join(parts))

    for item in _compound_items(geospatial.get("geographicBoundingBox")):
        west = _parse_float(_subfield_value(item, "westLongitude"))
        east = _parse_float(_subfield_value(item, "eastLongitude"))
        north = _parse_float(_subfield_value(item, "northLatitude"))
        south = _parse_float(_subfield_value(item, "southLatitude"))
        if west is not None and east is not None and north is not None and south is not None:
            meta.geo_bounding_boxes.append(GeoBoundingBox(west=west, east=east, south=south, north=north))

    # Socialscience block
    meta.analysis_units.extend(_primitive_values(social.get("unitOfAnalysis")))
    meta.universe.extend(_primitive_values(social.get("universe")))
    meta.sampling_procedure.extend(_primitive_values(social.get("samplingProcedure")))
    meta.collection_mode.extend(_primitive_values(social.get("collectionMode")))
    meta.weighting.extend(_primitive_values(social.get("weighting")))
    for collector in _primitive_values(social.get("dataCollector")):
        meta.data_collectors.append(StudyAgent(name=collector, role="dataCollector"))

    # Access & Rights / License
    lic = dv.get("license")
    if isinstance(lic, dict):
        meta.license = _clean_str(lic.get("name"))
        meta.license_url = _clean_str(lic.get("uri"))
    elif isinstance(lic, str):
        meta.license = _clean_str(lic)

    terms_of_use = _clean_str(dv.get("termsOfUse"))
    if terms_of_use:
        meta.access_conditions.append(terms_of_use)
    terms_of_access = _clean_str(dv.get("termsOfAccess"))
    if terms_of_access:
        meta.access_conditions.append(terms_of_access)
    restrictions = _clean_str(dv.get("restrictions"))
    if restrictions:
        meta.restrictions.append(restrictions)

    # Files
    for entry in _as_list(dv.get("files")):
        if not isinstance(entry, dict):
            continue
        df = _as_dict(entry.get("dataFile"))
        fid_raw = df.get("id")
        fname = _clean_str(df.get("filename")) or _clean_str(entry.get("label")) or str(fid_raw or "file")
        fid = str(fid_raw) if fid_raw is not None else fname
        download_url = (
            f"https://{clean_host}/api/access/datafile/{fid_raw}" if clean_host and fid_raw is not None else None
        )
        size_val = df.get("filesize")
        meta.files.append(
            FileSummary(
                id=fid,
                name=fname,
                description=_clean_str(df.get("description")) or _clean_str(entry.get("description")),
                media_type=_clean_str(df.get("contentType")),
                download_url=download_url,
                notes=[f"UNF: {df['UNF']}"] if df.get("UNF") else [],
                file_size=int(size_val) if isinstance(size_val, int) else None,
            )
        )

    return meta


def _map_ir_dtype(raw: str | None) -> Any:
    mapping = {
        "integer": "integer",
        "int": "integer",
        "number": "number",
        "numeric": "number",
        "float": "float",
        "decimal": "float",
        "boolean": "boolean",
        "bool": "boolean",
        "date": "date",
        "datetime": "datetime",
    }
    if not raw:
        return "string"
    return mapping.get(raw.strip().lower(), "string")


def _map_ir_measurement(raw: str | None) -> Any:
    if not raw:
        return None
    low = raw.strip().lower()
    if low in {"nominal", "ordinal", "interval", "ratio", "continuous", "discrete"}:
        return low
    return None


def dataverse_metadata_to_ir(
    meta: CodebookMetadata,
    *,
    source_spec: str = "dataverse",
    source_version: str = "6.0",
) -> FairMetadataIR:
    """Convert canonical ``CodebookMetadata`` extracted from Dataverse into ``FairMetadataIR``."""
    files = [
        DistributionFile(
            id=f.id,
            name=f.name or f.id,
            description=f.description,
            download_url=f.download_url,
            media_type=f.media_type,
            row_count=f.case_count,
            var_count=f.variable_count,
        )
        for f in meta.files
    ]
    tables = [TableStructure(id=f.id, name=f.name, description=f.description, file_id=f.id) for f in files]

    codelists: dict[str, CodeList] = {}
    variables: list[VariableField] = []
    for v in meta.variables:
        cl_id: str | None = None
        if v.categories:
            cl_id = f"cl_{v.id}"
            codelists[cl_id] = CodeList(
                id=cl_id,
                name=v.label or v.name,
                categories=[
                    CodeCategory(
                        value=str(c.value),
                        label=c.label,
                        is_missing=bool(c.is_missing),
                        frequency=int(c.frequency) if c.frequency is not None else None,
                    )
                    for c in v.categories
                ],
            )
        ss = v.summary_stats or {}
        min_v = ss.get("min")
        max_v = ss.get("max")
        mean_v = ss.get("mean")
        stdev_v = ss.get("stdev")
        valid_v = ss.get("vald") or ss.get("valid")
        missing_v = ss.get("invd") or ss.get("missing")

        v_stats = None
        if any(x is not None for x in (min_v, max_v, mean_v, stdev_v, valid_v, missing_v)):
            v_stats = VariableStats(
                min_val=min_v,
                max_val=max_v,
                mean=float(mean_v) if mean_v is not None else None,
                stdev=float(stdev_v) if stdev_v is not None else None,
                valid_count=int(valid_v) if valid_v is not None else None,
                missing_count=int(missing_v) if missing_v is not None else None,
            )
        v_constraints = None
        if min_v is not None or max_v is not None:
            v_constraints = FieldConstraints(minimum=min_v, maximum=max_v)

        variables.append(
            VariableField(
                id=v.id,
                name=v.name,
                label=v.label,
                description=v.description,
                file_id=v.file_ids[0] if v.file_ids else (files[0].id if files else None),
                data_type=_map_ir_dtype(v.data_type),
                measurement_level=_map_ir_measurement(v.interval),
                codelist_id=cl_id,
                stats=v_stats,
                constraints=v_constraints,
                question_text=v.question_text,
            )
        )

    publishers = [
        Agent(
            name=p.name,
            agent_type="organization",
            role=p.role or "publisher",
            ror=p.ror,
            url=p.uri or meta.catalog_url,
        )
        for p in (list(meta.distributors) + list(meta.producers))
        if p.name
    ]
    if not publishers and meta.provider_org and meta.provider_org.name:
        publishers.append(
            Agent(
                name=meta.provider_org.name,
                agent_type="organization",
                role="publisher",
                ror=meta.provider_org.ror,
                url=meta.provider_org.uri or meta.catalog_url,
            )
        )
    elif not publishers and meta.catalog_name:
        publishers.append(Agent(name=meta.catalog_name, agent_type="organization", url=meta.catalog_url))

    creators = [
        Agent(
            name=a.name,
            agent_type="organization" if a.affiliation else "unknown",
            role=a.role or "creator",
            affiliation=a.affiliation,
            ror=a.ror,
            email=a.email,
            url=a.uri,
        )
        for a in meta.authors
        if a.name
    ]
    funders = [
        Agent(name=f.agency, agent_type="organization", role=f.role or "funder") for f in meta.funders if f.agency
    ]
    contacts = [Agent(name=c.name, role=c.role or "contact", email=c.email, url=c.uri) for c in meta.contacts if c.name]

    raw_access_cond = "; ".join(meta.access_conditions) if meta.access_conditions else None
    inferred_license = meta.license_url or meta.license
    if not inferred_license and raw_access_cond and raw_access_cond.startswith(("http://", "https://")):
        inferred_license = raw_access_cond

    return FairMetadataIR(
        identification=IdentificationFacet(
            id=meta.id or "dataset",
            doi=meta.doi,
            identifiers=[
                Identifier(value=i.value, scheme=i.agency, is_doi=i.is_doi) for i in meta.identifiers if i.value
            ],
            version=meta.version,
            landing_page=meta.landing_page,
        ),
        descriptive=DescriptiveFacet(
            title=meta.title or meta.id or "dataset",
            alt_titles=[meta.alternate_title] if meta.alternate_title else [],
            abstract=meta.abstract,
            keywords=[k.value for k in meta.keywords if k.value],
            themes=[t.value for t in meta.topics if t.value],
            languages=[meta.language] if meta.language else [],
        ),
        agents=AgentsFacet(
            creators=creators,
            publishers=publishers,
            funders=funders,
            contact_points=contacts,
        ),
        coverage=CoverageFacet(
            temporal=[
                IrTemporalRange(start=t.start, end=t.end, description=t.label)
                for t in meta.temporal_coverage
                if t.start or t.end or t.label
            ],
            spatial_names=[n.name for n in meta.nations if n.name] + list(meta.geog_cover),
            spatial_codes=[n.abbr for n in meta.nations if n.abbr],
            bboxes=[
                BoundingBox(west=b.west, east=b.east, south=b.south, north=b.north) for b in meta.geo_bounding_boxes
            ],
            universe="; ".join(meta.universe) if meta.universe else None,
            unit_of_analysis="; ".join(meta.analysis_units) if meta.analysis_units else None,
        ),
        access_and_rights=AccessAndRightsFacet(
            license=inferred_license,
            license_name=meta.license,
            access_rights=("; ".join(meta.restrictions) if meta.restrictions else None) or meta.data_access_type,
            access_conditions=raw_access_cond,
            citation=meta.citation,
        ),
        distributions=DistributionsFacet(files=files),
        structure=StructureFacet(tables=tables, variables=variables),
        codelists=codelists,
        methodology=MethodologyFacet(
            sampling="; ".join(meta.sampling_procedure) if meta.sampling_procedure else None,
            collection_mode="; ".join(meta.collection_mode) if meta.collection_mode else None,
            weighting="; ".join(meta.weighting) if meta.weighting else None,
            data_collector=meta.data_collectors[0].name if meta.data_collectors else None,
        ),
        provenance=ProvenanceFacet(
            source_spec=source_spec,
            source_version=source_version,
            date_created=meta.date_created,
            date_modified=meta.date_modified,
            date_published=meta.date_published,
        ),
    )
