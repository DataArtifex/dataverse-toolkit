from __future__ import annotations

import inspect
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Literal

import requests
import requests_cache
import yaml
from pydantic import BaseModel, ConfigDict, Field

from dartfx.utils.health import (
    ProbeCheck,
    ProbeLevel,
    ServerHealthReport,
    derive_status_from_checks,
)
from dartfx.utils.network import (
    HealthErrorCategory,
    TlsStatus,
    bypass_requests_cache,
    classify_availability,
    classify_exception,
    classify_ssl_error,
    diagnose_http_response,
    resolve_aia_intermediate_ca,
)

from .__about__ import __version__

# Raw Country Name to ISO 3166-1 Alpha-2 Code Crosswalk (Alphabetical)
COUNTRY_TO_ISO2: dict[str, str] = {
    "AFGHANISTAN": "AF",
    "ALBANIA": "AL",
    "ALGERIA": "DZ",
    "ANDORRA": "AD",
    "ANGOLA": "AO",
    "ARGENTINA": "AR",
    "ARMENIA": "AM",
    "AUSTRALIA": "AU",
    "AUSTRIA": "AT",
    "AZERBAIJAN": "AZ",
    "BAHAMAS": "BS",
    "BAHRAIN": "BH",
    "BANGLADESH": "BD",
    "BARBADOS": "BB",
    "BELARUS": "BY",
    "BELGIUM": "BE",
    "BELIZE": "BZ",
    "BENIN": "BJ",
    "BHUTAN": "BT",
    "BOLIVIA": "BO",
    "BOSNIA AND HERZEGOVINA": "BA",
    "BOTSWANA": "BW",
    "BRAZIL": "BR",
    "BRUNEI": "BN",
    "BULGARIA": "BG",
    "BURKINA FASO": "BF",
    "BURUNDI": "BI",
    "CABO VERDE": "CV",
    "CAMBODIA": "KH",
    "CAMEROON": "CM",
    "CANADA": "CA",
    "CAPE VERDE": "CV",
    "CENTRAL AFRICAN REPUBLIC": "CF",
    "CHAD": "TD",
    "CHILE": "CL",
    "CHINA": "CN",
    "COLOMBIA": "CO",
    "COMOROS": "KM",
    "CONGO": "CG",
    "COSTA RICA": "CR",
    "CROATIA": "HR",
    "CUBA": "CU",
    "CYPRUS": "CY",
    "CZECH REPUBLIC": "CZ",
    "CZECHIA": "CZ",
    "DEMOCRATIC REPUBLIC OF THE CONGO": "CD",
    "DENMARK": "DK",
    "DEUTSCHLAND": "DE",
    "DJIBOUTI": "DJ",
    "DOMINICA": "DM",
    "DOMINICAN REPUBLIC": "DO",
    "ECUADOR": "EC",
    "EGYPT": "EG",
    "EL SALVADOR": "SV",
    "EQUATORIAL GUINEA": "GQ",
    "ERITREA": "ER",
    "ESTONIA": "EE",
    "ESWATINI": "SZ",
    "ETHIOPIA": "ET",
    "FIJI": "FJ",
    "FINLAND": "FI",
    "FRANCE": "FR",
    "GABON": "GA",
    "GAMBIA": "GM",
    "GEORGIA": "GE",
    "GERMANY": "DE",
    "GHANA": "GH",
    "GREAT BRITAIN": "GB",
    "GREECE": "GR",
    "GRENADA": "GD",
    "GUATEMALA": "GT",
    "GUINEA": "GN",
    "GUINEA-BISSAU": "GW",
    "GUYANA": "GY",
    "HAITI": "HT",
    "HOLLAND": "NL",
    "HONDURAS": "HN",
    "HONG KONG": "HK",
    "HUNGARY": "HU",
    "ICELAND": "IS",
    "INDIA": "IN",
    "INDONESIA": "ID",
    "IRAN": "IR",
    "IRAQ": "IQ",
    "IRELAND": "IE",
    "ISRAEL": "IL",
    "ITALY": "IT",
    "IVORY COAST": "CI",
    "JAMAICA": "JM",
    "JAPAN": "JP",
    "JORDAN": "JO",
    "KAZAKHSTAN": "KZ",
    "KENYA": "KE",
    "KIRIBATI": "KI",
    "KOREA": "KR",
    "KUWAIT": "KW",
    "KYRGYZSTAN": "KG",
    "LAOS": "LA",
    "LATVIA": "LV",
    "LEBANON": "LB",
    "LESOTHO": "LS",
    "LIBERIA": "LR",
    "LIBYA": "LY",
    "LIECHTENSTEIN": "LI",
    "LITHUANIA": "LT",
    "LUXEMBOURG": "LU",
    "MADAGASCAR": "MG",
    "MALAWI": "MW",
    "MALAYSIA": "MY",
    "MALDIVES": "MV",
    "MALI": "ML",
    "MALTA": "MT",
    "MARSHALL ISLANDS": "MH",
    "MAURITANIA": "MR",
    "MAURITIUS": "MU",
    "MEXICO": "MX",
    "MICRONESIA": "FM",
    "MOLDOVA": "MD",
    "MONACO": "MC",
    "MONGOLIA": "MN",
    "MONTENEGRO": "ME",
    "MOROCCO": "MA",
    "MOZAMBIQUE": "MZ",
    "MYANMAR": "MM",
    "NAMIBIA": "NA",
    "NAURU": "NR",
    "NEPAL": "NP",
    "NETHERLANDS": "NL",
    "NEW ZEALAND": "NZ",
    "NICARAGUA": "NI",
    "NIGER": "NE",
    "NIGERIA": "NG",
    "NORTH KOREA": "KP",
    "NORTH MACEDONIA": "MK",
    "NORWAY": "NO",
    "OMAN": "OM",
    "PAKISTAN": "PK",
    "PALAU": "PW",
    "PALESTINE": "PS",
    "PANAMA": "PA",
    "PAPUA NEW GUINEA": "PG",
    "PARAGUAY": "PY",
    "PERU": "PE",
    "PHILIPPINES": "PH",
    "POLAND": "PL",
    "PORTUGAL": "PT",
    "QATAR": "QA",
    "ROMANIA": "RO",
    "RUSSIA": "RU",
    "RUSSIAN FEDERATION": "RU",
    "RWANDA": "RW",
    "SAINT KITTS AND NEVIS": "KN",
    "SAINT LUCIA": "LC",
    "SAINT VINCENT AND THE GRENADINES": "VC",
    "SAMOA": "WS",
    "SAN MARINO": "SM",
    "SAO TOME AND PRINCIPE": "ST",
    "SAUDI ARABIA": "SA",
    "SENEGAL": "SN",
    "SERBIA": "RS",
    "SEYCHELLES": "SC",
    "SIERRA LEONE": "SL",
    "SINGAPORE": "SG",
    "SLOVAKIA": "SK",
    "SLOVENIA": "SI",
    "SOLOMON ISLANDS": "SB",
    "SOMALIA": "SO",
    "SOUTH AFRICA": "ZA",
    "SOUTH KOREA": "KR",
    "SOUTH SUDAN": "SS",
    "SPAIN": "ES",
    "SRI LANKA": "LK",
    "SUDAN": "SD",
    "SURINAME": "SR",
    "SWEDEN": "SE",
    "SWITZERLAND": "CH",
    "SYRIA": "SY",
    "TAIWAN": "TW",
    "TAIWAN (ROC)": "TW",
    "TAJIKISTAN": "TJ",
    "TANZANIA": "TZ",
    "THAILAND": "TH",
    "TIMOR-LESTE": "TL",
    "TOGO": "TG",
    "TONGA": "TO",
    "TRINIDAD AND TOBAGO": "TT",
    "TUNISIA": "TN",
    "TURKEY": "TR",
    "TURKMENISTAN": "TM",
    "TUVALU": "TV",
    "TÜRKIYE": "TR",
    "UGANDA": "UG",
    "UK": "GB",
    "UKRAINE": "UA",
    "UNITED ARAB EMIRATES": "AE",
    "UNITED KINGDOM": "GB",
    "UNITED STATES": "US",
    "UNITED STATES OF AMERICA": "US",
    "URUGUAY": "UY",
    "USA": "US",
    "UZBEKISTAN": "UZ",
    "VANUATU": "VU",
    "VATICAN CITY": "VA",
    "VENEZUELA": "VE",
    "VIETNAM": "VN",
    "YEMEN": "YE",
    "ZAMBIA": "ZM",
    "ZIMBABWE": "ZW",
}


