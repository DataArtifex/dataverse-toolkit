# SPDX-FileCopyrightText: 2024-present kulnor <pascal@codata.org>
#
# SPDX-License-Identifier: MIT
from dotenv import find_dotenv, load_dotenv

from .cdif import DataverseCdifGenerator
from .dataset import DataverseDataset, normalize_persistent_id
from .dataverse import (
    COUNTRY_TO_ISO2,
    DATAVERSES_DIRECTORY_URLS,
    DataverseApiError,
    DataverseServer,
    SearchParameters,
    ServerInstallation,
    fetch_dataverse_installations,
    get_iso2_code,
    get_known_servers,
    matches_country,
)
from .dcat import DataverseDcatGenerator
from .dv_json import (
    dataverse_metadata_to_ir,
    extract_dataverse_json_metadata,
    is_dataverse_metadata_json,
    unwrap_dataverse_payload,
)
from .harvester import (
    ServerHarvester,
    analyze_harvest_errors,
    classify_harvest_error,
    fetch_active_datasets,
    fetch_server_stats,
    format_dataset_url,
    format_response_latency,
    format_version,
    resolve_server_token,
    save_server_token,
)

# Auto-load environment variables from .env file
load_dotenv(find_dotenv(usecwd=True))

__all__ = [
    "COUNTRY_TO_ISO2",
    "DATAVERSES_DIRECTORY_URLS",
    "DataverseApiError",
    "DataverseCdifGenerator",
    "DataverseDataset",
    "DataverseDcatGenerator",
    "DataverseServer",
    "SearchParameters",
    "ServerInstallation",
    "dataverse_metadata_to_ir",
    "extract_dataverse_json_metadata",
    "fetch_dataverse_installations",
    "get_iso2_code",
    "get_known_servers",
    "is_dataverse_metadata_json",
    "matches_country",
    "normalize_persistent_id",
    "unwrap_dataverse_payload",
    "ServerHarvester",
    "fetch_active_datasets",
    "fetch_server_stats",
    "format_dataset_url",
    "format_response_latency",
    "format_version",
    "resolve_server_token",
    "save_server_token",
    "classify_harvest_error",
    "analyze_harvest_errors",
]