def get_iso2_code(raw_country: str, existing_code: str = "") -> str:
    """Resolve raw country string to 2-letter ISO 3166-1 Alpha-2 code."""
    if existing_code and len(existing_code.strip()) == 2:
        return existing_code.strip().upper()

    clean_country = raw_country.strip().upper()
    if clean_country in COUNTRY_TO_ISO2:
        return COUNTRY_TO_ISO2[clean_country]

    if len(clean_country) == 2:
        return clean_country

    return ""


def matches_country(target_filter: str, raw_country: str, existing_code: str = "") -> bool:
    """Check if user filter matches 2-letter ISO country code or raw country name."""
    tf = target_filter.strip().upper()
    server_iso2 = get_iso2_code(raw_country, existing_code)

    # 1. If target filter is a 2-letter code, strictly match server ISO2 code only (do not substring match names)
    if len(tf) == 2:
        return tf == server_iso2

    # 2. Compare target filter resolved ISO2 vs server ISO2
    filter_iso2 = COUNTRY_TO_ISO2.get(tf)
    if filter_iso2 and server_iso2 and filter_iso2 == server_iso2:
        return True

    # 3. Fallback substring matching on raw country string ONLY for filters longer than 2 characters
    tf_low = target_filter.strip().lower()
    if len(tf_low) > 2 and tf_low in raw_country.lower():
        return True

    return False


DATAVERSES_DIRECTORY_URLS: list[str] = [
    "https://raw.githubusercontent.com/IQSS/dataverse-installations/refs/heads/main/data/data.json",
]

_BUNDLED_SERVERS_PATH = Path(__file__).parent / "data" / "servers.yaml"
_KNOWN_SERVERS_CACHE: dict[str, ServerInstallation] | None = None


def get_known_servers() -> dict[str, ServerInstallation]:
    """Load the bundled static snapshot of known public Dataverse installations."""
    global _KNOWN_SERVERS_CACHE
    if _KNOWN_SERVERS_CACHE is not None:
        return dict(_KNOWN_SERVERS_CACHE)

    servers: dict[str, ServerInstallation] = {}
    if _BUNDLED_SERVERS_PATH.is_file():
        try:
            raw = yaml.safe_load(_BUNDLED_SERVERS_PATH.read_text(encoding="utf-8")) or {}
            entries = raw.get("servers", {}) if isinstance(raw, dict) else {}
            if isinstance(entries, dict):
                for host, data in entries.items():
                    if not isinstance(data, dict):
                        continue
                    clean_host = str(host).replace("https://", "").replace("http://", "").strip("/")
                    servers[clean_host] = ServerInstallation(hostname=clean_host, **data)
        except Exception as err:
            logging.warning("Failed to load bundled Dataverse servers registry: %s", err)

    _KNOWN_SERVERS_CACHE = servers
    return dict(servers)


class ServerInstallation(BaseModel):
    """Represents a dataverse installation.
    Based on the content of the data.json file in the dataverse-installations
    repository at https://github.com/IQSS/dataverse-installations
    """

    model_config = ConfigDict(extra="ignore")

    name: str | None = None
    description: str | None = None
    lat: float | None = None
    lng: float | None = None
    hostname: str | None = None
    metrics: bool | None = False
    launch_year: str | None = None
    country: str | None = None
    country_code: str | None = None
    continent: str | None = None
    harvesting_sets: list[str] | None = None
    core_trust_seals: list[str] | None = None
    gdcc_member: bool | None = None
    doi_authority: str | None = None
    board: str | None = None
    contact_email: str | None = None
    about_url: str | None = None
    dv_hub_id: str | None = None

    def model_post_init(self, __context: Any) -> None:
        """Derive country_code and clean hostname if not provided."""
        if not self.country_code and self.country:
            self.country_code = get_iso2_code(self.country)
        if self.hostname:
            self.hostname = self.hostname.replace("https://", "").replace("http://", "").strip("/")

    @property
    def clean_hostname(self) -> str:
        """Return cleaned hostname without protocol or trailing slash."""
        if not self.hostname:
            return ""
        return self.hostname.replace("https://", "").replace("http://", "").strip("/")

    @property
    def url(self) -> str:
        """Return HTTPS URL for the installation."""
        if not self.hostname:
            return ""
        return f"https://{self.clean_hostname}"


def fetch_dataverse_installations(
    target_server: str | None = None,
    country: str | None = None,
    timeout: float = 10.0,
    urls: list[str] | None = None,
    fallback_unlisted: bool = False,
) -> list[ServerInstallation]:
    """Returns a list of dataverse installations from remote registry endpoints.

    Supports optional filtering by server hostname or country (ISO-2 code or country name).
    If fallback_unlisted is True and a specific target_server is requested but not found in the
    registry, a fallback ServerInstallation is synthesized to support private/unlisted servers.
    """
    directory_urls = urls or DATAVERSES_DIRECTORY_URLS
    raw_list: list[dict[str, Any]] = []

    for url in directory_urls:
        if not url:
            continue
        try:
            resp = requests.get(url, timeout=timeout)
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, dict) and "installations" in data:
                    raw_list = data["installations"]
                    break
                elif isinstance(data, list):
                    raw_list = data
                    break
        except Exception:
            continue

    clean_target = (
        target_server.replace("https://", "").replace("http://", "").strip("/")
        if target_server and target_server.upper() != "ALL"
        else None
    )

    servers: list[ServerInstallation] = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        inst = ServerInstallation(**item)
        if not inst.hostname:
            continue

        # Target server filter
        if clean_target and inst.clean_hostname.lower() != clean_target.lower():
            continue

        # Country filter
        if country:
            if not matches_country(country, inst.country or "", inst.country_code or ""):
                continue

        servers.append(inst)

    # Fallback if specific target server was not found in registry
    if clean_target and not servers and fallback_unlisted:
        servers.append(
            ServerInstallation(
                hostname=clean_target,
                name=clean_target,
                country="Target Server",
                country_code="-",
            )
        )

    return servers


class DataverseApiError(Exception):
    """Custom exception for Dataverse API errors."""

    def __init__(
        self,
        message: str,
        url: str,
        status_code: int | None = None,
        response: requests.Response | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.url = url
        self.status_code = status_code
        self.response = response

    def __str__(self) -> str:
        base_message = f"{self.message}"
        base_message += f"; URL: {self.url}"
        if self.status_code is not None:
            base_message += f"; Status Code: {self.status_code}"
        return base_message


class SearchParameters(BaseModel):
    """Represents the parameters that can be passed to the search endpoint.
    See https://guides.dataverse.org/en/latest/api/search.html
    """

    q: str = Field(
        default="*",
        description=(
            "The search term or terms. Using “title:data” will search only the “title” field. "
            "“*” can be used as a wildcard either alone or adjacent to a term (i.e. “bird*”)."
        ),
    )
    type: Literal["dataverse", "dataset", "file"] | list[Literal["dataverse", "dataset", "file"]] | None = Field(
        default=None,
        description=(
            "Can be either “dataverse”, “dataset”, or “file”. "
            "Multiple “type” parameters can be used to include multiple types"
        ),
    )
    subtree: str | None = Field(
        default=None,
        description=(
            "The identifier of the Dataverse collection to which the search should be narrowed. "
            "The subtree of this Dataverse collection and all its children will be searched. "
            "Multiple “subtree” parameters can be used to include multiple Dataverse collections."
        ),
    )
    sort: Literal["name", "date"] | None = Field(
        default=None, description="The sort field. Supported values include “name” and “date”."
    )
    order: Literal["asc", "desc"] | None = Field(
        default=None, description="The order in which to sort. Can either be “asc” or “desc”"
    )
    per_page: int | None = Field(
        default=None,
        ge=1,
        le=1000,
        description="The number of results to return per request. The default is 10. The max is 1000.",
    )
    start: int | None = Field(default=None, description="A cursor for paging through search results.")
    show_relevance: bool | None = Field(
        default=None,
        description="Whether or not to show details of which fields were matched by the query. False by default.",
    )
    show_facets: bool | None = Field(
        default=None,
        description="Whether or not to show facets that can be operated on by the “fq” parameter. False by default.",
    )
    fq: list[str] | None = Field(
        default=None, description="A filter query on the search term. Multiple “fq” parameters can be used."
    )
    show_entity_ids: bool | None = Field(
        default=None, description="Whether or not to show the database IDs of the search results (for developer use)."
    )
    geo_point: str | None = Field(
        default=None,
        description="Latitude and longitude in the form geo_point=42.3,-71.1. You must supply geo_radius as well.",
    )
    geo_radius: str | None = Field(
        default=None,
        description=(
            "Radial distance in kilometers from geo_point (which must be supplied as well) such as geo_radius=1.5."
        ),
    )
    metadata_fields: list[str] | None = Field(
        default=None,
        description=(
            "Includes the requested fields for each dataset in the response. "
            "Multiple “metadata_fields” parameters can be used to include several fields."
        ),
    )


def _get_caller_name() -> str:
    """Returns the name of the function that called the current function."""
    frame = inspect.currentframe()
    if frame is None:
        return "<unknown>"
    try:
        caller_frame = frame.f_back.f_back if frame.f_back else None  # f_back of the current frame's caller
        return caller_frame.f_code.co_name if caller_frame else "<unknown>"
    finally:
        # Clean up to avoid reference cycles
        del frame


class DataverseServer(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    installation: ServerInstallation
    api_key: str | None = None
    on_api_error: Literal["raise", "none"] = "raise"
    on_api_success_return: Literal["json", "text", "response"] = "json"
    session: requests.Session | requests_cache.CachedSession = Field(
        default_factory=lambda: requests_cache.CachedSession(backend="memory", cache_name="dataverse")
    )
    user_agent: str = Field(default=f"dartfx-dataverse/{__version__}")
    ssl_verify: bool | str = True

    def __init__(
        self,
        server: str | ServerInstallation | None = None,  # hostname or ServerInstallation
        api_key: str | None = None,
        on_api_error: Literal["raise", "none"] = "raise",
        on_api_success_return: Literal["json", "text", "response"] = "json",
        session: requests.Session | requests_cache.CachedSession | None = None,
        lookup_installation: bool = True,
        use_global_cache: bool = False,
        **kwargs: Any,
    ) -> None:
        if server is None:
            server = (
                os.environ.get("DATAVERSE_SERVER") or os.environ.get("DATAVERSE_HOSTNAME") or "dataverse.harvard.edu"
            )

        explicit_api_key = api_key is not None
        if api_key is None:
            api_key = os.environ.get("DARTFX_DATAVERSE_API_KEY") or os.environ.get("DATAVERSE_API_KEY")

        # server
        if isinstance(server, str):
            # convert hostname to a ServerInstallation
            clean_host = server.replace("https://", "").replace("http://", "").strip("/")
            server_inst = ServerInstallation(hostname=clean_host)
            if lookup_installation:
                known = get_known_servers()
                matched = next((v for k, v in known.items() if k.lower() == clean_host.lower()), None)
                if matched is not None:
                    server_inst = matched
                else:
                    for inst in fetch_dataverse_installations(target_server=clean_host, fallback_unlisted=False):
                        if inst.clean_hostname.lower() == clean_host.lower() or (
                            inst.hostname and inst.hostname.lower() == clean_host.lower()
                        ):
                            server_inst = inst
                            break
        else:
            server_inst = server

        if not isinstance(server_inst, ServerInstallation):
            raise TypeError("server must be either a hostname or a ServerInstallation")

        if server_inst.hostname and server_inst.hostname.startswith("https://"):
            server_inst.hostname = server_inst.hostname[8:]

        # Create session if not provided.
        # Never share a cached session when an explicit per-request api_key is supplied.
        if session is None:
            if explicit_api_key and api_key:
                session = requests.Session()
            elif use_global_cache:
                session = requests_cache.CachedSession(backend="memory", cache_name="dataverse")
            else:
                session = requests_cache.CachedSession(backend="memory", cache_name="dataverse")

        ssl_verify_arg = kwargs.pop("ssl_verify", True)
        if ssl_verify_arg is True and server_inst.clean_hostname:
            from .harvester import get_ca_bundle_for_host

            cached_bundle = get_ca_bundle_for_host(server_inst.clean_hostname)
            if cached_bundle:
                ssl_verify_arg = cached_bundle

        super().__init__(
            installation=server_inst,
            api_key=api_key,
            on_api_error=on_api_error,
            on_api_success_return=on_api_success_return,
            session=session,
            ssl_verify=ssl_verify_arg,
            **kwargs,
        )

    #
    # API REQUESTS
    #
    def request(
        self,
        method: str,
        path: str,
        description: str | None = None,
        headers: dict[str, str] | None = None,
        success: int = 200,
        return_type: str | None = None,
        **kwargs: Any,
    ) -> Any:
        """Call the API."""
        # prepare headers
        default_headers = {"Content-Type": "application/json", "User-Agent": self.user_agent}
        if self.api_key:
            default_headers["X-Dataverse-key"] = self.api_key
        if headers is None:
            headers = {}
        headers = default_headers | headers
        # call the API
        url = f"https://{self.installation.hostname}/api/{path}"
        try:
            response = self.session.request(method, url, headers=headers, verify=self.ssl_verify, **kwargs)
        except requests.exceptions.SSLError as ssl_err:
            if "unable to get local issuer certificate" in str(ssl_err) or "incomplete chain" in str(ssl_err).lower():
                try:
                    from .harvester import resolve_aia_intermediate_ca

                    bundle = resolve_aia_intermediate_ca(self.installation.clean_hostname)
                    if bundle:
                        self.ssl_verify = str(bundle)
                        response = self.session.request(method, url, headers=headers, verify=self.ssl_verify, **kwargs)
                    else:
                        raise ssl_err
                except Exception:
                    raise ssl_err from None
            else:
                raise

        # Check if response triggered WAF or bot protection challenge (e.g. Anubis / Cloudflare)
        from .harvester import DEFAULT_BROWSER_USER_AGENT, is_waf_or_bot_challenge_response

        resp_text = response.text if response.status_code in (200, 202, 403, 429) else ""
        if is_waf_or_bot_challenge_response(response.status_code, resp_text, response.headers):
            current_ua = headers.get("User-Agent", "")
            alt_ua = (
                self.user_agent
                if current_ua == DEFAULT_BROWSER_USER_AGENT or current_ua.startswith("Mozilla/")
                else DEFAULT_BROWSER_USER_AGENT
            )
            alt_headers = dict(headers)
            alt_headers["User-Agent"] = alt_ua
            try:
                alt_resp = self.session.request(method, url, headers=alt_headers, verify=self.ssl_verify, **kwargs)
                alt_text = alt_resp.text if alt_resp.status_code in (200, 202, 403, 429) else ""
                if not is_waf_or_bot_challenge_response(alt_resp.status_code, alt_text, alt_resp.headers):
                    response = alt_resp
                    self.user_agent = alt_ua
            except Exception:
                pass
        # handle response
        actual_return_type = return_type or self.on_api_success_return
        if response.status_code == success:
            if actual_return_type == "json":
                try:
                    return response.json()
                except json.JSONDecodeError as e:
                    message = f"{description} -- JSONDecodeError: {e.msg}"
                    logging.error(message)
                    if self.on_api_error != "none":
                        raise DataverseApiError(message, path, response.status_code, response) from e
                    return None
            elif actual_return_type == "text":
                return response.text
            return response
        logging.error(f"{description} -- {response.status_code}")
        logging.error(response.text)
        if self.on_api_error != "none":
            raise DataverseApiError(description or "Dataverse API Error", path, response.status_code, response)
        return None

    def get_request(
        self,
        path: str,
        description: str | None = None,
        headers: dict[str, str] | None = None,
        success: int = 200,
        return_type: str | None = None,
        **kwargs: Any,
    ) -> Any:
        """Call the API using the GET method."""
        if headers is None:
            headers = {}
        if not description:
            description = _get_caller_name()
        return self.request(
            "get", path, description, headers=headers, success=success, return_type=return_type, **kwargs
        )

    def post_request(
        self,
        path: str,
        description: str | None = None,
        headers: dict[str, str] | None = None,
        success: int = 200,
        **kwargs: Any,
    ) -> Any:
        """Call the API using the POST method."""
        if headers is None:
            headers = {}
        if not description:
            description = _get_caller_name()
        return self.request("post", path, description, headers=headers, success=success, **kwargs)

    #
    # INFO
    #
    def get_info_api_terms(self) -> Any:
        """Get API Terms of Use.

        The response contains the text value inserted as API Terms of use
        which uses the database setting :ApiTermsOfUse:.
        """
        return self.get_request("info/apiTermsOfUse")

    def get_info_export_formats(self) -> Any:
        """Get the available export formats, including custom formats.
        Introduced in version 6.5
        """
        return self.get_request("info/exportFormats")

    def get_info_server(self) -> Any:
        """Get the server name.

        This is useful when a Dataverse installation is composed of multiple app
        servers behind a load balancer.
        """
        return self.get_request("info/server")

    def get_server_info(self) -> Any:
        """Alias for get_info_server."""
        return self.get_info_server()

    def get_info_version(self) -> Any:
        """Get the Dataverse installation version. The response contains the version and build numbers:."""
        return self.get_request("info/version")

    def get_info_zip_download_limit(self) -> Any:
        """Get the configured zip file download limit. The response contains the long value of the limit in bytes."""
        return self.get_request("info/zipDownloadLimit")

    #
    # METADATA BLOCKS
    #

    def get_metadatablocks(self) -> Any:
        """Lists brief info about all metadata blocks registered in the system."""
        return self.get_request("metadatablocks")

    def get_metadatablock(self, identifier: str) -> Any:
        """Return data about the block whose identifier is passed, including
        allowed controlled vocabulary values. identifier can either be the
        block’s database id, or its name (i.e. “citation”).
        """
        return self.get_request(f"metadatablocks/{identifier}")

    #
    # DATAVERSES (COLLECTIONS)
    #

    def get_dataverse(self, alias: str = ":root") -> Any:
        """Get metadata for a Dataverse collection by alias (default ':root')."""
        return self.get_request(f"dataverses/{alias}")

    def get_dataverse_contents(self, alias: str = ":root") -> Any:
        """List contents (sub-dataverses and datasets) of a Dataverse collection by alias."""
        return self.get_request(f"dataverses/{alias}/contents")

    #
    # DATASETS
    #

    def get_dataset(self, identifier: str) -> Any:
        """Get information about a specific dataset by its persistent identifier.

        Args:
            identifier: Persistent identifier (e.g., "doi:10.5683/SP3/FNS9EF")
        """
        return self.get_request("datasets/:persistentId/", params={"persistentId": identifier})

    def get_dataset_export(self, identifier: str, exporter: str) -> Any:
        """Get a dataset in a specific export format.

        Args:
            identifier: Persistent identifier (e.g., "doi:10.5683/SP3/FNS9EF")
            exporter: Name of the exporter (e.g., "ddi", "oai_dc", "schema.org")
        """
        return self.get_request(
            "datasets/export/", params={"exporter": exporter, "persistentId": identifier}, return_type="text"
        )

    #
    # SEARCH
    #

    def search_simple(self, q: str, **kwargs: Any) -> Any:
        """Search for dataverses, datasets, and files using a simple query string.

        Args:
            q: The search query string.
            **kwargs: Additional search parameters (type, sort, order, per_page, start, etc.)
        """
        params = SearchParameters(q=q, **kwargs)
        return self.search(params)

    def search(self, parameters: SearchParameters) -> Any:
        """Search for dataverses, datasets, and files.

        References:
        - https://guides.dataverse.org/en/latest/api/search.html
        - https://github.com/IQSS/dataverse/issues/2558

        """
        return self.get_request("search", description="Search", params=parameters.model_dump(exclude_none=True))

    def check_health(self, level: ProbeLevel = "health", timeout: float = 10.0) -> ServerHealthReport:
        """Probe this Dataverse server and return a harmonized :class:`ServerHealthReport`.

        Uses ``bypass_requests_cache()`` so probes always hit the live upstream server.
        """
        clean_host = self.installation.clean_hostname or self.installation.hostname or ""
        base_url = f"https://{self.installation.hostname}".rstrip("/")
        req_headers: dict[str, str] = {"User-Agent": self.user_agent, "Accept": "application/json"}
        if self.api_key:
            req_headers["X-Dataverse-key"] = self.api_key

        checks: dict[str, ProbeCheck] = {}
        extended: dict[str, Any] = {
            "build": None,
            "server_name": None,
            "export_formats": None,
            "waf_detected": False,
        }

        reachable = False
        tls_valid: bool | None = None
        tls_status: TlsStatus = "unknown"
        tls_error: str | None = None
        requires_auth = False
        blocking_provider: str | None = None
        error_category: HealthErrorCategory | None = None
        error: str | None = None
        http_status: int | None = None
        latency_ms: float | None = None
        software_version: str | None = None
        dataset_count: int | None = None
        verify_opt: bool | str = self.ssl_verify

        version_url = f"{base_url}/api/info/version"
        search_url = f"{base_url}/api/search?q=*&type=dataset&per_page=1"
        server_info_url = f"{base_url}/api/info/server"
        export_formats_url = f"{base_url}/api/info/exportFormats"

        with bypass_requests_cache():
            t0 = time.perf_counter()
            try:
                try:
                    v_resp = requests.get(version_url, headers=req_headers, timeout=timeout, verify=verify_opt)
                    tls_valid = True
                    tls_status = "valid"
                except Exception as ssl_exc:
                    _, msg, is_ssl = classify_exception(ssl_exc)
                    if is_ssl and self.ssl_verify and classify_ssl_error(ssl_exc) == "incomplete_chain":
                        bundle = resolve_aia_intermediate_ca(clean_host, timeout=min(5.0, timeout))
                        if bundle is not None:
                            verify_opt = str(bundle)
                            v_resp = requests.get(version_url, headers=req_headers, timeout=timeout, verify=verify_opt)
                            tls_valid = True
                            tls_status = "repaired_aia"
                            tls_error = msg
                            extended["aia_repaired"] = True
                            checks["tls"] = ProbeCheck(
                                status="warn",
                                endpoint=base_url,
                                message="Incomplete TLS chain repaired via AIA intermediate CA",
                            )
                        else:
                            raise
                    else:
                        raise

                latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                http_status = v_resp.status_code
                reachable = True
                body = v_resp.text or ""
                final_url = str(getattr(v_resp, "url", version_url))
                v_headers = getattr(v_resp, "headers", None) or {}
                diag = diagnose_http_response(clean_host, v_resp.status_code, v_headers, body, final_url=final_url)

                if diag is not None:
                    error_category = diag.error_category
                    blocking_provider = diag.blocking_provider
                    error = diag.message
                    if diag.error_category in ("cloudflare_challenge", "waf_blocked"):
                        extended["waf_detected"] = True
                    if diag.error_category == "auth_required":
                        requires_auth = True
                    checks["version"] = ProbeCheck(
                        status="warn" if diag.error_category == "auth_required" else "fail",
                        endpoint=version_url,
                        http_status=v_resp.status_code,
                        latency_ms=latency_ms,
                        message=error,
                    )
                elif v_resp.status_code == 200:
                    try:
                        v_data = v_resp.json()
                    except Exception:
                        error_category = "invalid_response"
                        error = "Version endpoint did not return valid JSON"
                        checks["version"] = ProbeCheck(
                            status="fail",
                            endpoint=version_url,
                            http_status=200,
                            latency_ms=latency_ms,
                            message=error,
                        )
                    else:
                        if isinstance(v_data, dict) and v_data.get("status") == "OK":
                            payload = v_data.get("data") or {}
                            if isinstance(payload, dict):
                                software_version = payload.get("version")
                                extended["build"] = payload.get("build")
                            checks["version"] = ProbeCheck(
                                status="pass",
                                endpoint=version_url,
                                http_status=200,
                                latency_ms=latency_ms,
                                observed_value=software_version,
                            )
                        else:
                            error_category = "invalid_response"
                            error = "Unexpected response from /api/info/version"
                            checks["version"] = ProbeCheck(
                                status="fail",
                                endpoint=version_url,
                                http_status=200,
                                latency_ms=latency_ms,
                                message=error,
                            )
                else:
                    error_category = "http_error"
                    error = f"HTTP {v_resp.status_code} from /api/info/version"
                    checks["version"] = ProbeCheck(
                        status="fail",
                        endpoint=version_url,
                        http_status=v_resp.status_code,
                        latency_ms=latency_ms,
                        message=error,
                    )
            except Exception as exc:
                latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                cat, msg, is_ssl = classify_exception(exc)
                error_category = cat
                error = msg
                if is_ssl:
                    tls_valid = False
                    tls_status = classify_ssl_error(exc)
                    tls_error = msg
                checks["version"] = ProbeCheck(
                    status="fail",
                    endpoint=version_url,
                    latency_ms=latency_ms,
                    message=msg,
                )

            if level in ("health", "status") and reachable and error_category in (None, "auth_required"):
                t_s = time.perf_counter()
                try:
                    s_resp = requests.get(search_url, headers=req_headers, timeout=timeout, verify=verify_opt)
                    s_lat = round((time.perf_counter() - t_s) * 1000.0, 2)
                    s_body = s_resp.text or ""
                    s_headers = getattr(s_resp, "headers", None) or {}
                    s_diag = diagnose_http_response(
                        clean_host,
                        s_resp.status_code,
                        s_headers,
                        s_body,
                        final_url=str(getattr(s_resp, "url", search_url)),
                    )
                    if s_diag is not None:
                        if s_diag.error_category in ("cloudflare_challenge", "waf_blocked", "geo_ip_blocked"):
                            if s_diag.error_category in ("cloudflare_challenge", "waf_blocked"):
                                extended["waf_detected"] = True
                            error_category = s_diag.error_category
                            blocking_provider = s_diag.blocking_provider
                            error = s_diag.message
                            checks["search"] = ProbeCheck(
                                status="fail",
                                endpoint=search_url,
                                http_status=s_resp.status_code,
                                latency_ms=s_lat,
                                message=error,
                            )
                        elif s_diag.error_category == "auth_required":
                            requires_auth = True
                            error_category = error_category or "auth_required"
                            error = error or s_diag.message
                            checks["search"] = ProbeCheck(
                                status="warn",
                                endpoint=search_url,
                                http_status=s_resp.status_code,
                                latency_ms=s_lat,
                                message=f"HTTP {s_resp.status_code} requires API token",
                            )
                        else:
                            checks["search"] = ProbeCheck(
                                status="warn",
                                endpoint=search_url,
                                http_status=s_resp.status_code,
                                latency_ms=s_lat,
                                message=s_diag.message,
                            )
                    elif s_resp.status_code == 200:
                        try:
                            s_data = s_resp.json()
                        except Exception:
                            error_category = "invalid_response"
                            error = "/api/search did not return valid JSON"
                            checks["search"] = ProbeCheck(
                                status="fail",
                                endpoint=search_url,
                                http_status=200,
                                latency_ms=s_lat,
                                message=error,
                            )
                        else:
                            if isinstance(s_data, dict) and s_data.get("status") == "OK":
                                total = (s_data.get("data") or {}).get("total_count")
                                if isinstance(total, int):
                                    dataset_count = total
                                checks["search"] = ProbeCheck(
                                    status="pass",
                                    endpoint=search_url,
                                    http_status=200,
                                    latency_ms=s_lat,
                                    observed_value=dataset_count,
                                    observed_unit="datasets" if dataset_count is not None else None,
                                )
                            else:
                                checks["search"] = ProbeCheck(
                                    status="fail",
                                    endpoint=search_url,
                                    http_status=200,
                                    latency_ms=s_lat,
                                    message="Unexpected response from /api/search",
                                )
                except Exception as exc:
                    s_lat = round((time.perf_counter() - t_s) * 1000.0, 2)
                    checks["search"] = ProbeCheck(
                        status="warn",
                        endpoint=search_url,
                        latency_ms=s_lat,
                        message=str(exc),
                    )

            if level == "status" and reachable and error_category in (None, "auth_required"):
                try:
                    si_resp = requests.get(
                        server_info_url, headers=req_headers, timeout=timeout, verify=self.ssl_verify
                    )
                    if si_resp.status_code == 200:
                        si_data = si_resp.json()
                        if isinstance(si_data, dict) and si_data.get("status") == "OK":
                            extended["server_name"] = (si_data.get("data") or {}).get("message")
                            checks["server_info"] = ProbeCheck(
                                status="pass",
                                endpoint=server_info_url,
                                http_status=200,
                                observed_value=extended["server_name"],
                            )
                except Exception as exc:
                    checks["server_info"] = ProbeCheck(
                        status="warn",
                        endpoint=server_info_url,
                        message=str(exc),
                    )

                try:
                    ef_resp = requests.get(
                        export_formats_url, headers=req_headers, timeout=timeout, verify=self.ssl_verify
                    )
                    if ef_resp.status_code == 200:
                        ef_data = ef_resp.json()
                        if isinstance(ef_data, dict) and ef_data.get("status") == "OK":
                            raw_formats = ef_data.get("data")
                            if isinstance(raw_formats, list):
                                extended["export_formats"] = raw_formats
                            elif isinstance(raw_formats, dict):
                                extended["export_formats"] = list(raw_formats.keys())
                            checks["export_formats"] = ProbeCheck(
                                status="pass",
                                endpoint=export_formats_url,
                                http_status=200,
                                observed_value=len(extended["export_formats"] or []),
                                observed_unit="formats",
                            )
                except Exception:
                    # /api/info/exportFormats was introduced in Dataverse 6.5; tolerate failures cleanly
                    pass

        status = derive_status_from_checks(
            checks,
            reachable=reachable,
            requires_auth=requires_auth,
            tls_valid=tls_valid,
            tls_status=tls_status,
        )
        availability = classify_availability(
            reachable=reachable,
            status=status,
            error_category=error_category,
            requires_auth=requires_auth,
        )
        return ServerHealthReport(
            server_id=clean_host,
            host=clean_host,
            url=base_url,
            platform="dataverse",
            status=status,
            healthy=status in ("pass", "warn"),
            availability=availability,
            level=level,
            source="live",
            reachable=reachable,
            http_status=http_status,
            latency_ms=latency_ms,
            tls_valid=tls_valid,
            tls_status=tls_status,
            tls_error=tls_error,
            requires_auth=requires_auth,
            blocking_provider=blocking_provider,
            error_category=error_category,
            error=error,
            software_version=software_version,
            dataset_count=dataset_count,
            checks=checks,
            extended=extended,
        )

    def is_healthy(self, timeout: float = 5.0) -> bool:
        """Return ``True`` when the Dataverse version endpoint responds with a healthy status."""
        return self.check_health(level="liveness", timeout=timeout).healthy
